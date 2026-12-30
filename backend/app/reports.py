"""Custom reports: the user picks sections (sales activity, pipeline, renewals, accounts), a period and filters; the
report is shown, downloaded as PDF or Excel, or emailed to CRM users on a schedule.

Every section returns a Table: a title, columns and rows of plain values. The same tables are rendered as HTML (the
preview, the PDF and the email, which shows the first rows of each section) and as Excel (one sheet per section).
"""
from __future__ import annotations

import calendar
import collections
import datetime as dt
import html
import io
from dataclasses import dataclass, field
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import false, func, or_, select, true
from sqlalchemy.orm import Session, aliased, selectinload

from .config import get_settings
from .models import (
    Account,
    Activity,
    Brand,
    Contact,
    Entitlement,
    Inquiry,
    InstallBaseLine,
    Opportunity,
    Pipeline,
    Quote,
    Report,
    ReportRun,
    Stage,
    StageHistory,
    User,
)

# ---------------------------------------------------------------- the catalogue the builder shows
CATEGORIES = ["Sales activity", "Pipeline & forecast", "Renewals & licences", "Accounts & contacts"]
FEED_KINDS = {
    "deals_created": "New opportunities", "stage_moves": "Stage changes", "won": "Deals won", "lost": "Deals lost",
    "quotes": "Quotes", "notes": "Notes", "calls": "Calls", "meetings": "Meetings", "emails": "Emails",
    "tasks_done": "Tasks completed", "inquiries": "Current activities opened and closed",
    "accounts": "New accounts", "contacts": "New contacts",
}
SECTIONS = {
    "activity_feed": {"category": "Sales activity", "title": "Activity feed",
                      "description": "Everything that happened in the period, newest first.",
                      "options": {"kinds": {"type": "multi", "label": "Include", "choices": FEED_KINDS,
                                            "default": list(FEED_KINDS)},
                                  "limit": {"type": "int", "label": "At most", "default": 200, "min": 10, "max": 1000}}},
    "activity_by_user": {"category": "Sales activity", "title": "Activities per person",
                         "description": "Notes, calls, meetings, emails and tasks done, new deals and stage moves, "
                                        "per person.", "options": {}},
    "won_lost": {"category": "Sales activity", "title": "Deals won and lost",
                 "description": "Deals closed in the period, with their value and the reason when lost.",
                 "options": {"outcome": {"type": "choice", "label": "Show", "default": "both",
                                         "choices": {"both": "Won and lost", "won": "Won only", "lost": "Lost only"}}}},
    "pipeline_by_stage": {"category": "Pipeline & forecast", "title": "Open pipeline by stage",
                          "description": "Open deals per pipeline stage: count, value and weighted value (value × "
                                         "probability), per currency.", "options": {}},
    "pipeline_by_platform": {"category": "Pipeline & forecast", "title": "Open pipeline by referring platform",
                             "description": "Open deals per platform partner that referred them, per currency.",
                             "options": {}},
    "closing_soon": {"category": "Pipeline & forecast", "title": "Deals closing soon",
                     "description": "Open deals expected to close within the next days, and overdue ones.",
                     "options": {"days": {"type": "int", "label": "Next days", "default": 30, "min": 1, "max": 365},
                                 "overdue": {"type": "bool", "label": "Include overdue deals", "default": True}}},
    "new_opportunities": {"category": "Pipeline & forecast", "title": "New opportunities",
                          "description": "Deals created in the period, largest first.",
                          "options": {"limit": {"type": "int", "label": "At most", "default": 50, "min": 5, "max": 500}}},
    "stalled_deals": {"category": "Pipeline & forecast", "title": "Stalled deals",
                      "description": "Open deals with no activity and no stage change for a while.",
                      "options": {"days": {"type": "int", "label": "Quiet for (days)", "default": 30, "min": 7,
                                           "max": 365}}},
    "licence_renewals": {"category": "Renewals & licences", "title": "Licences renewing",
                         "description": "Licences (MarketZone and added by hand) renewing within the next days.",
                         "options": {"days": {"type": "int", "label": "Next days", "default": 90, "min": 7, "max": 730}}},
    "subscriptions_ending": {"category": "Renewals & licences", "title": "BMC subscriptions ending",
                             "description": "Subscriptions in BMC's install base ending within the next days.",
                             "options": {"days": {"type": "int", "label": "Next days", "default": 90, "min": 7,
                                                  "max": 730}}},
    "lapsed_licences": {"category": "Renewals & licences", "title": "Lapsed licences",
                        "description": "Licences that ended without a renewal and are not resolved yet.", "options": {}},
    "renewal_pipeline": {"category": "Renewals & licences", "title": "Open renewal opportunities",
                         "description": "Open deals in the Renewals pipeline.", "options": {}},
    "new_accounts": {"category": "Accounts & contacts", "title": "New accounts",
                     "description": "Accounts created in the period.", "options": {}},
    "new_contacts": {"category": "Accounts & contacts", "title": "New contacts",
                     "description": "Contacts created in the period.",
                     "options": {"limit": {"type": "int", "label": "At most", "default": 200, "min": 10, "max": 2000}}},
    "open_inquiries": {"category": "Accounts & contacts", "title": "Open current activities",
                       "description": "Queries and RFIs not answered yet.",
                       "options": {"overdue_only": {"type": "bool", "label": "Overdue only", "default": False}}},
    "platforms": {"category": "Accounts & contacts", "title": "Observability platforms",
                  "description": "How many accounts use each platform (BMC install base and licences, deals, "
                                 "website, confirmed by your team).",
                  "options": {"customers_only": {"type": "bool", "label": "Customers only", "default": False}}},
}
PERIODS = {
    "last_7_days": "Last 7 days", "last_14_days": "Last 14 days", "last_30_days": "Last 30 days",
    "last_90_days": "Last 90 days", "previous_week": "Previous week (Mon–Sun)", "previous_month": "Previous month",
    "month_to_date": "This month so far", "previous_quarter": "Previous quarter", "quarter_to_date": "This quarter so far",
}
FREQUENCIES = {"none": "Not scheduled", "daily": "Every day", "weekdays": "Every weekday (Mon–Fri)",
               "weekly": "Every week", "monthly": "Every month"}
