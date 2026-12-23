"""BMC install base: what each customer currently owns of the Sentry products sold through BMC.

BMC's install base report ("Sentry Install - <date>.xlsx") has an "Install" sheet, one row per product line of a
subscription, and a "SKU list" sheet, BMC's catalogue of Sentry SKUs. It has no prices: the MarketZone fee reports
say what was invoiced, the install base what each customer owns and until when. Here it is used to:

  * tie BMC customer numbers (CSN) to accounts, so the next report matches by number;
  * show each account's subscriptions (Licences tab) and feed the account's observability platforms;
  * open renewal opportunities from subscription end dates, for what the fee reports miss (prepaid multi-year
    subscriptions, support of perpetual licences);
  * compare the install base with the CRM's licences, and list customers to move off Transition products and
    perpetual licences.

Each import is a snapshot: lines are matched on their rate plan charge number; a line missing from a later report is
marked dropped. A line is ended when BMC flags it removed, or its product end date is before the report date.
"""
from __future__ import annotations

import collections
import datetime as dt
import io
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

import openpyxl
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .entitlements import AccountMatcher, _recipients, holdings, norm_name
from .models import (
    Account,
    Activity,
    BmcCustomer,
    BmcSku,
    Brand,
    Entitlement,
    InstallBaseImport,
    InstallBaseLine,
    LineItem,
    Notification,
    Opportunity,
    Stage,
    StageHistory,
)
from .product_families import family

SOURCE = "install_base"


class ReportError(ValueError):
    pass


# ---------------------------------------------------------------- reading the workbook
COLUMNS = {  # our field: header in BMC's report (compared lower case, spaces collapsed)
    "csn": "subscription owner account csn",
    "customer": "subscription owner account name",
    "country": "ship to site country",
    "geo": "geo",
    "product_sku": "product sku",
    "product_name": "product name",
    "product_status": "product status",
    "marketing_name": "marketing schedule name",
    "removed": "removed product flag",
    "rate_plan_name": "product rate plan name",
    "charge_number": "rate plan charge number",
    "product_end": "rate plan charge effective end date (product end date)",
    "subscription_number": "subscription number",
    "subscription_start": "subscription start date",
    "subscription_end": "subscription end date",
    "subscription_status": "subscription status",
    "quantity": "quantity",
    "revenue_type": "product rate plan charge revenue type",
    "service_type": "product rate plan service type",
    "license_type": "product rate plan license type",
    "tier": "tier coverage",
    "currency": "tier currency",
    "industry": "industry",
    "agreement_number": "agreement number",
    "agreement_name": "agreement name",
    "family_code": "product family code",
    "order_date": "order date",
}
REQUIRED = ("csn", "customer", "product_name", "quantity", "subscription_end")
SKU_COLUMNS = {
    "product_line": "product line", "product_family": "product family", "segment": "segment",
    "sub_segment": "sub segment", "product_smart_number": "smart number", "product_name": "product name",
    "obsolete_on": "projected obsolete date(pod)", "status": "status",
    "smart_number": "marketing schedule legacy smart number", "marketing_name": "marketing schedule name",
    "schedule_status": "marketing schedule status", "code": "marketing schedule code",
}
DATE_IN_NAME = re.compile(r"(\d{1,2})[\s_-]+([A-Za-z]{3,9})[\s_-]+(\d{4})")


def _key(h) -> str:
    return re.sub(r"\s+", " ", str(h or "")).strip().lower()


