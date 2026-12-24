from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased, selectinload

from .. import account_merge
from .. import technologies as tech
from ..crud import apply_changes, audit, get_or_404, paginate
from ..db import get_db
from ..models import Account, Contact, Opportunity, Stage, User
from ..schemas import AccountCreate, AccountOut, AccountUpdate, Page
from ..security import get_current_user, require_writer

router = APIRouter(prefix="/api/accounts", tags=["accounts"])

SORTS = {"name": func.lower(Account.name), "created_at": Account.created_at, "updated_at": Account.updated_at,
         "country": Account.country, "account_type": Account.account_type, "domain": Account.domain,
         "contacts": select(func.count()).where(Contact.account_id == Account.id).scalar_subquery(),
         "open_deals": select(func.count()).select_from(Opportunity).join(Stage, Opportunity.stage_id == Stage.id)
         .where(Opportunity.account_id == Account.id, Stage.kind == "open").scalar_subquery()}


def _with_counts(db: Session, accounts: list[Account]) -> list[AccountOut]:
    ids = [a.id for a in accounts]
    if not ids:
        return []
    contacts = dict(db.execute(select(Contact.account_id, func.count()).where(Contact.account_id.in_(ids))
                               .group_by(Contact.account_id)).all())
    opps = dict(db.execute(select(Opportunity.account_id, func.count()).join(Stage, Opportunity.stage_id == Stage.id)
                           .where(Opportunity.account_id.in_(ids), Stage.kind == "open")
                           .group_by(Opportunity.account_id)).all())
    techs = tech.bulk_keys(db, ids)
    out = []
    for a in accounts:
        item = AccountOut.model_validate(a)
        item.contact_count = contacts.get(a.id, 0)
        item.open_opportunity_count = opps.get(a.id, 0)
        item.technologies = techs.get(a.id, [])
        out.append(item)
    return out


def build_query(q: str | None = None, account_type: list[str] | None = None, owner_id: int | None = None,
                country: str | None = None, technology: list[str] | None = None):
    stmt = select(Account).options(selectinload(Account.owner))
    if q:
        term = f"%{q.strip()}%"
        stmt = stmt.where(or_(Account.name.ilike(term), Account.domain.ilike(term), Account.city.ilike(term)))
    if account_type:
        stmt = stmt.where(Account.account_type.in_(account_type))
    if owner_id:
        stmt = stmt.where(Account.owner_id == owner_id)
    if country:
        stmt = stmt.where(Account.country.ilike(country))
    if technology:  # uses any of these observability platforms
        stmt = stmt.where(tech.uses_filter(technology))
    return stmt


