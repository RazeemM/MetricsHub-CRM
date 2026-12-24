"""Merging duplicate accounts and finding likely duplicates."""
import datetime as dt
from decimal import Decimal

from sqlalchemy import delete, select

from app.db import SessionLocal
from app.entitlements import AccountMatcher
from app.models import Account, AccountTechnology, Activity, Contact, Entitlement, InstallBaseLine
from app.services import find_or_create_account


def _acc(client, name, **extra):
    r = client.post("/api/accounts", json={"name": name, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def test_find_and_merge_duplicates(client, ref):
    keep = _acc(client, "KraftHeinz", account_type="customer", country="USA")
    drop = _acc(client, "Kraft Heinz Company", domain="kraftheinz.example", phone="+1 555 0100",
                notes="From the Freshsales import")
    other = _acc(client, "Krafton Games")  # similar start, different company
    child = _acc(client, "Kraft Heinz Canada", parent_id=drop["id"])
    contact = client.post("/api/contacts", json={"first_name": "Ann", "email": "ann@kraftheinz.example",
                                                 "account_id": drop["id"]}).json()
    opp = client.post("/api/opportunities", json={"title": "Kraft Heinz - Datadog", "account_id": drop["id"],
                                                  "brand_id": ref["brands"]["SENTRY"]}).json()
    inq = client.post("/api/inquiries", json={"title": "Pricing question", "account_id": drop["id"]}).json()
    client.post("/api/activities", json={"type": "note", "subject": "Call", "account_id": drop["id"]})
    client.put(f"/api/accounts/{keep['id']}/technologies/splunk", json={"status": "confirmed"})
    client.put(f"/api/accounts/{drop['id']}/technologies/splunk", json={"status": "rejected"})  # collides
    client.put(f"/api/accounts/{drop['id']}/technologies/dynatrace", json={"status": "confirmed"})
    with SessionLocal() as db:
        db.add(Entitlement(account_id=drop["id"], brand_id=ref["brands"]["SENTRY"], quantity=Decimal(5),
                           product_name="Sentry Storage Monitor", end_date=dt.date.today() + dt.timedelta(days=300)))
        db.add(InstallBaseLine(account_id=drop["id"], csn="9999", line_key="MERGE-TEST-1", product_name="Sentry X",
                               quantity=Decimal(1), removed=False, first_seen=dt.date.today(),
                               last_seen=dt.date.today()))
        db.commit()

    # duplicates: KraftHeinz / Kraft Heinz Company (legal form ignored, spaces ignored), not Krafton Games
    groups = client.get("/api/accounts/duplicates").json()
    g = next(g for g in groups if keep["id"] in [a["id"] for a in g["accounts"]])
    ids = {a["id"] for a in g["accounts"]}
    assert drop["id"] in ids and other["id"] not in ids and "same name" in g["reasons"]
    assert any(drop["id"] in [a["id"] for a in x["accounts"]]
               for x in client.get("/api/accounts/duplicates", params={"account_id": keep["id"]}).json())

    pv = client.get(f"/api/accounts/{keep['id']}/merge-preview", params={"other": drop["id"]}).json()
    c = pv["drop"]["counts"]
    assert c["contacts"] == 1 and c["opportunities"] == 1 and c["licence lines"] == 1 and c["child accounts"] == 1
    assert c["install base lines"] == 1 and c["current activities"] == 1 and c["observability platform entries"] == 2
    assert {f["field"]: f["drop"] for f in pv["fields"]}["phone"] == "+1 555 0100"
    assert client.post(f"/api/accounts/{keep['id']}/merge", json={"other_id": keep["id"]}).status_code == 422
    assert client.post(f"/api/accounts/{keep['id']}/merge",
                       json={"other_id": drop["id"], "fields": {"nope": "drop"}}).status_code == 422

    # merge, taking the other account's name; empty fields are filled, notes joined
    r = client.post(f"/api/accounts/{keep['id']}/merge",
                    json={"other_id": drop["id"], "fields": {"name": "drop"}})
    assert r.status_code == 200, r.text
    merged = r.json()
    assert merged["name"] == "Kraft Heinz Company" and merged["domain"] == "kraftheinz.example"
    assert merged["phone"] == "+1 555 0100" and merged["country"] == "USA" and merged["account_type"] == "customer"
    assert client.get(f"/api/accounts/{drop['id']}").status_code == 404
    with SessionLocal() as db:
        k = db.get(Account, keep["id"])
        assert k.extra["aka"] == ["KraftHeinz"] and k.notes == "From the Freshsales import"
        assert db.get(Contact, contact["id"]).account_id == keep["id"]
        assert db.get(Account, child["id"]).parent_id == keep["id"]
        assert db.scalar(select(Entitlement.account_id).where(Entitlement.product_name == "Sentry Storage Monitor")) \
            == keep["id"]
        assert db.scalar(select(InstallBaseLine.account_id).where(InstallBaseLine.line_key == "MERGE-TEST-1")) \
            == keep["id"]
        techs = {(t.technology, t.status) for t in db.scalars(select(AccountTechnology).where(
            AccountTechnology.account_id == keep["id"]))}
        assert techs == {("splunk", "confirmed"), ("dynatrace", "confirmed")}  # the kept account's choice wins
        note = db.scalar(select(Activity).where(Activity.account_id == keep["id"],
                                                Activity.subject == "Merged with Kraft Heinz Company"))
        assert note and "1 contacts" in note.body
        # later imports find the merged spelling
        assert AccountMatcher(db).find("KraftHeinz Inc.").id == keep["id"]
        assert find_or_create_account(db, "kraftheinz", None).id == keep["id"]
        db.execute(delete(Entitlement).where(Entitlement.product_name == "Sentry Storage Monitor"))
        db.execute(delete(InstallBaseLine).where(InstallBaseLine.line_key == "MERGE-TEST-1"))
        db.commit()
    assert client.get(f"/api/opportunities/{opp['id']}").json()["account_id"] == keep["id"]
    assert client.get(f"/api/inquiries/{inq['id']}").json()["account"]["id"] == keep["id"]

    # different companies with similar names can be dismissed
    a = _acc(client, "Grupo Bimbo Norte")
    b = _acc(client, "Grupo Bimba Norte")
    assert any({a["id"], b["id"]} <= {x["id"] for x in g["accounts"]}
               for g in client.get("/api/accounts/duplicates").json())
    assert client.post(f"/api/accounts/{a['id']}/not-duplicate", json={"other_id": b["id"]}).status_code == 204
    assert not any({a["id"], b["id"]} <= {x["id"] for x in g["accounts"]}
                   for g in client.get("/api/accounts/duplicates").json())
