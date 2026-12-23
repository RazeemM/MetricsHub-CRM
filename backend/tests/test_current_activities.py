"""Current activities (queries, RFIs... that are not deals yet) and the dashboard's What's new."""
import datetime as dt


def _account(client, name):
    r = client.post("/api/accounts", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


def test_current_activity_lifecycle_and_conversion(client, ref):
    acc = _account(client, "RFI Bank")
    contact = client.post("/api/contacts", json={"first_name": "Rita", "last_name": "Fields",
                                                 "email": "rita@rfi-bank.example", "account_id": acc["id"]}).json()
    # the account follows the contact when only the contact is given
    r = client.post("/api/inquiries", json={"title": "RFI: hardware monitoring for 3 data centres", "kind": "rfi",
                                            "priority": "high", "channel": "email", "contact_id": contact["id"],
                                            "brand_id": ref["brands"]["METRICSHUB"],
                                            "due_on": (dt.date.today() - dt.timedelta(days=1)).isoformat()})
    assert r.status_code == 201, r.text
    i = r.json()
    assert i["account"]["id"] == acc["id"] and i["status"] == "open" and i["overdue"] is True
    assert i["owner"]["full_name"] == "Administrator" and i["received_on"] == dt.date.today().isoformat()

    q = client.post("/api/inquiries", json={"title": "Does MetricsHub support IBM i?", "kind": "technical"}).json()
    assert client.post("/api/inquiries", json={"title": "x", "status": "converted"}).status_code == 422
    assert client.post("/api/inquiries", json={"title": "x", "account_id": 999999}).status_code == 422

    # an activity can be logged on it
    a = client.post("/api/activities", json={"type": "call", "subject": "Clarified the RFI scope",
                                              "inquiry_id": i["id"]})
    assert a.status_code == 201, a.text
    assert client.get("/api/activities", params={"inquiry_id": i["id"]}).json()["total"] == 1

    # listing: open first, filters
    open_ids = [x["id"] for x in client.get("/api/inquiries").json()["items"]]
    assert open_ids.index(i["id"]) < open_ids.index(q["id"])  # high priority and overdue first
    assert [x["id"] for x in client.get("/api/inquiries", params={"kind": "technical"}).json()["items"]] == [q["id"]]
    assert client.get("/api/inquiries", params={"q": "rfi-bank"}).json()["items"][0]["id"] == i["id"]
    assert [x["id"] for x in client.get("/api/inquiries", params={"account_id": acc["id"]}).json()["items"]] == [i["id"]]
    platform = _account(client, "RFI Platform")
    via = client.post("/api/inquiries", json={"title": "Partner asks about Grafana", "kind": "partner",
                                              "referring_platform_id": platform["id"]}).json()
    by_platform = client.get("/api/inquiries", params={"referring_platform_id": platform["id"], "status": "all"}).json()
    assert [x["id"] for x in by_platform["items"]] == [via["id"]]
    client.delete(f"/api/inquiries/{via['id']}")

    # answering closes it (closed_at set), reopening clears it
    ans = client.patch(f"/api/inquiries/{q['id']}", json={"status": "answered", "outcome": "Yes, via JDBC"}).json()
    assert ans["closed_at"] and ans["overdue"] is False
    assert q["id"] in [x["id"] for x in client.get("/api/inquiries", params={"status": "done"}).json()["items"]]
    reopened = client.patch(f"/api/inquiries/{q['id']}", json={"status": "in_progress"}).json()
    assert reopened["closed_at"] is None
    assert client.patch(f"/api/inquiries/{q['id']}", json={"status": "converted"}).status_code == 422

    summary = client.get("/api/inquiries/summary").json()
    assert summary["open"] >= 2 and summary["overdue"] >= 1 and summary["open_by_kind"]["rfi"] >= 1

    # converting needs an account and a brand, and creates a New Business opportunity once
    assert client.post(f"/api/inquiries/{q['id']}/convert", json={}).status_code == 422
    conv = client.post(f"/api/inquiries/{i['id']}/convert", json={"expected_close_date": "2027-03-31"})
    assert conv.status_code == 200, conv.text
    body = conv.json()
    opp = client.get(f"/api/opportunities/{body['opportunity_id']}").json()
    assert opp["title"] == i["title"] and opp["account"]["id"] == acc["id"] and opp["stage"]["name"] == "New"
    assert opp["primary_contact"]["id"] == contact["id"] and opp["expected_close_date"] == "2027-03-31"
    assert body["inquiry"]["status"] == "converted" and body["inquiry"]["opportunity_id"] == opp["id"]
    assert client.post(f"/api/inquiries/{i['id']}/convert", json={}).status_code == 422

    assert client.delete(f"/api/inquiries/{q['id']}").status_code == 204
    assert client.get(f"/api/inquiries/{q['id']}").status_code == 404


def test_whats_new(client, ref):
    acc = _account(client, "Whats New Telecom")
    brand = ref["brands"]["SENTRY"]
    opp = client.post("/api/opportunities", json={
        "title": "WN – BHOM bundle", "account_id": acc["id"], "brand_id": brand,
        "line_items": [{"product_id": ref["products"]["SEN-BHOM-BUNDLE"]["id"], "quantity": 10}]}).json()
    stages = {s["name"]: s["id"] for s in ref["pipelines"]["new_business"]["stages"]}
    client.post(f"/api/opportunities/{opp['id']}/stage", json={"stage_id": stages["Demo"]})
    client.post(f"/api/opportunities/{opp['id']}/stage", json={"stage_id": stages["Won"]})
    client.post("/api/activities", json={"type": "meeting", "subject": "Kick-off with WN", "opportunity_id": opp["id"]})
    task = client.post("/api/activities", json={"type": "task", "subject": "Send WN the licence keys",
                                                "account_id": acc["id"]}).json()
    client.post("/api/activities", json={"type": "task", "subject": "Open task is not news",
                                         "account_id": acc["id"]})
    client.patch(f"/api/activities/{task['id']}", json={"completed_at": dt.datetime.now(dt.UTC).isoformat()})
    client.post("/api/inquiries", json={"title": "WN pricing question", "kind": "pricing", "brand_id": brand,
                                        "account_id": acc["id"]})

    r = client.get("/api/dashboard/whats-new", params={"days": 30})
    assert r.status_code == 200, r.text
    d = r.json()
    c = d["counts"]
    assert c["new_opportunities"] >= 1 and c["won"] >= 1 and c["stage_moves"] >= 1
    assert c["inquiries_opened"] >= 1 and c["new_accounts"] >= 1 and c["activities_by_type"]["meeting"] >= 1
    kinds = {(e["kind"], e["title"]) for e in d["events"]}
    assert ("opportunity_created", "WN – BHOM bundle") in kinds
    assert ("task_done", "Send WN the licence keys") in kinds
    assert ("activity", "Kick-off with WN") in kinds
    assert ("inquiry_opened", "WN pricing question") in kinds
    assert not any(t == "Open task is not news" for _, t in kinds)
    moves = [e for e in d["events"] if e["kind"] == "stage_changed" and e["title"] == "WN – BHOM bundle"]
    assert {m["outcome"] for m in moves} == {"moved", "won"} and moves[0]["detail"] == "Demo → Won"
    assert [e["at"] for e in d["events"]] == sorted((e["at"] for e in d["events"]), reverse=True)
    assert ("opportunity_created", "WN – BHOM bundle") in kinds
    tcv = [float(o["amount"]) for o in d["new_opportunities"]]  # the largest new deals, largest first
    assert len(tcv) <= 8 and tcv == sorted(tcv, reverse=True)

    # brand filter: the Sentry deal disappears under MetricsHub, accounts stay
    mh = client.get("/api/dashboard/whats-new", params={"days": 30, "brand_id": ref["brands"]["METRICSHUB"]}).json()
    assert not any(e["title"] == "WN – BHOM bundle" for e in mh["events"])
    assert any(e["kind"] == "account_created" and e["title"] == "Whats New Telecom" for e in mh["events"])
    assert client.get("/api/dashboard/whats-new", params={"days": 0}).status_code == 422
