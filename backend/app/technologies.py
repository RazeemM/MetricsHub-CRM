"""Observability platforms an account uses, from evidence the CRM already has and from the account's public website.

Evidence, strongest first:
  manual    a user confirmed the platform, or marked it as not used (which hides every other piece of evidence)
  install_base  a subscription in BMC's install base (Sentry products for TrueSight, BMC Helix OnPrem or SaaS)
  licence   a licence line (BMC MarketZone: Sentry products for TrueSight or BMC Helix)
  deal      an opportunity referred by a platform partner (Datadog, BMC Helix, Splunk...)
  website   a monitoring script or cookie on the account's public website (real-user monitoring agents)
  mention   the platform is named in a note, activity, opportunity or current activity (shown, but weak)

Licences, deals and mentions are read live, so they are always current. Website findings are stored: the website is
checked once per account (all accounts after the upgrade, then each new account, or when its domain or website
changes), and again only when someone asks.
"""
from __future__ import annotations

import collections
import dataclasses
import datetime as dt
import ipaddress
import logging
import re
import socket
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable

import httpx
from sqlalchemy import and_, exists, false, func, or_, select
from sqlalchemy.orm import Session

from .models import (
    Account,
    AccountTechnology,
    Activity,
    Contact,
    Entitlement,
    Inquiry,
    InstallBaseLine,
    Opportunity,
    Stage,
)

log = logging.getLogger("crm.technologies")

PARTNER_TYPES = ("platform_partner",)  # their own website says nothing about what a customer runs


@dataclasses.dataclass(frozen=True)
class Tech:
    key: str
    name: str
    category: str
    text: str | None = None  # regex for names in licences, platform partners and notes; \b is translated for Postgres
    web: tuple[str, ...] = ()  # lowercase fragments of a page or tag-manager container that reveal its agent
    cookies: tuple[str, ...] = ()
    headers: tuple[str, ...] = ()  # lowercase fragments of response header values


CATALOG: tuple[Tech, ...] = (
    Tech("bmc_helix", "BMC Helix", "Observability / AIOps",
         r"\bbmc helix\b|\bbhom\b|\bbhco\b|\bhelix (operations|continuous|itom|aiops|monitor)"),
    Tech("bmc_truesight", "BMC TrueSight / PATROL", "Infrastructure monitoring",
         r"\btrue ?sight\b|\btsom\b|\btsco\b|\bbmc patrol\b|\bpatrol agent|\bbppm\b|\bproactivenet\b"),
    Tech("bmc", "BMC (TrueSight or Helix)", "Infrastructure monitoring"),  # MarketZone licence, platform not named
    Tech("datadog", "Datadog", "Observability platform", r"\bdatadog\b",
         web=("datadoghq-browser-agent.com", "browser-intake-datadoghq", "dd_rum", "datadog-rum")),
    Tech("dynatrace", "Dynatrace", "Observability platform", r"\bdynatrace\b|\bruxit\b",
         web=("ruxitagentjs", "/ruxitagent", "js-cdn.dynatrace.com", "dynatrace.com/jstag"),
         cookies=("dtcookie", "rxvisitor"), headers=("dtrpid", "dtsinfo")),
    Tech("splunk", "Splunk", "Observability / logs", r"\bsplunk\b|\bsignalfx\b",
         web=("splunk-otel-web", "cdn.signalfx.com", "splunkrum")),
    Tech("new_relic", "New Relic", "Observability platform", r"\bnew ?relic\b",
         web=("js-agent.newrelic.com", "nreum", "bam.nr-data.net", "bam.eu01.nr-data.net")),
    Tech("appdynamics", "AppDynamics", "APM", r"\bapp ?dynamics\b",
         web=("cdn.appdynamics.com", "eum-appdynamics.com", "adrum-latest", "adrum.js", "adrum-start-time"),
         cookies=("adrum",)),
    Tech("grafana", "Grafana", "Observability platform", r"\bgrafana\b",
         web=("faro-web-sdk", "@grafana/faro", "grafana.net/collect", "faro-collector")),
    Tech("elastic", "Elastic Observability", "Observability / logs",
         r"\belastic (apm|observability|stack|cloud)\b|\bkibana\b|\belk stack\b",
         web=("elastic-apm-rum", "elasticapm.init")),
    Tech("instana", "IBM Instana", "APM", r"\binstana\b", web=("eum.instana.io", "ineum(")),
    Tech("ibm_tivoli", "IBM Tivoli / Netcool", "Infrastructure monitoring", r"\btivoli\b|\bnetcool\b"),
    Tech("azure_monitor", "Azure Monitor / Application Insights", "Observability platform",
         r"\bapplication insights\b|\bazure monitor\b|\bapp insights\b",
         web=("js.monitor.azure.com/scripts/b/ai", "az416426.vo.msecnd.net", "applicationinsights")),
    Tech("aws_cloudwatch", "Amazon CloudWatch", "Observability platform", r"\bcloudwatch\b",
         web=("client.rum.", "cwr('config'", "aws-rum-web")),
    Tech("microsoft_scom", "Microsoft SCOM", "Infrastructure monitoring",
         r"\bscom\b|\bsystem center operations manager\b"),
    Tech("solarwinds", "SolarWinds", "Infrastructure monitoring", r"\bsolar ?winds\b|\bpingdom\b",
         web=("rum-static.pingdom.net", "rum-collector.pingdom.net")),
    Tech("logicmonitor", "LogicMonitor", "Infrastructure monitoring", r"\blogic ?monitor\b"),
    Tech("zabbix", "Zabbix", "Infrastructure monitoring", r"\bzabbix\b"),
    Tech("nagios", "Nagios", "Infrastructure monitoring", r"\bnagios\b"),
    Tech("prometheus", "Prometheus", "Infrastructure monitoring", r"\bprometheus\b"),
    Tech("opsramp", "OpsRamp", "Observability / AIOps", r"\bopsramp\b"),
    Tech("servicenow", "ServiceNow ITOM", "Observability / AIOps", r"\bservicenow (itom|discovery|event)"),
    Tech("sentry_io", "Sentry.io (error tracking)", "Error tracking",  # not us: its name clashes with ours
         web=("browser.sentry-cdn.com", "js.sentry-cdn.com", "ingest.sentry.io", ".ingest.us.sentry.io")),
)
BY_KEY = {t.key: t for t in CATALOG}
_RX = {t.key: re.compile(t.text, re.I) for t in CATALOG if t.text}
BMC_PARTNER = r"\bbmc\b|" + "|".join(t.text for t in CATALOG if t.key.startswith("bmc") and t.text)
NAMED_BMC = ("bmc_helix", "bmc_truesight")
STRONG_SOURCES = ("manual", "install_base", "licence", "deal", "website")