@router.get("", response_model=Page[AccountOut])
def list_accounts(
    q: str | None = None,
    account_type: list[str] | None = Query(None),
    owner_id: int | None = None,
    country: str | None = None,
    technology: list[str] | None = Query(None, description="uses any of these platforms (GET /api/technologies)"),
    sort: str = "name",
    desc: bool = False,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    stmt = build_query(q, account_type, owner_id, country, technology)
    if sort == "owner":
        owner = aliased(User)
        stmt, col = stmt.outerjoin(owner, Account.owner_id == owner.id), func.lower(owner.full_name)
    else:
        col = SORTS.get(sort, SORTS["name"])
    stmt = stmt.order_by(col.desc().nulls_last() if desc else col.asc().nulls_last(), Account.id)
    items, total = paginate(db, stmt, page, page_size)
    return Page(items=_with_counts(db, items), total=total, page=page, page_size=page_size)


class MergeIn(BaseModel):
    other_id: int  # the account merged into this one, then deleted
    fields: dict[str, Literal["keep", "drop"]] = {}  # per field: keep this account's value or take the other's


class PairIn(BaseModel):
    other_id: int


@router.get("/duplicates")
def duplicates(account_id: int | None = None, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Groups of accounts that look like the same company (or, with account_id, those of one account)."""
    return account_merge.duplicate_groups(db, account_id=account_id)


@router.get("/{account_id}/merge-preview")
def merge_preview(account_id: int, other: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    keep, drop = get_or_404(db, Account, account_id), get_or_404(db, Account, other)
    if keep.id == drop.id:
        raise HTTPException(422, "Pick two different accounts")
    users = {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(
        [x for x in (keep.owner_id, drop.owner_id) if x])))}
    parents = {a.id: a.name for a in db.scalars(select(Account).where(Account.id.in_(
        [x for x in (keep.parent_id, drop.parent_id) if x])))}

    def show(a: Account, f: str):
        v = getattr(a, f)
        return users.get(v) if f == "owner_id" else parents.get(v) if f == "parent_id" else v
    return {
        "keep": {"id": keep.id, "name": keep.name, "counts": account_merge.counts(db, keep.id)},
        "drop": {"id": drop.id, "name": drop.name, "counts": account_merge.counts(db, drop.id)},
        "fields": [{"field": f, "keep": show(keep, f), "drop": show(drop, f)} for f in account_merge.FIELDS],
    }


@router.post("/{account_id}/merge", response_model=AccountOut)
def merge_accounts(account_id: int, data: MergeIn, db: Session = Depends(get_db), user: User = Depends(require_writer)):
    """Merge another account into this one: everything linked to it moves here, then it is deleted."""
    keep, drop = get_or_404(db, Account, account_id), get_or_404(db, Account, data.other_id)
    drop_name = drop.name
    try:
        moved = account_merge.merge(db, keep, drop, data.fields, user)
    except account_merge.MergeError as e:
        raise HTTPException(422, str(e)) from None
    audit(db, user, "account", account_id, "merge", {"merged_id": data.other_id, "merged_name": drop_name,
                                                     "moved": moved, "fields": data.fields})
    audit(db, user, "account", data.other_id, "merged_into", {"into": account_id, "name": drop_name})
    db.commit()
    return _with_counts(db, [get_or_404(db, Account, account_id)])[0]


@router.post("/{account_id}/not-duplicate", status_code=204)
def not_duplicate(account_id: int, data: PairIn, db: Session = Depends(get_db), user: User = Depends(require_writer)):
    """Two accounts with similar names that are different companies: stop suggesting them as duplicates."""
    a, b = get_or_404(db, Account, account_id), get_or_404(db, Account, data.other_id)
    account_merge.not_duplicates(db, a, b)
    audit(db, user, "account", a.id, "not_duplicate", {"other_id": b.id})
    db.commit()


@router.get("/{account_id}", response_model=AccountOut)
def get_account(account_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return _with_counts(db, [get_or_404(db, Account, account_id)])[0]


@router.post("", response_model=AccountOut, status_code=201)
def create_account(data: AccountCreate, db: Session = Depends(get_db), user: User = Depends(require_writer)):
    acc = Account(**data.model_dump(), extra={})
    if acc.owner_id is None:
        acc.owner_id = user.id
    db.add(acc)
    db.flush()
    audit(db, user, "account", acc.id, "create")
    db.commit()
    db.refresh(acc)
    return _with_counts(db, [acc])[0]


@router.patch("/{account_id}", response_model=AccountOut)
def update_account(account_id: int, data: AccountUpdate, db: Session = Depends(get_db),
                   user: User = Depends(require_writer)):
    acc = get_or_404(db, Account, account_id)
    if data.parent_id == account_id:
        raise HTTPException(422, "An account cannot be its own parent")
    changes = apply_changes(acc, data)
    audit(db, user, "account", acc.id, "update", changes)
    db.commit()
    db.refresh(acc)
    return _with_counts(db, [acc])[0]


@router.delete("/{account_id}", status_code=204)
def delete_account(account_id: int, db: Session = Depends(get_db), user: User = Depends(require_writer)):
    acc = get_or_404(db, Account, account_id)
    if db.scalar(select(func.count()).select_from(Opportunity).where(Opportunity.account_id == account_id)):
        raise HTTPException(409, "This account has opportunities; delete or move them first")
    audit(db, user, "account", acc.id, "delete", {"name": acc.name})
    db.delete(acc)
    db.commit()