def clean(v) -> str | None:
    """BMC's export carries stray non-breaking spaces (also mis-encoded as "Â\xa0")."""
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).replace("Â\xa0", " ").replace("\xa0", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s or None


def _date(v) -> dt.date | None:
    if isinstance(v, dt.datetime):
        v = v.date()
    if isinstance(v, dt.date):
        return None if v.year <= 1901 else v  # 1900-01-01: BMC's placeholder for "unknown"
    s = clean(v)
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%m/%d/%Y", "%d/%m/%Y"):
        try:
            d = dt.datetime.strptime(s[:11].strip(), fmt).date()
            return None if d.year <= 1901 else d
        except ValueError:
            continue
    return None


def _dec(v) -> Decimal:
    try:
        return Decimal(str(v).replace(",", "")) if v not in (None, "") else Decimal(0)
    except InvalidOperation:
        return Decimal(0)


def partner_hint(agreement: str | None, customer: str) -> str | None:
    """'OF Example Asset M_Partner Co_0' -> 'Partner Co': the partner, as far as BMC's 10 characters go."""
    if not agreement or "_" not in agreement:
        return None
    parts = [p.strip() for p in agreement.split("_")]
    middle = [p for p in parts[1:] if p and not p.isdigit()]
    if not middle:
        return None
    hint = middle[0]
    return None if norm_name(hint) and norm_name(customer).startswith(norm_name(hint)) else hint[:120]


def report_date_from(filename: str) -> dt.date | None:
    m = DATE_IN_NAME.search(filename or "")
    if not m:
        return None
    for fmt in ("%d %b %Y", "%d %B %Y"):
        try:
            return dt.datetime.strptime(f"{m[1]} {m[2][:3] if fmt == '%d %b %Y' else m[2]} {m[3]}", fmt).date()
        except ValueError:
            continue
    return None


@dataclass
class Line:
    csn: str
    customer: str
    product_name: str
    quantity: Decimal
    subscription_end: dt.date | None
    subscription_start: dt.date | None = None
    product_end: dt.date | None = None
    order_date: dt.date | None = None
    subscription_number: str | None = None
    charge_number: str | None = None
    product_sku: str | None = None
    marketing_name: str | None = None
    rate_plan_name: str | None = None
    product_status: str | None = None
    family_code: str | None = None
    revenue_type: str | None = None
    service_type: str | None = None
    license_type: str | None = None
    removed: bool = False
    tier: str | None = None
    currency: str | None = None
    agreement_number: str | None = None
    agreement_name: str | None = None
    country: str | None = None
    geo: str | None = None
    industry: str | None = None
    subscription_status: str | None = None

    @property
    def key(self) -> str:
        return (self.charge_number or "|".join(str(x) for x in (self.subscription_number, self.product_sku,
                                                                self.rate_plan_name or self.product_name,
                                                                self.revenue_type)))[:160]


@dataclass
class Report:
    report_date: dt.date
    lines: list[Line]
    skus: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _header(rows) -> tuple[int, dict[str, int]] | None:
    for i, row in enumerate(rows[:15]):
        keys = [_key(c) for c in row]
        if "subscription owner account csn" in keys or "marketing schedule legacy smart number" in keys:
            return i, {k: j for j, k in enumerate(keys) if k}
    return None


def parse(raw: bytes, filename: str = "", report_date: dt.date | None = None) -> Report:
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001 - anything unreadable is the user's file, not our bug
        raise ReportError("This is not an Excel workbook (.xlsx).") from e
    lines: list[Line] = []
    skus: list[dict] = []
    warnings: list[str] = []
    found = False
    for ws in wb.worksheets:
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        head = _header(rows)
        if not head:
            continue
        start, cols = head
        if "subscription owner account csn" in cols:
            found = True
            missing = [f for f in REQUIRED if COLUMNS[f] not in cols]
            if missing:
                raise ReportError(f"Sheet \"{ws.title}\" lacks the column(s): "
                                  + ", ".join(COLUMNS[m] for m in missing))
            idx = {f: cols[h] for f, h in COLUMNS.items() if h in cols}
            for n, row in enumerate(rows[start + 1:], start=start + 2):
                get = lambda f: row[idx[f]] if f in idx and idx[f] < len(row) else None  # noqa: E731
                csn, customer, product = clean(get("csn")), clean(get("customer")), clean(get("product_name"))
                if not (csn or customer or product):
                    continue
                if not (csn and customer and product):
                    warnings.append(f"Row {n}: no customer number, customer or product; left out")
                    continue
                ln = Line(csn=csn, customer=customer, product_name=product[:255], quantity=_dec(get("quantity")),
                          subscription_end=_date(get("subscription_end")))
                for f in ("subscription_start", "product_end", "order_date"):
                    setattr(ln, f, _date(get(f)))
                for f in ("subscription_number", "charge_number", "product_sku", "marketing_name", "rate_plan_name",
                          "product_status", "family_code", "revenue_type", "service_type", "license_type", "tier",
                          "currency", "agreement_number", "agreement_name", "country", "geo", "industry",
                          "subscription_status"):
                    v = clean(get(f))
                    setattr(ln, f, v[:255] if v else None)
                if ln.agreement_number and ln.agreement_number.endswith(".0"):
                    ln.agreement_number = ln.agreement_number[:-2]
                ln.currency = (ln.currency or "")[:3].upper() or None
                ln.removed = str(get("removed")).strip().lower() in ("true", "1", "yes")
                lines.append(ln)
        else:
            idx = {f: cols[h] for f, h in SKU_COLUMNS.items() if h in cols}
            if "smart_number" not in idx or "product_name" not in idx:
                continue
            for row in rows[start + 1:]:
                sku = {f: (row[j] if j < len(row) else None) for f, j in idx.items()}
                sku = {f: (_date(v) if f == "obsolete_on" else clean(v)) for f, v in sku.items()}
                if sku.get("smart_number") and sku.get("product_name"):
                    skus.append(sku)
    if not found:
        raise ReportError("No install base sheet found: it needs a header row with \"Subscription Owner Account "
                          "Csn\", \"Product Name\", \"Quantity\" and \"Subscription End Date\".")
    if not lines:
        raise ReportError("The install base sheet has no product lines.")
    keys = collections.Counter(ln.key for ln in lines)
    dupes = [k for k, n in keys.items() if n > 1]
    if dupes:
        warnings.append(f"{len(dupes)} rate plan charge number(s) appear more than once; the last row is kept: "
                        + ", ".join(dupes[:5]))
    inactive = sum(1 for ln in lines if ln.subscription_status and ln.subscription_status.lower() != "active")
    if inactive:
        warnings.append(f"{inactive} line(s) are on subscriptions that are not Active")
    return Report(report_date=report_date or report_date_from(filename) or dt.date.today(), lines=lines, skus=skus,
                  warnings=warnings)


# ---------------------------------------------------------------- status of a stored line
def line_status(ln: InstallBaseLine, today: dt.date | None = None) -> str:
    today = today or dt.date.today()
    if ln.dropped_at:
        return "dropped"  # no longer in BMC's install base
    if ln.removed:
        return "removed"
    if ln.product_end and ln.product_end < ln.last_seen:
        return "ended"  # the product ended within a subscription that goes on (replaced, or dropped at renewal)
    if ln.subscription_end and ln.subscription_end < today:
        return "expired"
    return "active"


def is_perpetual_licence(ln) -> bool:
    return (ln.service_type or "").lower() == "perpetual" and (ln.revenue_type or "").lower() == "license"


def active_lines(db: Session, account_ids: list[int] | None = None) -> list[InstallBaseLine]:
    stmt = select(InstallBaseLine).where(InstallBaseLine.dropped_at.is_(None), InstallBaseLine.removed.is_(False))
    if account_ids is not None:
        stmt = stmt.where(InstallBaseLine.account_id.in_(account_ids))
    return [ln for ln in db.scalars(stmt) if line_status(ln) == "active"]


# ---------------------------------------------------------------- import
@dataclass
class CustomerMatch:
    csn: str
    name: str
    country: str | None
    lines: int
    subscriptions: int
    products: list[str]
    account_id: int | None
    account: str | None
    how: str  # csn (known customer number), name (same name), chosen (by the user), new (account to create)


@dataclass
class ImportResult:
    dry_run: bool
    report_date: dt.date
    rows: int
    customers: int
    subscriptions: int
    active_lines: int
    ended_lines: int
    created: int = 0
    updated: int = 0
    dropped: int = 0
    accounts_created: int = 0
    skus: int = 0
    renewal_opportunities: int = 0
    warnings: list[str] = field(default_factory=list)
    matches: list[CustomerMatch] = field(default_factory=list)


def _match(db: Session, report: Report, overrides: dict[str, int | None]) -> list[CustomerMatch]:
    by_csn = {c.csn: c for c in db.scalars(select(BmcCustomer))}
    matcher = AccountMatcher(db)
    grouped: dict[str, list[Line]] = collections.defaultdict(list)
    for ln in report.lines:
        grouped[ln.csn].append(ln)
    out = []
    for csn, lines in sorted(grouped.items(), key=lambda g: g[1][0].customer.lower()):
        name = lines[-1].customer
        acc, how = None, "new"
        if csn in overrides:
            acc = db.get(Account, overrides[csn]) if overrides[csn] else None
            how = "chosen" if acc else "new"
        elif csn in by_csn:
            acc, how = by_csn[csn].account, "csn"
        else:
            acc = matcher.find(name)
            how = "name" if acc else "new"
        out.append(CustomerMatch(
            csn=csn, name=name, country=lines[-1].country, lines=len(lines),
            subscriptions=len({ln.subscription_number for ln in lines}),
            products=sorted({ln.product_name for ln in lines}), account_id=acc.id if acc else None,
            account=acc.name if acc else None, how=how))
    return out


def import_report(db: Session, report: Report, filename: str, *, overrides: dict[str, int | None] | None = None,
                  dry_run: bool = True, user_id: int | None = None) -> ImportResult:
    """Match the report's customers to accounts and (unless dry_run) store the snapshot. overrides: CSN -> account id
    chosen by the user, or None to create a new account."""
    overrides = overrides or {}
    matches = _match(db, report, overrides)
    today = dt.date.today()
    ended = sum(1 for ln in report.lines if ln.removed or (ln.product_end and ln.product_end < report.report_date)
                or (ln.subscription_end and ln.subscription_end < today))
    res = ImportResult(dry_run=dry_run, report_date=report.report_date, rows=len(report.lines), customers=len(matches),
                       subscriptions=len({ln.subscription_number for ln in report.lines}),
                       active_lines=len(report.lines) - ended, ended_lines=ended, warnings=list(report.warnings),
                       matches=matches, skus=len(report.skus))
    newer = db.scalar(select(func.max(InstallBaseImport.report_date)))
    if newer and newer > report.report_date:
        res.warnings.append(f"A newer install base ({newer:%d %b %Y}) was imported already: this older report "
                            "would mark lines as dropped that are still there.")
    if dry_run:
        return res

    accounts: dict[str, int] = {}
    for m in matches:
        if m.account_id is None:
            acc = Account(name=m.name[:255], country=(m.country or "")[:80] or None, account_type="customer",
                          extra={})
            db.add(acc)
            db.flush()
            m.account_id, m.account = acc.id, acc.name
            res.accounts_created += 1
        accounts[m.csn] = m.account_id
    customers = {c.csn: c for c in db.scalars(select(BmcCustomer))}
    last = {ln.csn: ln for ln in report.lines}
    for csn, account_id in accounts.items():
        src = last[csn]
        c = customers.get(csn) or BmcCustomer(csn=csn)
        c.account_id, c.name = account_id, src.customer[:255]
        c.country, c.geo, c.industry = src.country, src.geo, src.industry
        db.add(c)
        acc = db.get(Account, account_id)
        if acc.account_type == "prospect":
            acc.account_type = "customer"
        if not acc.country and src.country:
            acc.country = src.country[:80]
        if not acc.industry and src.industry:
            acc.industry = src.industry[:120]

    existing = {ln.line_key: ln for ln in db.scalars(select(InstallBaseLine))}
    seen = set()
    for src in report.lines:
        key = src.key
        seen.add(key)
        row = existing.get(key)
        if row is None:
            row = InstallBaseLine(line_key=key, first_seen=report.report_date)
            db.add(row)
            existing[key] = row
            res.created += 1
        else:
            res.updated += 1
        if row.renewal_opportunity_id and row.subscription_end != src.subscription_end:
            row.renewal_opportunity_id = None  # renewed: the next end date gets its own renewal
        row.account_id, row.csn = accounts[src.csn], src.csn
        for f in ("subscription_number", "charge_number", "product_sku", "product_name", "marketing_name",
                  "rate_plan_name", "product_status", "family_code", "revenue_type", "service_type", "license_type",
                  "quantity", "subscription_start", "subscription_end", "product_end", "order_date", "removed", "tier",
                  "currency", "agreement_number", "agreement_name", "country", "geo", "industry"):
            setattr(row, f, getattr(src, f))
        row.partner_hint = partner_hint(src.agreement_name, src.customer)
        if not row.last_seen or report.report_date >= row.last_seen:
            row.last_seen = report.report_date
        row.dropped_at = None
    for key, row in existing.items():
        if key not in seen and row.dropped_at is None and row.last_seen <= report.report_date:
            row.dropped_at = report.report_date
            res.dropped += 1
    for sku in report.skus:
        row = db.get(BmcSku, sku["smart_number"]) or BmcSku(smart_number=sku["smart_number"])
        for f, v in sku.items():
            if f != "smart_number":
                setattr(row, f, v[:255] if isinstance(v, str) else v)
        db.add(row)
    db.add(InstallBaseImport(filename=filename[:255], report_date=report.report_date, rows=res.rows,
                             customers=res.customers, subscriptions=res.subscriptions, created=res.created,
                             updated=res.updated, dropped=res.dropped, accounts_created=res.accounts_created,
                             skus=len(report.skus), created_by_id=user_id))
    db.flush()
    return res


# ---------------------------------------------------------------- renewals from subscription end dates
COVER_DAYS = 45  # a fee-report licence of the same product family ending this close covers the subscription


@dataclass
class RenewalResult:
    dry_run: bool
    days: int
    created: int = 0
    added: int = 0
    noted: int = 0
    covered: int = 0  # lines left to the fee-report renewals (a licence of the same family ends then)
    planned: list[dict] = field(default_factory=list)


def _renewable(ln: InstallBaseLine) -> bool:
    return not is_perpetual_licence(ln)  # a perpetual licence is not renewed; its Support line is


def _describe(ln: InstallBaseLine) -> str:
    parts = [ln.rate_plan_name or ln.product_name, f"qty {ln.quantity.normalize():,f}",
             f"subscription {ln.subscription_number or '?'}"]
    if ln.subscription_start:
        parts.append(f"{ln.subscription_start:%d %b %Y} to {ln.subscription_end:%d %b %Y}")
    else:
        parts.append(f"ends {ln.subscription_end:%d %b %Y}")
    if ln.service_type:
        parts.append(ln.service_type)
    if ln.product_status and ln.product_status.upper() != "AVAILABLE":
        parts.append(ln.product_status.capitalize())
    return " · ".join(parts)


def open_renewal_opportunities(db: Session, today: dt.date | None = None, dry_run: bool = False) -> RenewalResult:
    """Renewal opportunities for subscriptions ending within CRM_RENEWAL_OPPORTUNITY_DAYS that the fee reports do
    not cover. One per account: lines join an install-base renewal already open, or are noted on another open
    renewal. Each line is handled once per end date (renewal_opportunity_id)."""
    from . import renewal_deals
    from .config import get_settings
    from .services import default_pipeline, recompute, sync_contract_dates

    today = today or dt.date.today()
    days = get_settings().renewal_opportunity_days
    res = RenewalResult(dry_run=dry_run, days=days)
    if days <= 0:
        return res
    due = [ln for ln in db.scalars(select(InstallBaseLine).where(
        InstallBaseLine.dropped_at.is_(None), InstallBaseLine.removed.is_(False),
        InstallBaseLine.renewal_opportunity_id.is_(None), InstallBaseLine.subscription_end >= today,
        InstallBaseLine.subscription_end <= today + dt.timedelta(days=days)))
        if _renewable(ln) and line_status(ln, today) == "active"]
    if not due:
        return res
    ents = collections.defaultdict(list)
    for e in db.scalars(select(Entitlement).where(Entitlement.account_id.in_({ln.account_id for ln in due}))):
        if e.end_date:
            ents[e.account_id].append((family(e.product_name), e.end_date))
    groups: dict[int, list[InstallBaseLine]] = collections.defaultdict(list)
    for ln in due:
        fam = family(ln.product_name)
        if any(f == fam and abs((end - ln.subscription_end).days) <= COVER_DAYS for f, end in ents[ln.account_id]):
            res.covered += 1
            continue
        groups[ln.account_id].append(ln)
    brand = db.scalar(select(Brand).where(Brand.code == "SENTRY"))
    if not brand or not groups:
        return res
    pipeline = default_pipeline(db, "renewal")
    first_stage = next((s for s in pipeline.stages if s.kind == "open"), pipeline.stages[0])
    platform = renewal_deals._bmc(db)
    now = dt.datetime.now(dt.UTC)
    for account_id, lines in sorted(groups.items(), key=lambda g: min(x.subscription_end for x in g[1])):
        lines.sort(key=lambda x: (x.subscription_end, x.product_name))
        account = db.get(Account, account_id)
        end = min(x.subscription_end for x in lines)
        existing = renewal_deals._open_renewal(db, account_id, brand.id)
        action = "create" if not existing else ("add" if existing.external_source == SOURCE else "note")
        res.planned.append({"account_id": account_id, "account": account.name, "action": action, "end": end,
                            "opportunity_id": existing.id if existing else None,
                            "lines": [_describe(x) for x in lines]})
        if dry_run:
            continue
        body = "\n".join(f"- {_describe(x)}" for x in lines)
        if action == "note":
            opp = existing
            db.add(Activity(type="note", subject=f"BMC subscriptions ending by {end:%d %b %Y}", owner_id=opp.owner_id,
                            account_id=account_id, opportunity_id=opp.id, completed_at=now,
                            body="From BMC's install base (no prices):\n" + body))
            res.noted += 1
        else:
            if action == "create":
                currencies = {x.currency for x in lines if x.currency}
                opp = Opportunity(
                    title=f"{account.name} - Renewal {end:%b %Y} (BMC subscription)"[:255], account_id=account_id,
                    brand_id=brand.id, owner_id=account.owner_id, pipeline_id=pipeline.id, stage_id=first_stage.id,
                    deal_type="renewal", lead_source="platform_referral", route_to_market="bmc_marketzone",
                    referring_platform_id=platform.id if platform else None,
                    currency=currencies.pop() if len(currencies) == 1 else "USD", expected_close_date=end,
                    contract_start=end + dt.timedelta(days=1), term_months=12, external_source=SOURCE,
                    external_id=f"{account_id}:{end.isoformat()}",
                    description=("Opened automatically from BMC's install base: these subscriptions end within "
                                 f"{days} days and no MarketZone licence covers them. The install base has no prices: "
                                 "update the lines from the BMC renewal quote (Edit > Update from a BMC quote).\n"
                                 + body))
                sync_contract_dates(opp)
                db.add(opp)
                db.flush()
                db.add(StageHistory(opportunity_id=opp.id, from_stage_id=None, to_stage_id=first_stage.id))
                res.created += 1
            else:
                opp = existing
                opp.expected_close_date = min(opp.expected_close_date or end, end)
                res.added += 1
            pos = max((li.position for li in opp.line_items), default=-1) + 1
            for k, x in enumerate(lines):
                opp.line_items.append(LineItem(
                    position=pos + k, name=(x.rate_plan_name or x.product_name)[:200], description=_describe(x)[:2000],
                    billing_type="recurring", quantity=x.quantity if x.quantity > 0 else Decimal(1),
                    unit_price=Decimal(0), discount_pct=Decimal(0), term_months=12))
            recompute(opp)
        db.flush()
        res.planned[-1]["opportunity_id"] = opp.id
        for x in lines:
            x.renewal_opportunity_id = opp.id
        verb = {"create": "Renewal opportunity opened from BMC subscriptions", "add": "BMC subscriptions added",
                "note": "BMC subscriptions ending"}[action]
        for user in _recipients(db, account):
            db.add(Notification(user_id=user.id, kind="renewal_opportunity", link=f"/opportunities/{opp.id}",
                                title=f"{account.name}: {verb} (ends {end:%d %b %Y})", body=body[:2000]))
    if dry_run:
        db.rollback()
    else:
        db.commit()
    return res


# ---------------------------------------------------------------- views
def line_out(ln: InstallBaseLine, today: dt.date | None = None) -> dict:
    d = {c: getattr(ln, c) for c in (
        "id", "csn", "subscription_number", "charge_number", "product_sku", "product_name", "marketing_name",
        "rate_plan_name", "product_status", "family_code", "revenue_type", "service_type", "license_type", "quantity",
        "subscription_start", "subscription_end", "product_end", "order_date", "removed", "tier", "currency",
        "agreement_number", "agreement_name", "partner_hint", "first_seen", "last_seen", "dropped_at",
        "renewal_opportunity_id")}
    d["status"] = line_status(ln, today)
    d["family"] = family(ln.product_name)
    return d


def account_view(db: Session, account_id: int) -> dict:
    lines = db.scalars(select(InstallBaseLine).where(InstallBaseLine.account_id == account_id)
                       .order_by(InstallBaseLine.subscription_end, InstallBaseLine.product_name)).all()
    csns = db.scalars(select(BmcCustomer).where(BmcCustomer.account_id == account_id).order_by(BmcCustomer.csn)).all()
    subs: dict[str, dict] = {}
    for ln in lines:
        s = subs.setdefault(ln.subscription_number or "?", {
            "subscription_number": ln.subscription_number, "csn": ln.csn, "start": ln.subscription_start,
            "end": ln.subscription_end, "partner_hint": ln.partner_hint, "agreement_name": ln.agreement_name,
            "currency": ln.currency, "lines": []})
        s["lines"].append(line_out(ln))
        if ln.subscription_end and (not s["end"] or ln.subscription_end > s["end"]):
            s["end"] = ln.subscription_end
    for s in subs.values():
        st = {x["status"] for x in s["lines"]}
        s["status"] = "active" if "active" in st else sorted(st)[0]
    latest = db.scalar(select(InstallBaseImport).order_by(InstallBaseImport.report_date.desc(),
                                                          InstallBaseImport.id.desc()))
    return {"customer_numbers": [{"csn": c.csn, "name": c.name} for c in csns],
            "report_date": latest.report_date if latest else None,
            "subscriptions": sorted(subs.values(), key=lambda s: (s["status"] != "active", s["end"] or dt.date.max))}


def _accounts(db: Session, ids) -> dict[int, Account]:
    return {a.id: a for a in db.scalars(select(Account).where(Account.id.in_(set(ids))))} if ids else {}


def compare(db: Session) -> dict:
    """The install base against the CRM's licences, per account and product family."""
    today = dt.date.today()
    ib = active_lines(db)
    ib_fams: dict[int, dict[str, list[InstallBaseLine]]] = collections.defaultdict(lambda: collections.defaultdict(list))
    for ln in ib:
        ib_fams[ln.account_id][family(ln.product_name)].append(ln)
    ent_fams: dict[int, set[str]] = collections.defaultdict(set)
    for acc_id, name in db.execute(select(Entitlement.account_id, Entitlement.product_name)).all():
        ent_fams[acc_id].add(family(name))
    # (a) owned according to BMC, never in the CRM's licences
    missing = []
    for acc_id, fams in ib_fams.items():
        for fam, lines in fams.items():
            if fam not in ent_fams[acc_id]:
                missing.append({"account_id": acc_id, "family": fam, "products": sorted({x.product_name for x in lines}),
                                "quantity": sum((x.quantity for x in lines if not is_perpetual_licence(x)), Decimal(0))
                                or sum((x.quantity for x in lines), Decimal(0)),
                                "end": max((x.subscription_end for x in lines if x.subscription_end), default=None),
                                "service_types": sorted({x.service_type for x in lines if x.service_type})})
    # (b) active in the CRM (MarketZone licences), not in the install base
    hs = [h for h in holdings(db, today=today) if h.status in ("active", "renewal_due")]
    sources = dict(db.execute(select(Entitlement.id, Entitlement.source).where(
        Entitlement.id.in_([h.latest_line_id for h in hs]))).all()) if hs else {}
    not_in_ib = [{"account_id": h.account_id, "family": family(h.product_name), "product": h.product_name,
                  "quantity": h.quantity, "renewal_date": h.renewal_date, "status": h.status}
                 for h in hs if sources.get(h.latest_line_id) == "bmc_mzd"
                 and family(h.product_name) not in ib_fams.get(h.account_id, {})]
    # (c) dropped from the install base by a later report
    dropped = [{"account_id": ln.account_id, "product": ln.product_name, "quantity": ln.quantity,
                "subscription_number": ln.subscription_number, "subscription_end": ln.subscription_end,
                "dropped_at": ln.dropped_at}
               for ln in db.scalars(select(InstallBaseLine).where(InstallBaseLine.dropped_at.is_not(None))
                                    .order_by(InstallBaseLine.dropped_at.desc()))]
    names = _accounts(db, [x["account_id"] for x in missing + not_in_ib + dropped])
    for x in missing + not_in_ib + dropped:
        x["account"] = names[x["account_id"]].name if x["account_id"] in names else "?"
    key = lambda x: (x["account"].lower(), x.get("family") or x.get("product"))  # noqa: E731
    return {"missing_in_crm": sorted(missing, key=key), "not_in_install_base": sorted(not_in_ib, key=key),
            "dropped": dropped}


def migration_targets(db: Session) -> list[dict]:
    """Customers on Transition products (being phased out by BMC) or perpetual licences."""
    obsolete = {s.product_name.lower(): s.obsolete_on for s in db.scalars(select(BmcSku)) if s.obsolete_on}
    per: dict[int, dict] = {}
    for ln in active_lines(db):
        transition = (ln.product_status or "").upper() == "TRANSITION"
        perpetual = (ln.service_type or "").lower() == "perpetual"
        if not (transition or perpetual):
            continue
        p = per.setdefault(ln.account_id, {"account_id": ln.account_id, "transition": set(), "perpetual": set(),
                                           "next_end": None, "platforms": set(), "obsolete_on": None})
        if transition:
            p["transition"].add(ln.product_name)
        if perpetual:
            p["perpetual"].add(ln.product_name)
        p["platforms"].add(platform_of(ln))
        if ln.subscription_end and (p["next_end"] is None or ln.subscription_end < p["next_end"]) \
                and ln.subscription_end >= dt.date.today():
            p["next_end"] = ln.subscription_end
        pod = obsolete.get(ln.product_name.lower())
        if pod and (p["obsolete_on"] is None or pod < p["obsolete_on"]):
            p["obsolete_on"] = pod
    names = _accounts(db, per)
    open_opps = dict(db.execute(select(Opportunity.account_id, func.count())
                                .join(Stage, Opportunity.stage_id == Stage.id)
                                .where(Opportunity.account_id.in_(list(per)), Stage.kind == "open")
                                .group_by(Opportunity.account_id)).all()) if per else {}
    out = []
    for acc_id, p in per.items():
        out.append({**p, "account": names[acc_id].name, "transition": sorted(p["transition"]),
                    "perpetual": sorted(p["perpetual"]), "platforms": sorted(p["platforms"]),
                    "open_opportunities": open_opps.get(acc_id, 0)})
    return sorted(out, key=lambda x: (x["next_end"] or dt.date.max, x["account"].lower()))


def summary(db: Session) -> dict:
    today = dt.date.today()
    latest = db.scalar(select(InstallBaseImport).order_by(InstallBaseImport.report_date.desc(),
                                                          InstallBaseImport.id.desc()))
    lines = active_lines(db)
    subs = {ln.subscription_number for ln in lines}
    by_quarter: dict[str, dict] = {}
    for ln in lines:
        if not ln.subscription_end or not _renewable(ln):
            continue
        q = f"{ln.subscription_end.year} Q{(ln.subscription_end.month - 1) // 3 + 1}"
        b = by_quarter.setdefault(q, {"quarter": q, "subscriptions": set(), "customers": set(), "lines": 0})
        b["subscriptions"].add(ln.subscription_number)
        b["customers"].add(ln.account_id)
        b["lines"] += 1
    soon = [ln for ln in lines if ln.subscription_end and ln.subscription_end <= today + dt.timedelta(days=90)
            and _renewable(ln)]
    platforms = collections.Counter(p for ps in _platforms_by_account(lines).values() for p in ps)
    return {
        "report_date": latest.report_date if latest else None,
        "imported_at": latest.created_at if latest else None,
        "filename": latest.filename if latest else None,
        "customers": len({ln.account_id for ln in lines}),
        "subscriptions": len(subs),
        "active_lines": len(lines),
        "ending_90d": {"customers": len({ln.account_id for ln in soon}),
                       "subscriptions": len({ln.subscription_number for ln in soon})},
        "transition_customers": len({ln.account_id for ln in lines if (ln.product_status or "").upper() == "TRANSITION"}),
        "perpetual_customers": len({ln.account_id for ln in lines if (ln.service_type or "").lower() == "perpetual"}),
        "platforms": dict(platforms),
        "by_quarter": [{**b, "subscriptions": len(b["subscriptions"]), "customers": len(b["customers"])}
                       for _, b in sorted(by_quarter.items())],
        "skus": db.scalar(select(func.count()).select_from(BmcSku)),
    }


def platform_of(ln: InstallBaseLine) -> str:
    name = ln.product_name.lower()
    if (ln.family_code or "").upper().endswith("SAAS"):
        return "BMC Helix SaaS"
    if "truesight" in name:
        return "TrueSight"
    return "BMC Helix OnPrem" if "helix" in name or "onprem" in name else "BMC (platform not named)"


def _platforms_by_account(lines: list[InstallBaseLine]) -> dict[int, set[str]]:
    out: dict[int, set[str]] = collections.defaultdict(set)
    for ln in lines:
        out[ln.account_id].add(platform_of(ln))
    return out