def pg_regex(pattern: str) -> str:
    """The same regex for Postgres' ~* operator: its word boundary is \\y."""
    return pattern.replace(r"\b", r"\y")


def match_text(text: str | None) -> list[str]:
    if not text:
        return []
    return [k for k, rx in _RX.items() if rx.search(text)]


# ------------------------------------------------------------------ evidence already in the CRM


@dataclasses.dataclass
class Evidence:
    source: str  # manual, licence, deal, website, mention
    detail: str
    link: str | None = None
    at: dt.datetime | dt.date | None = None
    strength: str = "high"  # high, medium, low


def _licence_evidence(db: Session, ids: list[int]) -> dict[int, dict[str, list[Evidence]]]:
    out: dict[int, dict[str, list[Evidence]]] = collections.defaultdict(lambda: collections.defaultdict(list))
    rows = db.execute(select(Entitlement.account_id, Entitlement.product_name, Entitlement.source,
                             func.max(Entitlement.end_date), func.bool_or(Entitlement.end_date.is_(None)))
                      .where(Entitlement.account_id.in_(ids))
                      .group_by(Entitlement.account_id, Entitlement.product_name, Entitlement.source)).all()
    grouped: dict[tuple[int, str], list[tuple[str, dt.date | None]]] = collections.defaultdict(list)
    for acc_id, product, source, end, perpetual in rows:
        keys = [k for k in match_text(product) if k.startswith("bmc")] or (["bmc"] if source == "bmc_mzd" else [])
        for k in keys:
            grouped[(acc_id, k)].append((product, None if perpetual else end))
    today = dt.date.today()
    for (acc_id, key), products in grouped.items():
        ends = [e for _, e in products]
        active = any(e is None or e >= today for e in ends)
        last = None if any(e is None for e in ends) else max(ends)
        names = sorted({p for p, _ in products})
        detail = names[0] + (f" (+{len(names) - 1} more)" if len(names) > 1 else "")
        detail += "" if last is None else f", {'until' if active else 'ended'} {last:%d %b %Y}"
        out[acc_id][key].append(Evidence("licence", detail, f"/accounts/{acc_id}?tab=licences", last,
                                         "high" if active else "medium"))
    return out


