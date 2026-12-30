"""Custom reports: sections, periods, preview, PDF/Excel downloads, emailing and the schedule."""
import datetime as dt
import io
from zoneinfo import ZoneInfo

import openpyxl
import pytest

from app import mail
from app import reports as rp
from app.config import get_settings
from app.db import SessionLocal
from app.models import Report


@pytest.fixture
def log_mail(monkeypatch):
    monkeypatch.setattr(get_settings(), "mail_backend", "log")
    mail.outbox.clear()
    yield mail.outbox
    mail.outbox.clear()


ALL = [{"key": k, "options": {}} for k in rp.SECTIONS]


def test_periods():
    now = dt.datetime(2026, 12, 30, 10, tzinfo=dt.UTC)  # a Wednesday
    s, e, label = rp.period_range("previous_week", "Europe/Paris", now)
    assert (s.date(), e.date(), label) == (dt.date(2026, 12, 21), dt.date(2026, 12, 28), "21 Dec 2026 – 27 Dec 2026")
    assert rp.period_range("previous_month", "UTC", now)[2] == "01 Nov 2026 – 30 Nov 2026"
    assert rp.period_range("previous_quarter", "UTC", now)[2] == "01 Jul 2026 – 30 Sep 2026"
    assert rp.period_range("previous_quarter", "UTC", dt.datetime(2027, 2, 1, tzinfo=dt.UTC))[2] == \
        "01 Oct 2026 – 31 Dec 2026"
    assert rp.period_range("last_7_days", "UTC", now)[2] == "24 Dec 2026 – 30 Dec 2026"  # today included


def test_schedule():
    r = Report(name="x", frequency="weekly", weekday=0, hour=8, timezone="Europe/Paris", enabled=True)
    after = dt.datetime(2026, 12, 30, 10, tzinfo=dt.UTC)  # Wednesday
    nxt = rp.next_run(r, after)
    assert nxt.astimezone(ZoneInfo("Europe/Paris")) == dt.datetime(2027, 1, 4, 8, tzinfo=ZoneInfo("Europe/Paris"))
    r.frequency, r.month_day = "monthly", 31
    assert rp.next_run(r, after).astimezone(ZoneInfo("Europe/Paris")).date() == dt.date(2026, 12, 31)
    assert rp.next_run(r, dt.datetime(2027, 1, 5, tzinfo=dt.UTC)).astimezone(ZoneInfo("Europe/Paris")).date() == \
        dt.date(2027, 1, 31)
    r.frequency = "weekdays"
    sat = dt.datetime(2027, 1, 2, 12, tzinfo=dt.UTC)
    assert rp.next_run(r, sat).astimezone(ZoneInfo("Europe/Paris")).weekday() == 0
    r.frequency = "none"
    assert rp.next_run(r, after) is None


