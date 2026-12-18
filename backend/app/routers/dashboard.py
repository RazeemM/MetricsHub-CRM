import datetime as dt
import re
from collections import defaultdict
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased, selectinload

from ..db import get_db
from ..entitlements import holdings
from ..models import (
    Account, Activity, Brand, Contact, Entitlement, Inquiry, Opportunity, Quote, Stage, StageHistory, User,
)
from ..regions import REGIONS, region_of
from ..security import get_current_user

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("")
def summary(brand_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    def scoped(stmt):
        return stmt.where(Opportunity.brand_id == brand_id) if brand_id else stmt

    open_q = scoped(select(Opportunity).join(Stage, Opportunity.stage_id == Stage.id).where(Stage.kind == "open"))
    open_opps = db.scalars(open_q).all()
    # Amounts are never summed across currencies
    pipeline: dict[str, dict] = {}
    for o in open_opps:
        cur = pipeline.setdefault(o.currency, {"total": Decimal(0), "weighted": Decimal(0), "count": 0})
        cur["total"] += o.amount_tcv
        cur["weighted"] += o.weighted_amount
        cur["count"] += 1

    today = dt.date.today()
    q_start = dt.date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
    won_q = scoped(select(Opportunity.currency, func.count(), func.coalesce(func.sum(Opportunity.amount_tcv), 0))
                   .join(Stage, Opportunity.stage_id == Stage.id)
                   .where(Stage.kind == "won", Opportunity.closed_at >= q_start).group_by(Opportunity.currency))
    won = [{"currency": c, "count": n, "amount": a} for c, n, a in db.execute(won_q).all()]
    closed_q = scoped(select(Stage.kind, func.count()).join(Opportunity, Opportunity.stage_id == Stage.id)
                      .where(Stage.kind.in_(["won", "lost"]),
                             Opportunity.closed_at >= today - dt.timedelta(days=365)).group_by(Stage.kind))
    closed = dict(db.execute(closed_q).all())
    win_rate = round(100 * closed.get("won", 0) / max(closed.get("won", 0) + closed.get("lost", 0), 1))

    by_stage = db.execute(scoped(
        select(Stage.name, Opportunity.currency, func.count(Opportunity.id),
               func.coalesce(func.sum(Opportunity.amount_tcv), 0))
        .join(Opportunity, Opportunity.stage_id == Stage.id).where(Stage.kind == "open")
        .group_by(Stage.id, Stage.name, Stage.position, Stage.pipeline_id, Opportunity.currency)
        .order_by(Stage.pipeline_id, Stage.position))).all()

    platform = aliased(Account)
    by_platform = db.execute(scoped(
        select(func.coalesce(platform.name, "Direct / none"), Opportunity.currency, func.count(Opportunity.id),
               func.coalesce(func.sum(Opportunity.amount_tcv), 0))
        .join(Stage, Opportunity.stage_id == Stage.id)
        .outerjoin(platform, Opportunity.referring_platform_id == platform.id)
        .where(Stage.kind == "open").group_by(platform.name, Opportunity.currency)
        .order_by(func.sum(Opportunity.amount_tcv).desc()))).all()

    by_brand = db.execute(
        select(Brand.name, Opportunity.currency, func.count(Opportunity.id),
               func.coalesce(func.sum(Opportunity.amount_tcv), 0))
        .join(Opportunity, Opportunity.brand_id == Brand.id).join(Stage, Opportunity.stage_id == Stage.id)
        .where(Stage.kind == "open").group_by(Brand.name, Opportunity.currency)).all()

    closing_soon = scoped(select(Opportunity).join(Stage, Opportunity.stage_id == Stage.id).where(
        Stage.kind == "open", Opportunity.expected_close_date <= today + dt.timedelta(days=30))
        .order_by(Opportunity.expected_close_date).limit(10))

    my_tasks = db.scalars(select(Activity).where(Activity.type == "task", Activity.completed_at.is_(None),
                                                 Activity.owner_id == user.id)
                          .order_by(Activity.due_at.asc().nulls_last()).limit(10)).all()
    new_leads = db.scalar(select(func.count()).select_from(Contact).where(
        Contact.lifecycle == "lead", Contact.created_at >= today - dt.timedelta(days=30)))

    return {
        "open_count": len(open_opps),
        "pipeline": [{"currency": c, **v} for c, v in sorted(pipeline.items())],
        "won_this_quarter": won,
        "win_rate_12m": win_rate,
        "new_leads_30d": new_leads,
        "by_stage": [{"stage": n, "currency": cur, "count": c, "amount": a} for n, cur, c, a in by_stage],
        "by_platform": [{"platform": n, "currency": cur, "count": c, "amount": a} for n, cur, c, a in by_platform],
        "by_brand": [{"brand": n, "currency": cur, "count": c, "amount": a} for n, cur, c, a in by_brand],
        "closing_soon": [{"id": o.id, "title": o.title, "amount": o.amount_tcv, "currency": o.currency,
                          "expected_close_date": o.expected_close_date, "stage": o.stage.name}
                         for o in db.scalars(closing_soon)],
        "my_tasks": [{"id": t.id, "subject": t.subject, "due_at": t.due_at, "contact_id": t.contact_id,
                      "account_id": t.account_id, "opportunity_id": t.opportunity_id} for t in my_tasks],
    }


# ---------------- licences (BMC MarketZone reports and licences added by hand) ----------------
HELD = ("active", "renewal_due", "awaiting_report", "upcoming", "perpetual")


def _service(e: Entitlement) -> tuple[dt.date | None, dt.date | None]:
    """A line's paid period; a perpetual licence (no end) counts in its purchase year."""
    start = e.start_date or e.document_date
    end = e.end_date or (dt.date(start.year, 12, 31) if start else None)
    return start, end


def _line_date(e: Entitlement) -> dt.date | None:
    """When a licence line counts for revenue: its invoice date, else its start."""
    return e.document_date or e.start_date


def _quarter(d: dt.date) -> int:
    return (d.month - 1) // 3 + 1


def _period_range(period: str) -> tuple[dt.date, dt.date] | None:
    """ "2026" -> the calendar year, "2026-Q3" -> the quarter, "all" -> None."""
    m = re.fullmatch(r"(\d{4})(?:-Q([1-4]))?", period or "")
    if not m:
        return None
    y = int(m.group(1))
    if not m.group(2):
        return dt.date(y, 1, 1), dt.date(y, 12, 31)
    q = int(m.group(2))
    start = dt.date(y, 3 * q - 2, 1)
    end = (dt.date(y + 1, 1, 1) if q == 4 else dt.date(y, 3 * q + 1, 1)) - dt.timedelta(days=1)
    return start, end


def _buckets(granularity: str, today: dt.date) -> list[tuple[str, dt.date, dt.date]]:
    """The Active customers bars: the current and 2 previous years, or the current and 7 previous quarters."""
    if granularity == "quarter":
        y, q, out = today.year, _quarter(today), []
        for _ in range(8):
            start, end = _period_range(f"{y}-Q{q}")
            out.append((f"{y} Q{q}", start, end))
            y, q = (y, q - 1) if q > 1 else (y - 1, 4)
        return out[::-1]
    return [(str(y), *_period_range(str(y))) for y in (today.year - 2, today.year - 1, today.year)]


@router.get("/licences")
def licence_analytics(period: str = "all", granularity: str = "year", db: Session = Depends(get_db),
                      _: User = Depends(get_current_user)):
    """Data for the licence charts. period = "all", a year ("2026") or a quarter ("2026-Q3") for products and
    revenue; granularity = "year" or "quarter" for the active-customer bars."""
    today = dt.date.today()
    granularity = "quarter" if granularity == "quarter" else "year"
    rng = _period_range(period)
    rows = db.execute(select(Entitlement, Account.country, Account.region)
                      .join(Account, Entitlement.account_id == Account.id)).all()
    # the report's Sold To Country on each line; the account's country only for licences added by hand
    def line_country(e: Entitlement, account_country: str | None) -> str:
        return ((e.country or account_country or "").strip()) or "Unknown"

    line_region = {e.id: region_of(line_country(e, c), r) for e, c, r in rows}
    country_of_line = {e.id: line_country(e, c) for e, c, _ in rows}
    # an account counts in the region of its most recent licence line
    latest: dict[int, Entitlement] = {}
    for e, _, _ in rows:
        cur = latest.get(e.account_id)
        if cur is None or (_line_date(e) or dt.date.min, e.id) > (_line_date(cur) or dt.date.min, cur.id):
            latest[e.account_id] = e
    region_of_account = {a: line_region[e.id] for a, e in latest.items()}
    in_period = [e for e, _, _ in rows if e.net_amount is not None and _line_date(e)
                 and (rng is None or rng[0] <= _line_date(e) <= rng[1])]

    # products: customers holding each product (now, or with a paid licence during the period), and revenue
    holders: dict[str, set[int]] = defaultdict(set)
    if rng is None:
        for h in holdings(db, today=today):
            if h.status in HELD:
                holders[h.product_name].add(h.account_id)
    else:
        held_qty: dict[tuple[str, int], Decimal] = defaultdict(Decimal)
        for e, _, _ in rows:
            start, end = _service(e)
            if start and end and start <= rng[1] and end >= rng[0]:
                held_qty[(e.product_name, e.account_id)] += e.quantity  # credit memos cancel their invoice
        for (product, account_id), q in held_qty.items():
            if q > 0:
                holders[product].add(account_id)
    revenue_by_product: dict[str, Decimal] = defaultdict(Decimal)
    by_region: dict[str, Decimal] = defaultdict(Decimal)
    by_country: dict[str, Decimal] = defaultdict(Decimal)
    for e in in_period:
        revenue_by_product[e.product_name] += e.net_amount
        by_region[line_region[e.id]] += e.net_amount
        by_country[country_of_line[e.id]] += e.net_amount
    names = set(holders) | set(revenue_by_product)
    products = sorted(({"product": n, "customers": len(holders.get(n, ())), "revenue": revenue_by_product.get(n, 0)}
                       for n in names), key=lambda p: (-p["customers"], -p["revenue"], p["product"]))

    # active customers per year or quarter and region: a paid licence period overlapping it
    buckets = _buckets(granularity, today)
    qty: dict[tuple[str, int], Decimal] = defaultdict(Decimal)
    for e, _, _ in rows:
        start, end = _service(e)
        if not start or not end:
            continue
        for label, b_start, b_end in buckets:
            if start <= b_end and end >= b_start:
                qty[(label, e.account_id)] += e.quantity  # credit memos cancel their invoice
    active = {label: defaultdict(int) for label, _, _ in buckets}
    for (label, account_id), q in qty.items():
        if q > 0:
            active[label][region_of_account[account_id]] += 1

    # invoiced (net) and paid to Sentry (fee) per invoice year
    years4 = [today.year - 3, today.year - 2, today.year - 1, today.year]
    money = {y: {"invoiced": Decimal(0), "fee": Decimal(0)} for y in years4}
    missing_fee = 0
    implausible = []  # a fee larger than the amount invoiced is a reporting error (seen: fee = net x quantity)
    for e, _, _ in rows:
        d = _line_date(e)
        if e.net_amount is None or not d or d.year not in money:
            continue
        money[d.year]["invoiced"] += e.net_amount
        if e.fee_amount is None:
            missing_fee += e.source == "bmc_mzd"
        elif e.net_amount > 0 and e.fee_amount > e.net_amount:
            implausible.append({"report": (e.report_name or "").replace("\\", "/").rsplit("/", 1)[-1],
                                "invoice": e.source_ref, "date": d, "account_id": e.account_id,
                                "product": e.product_name, "invoiced": e.net_amount, "fee": e.fee_amount})
        else:
            money[d.year]["fee"] += e.fee_amount

    dates = [d for e, _, _ in rows if (d := _line_date(e))]
    years_with_data = sorted({d.year for d in dates}, reverse=True)
    quarters_with_data = sorted({(d.year, _quarter(d)) for d in dates}, reverse=True)
    return {
        "period": period, "granularity": granularity, "currency": "USD", "years": years_with_data,
        "quarters": [f"{y}-Q{q}" for y, q in quarters_with_data],
        "products": products,
        "revenue_by_region": sorted(({"name": k, "amount": v} for k, v in by_region.items() if v),
                                    key=lambda r: -r["amount"]),
        "revenue_by_country": sorted(({"name": k, "amount": v} for k, v in by_country.items() if v),
                                     key=lambda r: -r["amount"]),
        "regions": [*REGIONS, "Other"],
        "active_customers": [{"label": label, **{r: active[label].get(r, 0) for r in [*REGIONS, "Other"]},
                              "total": sum(active[label].values())} for label, _, _ in buckets],
        "invoiced_vs_fee": [{"year": y, **money[y]} for y in years4],
        "lines_missing_fee": missing_fee,
        "fees_excluded": sorted(implausible, key=lambda x: -x["fee"]),
    }


# ---------------- What's new: what changed recently, for the dashboard ----------------
def _whats_new_amounts(rows) -> list[dict]:
    """[(currency, amount)] -> one total per currency (never added across currencies)."""
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for cur, amount in rows:
        totals[cur] += amount or 0
    return [{"currency": c, "amount": a} for c, a in sorted(totals.items())]


@router.get("/whats-new")
def whats_new(days: int = Query(30, ge=1, le=365), brand_id: int | None = None,
              limit: int = Query(60, ge=10, le=300), db: Session = Depends(get_db),
              _: User = Depends(get_current_user)):
    """Everything that happened in the last `days`: counts for the headline chips, the biggest new deals, and one
    feed of events (new deals, stage moves, quotes, activities, current activities, new accounts and contacts).

    The brand filter applies to deals, quotes, current activities and the activities logged on them; accounts and
    contacts are shared by both brands and are always shown."""
    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=days)
    users = {u.id: u.full_name for u in db.scalars(select(User))}
    events: list[dict] = []

    def ev(kind: str, at, title: str, link: str | None, detail: str | None = None, user_id: int | None = None,
           **extra):
        events.append({"kind": kind, "at": at, "title": title, "detail": detail, "link": link,
                       "user": users.get(user_id) if user_id else None, **extra})

    def opp_scope(stmt):
        return stmt.where(Opportunity.brand_id == brand_id) if brand_id else stmt

    # --- new opportunities
    new_opps = db.scalars(opp_scope(select(Opportunity).options(selectinload(Opportunity.account),
                                                                 selectinload(Opportunity.brand),
                                                                 selectinload(Opportunity.stage))
                                    .where(Opportunity.created_at >= since))
                          .order_by(Opportunity.created_at.desc())).all()
    for o in new_opps[:limit]:
        ev("opportunity_created", o.created_at, o.title, f"/opportunities/{o.id}",
           f"{o.account.name} · {o.brand.name} · {o.stage.name}", o.owner_id,
           amount=o.amount_tcv, currency=o.currency)

    # --- stage changes (creation is not a move), won and lost
    from_stage = aliased(Stage)
    to_stage = aliased(Stage)
    moves = db.execute(opp_scope(
        select(StageHistory, Opportunity, from_stage.name, to_stage.name, to_stage.kind)
        .join(Opportunity, StageHistory.opportunity_id == Opportunity.id)
        .join(from_stage, StageHistory.from_stage_id == from_stage.id)
        .join(to_stage, StageHistory.to_stage_id == to_stage.id)
        .where(StageHistory.changed_at >= since)).order_by(StageHistory.changed_at.desc())).all()
    stage_counts = {"moved": 0, "won": 0, "lost": 0}
    won_amounts, lost_amounts = [], []
    for h, o, f_name, t_name, t_kind in moves:
        key = t_kind if t_kind in ("won", "lost") else "moved"
        stage_counts[key] += 1
        if key == "won":
            won_amounts.append((o.currency, o.amount_tcv))
        elif key == "lost":
            lost_amounts.append((o.currency, o.amount_tcv))
        if sum(stage_counts.values()) <= limit:
            ev("stage_changed", h.changed_at, o.title, f"/opportunities/{o.id}", f"{f_name} → {t_name}",
               h.changed_by_id, outcome=key, amount=o.amount_tcv, currency=o.currency)

    # --- quotes
    quotes_q = select(Quote, Opportunity.title).join(Opportunity, Quote.opportunity_id == Opportunity.id) \
        .where(Quote.created_at >= since)
    if brand_id:
        quotes_q = quotes_q.where(Quote.brand_id == brand_id)
    quotes = db.execute(quotes_q.order_by(Quote.created_at.desc())).all()
    for q, title in quotes[:limit]:
        number = q.number if q.version == 1 else f"{q.number} v{q.version}"
        ev("quote_created", q.created_at, f"Quote {number}", f"/opportunities/{q.opportunity_id}", title,
           q.created_by_id, amount=q.amount_tcv, currency=q.currency)

    # --- current activities (queries, RFIs...) opened and closed
    inq_q = select(Inquiry).options(selectinload(Inquiry.account)).where(
        (Inquiry.created_at >= since) | (Inquiry.closed_at >= since))
    if brand_id:
        inq_q = inq_q.where(Inquiry.brand_id == brand_id)
    inquiries = db.scalars(inq_q).all()
    inq_counts = {"opened": 0, "closed": 0, "converted": 0}
    for i in inquiries:
        where = i.account.name if i.account else None
        kind = i.kind.upper() if i.kind in ("rfi", "rfp") else i.kind.capitalize()
        if i.created_at >= since:
            inq_counts["opened"] += 1
            ev("inquiry_opened", i.created_at, i.title, f"/current-activities/{i.id}",
               " · ".join(x for x in (kind, where) if x), i.created_by_id or i.owner_id)
        if i.closed_at and i.closed_at >= since:
            key = "converted" if i.status == "converted" else "closed"
            inq_counts[key] += 1
            if key == "converted":
                link, detail = f"/opportunities/{i.opportunity_id}", "Converted to an opportunity"
            else:
                link, detail = f"/current-activities/{i.id}", " · ".join(x for x in (i.status.capitalize(), where) if x)
            ev("inquiry_closed", i.closed_at, i.title, link, detail, i.owner_id, outcome=key)

    # --- activities logged (notes, calls, meetings, emails) and tasks completed
    act_q = select(Activity).where((Activity.created_at >= since) | (Activity.completed_at >= since))
    if brand_id:
        brand_opps = select(Opportunity.id).where(Opportunity.brand_id == brand_id)
        brand_inqs = select(Inquiry.id).where(Inquiry.brand_id == brand_id)
        act_q = act_q.where(Activity.opportunity_id.in_(brand_opps) | Activity.inquiry_id.in_(brand_inqs))
    acts = db.scalars(act_q.order_by(Activity.created_at.desc())).all()
    def names(id_col, name_col, ids):
        return dict(db.execute(select(id_col, name_col).where(id_col.in_(ids))).all()) if ids else {}

    acc_names = names(Account.id, Account.name, {a.account_id for a in acts if a.account_id})
    opp_names = names(Opportunity.id, Opportunity.title, {a.opportunity_id for a in acts if a.opportunity_id})
    inq_names = names(Inquiry.id, Inquiry.title, {a.inquiry_id for a in acts if a.inquiry_id})
    con_ids = {a.contact_id for a in acts if a.contact_id}
    con_names = {c.id: c.full_name for c in db.scalars(select(Contact).where(Contact.id.in_(con_ids)))} if con_ids else {}
    act_counts: dict[str, int] = defaultdict(int)
    for a in acts:
        target, link = None, None
        if a.opportunity_id:
            target, link = opp_names.get(a.opportunity_id), f"/opportunities/{a.opportunity_id}"
        elif a.inquiry_id:
            target, link = inq_names.get(a.inquiry_id), f"/current-activities/{a.inquiry_id}"
        elif a.contact_id:
            target, link = con_names.get(a.contact_id), f"/contacts/{a.contact_id}"
        elif a.account_id:
            target, link = acc_names.get(a.account_id), f"/accounts/{a.account_id}"
        if a.type == "task":
            if a.completed_at and a.completed_at >= since:
                act_counts["task_done"] += 1
                ev("task_done", a.completed_at, a.subject, link, target, a.owner_id)
            continue  # an open task is a to-do, not news
        if a.created_at >= since:
            act_counts[a.type] += 1
            ev("activity", a.created_at, a.subject, link, target, a.created_by_id or a.owner_id, activity_type=a.type)

    # --- new accounts and contacts (imports can add many: count them all, list the latest)
    new_accounts = db.scalars(select(Account).where(Account.created_at >= since)
                              .order_by(Account.created_at.desc())).all()
    for a in new_accounts[:limit]:
        ev("account_created", a.created_at, a.name, f"/accounts/{a.id}",
           " · ".join(x for x in (a.account_type.replace("_", " ").capitalize(), a.country) if x), a.owner_id)
    contacts_total = db.scalar(select(func.count()).select_from(Contact).where(Contact.created_at >= since)) or 0
    for c in db.scalars(select(Contact).options(selectinload(Contact.account)).where(Contact.created_at >= since)
                        .order_by(Contact.created_at.desc()).limit(limit)):
        ev("contact_created", c.created_at, c.full_name, f"/contacts/{c.id}",
           " · ".join(x for x in (c.job_title, c.account.name if c.account else None) if x), c.owner_id)

    events.sort(key=lambda e: e["at"], reverse=True)
    biggest = sorted(new_opps, key=lambda o: o.amount_tcv or 0, reverse=True)[:8]
    return {
        "days": days,
        "since": since,
        "counts": {
            "new_opportunities": len(new_opps),
            "new_opportunities_value": _whats_new_amounts((o.currency, o.amount_tcv) for o in new_opps),
            "won": stage_counts["won"], "won_value": _whats_new_amounts(won_amounts),
            "lost": stage_counts["lost"], "lost_value": _whats_new_amounts(lost_amounts),
            "stage_moves": stage_counts["moved"],
            "quotes": len(quotes),
            "activities": sum(v for k, v in act_counts.items() if k != "task_done"),
            "activities_by_type": dict(act_counts),
            "inquiries_opened": inq_counts["opened"], "inquiries_closed": inq_counts["closed"],
            "inquiries_converted": inq_counts["converted"],
            "new_accounts": len(new_accounts), "new_contacts": contacts_total,
        },
        "new_opportunities": [{"id": o.id, "title": o.title, "account": o.account.name, "brand": o.brand.name,
                               "stage": o.stage.name, "amount": o.amount_tcv, "currency": o.currency,
                               "owner": users.get(o.owner_id), "created_at": o.created_at} for o in biggest],
        "events": events[:limit],
        "truncated": len(events) > limit,
    }