def _deal_evidence(db: Session, ids: list[int]) -> dict[int, dict[str, list[Evidence]]]:
    out: dict[int, dict[str, list[Evidence]]] = collections.defaultdict(lambda: collections.defaultdict(list))
    platform = Account.__table__.alias("platform")
    rows = db.execute(select(Opportunity.account_id, Opportunity.id, Opportunity.title, platform.c.name, Stage.name,
                             Opportunity.created_at)
                      .join(platform, Opportunity.referring_platform_id == platform.c.id)
                      .join(Stage, Opportunity.stage_id == Stage.id)
                      .where(Opportunity.account_id.in_(ids))
                      .order_by(Opportunity.created_at.desc())).all()
    for acc_id, opp_id, title, platform_name, stage, created in rows:
        keys = match_text(platform_name)
        if any(k.startswith("bmc") for k in keys):  # "BMC Software (BMC Helix)" refers TrueSight customers too
            keys = [k for k in keys if not k.startswith("bmc")] + ["bmc"]
        for k in keys:
            out[acc_id][k].append(Evidence("deal", f"{title} ({stage}), referred by {platform_name}",
                                           f"/opportunities/{opp_id}", created))
    return out


def _mention_evidence(db: Session, acc_id: int) -> dict[str, list[Evidence]]:
    """Names of platforms in the account's notes, activities, deals and current activities (one account only)."""
    out: dict[str, list[Evidence]] = collections.defaultdict(list)
    opp_ids = select(Opportunity.id).where(Opportunity.account_id == acc_id)
    contact_ids = select(Contact.id).where(Contact.account_id == acc_id)
    inquiry_ids = select(Inquiry.id).where(Inquiry.account_id == acc_id)
    texts: list[tuple[str, str, str, dt.datetime | None]] = []
    for a in db.scalars(select(Activity).where(or_(Activity.account_id == acc_id, Activity.opportunity_id.in_(opp_ids),
                                                   Activity.contact_id.in_(contact_ids),
                                                   Activity.inquiry_id.in_(inquiry_ids)))
                        .order_by(Activity.created_at.desc()).limit(500)):
        link = (f"/opportunities/{a.opportunity_id}" if a.opportunity_id else
                f"/current-activities/{a.inquiry_id}" if a.inquiry_id else
                f"/contacts/{a.contact_id}" if a.contact_id else f"/accounts/{acc_id}?tab=activity")
        texts.append((f"{a.subject}\n{a.body or ''}", f"{a.type.capitalize()}: {a.subject}", link, a.created_at))
    for o in db.scalars(select(Opportunity).where(Opportunity.account_id == acc_id)):
        texts.append((f"{o.title}\n{o.description or ''}", f"Deal: {o.title}", f"/opportunities/{o.id}", o.created_at))
    for i in db.scalars(select(Inquiry).where(Inquiry.account_id == acc_id)):
        texts.append((f"{i.title}\n{i.description or ''}\n{i.outcome or ''}", f"Current activity: {i.title}",
                      f"/current-activities/{i.id}", i.created_at))
    for text, label, link, at in texts:
        for k in match_text(text):
            if len(out[k]) < 5:
                out[k].append(Evidence("mention", label[:200], link, at, "low"))
    return out


def _install_base_keys(ln) -> list[str]:
    keys = [k for k in match_text(f"{ln.product_name} {ln.marketing_name or ''}") if k.startswith("bmc")]
    if (ln.family_code or "").upper().endswith("SAAS") and "bmc_helix" not in keys:
        keys.append("bmc_helix")
    return keys or ["bmc"]


def _install_base_evidence(db: Session, ids: list[int]) -> dict[int, dict[str, list[Evidence]]]:
    """BMC's install base: each active subscription line names the BMC platform it runs on."""
    from .install_base import active_lines, platform_of

    out: dict[int, dict[str, list[Evidence]]] = collections.defaultdict(lambda: collections.defaultdict(list))
    grouped: dict[tuple[int, str], list] = collections.defaultdict(list)
    for ln in active_lines(db, ids):
        for k in _install_base_keys(ln):
            grouped[(ln.account_id, k)].append(ln)
    named = {acc for acc, k in grouped if k != "bmc"}
    for (acc_id, key), lines in grouped.items():
        if key == "bmc" and acc_id in named:
            continue  # the account's other subscriptions name the BMC platform already
        names = sorted({x.product_name for x in lines})
        end = max((x.subscription_end for x in lines if x.subscription_end), default=None)
        detail = names[0] + (f" (+{len(names) - 1} more)" if len(names) > 1 else "")
        detail += f" · {', '.join(sorted({platform_of(x) for x in lines}))}" + (f", until {end:%d %b %Y}" if end else "")
        out[acc_id][key].append(Evidence("install_base", detail, f"/accounts/{acc_id}?tab=licences", end))
    return out