EMAIL_ROWS = 25  # rows of each section in the email body; the attachments have them all


class ReportError(ValueError):
    pass


# ---------------------------------------------------------------- definition, period
@dataclass
class Definition:
    name: str
    period: str = "last_7_days"
    brand_id: int | None = None
    owner_ids: list[int] = field(default_factory=list)
    sections: list[dict] = field(default_factory=list)  # [{"key": ..., "options": {...}}]
    timezone: str = "UTC"
    description: str | None = None

    @classmethod
    def of(cls, r: Report) -> Definition:
        return cls(name=r.name, period=r.period, brand_id=r.brand_id, owner_ids=list(r.owner_ids or []),
                   sections=list(r.sections or []), timezone=r.timezone or "UTC", description=r.description)


def validate(d: Definition) -> None:
    if d.period not in PERIODS:
        raise ReportError(f"Unknown period {d.period}")
    if not d.sections:
        raise ReportError("Pick at least one section")
    for s in d.sections:
        if s.get("key") not in SECTIONS:
            raise ReportError(f"Unknown section {s.get('key')}")
    try:
        ZoneInfo(d.timezone)
    except Exception:  # noqa: BLE001 - ZoneInfoNotFoundError, ValueError...
        raise ReportError(f"Unknown time zone {d.timezone}") from None


