"""Observability platforms per account: evidence in the CRM, the website check, manual corrections, filters."""
import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy import select

from app import technologies as tech
from app.db import SessionLocal
from app.jobs import run_technology_checks
from app.models import Account, Entitlement

HOME = """<html><head>
<script src="https://www.datadoghq-browser-agent.com/us1/v5/datadog-rum.js"></script>
<script>(function(w,d,s,l,i){})(window,document,'script','dataLayer','GTM-ABC1234');</script>
</head><body>Welcome</body></html>"""
GTM = "var data = {}; /* tag */ 'https://js-agent.newrelic.com/nr-loader-spa.js'; NREUM.init = {};"


def fake_fetch(pages):
    def fetch(url):
        if url in pages:
            status, body, cookies = pages[url]
            return tech.Page(url, status, body, {"server": "nginx"}, cookies)
        raise tech.CheckError("connection refused")
    return fetch


def _account(client, name, **extra):
    r = client.post("/api/accounts", json={"name": name, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def _check(account_id, fetch):
    with SessionLocal() as db:
        acc = db.get(Account, account_id)
        tech.check_account(db, acc, fetch)
        db.commit()


def test_text_patterns_and_pg_translation():
    assert tech.match_text("Sentry Storage Analyzer for TSOM (Port) - MZ") == ["bmc_truesight"]
    assert tech.match_text("BMC Software (BMC Helix)") == ["bmc_helix"]
    assert tech.match_text("Customer runs Datadog and New Relic") == ["datadog", "new_relic"]
    assert tech.match_text("Tesco telescom customer") == []  # no TSCO / SCOM inside other words
    assert tech.pg_regex(r"\bdatadog\b") == r"\ydatadog\y"


def test_website_scan_finds_agents_in_page_tag_manager_and_cookies():
    fetch = fake_fetch({
        "https://acme.example/": (200, HOME, ["dtcookie"]),
        "https://www.googletagmanager.com/gtm.js?id=GTM-ABC1234": (200, GTM, []),
    })
    url, found = tech.scan("acme.example", fetch)
    keys = dict(found)
    assert url == "https://acme.example/"
    assert set(keys) == {"datadog", "new_relic", "dynatrace"}
    assert "tag manager GTM-ABC1234" in keys["new_relic"] and "dtcookie" in keys["dynatrace"]
    # falls back to www. when the bare domain does not answer
    url, found = tech.scan("beta.example", fake_fetch({"https://www.beta.example/": (200, HOME, [])}))
    assert url == "https://www.beta.example/" and dict(found).keys() == {"datadog"}
    with pytest.raises(tech.CheckError):
        tech.scan("down.example", fake_fetch({}))


@pytest.mark.parametrize("host", ["localhost", "intranet", "crm.internal", "10.0.0.1", "printer.local"])
def test_private_hosts_are_refused(host):
    with pytest.raises(tech.CheckError):
        tech._safe_host(host)


def test_account_evidence_check_manual_and_filters(client, ref):
    acc = _account(client, "Observa Bank", domain="observa.example", account_type="customer")
    other = _account(client, "Quiet Corp", account_type="prospect")
    no_site = _account(client, "Nosite Ltd")
    client.post("/api/contacts", json={"first_name": "Al", "email": "al@nosite-mail.example", "account_id": no_site["id"]})
    client.post("/api/contacts", json={"first_name": "Bo", "email": "bo@gmail.com", "account_id": other["id"]})

    # new accounts wait for their website check
    with SessionLocal() as db:
        assert db.get(Account, acc["id"]).tech_check_pending is True

    # licence (MarketZone), deal referred by a platform partner, and a mention in a note
    with SessionLocal() as db:
        db.add_all([
            Entitlement(account_id=acc["id"], brand_id=ref["brands"]["SENTRY"], quantity=Decimal(10), source="bmc_mzd",
                        product_name="Sentry Hardware for TrueSight Operations Management",
                        end_date=dt.date.today() + dt.timedelta(days=200)),
            Entitlement(account_id=acc["id"], brand_id=ref["brands"]["SENTRY"], quantity=Decimal(5), source="bmc_mzd",
                        product_name="Sentry Storage Monitoring KM", end_date=dt.date.today() - dt.timedelta(days=30)),
        ])
        db.commit()
    datadog = client.get("/api/accounts", params={"q": "datadog", "account_type": "platform_partner"}).json()["items"][0]
    opp = client.post("/api/opportunities", json={"title": "Observa - MetricsHub", "account_id": acc["id"],
                                                  "brand_id": ref["brands"]["METRICSHUB"],
                                                  "referring_platform_id": datadog["id"]})
    assert opp.status_code == 201, opp.text
    client.post("/api/activities", json={"type": "note", "subject": "Call", "body": "They also run Zabbix for the network",
                                         "account_id": acc["id"]})

    r = client.get(f"/api/accounts/{acc['id']}/technologies").json()
    items = {i["key"]: i for i in r["items"]}
    assert items["bmc_truesight"]["status"] == "detected" and items["bmc_truesight"]["evidence"][0]["source"] == "licence"
    # a licence naming neither BMC platform backs the platform named elsewhere (TrueSight here)
    assert "bmc" not in items and any(e["strength"] == "medium" and "ended" in e["detail"]
                                      for e in items["bmc_truesight"]["evidence"])
    assert items["datadog"]["evidence"][0]["source"] == "deal"
    assert items["zabbix"]["status"] == "mentioned"

    # the background queue checks the website; the result is stored
    pages = {"https://observa.example/": (200, '<script src="https://eum.instana.io/eum.min.js"></script>', [])}
    _check(acc["id"], fake_fetch(pages))
    r = client.get(f"/api/accounts/{acc['id']}/technologies").json()
    assert r["pending"] is False and r["url"] == "https://observa.example/" and r["note"] == "1 found"
    assert {i["key"]: i["status"] for i in r["items"]}["instana"] == "detected"

    # a failed re-check keeps what was found; a successful one without the agent removes it
    _check(acc["id"], fake_fetch({}))
    r = client.get(f"/api/accounts/{acc['id']}/technologies").json()
    assert "instana" in {i["key"] for i in r["items"]} and r["note"].startswith("website not reachable")
    _check(acc["id"], fake_fetch({"https://observa.example/": (200, "<html>plain</html>", [])}))
    assert "instana" not in {i["key"] for i in client.get(f"/api/accounts/{acc['id']}/technologies").json()["items"]}

    # no website: the company email domain of a contact is used; free mail is not
    with SessionLocal() as db:
        assert tech.website_of(db, db.get(Account, no_site["id"])) == "nosite-mail.example"
        assert tech.website_of(db, db.get(Account, other["id"])) is None
    _check(other["id"], fake_fetch({}))
    with SessionLocal() as db:
        assert db.get(Account, other["id"]).tech_check_note.startswith("No website")

    # manual: confirm one, mark another as not used, undo
    r = client.put(f"/api/accounts/{acc['id']}/technologies/splunk", json={"status": "confirmed", "note": "Told us"})
    assert {i["key"]: i["status"] for i in r.json()["items"]}["splunk"] == "confirmed"
    r = client.put(f"/api/accounts/{acc['id']}/technologies/datadog", json={"status": "rejected"})
    assert {i["key"]: i["status"] for i in r.json()["items"]}["datadog"] == "rejected"
    assert client.put(f"/api/accounts/{acc['id']}/technologies/nope", json={"status": "confirmed"}).status_code == 422

    # account list: platforms per row and the filter (strong evidence only, nothing marked not used)
    row = client.get("/api/accounts", params={"q": "Observa"}).json()["items"][0]
    assert row["technologies"] == ["bmc_truesight", "splunk"]
    ids = lambda **p: {a["id"] for a in client.get("/api/accounts", params=p).json()["items"]}  # noqa: E731
    assert acc["id"] in ids(technology="bmc_truesight") and acc["id"] in ids(technology="splunk")
    assert acc["id"] not in ids(technology="datadog")  # marked as not used
    assert acc["id"] not in ids(technology="zabbix")  # a mention is not enough
    client.put(f"/api/accounts/{acc['id']}/technologies/datadog", json={"status": None})
    assert acc["id"] in ids(technology="datadog")
    assert acc["id"] in ids(technology=["zabbix", "datadog"])

    s = client.get("/api/technologies/summary").json()
    assert {r["key"] for r in s["by_technology"]} >= {"bmc_truesight", "datadog", "splunk"}

    # changing the website queues a new check; "check all" queues every account (administrators)
    with SessionLocal() as db:
        db.get(Account, acc["id"]).tech_check_pending = False
        db.commit()
    client.patch(f"/api/accounts/{acc['id']}", json={"website": "https://www.observa.example"})
    with SessionLocal() as db:
        assert db.get(Account, acc["id"]).tech_check_pending is True
    assert client.post("/api/technologies/check-all", json={}).json()["queued"] >= 3
    with SessionLocal() as db:
        partners = db.scalars(select(Account).where(Account.account_type == "platform_partner")).all()
        assert partners and not any(p.tech_check_pending for p in partners if p.tech_checked_at)

    # the queue: platform partners are skipped quickly and everything waiting gets done
    tech_fetch = fake_fetch({})
    with SessionLocal() as db:
        while tech.run_pending(db, 50, tech_fetch):
            pass
        assert not db.scalars(select(Account).where(Account.tech_check_pending.is_(True))).first()
        assert db.get(Account, datadog["id"]).tech_check_note == "Platform partner: not checked"
    assert run_technology_checks() == 0  # nothing left


def test_check_now_refuses_platform_partners(client):
    datadog = client.get("/api/accounts", params={"q": "datadog", "account_type": "platform_partner"}).json()["items"][0]
    assert client.post(f"/api/accounts/{datadog['id']}/technologies/check").status_code == 422
