"""Current activities: queries, RFIs, RFPs and requests being worked on that are not (yet) opportunities."""
import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, selectinload

from ..crud import apply_changes, audit, get_or_404, paginate
from ..db import get_db
from ..enums import INQUIRY_DONE, InquiryChannel, InquiryKind, InquiryPriority, InquiryStatus
from ..models import Account, Brand, Contact, Inquiry, Opportunity, StageHistory, User
from ..schemas import ORM, Page, Ref, UserRef
from ..security import get_current_user, require_writer
from ..services import default_pipeline, default_price_book

router = APIRouter(prefix="/api/inquiries", tags=["current activities"])


class InquiryBase(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    kind: InquiryKind = InquiryKind.query
    status: InquiryStatus = InquiryStatus.open
    priority: InquiryPriority = InquiryPriority.normal
    channel: InquiryChannel | None = None
    brand_id: int | None = None
    account_id: int | None = None
    contact_id: int | None = None
    referring_platform_id: int | None = None
    owner_id: int | None = None
    received_on: dt.date | None = None
    due_on: dt.date | None = None
    description: str | None = None
    outcome: str | None = None


class InquiryCreate(InquiryBase):
    pass


class InquiryUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    kind: InquiryKind | None = None
    status: InquiryStatus | None = None
    priority: InquiryPriority | None = None
    channel: InquiryChannel | None = None
    brand_id: int | None = None
    account_id: int | None = None
    contact_id: int | None = None
    referring_platform_id: int | None = None
    owner_id: int | None = None
    received_on: dt.date | None = None
    due_on: dt.date | None = None
    description: str | None = None
    outcome: str | None = None


class ContactRef(ORM):
    id: int
    full_name: str
    email: str | None = None


class InquiryOut(ORM):
    id: int
    title: str
    kind: str
    status: str
    priority: str
    channel: str | None
    brand_id: int | None
    brand: Ref | None = None
    account_id: int | None
    account: Ref | None = None
    contact_id: int | None
    contact: ContactRef | None = None
    referring_platform_id: int | None
    referring_platform: Ref | None = None
    owner_id: int | None
    owner: UserRef | None = None
    received_on: dt.date
    due_on: dt.date | None
    description: str | None
    outcome: str | None
    closed_at: dt.datetime | None
    opportunity_id: int | None
    created_at: dt.datetime
    updated_at: dt.datetime
    overdue: bool = False


class ConvertIn(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    account_id: int | None = None  # defaults to the inquiry's account
    brand_id: int | None = None  # defaults to the inquiry's brand
    expected_close_date: dt.date | None = None


LOAD = (selectinload(Inquiry.brand), selectinload(Inquiry.account), selectinload(Inquiry.contact),
        selectinload(Inquiry.referring_platform), selectinload(Inquiry.owner))


def _out(i: Inquiry) -> InquiryOut:
    out = InquiryOut.model_validate(i)
    out.overdue = bool(i.due_on and i.due_on < dt.date.today() and i.status not in INQUIRY_DONE)
    return out


def _load(db: Session, inquiry_id: int) -> Inquiry:
    i = db.scalar(select(Inquiry).options(*LOAD).where(Inquiry.id == inquiry_id))
    if not i:
        raise HTTPException(404, "Current activity not found")
    return i


def _check_refs(db: Session, i: Inquiry) -> None:
    for model, val, label in ((Brand, i.brand_id, "Brand"), (Account, i.account_id, "Account"),
                              (Contact, i.contact_id, "Contact"), (Account, i.referring_platform_id, "Platform"),
                              (User, i.owner_id, "Owner")):
        if val is not None and not db.get(model, val):
            raise HTTPException(422, f"{label} not found")
    if i.contact_id and not i.account_id:  # follow the contact's company when no account was given
        c = db.get(Contact, i.contact_id)
        i.account_id = c.account_id if c else None


def _track_status(i: Inquiry, old_status: str | None) -> None:
    if i.status in INQUIRY_DONE and (old_status not in INQUIRY_DONE or not i.closed_at):
        i.closed_at = dt.datetime.now(dt.UTC)
    elif i.status not in INQUIRY_DONE:
        i.closed_at = None


@router.get("", response_model=Page[InquiryOut])
def list_inquiries(
    status: str = Query("open", description="open (not answered/closed/converted), done, all, or one status"),
    q: str | None = None, kind: list[str] | None = Query(None), owner_id: int | None = None,
    brand_id: int | None = None, account_id: int | None = None, referring_platform_id: int | None = None,
    mine: bool = False, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=500),
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    stmt = select(Inquiry).options(*LOAD)
    if status == "open":
        stmt = stmt.where(Inquiry.status.not_in(INQUIRY_DONE))
    elif status == "done":
        stmt = stmt.where(Inquiry.status.in_(INQUIRY_DONE))
    elif status != "all":
        stmt = stmt.where(Inquiry.status == status)
    if q:
        term = f"%{q.strip()}%"
        stmt = stmt.where(or_(Inquiry.title.ilike(term), Inquiry.description.ilike(term),
                              Inquiry.account.has(Account.name.ilike(term)),
                              Inquiry.contact.has(or_(Contact.email.ilike(term), Contact.last_name.ilike(term),
                                                      Contact.first_name.ilike(term)))))
    if kind:
        stmt = stmt.where(Inquiry.kind.in_(kind))
    if mine:
        owner_id = user.id
    for col, val in ((Inquiry.owner_id, owner_id), (Inquiry.brand_id, brand_id), (Inquiry.account_id, account_id),
                     (Inquiry.referring_platform_id, referring_platform_id)):
        if val:
            stmt = stmt.where(col == val)
    # open work first by urgency (overdue/high first, then due date), then the most recent
    prio = case((Inquiry.priority == "high", 0), (Inquiry.priority == "normal", 1), else_=2)
    stmt = stmt.order_by(case((Inquiry.status.in_(INQUIRY_DONE), 1), else_=0), prio,
                         Inquiry.due_on.asc().nulls_last(), Inquiry.received_on.desc(), Inquiry.id.desc())
    items, total = paginate(db, stmt, page, page_size)
    return Page(items=[_out(i) for i in items], total=total, page=page, page_size=page_size)


@router.get("/summary")
def summary(brand_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Counts for the page header: open, mine, overdue, opened and closed in the last 30 days, by kind."""
    base = select(Inquiry)
    if brand_id:
        base = base.where(Inquiry.brand_id == brand_id)
    sub = base.subquery()
    today = dt.date.today()
    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=30)
    open_ = sub.c.status.not_in(INQUIRY_DONE)
    row = db.execute(select(
        func.count().filter(open_),
        func.count().filter(open_, sub.c.owner_id == user.id),
        func.count().filter(open_, sub.c.due_on < today),
        func.count().filter(sub.c.created_at >= since),
        func.count().filter(sub.c.closed_at >= since),
        func.count().filter(sub.c.status == "converted", sub.c.closed_at >= since),
    ).select_from(sub)).one()
    by_kind = dict(db.execute(select(sub.c.kind, func.count()).where(open_).group_by(sub.c.kind)).all())
    return {"open": row[0], "mine": row[1], "overdue": row[2], "opened_30d": row[3], "closed_30d": row[4],
            "converted_30d": row[5], "open_by_kind": by_kind}


@router.get("/{inquiry_id}", response_model=InquiryOut)
def get_inquiry(inquiry_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return _out(_load(db, inquiry_id))


@router.post("", response_model=InquiryOut, status_code=201)
def create_inquiry(data: InquiryCreate, db: Session = Depends(get_db), user: User = Depends(require_writer)):
    i = Inquiry(**data.model_dump(exclude={"received_on"}), created_by_id=user.id)
    i.received_on = data.received_on or dt.date.today()
    i.owner_id = i.owner_id or user.id
    if i.status == "converted":
        raise HTTPException(422, "Use “Convert to opportunity” to convert a current activity")
    _check_refs(db, i)
    _track_status(i, None)
    db.add(i)
    db.flush()
    audit(db, user, "inquiry", i.id, "create")
    db.commit()
    return _out(_load(db, i.id))


@router.patch("/{inquiry_id}", response_model=InquiryOut)
def update_inquiry(inquiry_id: int, data: InquiryUpdate, db: Session = Depends(get_db),
                   user: User = Depends(require_writer)):
    i = _load(db, inquiry_id)
    old_status = i.status
    if data.status == "converted" and old_status != "converted":
        raise HTTPException(422, "Use “Convert to opportunity” to convert a current activity")
    changes = apply_changes(i, data)
    _check_refs(db, i)
    _track_status(i, old_status)
    audit(db, user, "inquiry", i.id, "update", changes)
    db.commit()
    return _out(_load(db, i.id))


@router.delete("/{inquiry_id}", status_code=204)
def delete_inquiry(inquiry_id: int, db: Session = Depends(get_db), user: User = Depends(require_writer)):
    i = get_or_404(db, Inquiry, inquiry_id)
    audit(db, user, "inquiry", i.id, "delete", {"title": i.title})
    db.delete(i)
    db.commit()


@router.post("/{inquiry_id}/convert")
def convert(inquiry_id: int, data: ConvertIn, db: Session = Depends(get_db), user: User = Depends(require_writer)):
    """Turn a current activity into an opportunity (first stage of New Business) and mark it converted."""
    i = _load(db, inquiry_id)
    if i.opportunity_id:
        raise HTTPException(422, "This current activity was already converted")
    account_id = data.account_id or i.account_id
    brand_id = data.brand_id or i.brand_id
    if not account_id:
        raise HTTPException(422, "Choose the account the opportunity is for")
    if not brand_id:
        raise HTTPException(422, "Choose the brand (MetricsHub or Sentry Software)")
    for model, val, label in ((Account, account_id, "Account"), (Brand, brand_id, "Brand")):
        if not db.get(model, val):
            raise HTTPException(422, f"{label} not found")
    pipeline = default_pipeline(db)
    stage = pipeline.stages[0]
    pb = default_price_book(db, brand_id)
    platform = i.referring_platform_id
    opp = Opportunity(
        title=(data.title or i.title)[:255], account_id=account_id, brand_id=brand_id, owner_id=i.owner_id or user.id,
        pipeline_id=pipeline.id, stage_id=stage.id, deal_type="new",
        lead_source="platform_referral" if platform else None, referring_platform_id=platform,
        primary_contact_id=i.contact_id, price_book_id=pb.id if pb else None,
        currency=pb.currency if pb else "USD", expected_close_date=data.expected_close_date,
        description="\n\n".join(x for x in (f"Converted from current activity: {i.title}", i.description) if x),
    )
    db.add(opp)
    db.flush()
    db.add(StageHistory(opportunity_id=opp.id, from_stage_id=None, to_stage_id=stage.id, changed_by_id=user.id))
    old = i.status
    i.opportunity_id, i.status, i.account_id, i.brand_id = opp.id, "converted", account_id, brand_id
    _track_status(i, old)
    audit(db, user, "opportunity", opp.id, "create", {"from_inquiry": i.id})
    audit(db, user, "inquiry", i.id, "convert", {"opportunity_id": opp.id})
    db.commit()
    return {"opportunity_id": opp.id, "inquiry": _out(_load(db, i.id))}
