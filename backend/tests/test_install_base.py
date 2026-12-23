"""BMC install base: reading the report, matching customers, snapshots, renewals, comparisons and platforms."""
import datetime as dt
import io
import json
from decimal import Decimal

import openpyxl
import pytest
from sqlalchemy import delete, func, select

from app import install_base as ib
from app.db import SessionLocal
from app.models import (
    Account,
    BmcCustomer,
    BmcSku,
    Entitlement,
    InstallBaseImport,
    InstallBaseLine,
    Notification,
    Opportunity,
)

HEAD = ["Product Business Unit Code", "Product Family Code", "Order1 FYQ", "Order Date",
        "Subscription Owner Account Csn", "Subscription Owner Account Name", "Ship To Site Country", "Geo",
        "Product Sku", "Product Name", "Product Status", "Marketing Schedule Smart Number", "Marketing Schedule Name",
        "Removed Product Flag", "Marketing Schedule Status", "Product Rate Plan Name", "Rate Plan Name",
        "Rate Plan Charge Number", "Rate Plan Charge Effective End Date (Product End date)", "Subscription Number",
        "Subscription Start Date", "Subscription End Date", "Subscription FYQ", "Subscription Status", "Quantity",
        "Product Rate Plan Smart Number", "Product Rate Plan Charge Revenue Type", "Product Rate Plan Service Type",
        "Product Rate Plan License Type", "Service Category", "Tier Coverage", "Tier Currency", "Tier Sales Area",
        "Industry", "Agreement Number", "SaaS Governing Agreement Number", "Agreement Name"]
SKU_HEAD = ["BU", "Product Line", "Product Family", "Segment", "Sub Segment", "Smart Number", "Product Name",
            "Projected Obsolete Date(POD)", "Status", "Sub Type", "Marketing Schedule Legacy Smart Number",
            "Marketing Schedule Name", "Marketing Schedule Status", "Marketing Schedule Code"]
TODAY = dt.date.today()


@pytest.fixture(autouse=True)
def _cleanup(client):
    """Leave no licences or install base behind: other test modules start from empty licence tables."""
    with SessionLocal() as db:
        before = db.scalar(select(func.coalesce(func.max(Entitlement.id), 0)))
        notes = db.scalar(select(func.coalesce(func.max(Notification.id), 0)))
    yield
    with SessionLocal() as db:
        db.execute(delete(Entitlement).where(Entitlement.id > before))
        db.execute(delete(Notification).where(Notification.id > notes))
        for model in (InstallBaseLine, BmcCustomer, InstallBaseImport, BmcSku):
            db.execute(delete(model))
        db.commit()
D = dt.datetime


def row(csn, customer, product, charge, sub, end, qty, *, family="ITOM ON PREM", status="AVAILABLE", revenue="License",
        service="OPS", plan=None, product_end=None, removed=False, start=None, order=D(1900, 1, 1),
        agreement="OF Customer_Partner Co_0", country="Germany", industry=None):
    values = {
        "Product Family Code": family, "Order Date": order, "Subscription Owner Account Csn": csn,
        "Subscription Owner Account Name": customer, "Ship To Site Country": country, "Geo": "EMEA",
        "Product Name": product + "Â\xa0", "Product Status": status, "Marketing Schedule Name": product + " - MarketZone",
        "Removed Product Flag": "True" if removed else "False", "Product Rate Plan Name": plan or f"{product} - MZ : x : {service}",
        "Rate Plan Charge Number": charge, "Rate Plan Charge Effective End Date (Product End date)": product_end or end,
        "Subscription Number": sub, "Subscription Start Date": start or D(2023, 1, 1), "Subscription End Date": end,
        "Subscription Status": "Active", "Quantity": qty, "Product Rate Plan Charge Revenue Type": revenue,
        "Product Rate Plan Service Type": service, "Tier Currency": "EUR", "Industry": industry,
        "Agreement Number": "00912345.0", "Agreement Name": agreement}
    return [values.get(h) for h in HEAD]