def _stored(db: Session, ids: list[int]) -> dict[int, list[AccountTechnology]]:
    out: dict[int, list[AccountTechnology]] = collections.defaultdict(list)
    for r in db.scalars(select(AccountTechnology).where(AccountTechnology.account_id.in_(ids))):
        out[r.account_id].append(r)
    return out


def bulk_keys(db: Session, ids: list[int]) -> dict[int, list[str]]:
    """The platforms each account uses, from strong evidence only (for lists): no mentions, nothing marked not used."""
    if not ids:
        return {}
    lic, deals, stored = _licence_evidence(db, ids), _deal_evidence(db, ids), _stored(db, ids)
    installed = _install_base_evidence(db, ids)
    out = {}
    for i in ids:
        rejected = {r.technology for r in stored.get(i, []) if r.status == "rejected"}
        keys = set(lic.get(i, {})) | set(deals.get(i, {})) | set(installed.get(i, {})) | \
            {r.technology for r in stored.get(i, [])}
        keys -= rejected
        if keys & set(NAMED_BMC):
            keys.discard("bmc")  # another source names the BMC platform
        out[i] = sorted(keys, key=lambda k: list(BY_KEY).index(k) if k in BY_KEY else 999)
    return out


def account_technologies(db: Session, acc: Account) -> list[dict]:
    """Every platform with its evidence, for the account page."""
    ev: dict[str, list[Evidence]] = collections.defaultdict(list)
    for src in (_install_base_evidence(db, [acc.id]).get(acc.id, {}), _licence_evidence(db, [acc.id]).get(acc.id, {}),
                _deal_evidence(db, [acc.id]).get(acc.id, {}), _mention_evidence(db, acc.id)):
        for k, items in src.items():
            ev[k].extend(items)
    manual: dict[str, AccountTechnology] = {}
    for r in _stored(db, [acc.id]).get(acc.id, []):
        if r.source == "manual":
            manual[r.technology] = r
        else:
            ev[r.technology].append(Evidence("website", r.detail or "Found on the website", r.url, r.created_at))
    named = [k for k in NAMED_BMC if k in ev or (k in manual and manual[k].status != "rejected")]
    if named and "bmc" in ev and "bmc" not in manual:
        ev[named[0]].extend(ev.pop("bmc"))  # evidence that only says "BMC" backs the platform named elsewhere
    items = []
    for key in sorted(set(ev) | set(manual), key=lambda k: list(BY_KEY).index(k) if k in BY_KEY else 999):
        t = BY_KEY.get(key)
        m = manual.get(key)
        found = ev.get(key, [])
        if m and m.status == "rejected":
            status = "rejected"
        elif m:
            status = "confirmed"
        elif any(e.strength in ("high", "medium") for e in found):
            status = "detected"
        else:
            status = "mentioned"
        items.append({
            "key": key, "name": t.name if t else key, "category": t.category if t else None, "status": status,
            "note": m.detail if m else None, "set_by": m.user.full_name if m and m.user else None,
            "set_at": m.created_at if m else None,
            "evidence": [dataclasses.asdict(e) for e in sorted(found, key=lambda e: ("high", "medium", "low").index(
                e.strength))],
        })
    order = {"confirmed": 0, "detected": 1, "mentioned": 2, "rejected": 3}
    items.sort(key=lambda x: order[x["status"]])
    return items