def test_build_preview_download_and_send(client, ref, log_mail):
    acc = client.post("/api/accounts", json={"name": "Report Co"}).json()
    opp = client.post("/api/opportunities", json={"title": "Report Co - Hardware", "account_id": acc["id"],
                                                  "brand_id": ref["brands"]["SENTRY"],
                                                  "expected_close_date": (dt.date.today()
                                                                          + dt.timedelta(days=10)).isoformat(),
                                                  "line_items": [{"name": "Licence", "quantity": 1,
                                                                  "unit_price": "1000", "billing_type": "one_time"}]})
    assert opp.status_code == 201, opp.text
    client.post("/api/activities", json={"type": "call", "subject": "Discovery call with Report Co",
                                         "account_id": acc["id"]})
    client.post("/api/inquiries", json={"title": "RFI from Report Co", "account_id": acc["id"],
                                        "due_on": (dt.date.today() - dt.timedelta(days=2)).isoformat()})

    cat = client.get("/api/reports/catalog").json()
    assert len(cat["categories"]) == 4 and "activity_feed" in cat["sections"] and "previous_week" in cat["periods"]

    body = {"name": "Weekly sales", "period": "last_7_days", "sections": ALL, "timezone": "Europe/Paris"}
    pv = client.post("/api/reports/preview", json=body)
    assert pv.status_code == 200, pv.text
    html = pv.json()["html"]
    assert "Discovery call with Report Co" in html and "Report Co - Hardware" in html and "RFI from Report Co" in html
    assert pv.json()["rows"]["open_inquiries"] >= 1
    # the user chooses the activities: only calls in the feed
    only_calls = {**body, "sections": [{"key": "activity_feed", "options": {"kinds": ["calls"]}}]}
    h2 = client.post("/api/reports/preview", json=only_calls).json()["html"]
    assert "Discovery call with Report Co" in h2 and "Report Co - Hardware" not in h2
    bad = client.post("/api/reports/preview", json={**body, "sections": [{"key": "nope"}]})
    assert bad.status_code == 422
    assert client.post("/api/reports/preview", json={**body, "timezone": "Mars/Olympus"}).status_code == 422

    pdf = client.post("/api/reports/download", params={"format": "pdf"}, json=body)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"

    # CRM users only as recipients; a schedule needs one
    admin = client.get("/api/auth/me").json()
    r = client.post("/api/reports", json={**body, "frequency": "weekly", "recipient_ids": [999999]})
    assert r.status_code == 422
    assert client.post("/api/reports", json={**body, "frequency": "daily"}).status_code == 422
    r = client.post("/api/reports", json={**body, "frequency": "weekly", "weekday": 0, "hour": 8,
                                          "recipient_ids": [admin["id"]]})
    assert r.status_code == 201, r.text
    rep = r.json()
    assert rep["next_run_at"] and rep["recipients"][0]["email"] == admin["email"]
    nxt = dt.datetime.fromisoformat(rep["next_run_at"]).astimezone(ZoneInfo("Europe/Paris"))
    assert nxt.weekday() == 0 and nxt.hour == 8

    x = client.get(f"/api/reports/{rep['id']}/download", params={"format": "xlsx"})
    wb = openpyxl.load_workbook(io.BytesIO(x.content))
    assert wb.sheetnames[0] == "Summary" and "Activity feed" in wb.sheetnames
    feed = wb["Activity feed"]
    assert [c.value for c in feed[1]][:3] == ["When", "Type", "What"]
    assert any(row[2] == "Discovery call with Report Co" for row in feed.iter_rows(values_only=True))

    s = client.post(f"/api/reports/{rep['id']}/send", json={"test": True})
    assert s.status_code == 200, s.text
    msg = log_mail[-1]
    assert msg.to == [admin["email"]] and msg.subject.startswith("Weekly sales · ")
    assert [a.name.rsplit(".", 1)[1] for a in msg.attachments] == ["pdf", "xlsx"]
    assert "Discovery call with Report Co" in msg.html and f"/reports/{rep['id']}" in msg.html

    # the scheduler sends what is due and plans the next one
    with SessionLocal() as db:
        row = db.get(Report, rep["id"])
        row.next_run_at = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1)
        db.commit()
        assert rp.run_due(db) == 1
        db.refresh(row)
        assert row.last_sent_at and row.next_run_at > dt.datetime.now(dt.UTC) and row.last_error is None
    runs = client.get(f"/api/reports/{rep['id']}/runs").json()
    assert [x["trigger"] for x in runs][:2] == ["schedule", "test"] and runs[0]["status"] == "sent"

    # email switched off: the run fails and says why
    get_settings().mail_backend = "disabled"
    try:
        f = client.post(f"/api/reports/{rep['id']}/send", json={"test": False})
        assert f.status_code == 422 and "Email is not set up" in f.json()["detail"]
    finally:
        get_settings().mail_backend = "log"

    upd = client.put(f"/api/reports/{rep['id']}", json={**body, "name": "Weekly sales (EMEA)", "frequency": "none"})
    assert upd.status_code == 200 and upd.json()["next_run_at"] is None
    assert any(x["name"] == "Weekly sales (EMEA)" for x in client.get("/api/reports").json())
    assert client.delete(f"/api/reports/{rep['id']}").status_code == 204
    assert client.get(f"/api/reports/{rep['id']}").status_code == 404


def test_filters_by_brand_and_owner(client, ref):
    acc = client.post("/api/accounts", json={"name": "Filter Co"}).json()
    client.post("/api/opportunities", json={"title": "Filter Co - MetricsHub", "account_id": acc["id"],
                                            "brand_id": ref["brands"]["METRICSHUB"]})
    base = {"name": "x", "period": "last_7_days", "sections": [{"key": "new_opportunities"}]}
    sentry = client.post("/api/reports/preview", json={**base, "brand_id": ref["brands"]["SENTRY"]}).json()["html"]
    mh = client.post("/api/reports/preview", json={**base, "brand_id": ref["brands"]["METRICSHUB"]}).json()["html"]
    assert "Filter Co - MetricsHub" not in sentry and "Filter Co - MetricsHub" in mh
    nobody = client.post("/api/reports/preview", json={**base, "owner_ids": [999999]}).json()["html"]
    assert "Filter Co - MetricsHub" not in nobody
