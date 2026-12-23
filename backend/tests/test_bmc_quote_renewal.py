"""Updating an opportunity (a renewal) from a pasted BMC quote: Sentry lines, combined per product, compared."""
from decimal import Decimal
from pathlib import Path

from app import bmc_quote

D = lambda v: Decimal(str(v)).quantize(Decimal("0.01"))  # noqa: E731 - JSON numbers come back as floats
QUOTE = (Path(__file__).parent / "fixtures" / "bmc_renewal_quote_q142307.txt").read_text()


def test_parse_renewal_quote_split_per_entity():
    q = bmc_quote.parse(QUOTE)
    assert q.quote_number == "Q142307" and q.customer == "Bank of India" and q.sales_rep == "Kunal Pednekar"
    assert len(q.lines) == 30 and len(q.sentry_lines) == 18
    assert sum((ln.total_charge for ln in q.sentry_lines), Decimal(0)) == Decimal("11359.65")
    merged = {(ln.revenue_type, ln.name): (ln, n) for ln, n in bmc_quote.combine(q.sentry_lines)}
    ssa, n = merged[("Support", "Sentry Storage Analyzer for TSOM (Port) - MZ : port : Perp")]
    assert n == 3 and ssa.quantity == 900 and ssa.total_charge == Decimal("5434.77") and ssa.list_price == Decimal("15.12")
    ops, n = merged[("License", "Sentry for TrueSight Operations Management - Base License - MZ : enterprise : OPS")]
    assert n == 2 and ops.quantity == 2 and ops.recurring_discount == Decimal("45.54")  # 91.08 and 0, weighted
    assert bmc_quote.product_key("Sentry Storage Analyzer for TSOM (Port) - MZ : port : Perp") == \
        bmc_quote.product_key("Sentry Storage Analyzer for TSOM (Port) - MZ")


def test_quote_lines_for_an_opportunity(client, ref):
    acc = client.post("/api/accounts", json={"name": "Bank of India (renewal test)"}).json()
    opp = client.post("/api/opportunities", json={
        "title": "Bank of India - renewal", "account_id": acc["id"], "brand_id": ref["brands"]["SENTRY"],
        "deal_type": "renewal", "currency": "USD",
        "line_items": [
            {"name": "Sentry Storage Analyzer for TSOM (Port) - MZ", "quantity": 850, "unit_price": "6",
             "fixed_total": "5100"},
            {"name": "TSCO for Storage Plus", "quantity": 850, "unit_price": "6", "fixed_total": "5400"},
            {"name": "Sentry Hardware for TrueSight Operations Management", "quantity": 10, "unit_price": "50"},
        ]})
    assert opp.status_code == 201, opp.text
    opp = opp.json()

    r = client.post("/api/opportunities/bmc-quote/lines", json={"text": QUOTE, "opportunity_id": opp["id"]})
    assert r.status_code == 200, r.text
    d = r.json()
    # zero-charge licence lines of perpetual products are left out by default: their support lines are the renewal
    assert sum(1 for x in d["sentry_lines"] if x["skip"]) == 8
    assert all(x["suggested_skip"] == x["skip"] for x in d["sentry_lines"])
    items = {i["name"]: i for i in d["line_items"]}
    assert len(items) == 4 and D(d["total"]) == Decimal("11359.65")
    ssa = items["Sentry Storage Analyzer for TSOM (Port) - MZ : port : Perp"]
    assert D(ssa["quantity"]) == 900 and D(ssa["fixed_total"]) == Decimal("5434.77")
    assert ssa["billing_type"] == "recurring" and ssa["term_months"] == 12 and "3 lines of the quote" in ssa["description"]
    # the discount shown is the quote's Total Discount (its Recurring Discount% is 0 on these support lines)
    assert D(ssa["discount_pct"]) == D("93.34")
    assert D(items["Sentry for TrueSight Operations Management - Base License - MZ : enterprise : Perp"]["discount_pct"]) == D("83.50")
    assert D(items["Sentry for TrueSight Operations Management - Base License - MZ : enterprise : OPS"]["discount_pct"]) == D("91.08")
    assert d["contract_start"] == "2026-12-31" and d["contract_end"] == "2027-12-30" and d["term_months"] == 12
    assert "Q142307" in d["note"] and not d["warnings"]

    cmp = {c["product"]: c for c in d["comparison"]}
    s = cmp["Sentry Storage Analyzer for TSOM (Port) - MZ (Perp)"]
    assert s["change"] == "changed" and D(s["current_quantity"]) == 850 and D(s["quote_quantity"]) == 900
    assert cmp["TSCO for Storage Plus (Perp)"]["current_name"] == "TSCO for Storage Plus"
    assert cmp["Sentry Hardware for TrueSight Operations Management"]["change"] == "not_in_quote"
    assert cmp["Sentry for TrueSight Operations Management - Base License - MZ (OPS)"]["change"] in ("new", "changed")

    # keep every line, one per quote line
    every = client.post("/api/opportunities/bmc-quote/lines",
                        json={"text": QUOTE, "skip": [], "combine": False}).json()
    assert len(every["line_items"]) == 18 and D(every["total"]) == Decimal("11359.65")
    licence = next(i for i in every["line_items"] if i["billing_type"] == "one_time")
    assert licence["term_months"] is None

    assert client.post("/api/opportunities/bmc-quote/lines",
                       json={"text": QUOTE, "skip": list(range(18))}).status_code == 422
    # the lines saved through the normal opportunity update keep the quote's values
    upd = client.patch(f"/api/opportunities/{opp['id']}", json={
        "line_items": d["line_items"], "contract_start": d["contract_start"], "term_months": d["term_months"]})
    assert upd.status_code == 200, upd.text
    assert D(upd.json()["amount_tcv"]) == Decimal("11359.65")