def workbook(rows, skus=()):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "SKU list"
    ws.append(SKU_HEAD)
    for s in skus:
        ws.append(s)
    ws2 = wb.create_sheet("Install ")
    ws2.append(HEAD)
    for r in rows:
        ws2.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


SOON = D.combine(TODAY + dt.timedelta(days=30), dt.time())
LATER = D(2029, 6, 30)
ROWS = [
    # Alpha Bank: matched by name; a subscription ending soon, a Transition TrueSight product with a perpetual
    # licence and its support, a line whose product ended, a removed line, a 1900 order date
    row("1001", "Alpha Bank AG", "Sentry Hardware Monitor for BMC Helix Operations Management OnPrem", "C-1", "A-S1",
        SOON, 120),
    row("1001", "Alpha Bank AG", "Sentry Storage Analyzer for TrueSight Operations Management", "C-2", "A-S2", LATER,
        40, status="TRANSITION", service="Perpetual", revenue="License"),
    row("1001", "Alpha Bank AG", "Sentry Storage Analyzer for TrueSight Operations Management", "C-3", "A-S2", LATER,
        40, status="TRANSITION", service="Perpetual", revenue="Support"),
    row("1001", "Alpha Bank AG", "Sentry Monitoring Studio for TrueSight Operations Management", "C-4", "A-S2", LATER,
        5, status="TRANSITION", product_end=D(2024, 3, 31)),
    row("1001", "Alpha Bank AG", "Sentry Integrator for BMC Solutions", "C-5", "A-S2", LATER, 1, removed=True),
    # Beta Telecom: unknown, a SaaS customer (BMC Helix SaaS) with the partner in the agreement name
    row("2002", "Beta Telecom Ltd", "Sentry Bundle for BMC Helix Operations Management - Resource Unit", "C-6", "A-S3",
        LATER, 35, family="ITOM SAAS", service="SaaS", revenue="SaaS", agreement="OF Beta Teleco_Wipro Limi_0",
        order=D(2026, 3, 23), industry="Telecommunication"),
]
SKUS = [["DSOM", "ITOM", "ITOM ON PREM", "TSOM ON PREM", "MZD SENTRY", "LY10S.0.0.00",
         "Sentry Storage Analyzer for TrueSight Operations Management", D(2027, 12, 31), "TRANSITION",
         "LY - LICENSED 3RD PARTY", "MS10S.1.0.001", "Sentry Storage Analyzer for TSOM - MarketZone", "TRANSITION",
         "GBMC 1000"]]


def test_parse_cleans_values_and_reads_skus():
    r = ib.parse(workbook(ROWS, SKUS), "Sentry_Install___12_Dec_2026.xlsx")
    assert r.report_date == dt.date(2026, 12, 12) and len(r.lines) == 6 and len(r.skus) == 1
    first = r.lines[0]
    assert first.product_name == "Sentry Hardware Monitor for BMC Helix Operations Management OnPrem"  # no "Â\xa0"
    assert first.order_date is None and first.agreement_number == "00912345" and first.currency == "EUR"
    assert r.lines[4].removed is True and r.skus[0]["obsolete_on"] == dt.date(2027, 12, 31)
    assert ib.partner_hint("OF Beta Teleco_Wipro Limi_0", "Beta Telecom Ltd") == "Wipro Limi"
    assert ib.partner_hint("OF Example Bank_0", "Example Bank") is None
    assert ib.report_date_from("Sentry Install - 3 March 2027.xlsx") == dt.date(2027, 3, 3)


def test_bad_files_are_refused(client):
    files = {"file": ("x.xlsx", b"not a workbook", "application/octet-stream")}
    assert client.post("/api/install-base/import", files=files).status_code == 422
    wb = openpyxl.Workbook()
    wb.active.append(["Customer", "Product"])
    buf = io.BytesIO()
    wb.save(buf)
    r = client.post("/api/install-base/import", files={"file": ("x.xlsx", buf.getvalue(), "application/octet-stream")})
    assert r.status_code == 422 and "Subscription Owner Account Csn" in r.json()["detail"]