def uses_filter(keys: Iterable[str]):
    """SQL condition: the account uses any of these platforms (strong evidence, not marked as not used)."""
    conds = []
    for key in keys:
        t = BY_KEY.get(key)
        if not t:
            continue
        stored = exists().where(AccountTechnology.account_id == Account.id, AccountTechnology.technology == key,
                                AccountTechnology.status != "rejected")
        rejected = exists().where(AccountTechnology.account_id == Account.id, AccountTechnology.technology == key,
                                  AccountTechnology.status == "rejected")
        parts = [stored]
        if key.startswith("bmc"):
            if t.text:
                lic = Entitlement.product_name.op("~*")(pg_regex(t.text))
            else:  # a MarketZone licence naming neither platform
                lic = and_(Entitlement.source == "bmc_mzd",
                           Entitlement.product_name.op("!~*")(pg_regex(BY_KEY["bmc_helix"].text)),
                           Entitlement.product_name.op("!~*")(pg_regex(BY_KEY["bmc_truesight"].text)))
            parts.append(exists().where(Entitlement.account_id == Account.id, lic))
            live = and_(InstallBaseLine.account_id == Account.id, InstallBaseLine.dropped_at.is_(None),
                        InstallBaseLine.removed.is_(False),
                        or_(InstallBaseLine.product_end.is_(None), InstallBaseLine.product_end >= InstallBaseLine.last_seen),
                        or_(InstallBaseLine.subscription_end.is_(None), InstallBaseLine.subscription_end >= func.current_date()))
            names = func.concat(InstallBaseLine.product_name, " ", func.coalesce(InstallBaseLine.marketing_name, ""))
            if t.text:
                ib = names.op("~*")(pg_regex(t.text))
                if key == "bmc_helix":
                    ib = or_(ib, InstallBaseLine.family_code.ilike("%saas"))
            else:
                ib = and_(names.op("!~*")(pg_regex(BY_KEY["bmc_helix"].text)),
                          names.op("!~*")(pg_regex(BY_KEY["bmc_truesight"].text)),
                          ~InstallBaseLine.family_code.ilike("%saas"))
            parts.append(exists().where(live, ib))
        deal_rx = BMC_PARTNER if key == "bmc" else None if key.startswith("bmc") else t.text
        if deal_rx:  # a deal referred by BMC does not say which BMC platform the customer runs
            platform = Account.__table__.alias("uses_platform")
            parts.append(exists().where(Opportunity.account_id == Account.id,
                                        Opportunity.referring_platform_id == platform.c.id,
                                        platform.c.name.op("~*")(pg_regex(deal_rx))))
        conds.append(and_(or_(*parts), ~rejected))
    return or_(*conds) if conds else false()


# ------------------------------------------------------------------ the website check


class CheckError(Exception):
    pass


USER_AGENT = "Mozilla/5.0 (compatible; MetricsHub-CRM technology check; +https://metricshub.com)"
MAX_BYTES = 2_000_000
TIMEOUT = 10.0


@dataclasses.dataclass
class Page:
    url: str
    status: int
    text: str
    headers: dict[str, str]
    cookies: list[str]


Fetcher = Callable[[str], Page]


def _safe_host(host: str) -> None:
    """Refuse addresses inside our own network: account data is typed by users and imported from files."""
    host = host.strip("[]").lower()
    if not host or host == "localhost" or host.endswith((".local", ".internal", ".localhost", ".lan", ".corp")) \
            or "." not in host:
        raise CheckError(f"{host or 'empty host'} is not a public website")
    try:
        ipaddress.ip_address(host)
        raise CheckError("websites are checked by name, not by IP address")
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        if urllib.request.getproxies():  # behind a proxy, which resolves names itself
            return
        raise CheckError(f"{host} does not exist (DNS)") from None
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise CheckError(f"{host} points to a private address")


def http_fetch(url: str) -> Page:
    """GET one page, following up to 5 redirects, each to a checked public host; at most 2 MB is read."""
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False, headers={"User-Agent": USER_AGENT,
                                                                        "Accept": "text/html,*/*;q=0.8"}) as client:
        for _ in range(6):
            parts = urllib.parse.urlsplit(url)
            if parts.scheme not in ("http", "https"):
                raise CheckError(f"unsupported address {url}")
            _safe_host(parts.hostname or "")
            with client.stream("GET", url) as r:
                if r.is_redirect and r.headers.get("location"):
                    url = urllib.parse.urljoin(url, r.headers["location"])
                    continue
                body = b""
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) >= MAX_BYTES:
                        break
                return Page(str(r.url), r.status_code, body.decode(r.encoding or "utf-8", "replace"),
                            {k.lower(): v for k, v in r.headers.items()},
                            [c.split("=", 1)[0].strip().lower() for c in r.headers.get_list("set-cookie")])
        raise CheckError("too many redirects")


def website_of(db: Session, acc: Account) -> str | None:
    """The host to check: the account's website, its domain, else its contacts' most common company email domain."""
    from .services import FREE_EMAIL_DOMAINS

    for raw in (acc.website, acc.domain):
        raw = (raw or "").strip()
        if raw:
            host = urllib.parse.urlsplit(raw if "//" in raw else f"//{raw}").hostname
            if host and "." in host:
                return host.lower()
    emails = db.scalars(select(Contact.email).where(Contact.account_id == acc.id, Contact.email.is_not(None))).all()
    domains = collections.Counter(e.rsplit("@", 1)[1].lower() for e in emails if "@" in e)
    for d, _ in domains.most_common():
        if d not in FREE_EMAIL_DOMAINS:
            return d
    return None