def period_range(period: str, tz: str, now: dt.datetime | None = None) -> tuple[dt.datetime, dt.datetime, str]:
    """(start, end, label) of the period, in the report's time zone; end is exclusive."""
    zone = ZoneInfo(tz)
    now = (now or dt.datetime.now(dt.UTC)).astimezone(zone)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period.startswith("last_"):
        days = int(period.split("_")[1])  # the last N days, today included
        start, end = today - dt.timedelta(days=days - 1), today + dt.timedelta(days=1)
    elif period == "previous_week":
        end = today - dt.timedelta(days=today.weekday())
        start = end - dt.timedelta(days=7)
    elif period == "previous_month":
        end = today.replace(day=1)
        start = (end - dt.timedelta(days=1)).replace(day=1)
    elif period == "month_to_date":
        start, end = today.replace(day=1), today + dt.timedelta(days=1)
    elif period in ("previous_quarter", "quarter_to_date"):
        q_start = today.replace(month=3 * ((today.month - 1) // 3) + 1, day=1)
        if period == "quarter_to_date":
            start, end = q_start, today + dt.timedelta(days=1)
        else:
            end = q_start
            start = (q_start - dt.timedelta(days=1)).replace(day=1)
            start = start.replace(month=3 * ((start.month - 1) // 3) + 1)
    else:
        raise ReportError(f"Unknown period {period}")
    last = end - dt.timedelta(days=1)
    label = f"{start:%d %b %Y}" if start.date() == last.date() else f"{start:%d %b %Y} – {last:%d %b %Y}"
    return start, end, label


# ---------------------------------------------------------------- tables
@dataclass
class Col:
    key: str
    label: str
    kind: str = "text"  # text, int, money, date, datetime, pct


@dataclass
class Table:
    key: str
    title: str
    description: str
    columns: list[Col]
    rows: list[dict]
    notes: list[str] = field(default_factory=list)  # one-line summary under the title
    empty: str = "Nothing in this period."
    truncated: int = 0  # rows left out by the section's limit


@dataclass
class Ctx:
    db: Session
    start: dt.datetime
    end: dt.datetime
    label: str
    tz: ZoneInfo
    brand_id: int | None
    owner_ids: list[int]
    users: dict[int, str]
    url: str

    @property
    def today(self) -> dt.date:
        return dt.datetime.now(self.tz).date()

    def owned(self, col):
        return col.in_(self.owner_ids) if self.owner_ids else true()

    def brand(self, col):
        return col == self.brand_id if self.brand_id else true()

    def who(self, uid: int | None) -> str | None:
        return self.users.get(uid) if uid else None

    def link(self, path: str) -> str:
        return f"{self.url}{path}"


def money(amount, currency: str | None) -> dict:
    return {"amount": Decimal(amount or 0), "currency": currency or "USD"}


def _totals(rows: list[dict], key: str = "value") -> str:
    by = collections.defaultdict(Decimal)
    for r in rows:
        v = r.get(key)
        if isinstance(v, dict):
            by[v["currency"]] += v["amount"]
    shown = {c: a for c, a in by.items() if a} or dict(list(by.items())[:1])  # leave out currencies at zero
    return " + ".join(fmt_money(a, c) for c, a in sorted(shown.items())) or "—"


def _opp_link(o: Opportunity, ctx: Ctx) -> dict:
    return {"text": o.title, "href": ctx.link(f"/opportunities/{o.id}")}


# ---------------------------------------------------------------- sections
def s_activity_feed(ctx: Ctx, opts: dict) -> Table:
    kinds = set(opts.get("kinds") or FEED_KINDS)
    limit = int(opts.get("limit") or 200)
    db, rows = ctx.db, []
    span = (ctx.start, ctx.end)

    def add(at, kind, title, detail, user, href=None, value=None):
        rows.append({"at": at, "type": FEED_KINDS.get(kind, kind), "what": {"text": title, "href": href} if href
                     else title, "detail": detail, "who": user, "value": value})

    deal = select(Opportunity).options(selectinload(Opportunity.account), selectinload(Opportunity.stage)).where(
        ctx.brand(Opportunity.brand_id))
    if "deals_created" in kinds:
        for o in db.scalars(deal.where(Opportunity.created_at >= span[0], Opportunity.created_at < span[1],
                                       ctx.owned(Opportunity.owner_id))):
            add(o.created_at, "deals_created", o.title, f"{o.account.name} · {o.stage.name}", ctx.who(o.owner_id),
                ctx.link(f"/opportunities/{o.id}"), money(o.amount_tcv, o.currency))
    if kinds & {"stage_moves", "won", "lost"}:
        fs, ts = aliased(Stage), aliased(Stage)
        q = (select(StageHistory, Opportunity, fs.name, ts.name, ts.kind)
             .join(Opportunity, StageHistory.opportunity_id == Opportunity.id)
             .join(fs, StageHistory.from_stage_id == fs.id).join(ts, StageHistory.to_stage_id == ts.id)
             .where(StageHistory.changed_at >= span[0], StageHistory.changed_at < span[1],
                    ctx.brand(Opportunity.brand_id), ctx.owned(Opportunity.owner_id)))
        for h, o, f, t, k in db.execute(q).all():
            kind = k if k in ("won", "lost") else "stage_moves"
            if kind in kinds:
                add(h.changed_at, kind, o.title, f"{f} → {t}" + (f" · {o.lost_reason}" if k == "lost" and
                                                                  o.lost_reason else ""),
                    ctx.who(o.owner_id), ctx.link(f"/opportunities/{o.id}"), money(o.amount_tcv, o.currency))
    if "quotes" in kinds:
        q = (select(Quote, Opportunity).join(Opportunity, Quote.opportunity_id == Opportunity.id)
             .where(Quote.created_at >= span[0], Quote.created_at < span[1], ctx.brand(Opportunity.brand_id),
                    ctx.owned(Opportunity.owner_id)))
        for qt, o in db.execute(q).all():
            add(qt.created_at, "quotes", f"{qt.number} v{qt.version} ({qt.status})", o.title, ctx.who(o.owner_id),
                ctx.link(f"/opportunities/{o.id}"), money(qt.amount_tcv, qt.currency))
    types = {"notes": "note", "calls": "call", "meetings": "meeting", "emails": "email"}
    wanted = [t for k, t in types.items() if k in kinds]
    if wanted or "tasks_done" in kinds:
        q = select(Activity).where(or_(
            (Activity.type.in_(wanted) & (Activity.created_at >= span[0]) & (Activity.created_at < span[1]))
            if wanted else false(),
            ((Activity.type == "task") & (Activity.completed_at >= span[0]) & (Activity.completed_at < span[1]))
            if "tasks_done" in kinds else false()),
            ctx.owned(func.coalesce(Activity.owner_id, Activity.created_by_id)))
        if ctx.brand_id:
            q = q.where(or_(Activity.opportunity_id.in_(select(Opportunity.id).where(
                Opportunity.brand_id == ctx.brand_id)), Activity.inquiry_id.in_(select(Inquiry.id).where(
                    Inquiry.brand_id == ctx.brand_id))))
        names = dict(db.execute(select(Account.id, Account.name)).all())
        for a in db.scalars(q):
            kind = "tasks_done" if a.type == "task" else next(k for k, t in types.items() if t == a.type)
            href = (f"/opportunities/{a.opportunity_id}" if a.opportunity_id else f"/current-activities/{a.inquiry_id}"
                    if a.inquiry_id else f"/contacts/{a.contact_id}" if a.contact_id else
                    f"/accounts/{a.account_id}" if a.account_id else None)
            add(a.completed_at if a.type == "task" else a.created_at, kind, a.subject,
                names.get(a.account_id) or (a.body or "")[:120] or None, ctx.who(a.owner_id or a.created_by_id),
                ctx.link(href) if href else None)
    if "inquiries" in kinds:
        q = select(Inquiry).options(selectinload(Inquiry.account)).where(
            ctx.brand(Inquiry.brand_id), ctx.owned(Inquiry.owner_id))
        for i in db.scalars(q.where(Inquiry.created_at >= span[0], Inquiry.created_at < span[1])):
            add(i.created_at, "inquiries", i.title, f"opened · {i.account.name if i.account else i.kind}",
                ctx.who(i.owner_id), ctx.link(f"/current-activities/{i.id}"))
        for i in db.scalars(q.where(Inquiry.closed_at >= span[0], Inquiry.closed_at < span[1])):
            add(i.closed_at, "inquiries", i.title, f"{i.status} · {i.account.name if i.account else i.kind}",
                ctx.who(i.owner_id), ctx.link(f"/current-activities/{i.id}"))
    if "accounts" in kinds:
        for a in db.scalars(select(Account).where(Account.created_at >= span[0], Account.created_at < span[1],
                                                  ctx.owned(Account.owner_id))):
            add(a.created_at, "accounts", a.name, " · ".join(x for x in (a.account_type, a.country) if x),
                ctx.who(a.owner_id), ctx.link(f"/accounts/{a.id}"))
    if "contacts" in kinds:
        for c in db.scalars(select(Contact).options(selectinload(Contact.account)).where(
                Contact.created_at >= span[0], Contact.created_at < span[1], ctx.owned(Contact.owner_id))):
            add(c.created_at, "contacts", c.full_name, c.account.name if c.account else c.email,
                ctx.who(c.owner_id), ctx.link(f"/contacts/{c.id}"))
    rows.sort(key=lambda r: r["at"], reverse=True)
    counts = collections.Counter(r["type"] for r in rows)
    t = Table("activity_feed", SECTIONS["activity_feed"]["title"], "", [
        Col("at", "When", "datetime"), Col("type", "Type"), Col("what", "What"), Col("detail", "Details"),
        Col("who", "Who"), Col("value", "Value", "money")], rows[:limit],
        notes=[" · ".join(f"{n} {k.lower()}" for k, n in counts.most_common())] if rows else [],
        truncated=max(0, len(rows) - limit))
    return t


def s_activity_by_user(ctx: Ctx, opts: dict) -> Table:
    db = ctx.db
    per: dict[int, collections.Counter] = collections.defaultdict(collections.Counter)
    q = select(Activity.type, func.coalesce(Activity.owner_id, Activity.created_by_id), func.count()).where(
        Activity.type.in_(["note", "call", "meeting", "email"]), Activity.created_at >= ctx.start,
        Activity.created_at < ctx.end).group_by(Activity.type, func.coalesce(Activity.owner_id, Activity.created_by_id))
    for typ, uid, n in db.execute(q).all():
        per[uid][typ] += n
    for uid, n in db.execute(select(func.coalesce(Activity.owner_id, Activity.created_by_id), func.count()).where(
            Activity.type == "task", Activity.completed_at >= ctx.start, Activity.completed_at < ctx.end)
            .group_by(func.coalesce(Activity.owner_id, Activity.created_by_id))).all():
        per[uid]["task"] += n
    for uid, n in db.execute(select(Opportunity.owner_id, func.count()).where(
            Opportunity.created_at >= ctx.start, Opportunity.created_at < ctx.end, ctx.brand(Opportunity.brand_id))
            .group_by(Opportunity.owner_id)).all():
        per[uid]["deal"] += n
    for uid, n in db.execute(select(Opportunity.owner_id, func.count()).join(
            StageHistory, StageHistory.opportunity_id == Opportunity.id).where(
            StageHistory.changed_at >= ctx.start, StageHistory.changed_at < ctx.end,
            StageHistory.from_stage_id.is_not(None), ctx.brand(Opportunity.brand_id)).group_by(Opportunity.owner_id)).all():
        per[uid]["move"] += n
    rows = []
    for uid, c in per.items():
        if ctx.owner_ids and uid not in ctx.owner_ids:
            continue
        rows.append({"who": ctx.who(uid) or "(no owner)", "note": c["note"], "call": c["call"],
                     "meeting": c["meeting"], "email": c["email"], "task": c["task"], "deal": c["deal"],
                     "move": c["move"], "total": sum(c.values())})
    rows.sort(key=lambda r: -r["total"])
    cols = [Col("who", "Person"), Col("note", "Notes", "int"), Col("call", "Calls", "int"),
            Col("meeting", "Meetings", "int"), Col("email", "Emails", "int"), Col("task", "Tasks done", "int"),
            Col("deal", "New deals", "int"), Col("move", "Stage moves", "int"), Col("total", "Total", "int")]
    return Table("activity_by_user", SECTIONS["activity_by_user"]["title"], "", cols, rows)


def _open_deals(ctx: Ctx):
    return (select(Opportunity).options(selectinload(Opportunity.account), selectinload(Opportunity.stage),
                                        selectinload(Opportunity.referring_platform))
            .join(Stage, Opportunity.stage_id == Stage.id)
            .where(Stage.kind == "open", ctx.brand(Opportunity.brand_id), ctx.owned(Opportunity.owner_id)))


def _deal_row(o: Opportunity, ctx: Ctx) -> dict:
    return {"deal": _opp_link(o, ctx), "account": o.account.name, "stage": o.stage.name,
            "value": money(o.amount_tcv, o.currency), "close": o.expected_close_date, "who": ctx.who(o.owner_id)}


DEAL_COLS = [Col("deal", "Opportunity"), Col("account", "Account"), Col("stage", "Stage"),
             Col("value", "Value", "money"), Col("close", "Expected close", "date"), Col("who", "Owner")]


def s_won_lost(ctx: Ctx, opts: dict) -> Table:
    outcome = opts.get("outcome") or "both"
    kinds = ["won", "lost"] if outcome == "both" else [outcome]
    q = (select(Opportunity, Stage.kind).options(selectinload(Opportunity.account))
         .join(Stage, Opportunity.stage_id == Stage.id)
         .where(Stage.kind.in_(kinds), Opportunity.closed_at >= ctx.start, Opportunity.closed_at < ctx.end,
                ctx.brand(Opportunity.brand_id), ctx.owned(Opportunity.owner_id))
         .order_by(Opportunity.closed_at.desc()))
    rows = [{"outcome": "Won" if k == "won" else "Lost", "deal": _opp_link(o, ctx), "account": o.account.name,
             "value": money(o.amount_tcv, o.currency), "closed": o.closed_at, "reason": o.lost_reason if k == "lost"
             else None, "who": ctx.who(o.owner_id)} for o, k in ctx.db.execute(q).all()]
    won = [r for r in rows if r["outcome"] == "Won"]
    lost = [r for r in rows if r["outcome"] == "Lost"]
    notes = []
    if rows and "won" in kinds:
        notes.append(f"Won: {len(won)} deal(s), {_totals(won)}")
    if rows and "lost" in kinds:
        notes.append(f"Lost: {len(lost)} deal(s), {_totals(lost)}")
    return Table("won_lost", SECTIONS["won_lost"]["title"], "", [
        Col("outcome", "Outcome"), Col("deal", "Opportunity"), Col("account", "Account"), Col("value", "Value", "money"),
        Col("closed", "Closed", "datetime"), Col("reason", "Lost reason"), Col("who", "Owner")], rows, notes=notes)


def _grouped_pipeline(ctx: Ctx, key_fn, label: str, key: str) -> Table:
    groups: dict[tuple, dict] = {}
    for o in ctx.db.scalars(_open_deals(ctx)):
        k = (key_fn(o), o.currency)
        g = groups.setdefault(k, {"group": k[0][1], "order": k[0][0], "count": 0, "value": Decimal(0),
                                  "weighted": Decimal(0), "currency": o.currency})
        g["count"] += 1
        g["value"] += o.amount_tcv or 0
        g["weighted"] += o.weighted_amount
    rows = [{"group": g["group"], "count": g["count"], "value": money(g["value"], g["currency"]),
             "weighted": money(g["weighted"], g["currency"])} for g in sorted(groups.values(), key=lambda g: (
                 g["order"], g["currency"]))]
    return Table(key, SECTIONS[key]["title"], "", [
        Col("group", label), Col("count", "Deals", "int"), Col("value", "Value", "money"),
        Col("weighted", "Weighted", "money")], rows,
        notes=[f"{sum(r['count'] for r in rows)} open deal(s): {_totals(rows)} · weighted {_totals(rows, 'weighted')}"]
        if rows else [], empty="No open deals.")


def s_pipeline_by_stage(ctx: Ctx, opts: dict) -> Table:
    return _grouped_pipeline(ctx, lambda o: ((o.pipeline_id, o.stage.position), o.stage.name), "Stage",
                             "pipeline_by_stage")


def s_pipeline_by_platform(ctx: Ctx, opts: dict) -> Table:
    return _grouped_pipeline(ctx, lambda o: ((0 if o.referring_platform else 1, o.referring_platform.name if
                                              o.referring_platform else ""),
                                             o.referring_platform.name if o.referring_platform else "Direct / none"),
                             "Referring platform", "pipeline_by_platform")


def s_closing_soon(ctx: Ctx, opts: dict) -> Table:
    days, overdue = int(opts.get("days") or 30), opts.get("overdue", True)
    q = _open_deals(ctx).where(Opportunity.expected_close_date <= ctx.today + dt.timedelta(days=days))
    if not overdue:
        q = q.where(Opportunity.expected_close_date >= ctx.today)
    rows = [_deal_row(o, ctx) | {"overdue": "overdue" if o.expected_close_date < ctx.today else None}
            for o in ctx.db.scalars(q.order_by(Opportunity.expected_close_date))]
    late = sum(1 for r in rows if r["overdue"])
    return Table("closing_soon", SECTIONS["closing_soon"]["title"], "", DEAL_COLS + [Col("overdue", "")], rows,
                 notes=[f"{len(rows)} deal(s), {_totals(rows)}" + (f" · {late} overdue" if late else "")] if rows
                 else [], empty="No deals expected to close.")


def s_new_opportunities(ctx: Ctx, opts: dict) -> Table:
    limit = int(opts.get("limit") or 50)
    q = (select(Opportunity).options(selectinload(Opportunity.account), selectinload(Opportunity.stage))
         .where(Opportunity.created_at >= ctx.start, Opportunity.created_at < ctx.end, ctx.brand(Opportunity.brand_id),
                ctx.owned(Opportunity.owner_id)).order_by(Opportunity.amount_tcv.desc()))
    all_rows = [_deal_row(o, ctx) for o in ctx.db.scalars(q)]
    return Table("new_opportunities", SECTIONS["new_opportunities"]["title"], "", DEAL_COLS, all_rows[:limit],
                 notes=[f"{len(all_rows)} new deal(s), {_totals(all_rows)}"] if all_rows else [],
                 truncated=max(0, len(all_rows) - limit))


def s_stalled_deals(ctx: Ctx, opts: dict) -> Table:
    days = int(opts.get("days") or 30)
    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=days)
    last_act = select(func.max(Activity.created_at)).where(Activity.opportunity_id == Opportunity.id).scalar_subquery()
    last_move = select(func.max(StageHistory.changed_at)).where(
        StageHistory.opportunity_id == Opportunity.id).scalar_subquery()
    q = _open_deals(ctx).add_columns(last_act, last_move).where(
        func.coalesce(last_act, Opportunity.created_at) < since, func.coalesce(last_move, Opportunity.created_at) < since)
    rows = []
    for o, la, lm in ctx.db.execute(q).all():
        last = max(x for x in (la, lm, o.created_at) if x)
        rows.append(_deal_row(o, ctx) | {"last": last})
    rows.sort(key=lambda r: r["last"])
    return Table("stalled_deals", SECTIONS["stalled_deals"]["title"], "", DEAL_COLS + [
        Col("last", "Last touched", "datetime")], rows, notes=[f"{len(rows)} deal(s) quiet for {days}+ days, "
                                                               f"{_totals(rows)}"] if rows else [],
        empty=f"No open deal quiet for {days} days.")


def _brand_code(ctx: Ctx) -> str | None:
    return ctx.db.scalar(select(Brand.code).where(Brand.id == ctx.brand_id)) if ctx.brand_id else None


def s_licence_renewals(ctx: Ctx, opts: dict) -> Table:
    from .entitlements import holdings

    days = int(opts.get("days") or 90)
    hs = [h for h in holdings(ctx.db, today=ctx.today) if h.status in ("active", "renewal_due") and h.renewal_date
          and h.renewal_date <= ctx.today + dt.timedelta(days=days) and not h.installments]
    lines = {e.id: e for e in ctx.db.scalars(select(Entitlement).where(Entitlement.id.in_(
        [h.latest_line_id for h in hs])))} if hs else {}
    owners = dict(ctx.db.execute(select(Account.id, Account.owner_id)).all())
    rows = []
    for h in sorted(hs, key=lambda h: h.renewal_date):
        line = lines.get(h.latest_line_id)
        if ctx.brand_id and line and line.brand_id != ctx.brand_id:
            continue
        if ctx.owner_ids and owners.get(h.account_id) not in ctx.owner_ids:
            continue
        rows.append({"account": {"text": h.account_name, "href": ctx.link(f"/accounts/{h.account_id}?tab=licences")},
                     "product": h.product_name, "quantity": h.quantity, "renewal": h.renewal_date,
                     "value": money(line.net_amount, line.currency) if line and line.net_amount is not None else None,
                     "renewal_deal": {"text": "open", "href": ctx.link(f"/opportunities/{h.renewal_opportunity_id}")}
                     if h.renewal_opportunity_id else None, "reseller": h.reseller})
    return Table("licence_renewals", SECTIONS["licence_renewals"]["title"], "", [
        Col("account", "Customer"), Col("product", "Product"), Col("quantity", "Qty", "int"),
        Col("renewal", "Renews", "date"), Col("value", "Invoiced (period)", "money"),
        Col("renewal_deal", "Renewal deal"), Col("reseller", "Reseller")], rows,
        notes=[f"{len(rows)} licence(s) of {len({r['account']['text'] for r in rows})} customer(s), {_totals(rows)}"]
        if rows else [], empty=f"No licence renews within {days} days.")


def s_subscriptions_ending(ctx: Ctx, opts: dict) -> Table:
    from .install_base import active_lines, is_perpetual_licence, platform_of

    days = int(opts.get("days") or 90)
    if _brand_code(ctx) not in (None, "SENTRY"):
        return Table("subscriptions_ending", SECTIONS["subscriptions_ending"]["title"], "", [], [],
                     empty="BMC subscriptions are Sentry products.")
    owners = dict(ctx.db.execute(select(Account.id, Account.owner_id)).all())
    names = dict(ctx.db.execute(select(Account.id, Account.name)).all())
    lines = [ln for ln in active_lines(ctx.db) if ln.subscription_end and not is_perpetual_licence(ln)
             and ln.subscription_end <= ctx.today + dt.timedelta(days=days)
             and (not ctx.owner_ids or owners.get(ln.account_id) in ctx.owner_ids)]
    lines.sort(key=lambda ln: (ln.subscription_end, names.get(ln.account_id, "")))
    rows = [{"account": {"text": names.get(ln.account_id, "?"), "href": ctx.link(f"/accounts/{ln.account_id}?tab=licences")},
             "product": ln.product_name, "quantity": ln.quantity, "type": ln.service_type, "platform": platform_of(ln),
             "subscription": ln.subscription_number, "end": ln.subscription_end,
             "renewal_deal": {"text": "open", "href": ctx.link(f"/opportunities/{ln.renewal_opportunity_id}")}
             if ln.renewal_opportunity_id else None} for ln in lines]
    return Table("subscriptions_ending", SECTIONS["subscriptions_ending"]["title"], "", [
        Col("account", "Customer"), Col("product", "Product"), Col("quantity", "Qty", "int"), Col("type", "Type"),
        Col("platform", "Platform"), Col("subscription", "Subscription"), Col("end", "Ends", "date"),
        Col("renewal_deal", "Renewal deal")], rows,
        notes=[f"{len({r['subscription'] for r in rows})} subscription(s) of "
               f"{len({r['account']['text'] for r in rows})} customer(s)"] if rows else [],
        empty=f"No BMC subscription ends within {days} days.")


def s_lapsed_licences(ctx: Ctx, opts: dict) -> Table:
    from .entitlements import lapsed

    owners = dict(ctx.db.execute(select(Account.id, Account.owner_id)).all())
    rows = [{"account": {"text": h.account_name, "href": ctx.link(f"/accounts/{h.account_id}?tab=licences")},
             "product": h.product_name, "quantity": h.quantity, "ended": h.period_end, "reseller": h.reseller}
            for h in lapsed(ctx.db) if not ctx.owner_ids or owners.get(h.account_id) in ctx.owner_ids]
    return Table("lapsed_licences", SECTIONS["lapsed_licences"]["title"], "", [
        Col("account", "Customer"), Col("product", "Product"), Col("quantity", "Qty", "int"),
        Col("ended", "Ended", "date"), Col("reseller", "Reseller")], rows, empty="No lapsed licence to resolve.")


def s_renewal_pipeline(ctx: Ctx, opts: dict) -> Table:
    q = _open_deals(ctx).join(Pipeline, Opportunity.pipeline_id == Pipeline.id).where(Pipeline.kind == "renewal")
    rows = [_deal_row(o, ctx) for o in ctx.db.scalars(q.order_by(Opportunity.expected_close_date.asc().nulls_last()))]
    return Table("renewal_pipeline", SECTIONS["renewal_pipeline"]["title"], "", DEAL_COLS, rows,
                 notes=[f"{len(rows)} open renewal(s), {_totals(rows)}"] if rows else [], empty="No open renewal.")


def s_new_accounts(ctx: Ctx, opts: dict) -> Table:
    q = select(Account).where(Account.created_at >= ctx.start, Account.created_at < ctx.end,
                              ctx.owned(Account.owner_id)).order_by(Account.created_at.desc())
    rows = [{"account": {"text": a.name, "href": ctx.link(f"/accounts/{a.id}")}, "type": a.account_type,
             "country": a.country, "created": a.created_at, "who": ctx.who(a.owner_id)} for a in ctx.db.scalars(q)]
    return Table("new_accounts", SECTIONS["new_accounts"]["title"], "", [
        Col("account", "Account"), Col("type", "Type"), Col("country", "Country"), Col("created", "Created", "datetime"),
        Col("who", "Owner")], rows, notes=[f"{len(rows)} new account(s)"] if rows else [])


def s_new_contacts(ctx: Ctx, opts: dict) -> Table:
    limit = int(opts.get("limit") or 200)
    q = (select(Contact).options(selectinload(Contact.account))
         .where(Contact.created_at >= ctx.start, Contact.created_at < ctx.end, ctx.owned(Contact.owner_id))
         .order_by(Contact.created_at.desc()))
    rows = [{"contact": {"text": c.full_name, "href": ctx.link(f"/contacts/{c.id}")},
             "account": c.account.name if c.account else None, "title": c.job_title, "source": c.source,
             "lifecycle": c.lifecycle, "created": c.created_at} for c in ctx.db.scalars(q)]
    return Table("new_contacts", SECTIONS["new_contacts"]["title"], "", [
        Col("contact", "Contact"), Col("account", "Account"), Col("title", "Job title"), Col("source", "Source"),
        Col("lifecycle", "Stage"), Col("created", "Created", "datetime")], rows[:limit],
        notes=[f"{len(rows)} new contact(s)"] if rows else [], truncated=max(0, len(rows) - limit))


def s_open_inquiries(ctx: Ctx, opts: dict) -> Table:
    from .enums import INQUIRY_DONE

    q = (select(Inquiry).options(selectinload(Inquiry.account))
         .where(Inquiry.status.not_in(INQUIRY_DONE), ctx.brand(Inquiry.brand_id), ctx.owned(Inquiry.owner_id))
         .order_by(Inquiry.due_on.asc().nulls_last(), Inquiry.received_on))
    if opts.get("overdue_only"):
        q = q.where(Inquiry.due_on < ctx.today)
    rows = [{"title": {"text": i.title, "href": ctx.link(f"/current-activities/{i.id}")},
             "account": i.account.name if i.account else None, "kind": i.kind, "status": i.status.replace("_", " "),
             "priority": i.priority, "received": i.received_on, "due": i.due_on,
             "overdue": "overdue" if i.due_on and i.due_on < ctx.today else None, "who": ctx.who(i.owner_id)}
            for i in ctx.db.scalars(q)]
    late = sum(1 for r in rows if r["overdue"])
    return Table("open_inquiries", SECTIONS["open_inquiries"]["title"], "", [
        Col("title", "Current activity"), Col("account", "Account"), Col("kind", "Type"), Col("status", "Status"),
        Col("priority", "Priority"), Col("received", "Received", "date"), Col("due", "Answer by", "date"),
        Col("overdue", ""), Col("who", "Owner")], rows,
        notes=[f"{len(rows)} open" + (f", {late} overdue" if late else "")] if rows else [],
        empty="No open current activity.")


def s_platforms(ctx: Ctx, opts: dict) -> Table:
    from . import technologies as tech

    base = [Account.account_type.not_in(tech.PARTNER_TYPES), ctx.owned(Account.owner_id)]
    if opts.get("customers_only"):
        base.append(Account.account_type == "customer")
    rows = []
    for t in tech.CATALOG:
        n = ctx.db.scalar(select(func.count()).select_from(Account).where(tech.uses_filter([t.key]), *base))
        if n:
            rows.append({"platform": {"text": t.name, "href": ctx.link(f"/accounts?technology={t.key}")},
                         "category": t.category, "accounts": n})
    rows.sort(key=lambda r: -r["accounts"])
    return Table("platforms", SECTIONS["platforms"]["title"], "", [
        Col("platform", "Platform"), Col("category", "Category"), Col("accounts", "Accounts", "int")], rows,
        empty="No platform known yet.")


BUILDERS = {k: globals()[f"s_{k}"] for k in SECTIONS}


# ---------------------------------------------------------------- running a report
@dataclass
class Built:
    name: str
    period_label: str
    generated_at: dt.datetime
    filters: list[str]
    tables: list[Table]
    description: str | None = None


def build(db: Session, d: Definition, now: dt.datetime | None = None) -> Built:
    validate(d)
    start, end, label = period_range(d.period, d.timezone, now)
    users = {u.id: u.full_name for u in db.scalars(select(User))}
    ctx = Ctx(db=db, start=start, end=end, label=label, tz=ZoneInfo(d.timezone), brand_id=d.brand_id,
              owner_ids=list(d.owner_ids or []), users=users, url=get_settings().app_url.rstrip("/"))
    tables = []
    for s in d.sections:
        meta = SECTIONS[s["key"]]
        opts = {k: v.get("default") for k, v in meta["options"].items()} | (s.get("options") or {})
        t = BUILDERS[s["key"]](ctx, opts)
        t.description = meta["description"]
        tables.append(t)
    filters = [f"Period: {PERIODS[d.period]} ({label})"]
    if d.brand_id:
        filters.append(f"Brand: {db.scalar(select(Brand.name).where(Brand.id == d.brand_id))}")
    if d.owner_ids:
        filters.append("Owners: " + ", ".join(users.get(i, f"#{i}") for i in d.owner_ids))
    return Built(name=d.name, period_label=label, generated_at=dt.datetime.now(ZoneInfo(d.timezone)),
                 filters=filters, tables=tables, description=d.description)


# ---------------------------------------------------------------- rendering
def fmt_money(amount, currency: str) -> str:
    symbol = {"USD": "$", "EUR": "€", "GBP": "£"}.get(currency)
    value = f"{Decimal(amount):,.0f}"
    return f"{symbol}{value}" if symbol else f"{currency} {value}"


def fmt(v, kind: str, tz: ZoneInfo | None = None) -> str:
    if v is None or v == "":
        return ""
    if isinstance(v, dict) and "text" in v:
        return str(v["text"])
    if kind == "money" and isinstance(v, dict):
        return fmt_money(v["amount"], v["currency"])
    if isinstance(v, dt.datetime):
        return (v.astimezone(tz) if tz else v).strftime("%d %b %Y %H:%M")
    if isinstance(v, dt.date):
        return v.strftime("%d %b %Y")
    if isinstance(v, Decimal):
        return f"{v.normalize():,f}" if v == v.to_integral() else f"{v:,.2f}"
    if isinstance(v, int) and kind == "int":
        return f"{v:,}"
    return str(v)


CSS = """
body { font-family: -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; color: #1f2430; font-size: 13px; }
h1 { font-size: 20px; margin: 0 0 4px; } h2 { font-size: 15px; margin: 22px 0 2px; }
.meta { color: #6b7280; font-size: 12px; margin-bottom: 4px; } .note { color: #374151; font-size: 12px; margin: 2px 0; }
.desc { color: #6b7280; font-size: 11px; margin: 0 0 6px; }
table { border-collapse: collapse; width: 100%; font-size: 12px; }
th { text-align: left; background: #f3f0ff; color: #4c3fb3; padding: 5px 6px; font-weight: 600; }
td { padding: 4px 6px; border-bottom: 1px solid #eceef2; vertical-align: top; }
td.num, th.num { text-align: right; white-space: nowrap; }
a { color: #6741d9; text-decoration: none; } .flag { color: #c92a2a; font-weight: 600; }
.more { color: #6b7280; font-size: 11px; margin-top: 4px; } .empty { color: #6b7280; font-style: italic; }
@page { size: A4 landscape; margin: 14mm 12mm; @bottom-right { content: counter(page) " / " counter(pages); font-size: 9px; color: #9ca3af; } }
"""


def to_html(b: Built, *, max_rows: int | None = None, footer: str | None = None, page: bool = True) -> str:
    e = html.escape
    tz = b.generated_at.tzinfo
    out = [f"<h1>{e(b.name)}</h1>",
           f"<div class='meta'>{e(' · '.join(b.filters))} · generated {b.generated_at:%d %b %Y %H:%M} "
           f"({e(str(tz))})</div>"]
    if b.description:
        out.append(f"<p class='note'>{e(b.description)}</p>")
    for t in b.tables:
        out.append(f"<h2>{e(t.title)}</h2><p class='desc'>{e(t.description)}</p>")
        for n in t.notes:
            out.append(f"<p class='note'><b>{e(n)}</b></p>")
        if not t.rows:
            out.append(f"<p class='empty'>{e(t.empty)}</p>")
            continue
        cols = t.columns
        out.append("<table><thead><tr>" + "".join(
            f"<th class='{'num' if c.kind in ('int', 'money') else ''}'>{e(c.label)}</th>" for c in cols)
            + "</tr></thead><tbody>")
        rows = t.rows if max_rows is None else t.rows[:max_rows]
        for r in rows:
            cells = []
            for c in cols:
                v = r.get(c.key)
                text = e(fmt(v, c.kind, tz))
                if isinstance(v, dict) and v.get("href"):
                    text = f"<a href='{e(v['href'])}'>{text}</a>"
                cls = "num" if c.kind in ("int", "money") else "flag" if v == "overdue" else ""
                cells.append(f"<td class='{cls}'>{text}</td>")
            out.append("<tr>" + "".join(cells) + "</tr>")
        out.append("</tbody></table>")
        left = len(t.rows) - len(rows) + t.truncated
        if left > 0:
            out.append(f"<p class='more'>… and {left} more row(s){' in the attachments' if max_rows else ''}.</p>")
    if footer:
        out.append(f"<p class='more' style='margin-top:24px'>{footer}</p>")
    body = "\n".join(out)
    if not page:
        return body
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{e(b.name)}</title><style>{CSS}</style>"
            f"</head><body>{body}</body></html>")


def to_pdf(b: Built) -> bytes:
    from .quotes import render_pdf

    return render_pdf(to_html(b))


def to_xlsx(b: Built) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append([b.name])
    ws["A1"].font = Font(bold=True, size=14)
    for f in b.filters:
        ws.append([f])
    ws.append([f"Generated {b.generated_at:%d %b %Y %H:%M} ({b.generated_at.tzinfo})"])
    ws.append([])
    ws.append(["Section", "Rows", "Summary"])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for t in b.tables:
        ws.append([t.title, len(t.rows) + t.truncated, " · ".join(t.notes)])
    ws.column_dimensions["A"].width = 38
    ws.column_dimensions["C"].width = 90
    used = {"Summary"}
    head_fill = PatternFill("solid", fgColor="F3F0FF")
    tz = b.generated_at.tzinfo
    for t in b.tables:
        title = t.title[:31].replace("/", "-").replace("&", "and")
        while title in used:
            title = title[:28] + f"_{len(used)}"
        used.add(title)
        sh = wb.create_sheet(title)
        headers = []
        for c in t.columns:
            headers.append(c.label or "Flag")
            if c.kind == "money":
                headers.append(f"{c.label} currency")
        sh.append(headers)
        for cell in sh[1]:
            cell.font, cell.fill = Font(bold=True, color="4C3FB3"), head_fill
        for r in t.rows:
            row = []
            for c in t.columns:
                v = r.get(c.key)
                if c.kind == "money":
                    row += [float(v["amount"]) if isinstance(v, dict) else None,
                            v["currency"] if isinstance(v, dict) else None]
                elif isinstance(v, dict):
                    row.append(v.get("text"))
                elif isinstance(v, dt.datetime):
                    row.append(v.astimezone(tz).replace(tzinfo=None))
                elif isinstance(v, Decimal):
                    row.append(float(v))
                else:
                    row.append(v)
            sh.append(row)
        for i, c in enumerate(r for r in headers):
            sh.column_dimensions[get_column_letter(i + 1)].width = min(60, max(12, len(c) + 4))
        sh.freeze_panes = "A2"
        if not t.rows:
            sh.append([t.empty])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- schedule
def next_run(r: Report, after: dt.datetime | None = None) -> dt.datetime | None:
    """The next time the report is due after `after`, in UTC; None when not scheduled."""
    if not r.enabled or r.frequency in (None, "none"):
        return None
    zone = ZoneInfo(r.timezone or "UTC")
    after = (after or dt.datetime.now(dt.UTC)).astimezone(zone)
    hour = r.hour if r.hour is not None else 8
    cand = after.replace(hour=hour, minute=0, second=0, microsecond=0)
    for _ in range(400):
        if cand > after:
            ok = (r.frequency == "daily"
                  or (r.frequency == "weekdays" and cand.weekday() < 5)
                  or (r.frequency == "weekly" and cand.weekday() == (r.weekday or 0))
                  or (r.frequency == "monthly" and cand.day == min(r.month_day or 1,
                                                                   calendar.monthrange(cand.year, cand.month)[1])))
            if ok:
                return cand.astimezone(dt.UTC)
        cand = (cand + dt.timedelta(days=1)).replace(hour=hour)
    return None


# ---------------------------------------------------------------- sending
def recipients(db: Session, r: Report) -> list[User]:
    """CRM users only: active users among the report's recipients."""
    ids = [int(i) for i in (r.recipient_ids or [])]
    return db.scalars(select(User).where(User.id.in_(ids), User.is_active.is_(True)).order_by(User.full_name)).all() \
        if ids else []


def send(db: Session, r: Report, trigger: str, by: User | None = None, only: list[User] | None = None) -> ReportRun:
    """Build the report and email it (summary in the body, PDF and Excel attached). Records a ReportRun; the caller
    commits. only: send to these users instead of the recipients (e.g. "send me a test")."""
    from . import mail
    to = only if only is not None else recipients(db, r)
    run = ReportRun(report_id=r.id, trigger=trigger, status="sent", recipients=[u.email for u in to],
                    by_id=by.id if by else None)
    db.add(run)
    try:
        if not to:
            raise ReportError("No recipients: pick CRM users to send it to")
        if not mail.status()["enabled"]:
            raise ReportError("Email is not set up (System status → Email)")
        b = build(db, Definition.of(r))
        stem = f"{r.name} {b.generated_at:%Y-%m-%d}".replace("/", "-")
        attachments = []
        if r.attach_pdf:
            attachments.append(mail.Attachment(f"{stem}.pdf", to_pdf(b)))
        if r.attach_xlsx:
            attachments.append(mail.Attachment(f"{stem}.xlsx", to_xlsx(b), "application/vnd.openxmlformats-"
                                               "officedocument.spreadsheetml.sheet"))
        url = get_settings().app_url.rstrip("/")
        footer = (f"Scheduled report from the CRM. Change or stop it: <a href='{url}/reports/{r.id}'>{html.escape(r.name)}"
                  f"</a>.")
        body = to_html(b, max_rows=EMAIL_ROWS, footer=footer)
        owner = db.get(User, r.owner_id) if r.owner_id else None
        mail.send(mail.Message(sender=mail.sender_for(owner.email if owner else to[0].email),
                               to=[u.email for u in to], subject=f"{r.name} · {b.period_label}", html=body,
                               attachments=attachments))
    except (ReportError, mail.MailError) as e:
        run.status, run.error = "failed", str(e)[:2000]
    except Exception as e:  # noqa: BLE001 - a broken section must not stop the other reports
        run.status, run.error = "failed", f"{e.__class__.__name__}: {e}"[:2000]
    if trigger == "schedule" or run.status == "sent":
        r.last_error = run.error
    if run.status == "sent" and trigger != "test":
        r.last_sent_at = dt.datetime.now(dt.UTC)
    return run


def run_due(db: Session, now: dt.datetime | None = None) -> int:
    """Send the reports whose time has come; commits after each one."""
    now = now or dt.datetime.now(dt.UTC)
    n = 0
    for r in db.scalars(select(Report).where(Report.enabled.is_(True), Report.next_run_at.is_not(None),
                                             Report.next_run_at <= now).order_by(Report.next_run_at)).all():
        send(db, r, "schedule")
        r.next_run_at = next_run(r, max(now, r.next_run_at))
        db.commit()
        n += 1
    return n