def test_import_review_snapshot_renewals_compare_and_platforms(client, ref):
    alpha = client.post("/api/accounts", json={"name": "Alpha Bank", "account_type": "prospect"}).json()
    chosen = client.post("/api/accounts", json={"name": "Beta Group (chosen)"}).json()
    raw = workbook(ROWS, SKUS)
    files = lambda: {"file": ("Sentry Install - 12 Dec 2026.xlsx", raw, "application/octet-stream")}  # noqa: E731

    # dry run: Alpha matched by name ("AG" is a legal form), Beta would be a new account
    dry = client.post("/api/install-base/import", files=files(), data={"commit": "false"}).json()
    m = {x["csn"]: x for x in dry["matches"]}
    assert dry["dry_run"] and dry["customers"] == 2 and dry["subscriptions"] == 3
    assert m["1001"]["how"] == "name" and m["1001"]["account_id"] == alpha["id"] and m["2002"]["how"] == "new"
    with SessionLocal() as db:
        assert not db.scalars(select(InstallBaseLine)).first()

    # commit, with Beta sent to an account chosen by the user
    res = client.post("/api/install-base/import", files=files(),
                      data={"commit": "true", "overrides": json.dumps({"2002": chosen["id"]})})
    assert res.status_code == 200, res.text
    res = res.json()
    assert res["created"] == 6 and res["accounts_created"] == 0 and res["skus"] == 1
    assert res["renewal_opportunities"] == 1  # Alpha's subscription ending in 30 days, not covered by a fee report
    with SessionLocal() as db:
        a = db.get(Account, alpha["id"])
        assert a.account_type == "customer" and a.country == "Germany"
        opp = db.scalar(select(Opportunity).where(Opportunity.account_id == alpha["id"],
                                                  Opportunity.external_source == "install_base"))
        assert opp and opp.deal_type == "renewal" and len(opp.line_items) == 1 and opp.line_items[0].quantity == 120
        assert "Update from a BMC quote" in opp.description

    # account view: subscriptions with line statuses
    view = client.get(f"/api/accounts/{alpha['id']}/install-base").json()
    assert view["customer_numbers"] == [{"csn": "1001", "name": "Alpha Bank AG"}]
    statuses = {ln["charge_number"]: ln["status"] for s in view["subscriptions"] for ln in s["lines"]}
    assert statuses == {"C-1": "active", "C-2": "active", "C-3": "active", "C-4": "ended", "C-5": "removed"}
    beta = client.get(f"/api/accounts/{chosen['id']}/install-base").json()
    assert beta["subscriptions"][0]["partner_hint"] == "Wipro Limi"

    # the next report matches by customer number; a line missing from it is dropped
    raw2 = workbook(ROWS[:3] + ROWS[4:], SKUS)
    again = client.post("/api/install-base/import", data={"commit": "true", "report_date": "2027-01-15"},
                        files={"file": ("ib.xlsx", raw2, "application/octet-stream")}).json()
    assert {x["how"] for x in again["matches"]} == {"csn"} and again["dropped"] == 1
    assert again["renewal_opportunities"] == 0  # handled once per end date
    older = client.post("/api/install-base/import", data={"report_date": "2026-11-01"},
                        files={"file": ("ib.xlsx", raw2, "application/octet-stream")}).json()
    assert any("newer install base" in w for w in older["warnings"])

    # comparison with the CRM's licences: Alpha has a MarketZone hardware licence, nothing for storage
    with SessionLocal() as db:
        db.add(Entitlement(account_id=alpha["id"], brand_id=ref["brands"]["SENTRY"], quantity=Decimal(120),
                           source="bmc_mzd", product_name="Sentry Hardware Monitor for BMC Helix Operations Management",
                           start_date=TODAY - dt.timedelta(days=300), end_date=TODAY + dt.timedelta(days=30)))
        db.add(Entitlement(account_id=alpha["id"], brand_id=ref["brands"]["SENTRY"], quantity=Decimal(9),
                           source="bmc_mzd", product_name="Sentry Backup Monitor for BMC Helix Operations Management",
                           start_date=TODAY - dt.timedelta(days=300), end_date=TODAY + dt.timedelta(days=200)))
        db.commit()
    cmp = client.get("/api/install-base/compare").json()
    missing = {(x["account"], x["family"]) for x in cmp["missing_in_crm"]}
    assert ("Alpha Bank", "Storage") in missing and ("Alpha Bank", "Hardware") not in missing
    assert ("Beta Group (chosen)", "Bundle (BMC Helix Operations Mgmt)") in missing
    assert [(x["account"], x["family"]) for x in cmp["not_in_install_base"]
            if x["account_id"] in (alpha["id"], chosen["id"])] == [("Alpha Bank", "Backup")]
    assert [x["product"] for x in cmp["dropped"]] == ["Sentry Monitoring Studio for TrueSight Operations Management"]

    targets = {x["account"]: x for x in client.get("/api/install-base/migration").json()}
    assert targets["Alpha Bank"]["transition"] == ["Sentry Storage Analyzer for TrueSight Operations Management"]
    assert targets["Alpha Bank"]["perpetual"] and targets["Alpha Bank"]["obsolete_on"] == "2027-12-31"
    assert "Beta Group (chosen)" not in targets

    s = client.get("/api/install-base/summary").json()
    assert s["report_date"] == "2027-01-15" and s["customers"] == 2 and s["ending_90d"]["customers"] == 1
    assert s["platforms"] == {"BMC Helix OnPrem": 1, "TrueSight": 1, "BMC Helix SaaS": 1}
    assert client.get("/api/install-base/skus").json()[0]["status"] == "TRANSITION"
    assert len(client.get("/api/install-base/imports").json()) == 2

    # observability platforms: BMC Helix (OnPrem, SaaS) and TrueSight from the install base
    ids = lambda key: {a["id"] for a in client.get("/api/accounts", params={"technology": key,  # noqa: E731
                                                                              "page_size": 500}).json()["items"]}
    assert alpha["id"] in ids("bmc_truesight") and alpha["id"] in ids("bmc_helix")
    assert chosen["id"] in ids("bmc_helix") and chosen["id"] not in ids("bmc_truesight")
    tech = client.get(f"/api/accounts/{chosen['id']}/technologies").json()["items"]
    assert tech[0]["key"] == "bmc_helix" and tech[0]["evidence"][0]["source"] == "install_base"
    assert "BMC Helix SaaS" in tech[0]["evidence"][0]["detail"]


def test_renewal_left_to_fee_report_when_covered(client, ref):
    acc = client.post("/api/accounts", json={"name": "Gamma Covered SA"}).json()
    with SessionLocal() as db:
        db.add(Entitlement(account_id=acc["id"], brand_id=ref["brands"]["SENTRY"], quantity=Decimal(10),
                           source="bmc_mzd", product_name="Sentry Storage Monitor for BMC Helix Operations Management",
                           start_date=TODAY - dt.timedelta(days=330), end_date=TODAY + dt.timedelta(days=40)))
        db.commit()
    raw = workbook([row("3003", "Gamma Covered SA", "Sentry Storage Monitor for BMC Helix Operations Management OnPrem",
                        "C-G1", "A-SG", D.combine(TODAY + dt.timedelta(days=35), dt.time()), 10)])
    client.post("/api/install-base/import", data={"commit": "true"},
                files={"file": ("ib.xlsx", raw, "application/octet-stream")})
    with SessionLocal() as db:
        res = ib.open_renewal_opportunities(db, dry_run=True)
        assert res.covered >= 1
        assert not db.scalar(select(Opportunity).where(Opportunity.account_id == acc["id"]))