GTM_RX = re.compile(r"\bGTM-[A-Z0-9]{4,10}\b")


def scan(host: str, fetch: Fetcher = http_fetch) -> tuple[str, list[tuple[str, str]]]:
    """Fetch the home page (and its Google Tag Manager containers) and return (url, [(technology, what was seen)])."""
    candidates = [f"https://{host}/"] + ([f"https://www.{host}/"] if not host.startswith("www.") else []) + \
        [f"http://{host}/"]
    page, errors = None, []
    for url in candidates:
        try:
            page = fetch(url)
        except (CheckError, httpx.HTTPError) as e:
            errors.append(str(e) or e.__class__.__name__)
            continue
        if page.status < 400:
            break
        errors.append(f"HTTP {page.status}")
        page = None
    if page is None:
        raise CheckError(f"website not reachable: {errors[0] if errors else 'no answer'}")
    sources = [("home page", page.text.lower())]
    for gtm in sorted(set(GTM_RX.findall(page.text)))[:2]:  # agents are often added through the tag manager
        try:
            tag = fetch(f"https://www.googletagmanager.com/gtm.js?id={gtm}")
            if tag.status < 400:
                sources.append((f"tag manager {gtm}", tag.text.lower()))
        except (CheckError, httpx.HTTPError):
            pass
    found: dict[str, str] = {}
    for t in CATALOG:
        for where, text in sources:
            hit = next((w for w in t.web if w in text), None)
            if hit:
                found.setdefault(t.key, f"{where} loads “{hit}”")
        hit = next((c for c in t.cookies if c in page.cookies), None)
        if hit:
            found.setdefault(t.key, f"the website sets the {hit} cookie")
        header_text = " ".join(f"{k}: {v}" for k, v in page.headers.items()).lower()
        hit = next((h for h in t.headers if h in header_text), None)
        if hit:
            found.setdefault(t.key, f"the website answers with a {hit} header")
    return page.url, sorted(found.items())


def check_account(db: Session, acc: Account, fetch: Fetcher = http_fetch) -> None:
    """Check one account's website now and store what was found. The caller commits."""
    now = dt.datetime.now(dt.UTC)
    acc.tech_check_pending = False
    acc.tech_checked_at = now
    if acc.account_type in PARTNER_TYPES:
        acc.tech_check_note, acc.tech_check_url = "Platform partner: not checked", None
        return
    host = website_of(db, acc)
    if not host:
        acc.tech_check_note, acc.tech_check_url = "No website, domain or company email address to check", None
        return
    try:
        url, found = scan(host, fetch)
    except CheckError as e:
        acc.tech_check_note, acc.tech_check_url = str(e)[:255], f"https://{host}/"
        return  # keep what an earlier check found: the site may only be down for now
    acc.tech_check_url = url[:500]
    acc.tech_check_note = (f"{len(found)} found" if found else "No monitoring agent visible on the website")[:255]
    old = {r.technology: r for r in db.scalars(select(AccountTechnology).where(
        AccountTechnology.account_id == acc.id, AccountTechnology.source == "website"))}
    for key, detail in found:
        row = old.pop(key, None)
        if row:
            row.detail, row.url = detail, url[:500]
        else:
            db.add(AccountTechnology(account_id=acc.id, technology=key, source="website", status="detected",
                                     detail=detail, url=url[:500]))
    for row in old.values():  # no longer on the website
        db.delete(row)


def run_pending(db: Session, limit: int = 25, fetch: Fetcher = http_fetch) -> int:
    """Check up to `limit` accounts waiting for a check; commits after each one."""
    done = 0
    while done < limit:
        acc = db.scalars(select(Account).where(Account.tech_check_pending.is_(True)).order_by(Account.id)
                         .limit(1).with_for_update(skip_locked=True)).first()
        if acc is None:
            break
        try:
            check_account(db, acc, fetch)
        except Exception as e:  # noqa: BLE001 - one odd website must not stop the queue
            log.exception("Technology check of account %s failed", acc.id)
            acc.tech_check_pending, acc.tech_checked_at = False, dt.datetime.now(dt.UTC)
            acc.tech_check_note = f"Check failed: {e.__class__.__name__}"
        db.commit()
        done += 1
    return done
