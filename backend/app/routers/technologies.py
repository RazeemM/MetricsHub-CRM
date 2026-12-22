"""Observability platforms per account (see app/technologies.py)."""
from __future__ import annotations

import datetime as dt
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .. import technologies as tech
from ..crud import audit, get_or_404
from ..db import get_db
from ..models import Account, AccountTechnology, User
from ..security import get_current_user, require_admin, require_writer

router = APIRouter(prefix="/api", tags=["observability platforms"])


class TechOut(BaseModel):
    key: str
    name: str
    category: str


class AccountTechOut(BaseModel):
    checked_at: dt.datetime | None
    pending: bool
    url: str | None
    note: str | None
    items: list[dict]


class ManualIn(BaseModel):
    status: Literal["confirmed", "rejected"] | None = Field(
        description="confirmed: the account uses it; rejected: it does not; null: back to what the evidence says")
    note: str | None = None


class CheckAllIn(BaseModel):
    only_unchecked: bool = False


def _out(db: Session, acc: Account) -> AccountTechOut:
    return AccountTechOut(checked_at=acc.tech_checked_at, pending=acc.tech_check_pending, url=acc.tech_check_url,
                          note=acc.tech_check_note, items=tech.account_technologies(db, acc))


@router.get("/technologies", response_model=list[TechOut])
def catalog(_: User = Depends(get_current_user)):
    return [TechOut(key=t.key, name=t.name, category=t.category) for t in tech.CATALOG]


@router.get("/technologies/summary")
def summary(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """How many accounts use each platform, and where the website check stands."""
    checkable = Account.account_type.not_in(tech.PARTNER_TYPES)
    count = lambda *w: db.scalar(select(func.count()).select_from(Account).where(checkable, *w))  # noqa: E731
    rows = []
    for t in tech.CATALOG:
        uses = tech.uses_filter([t.key])
        total = count(uses)
        if total:
            rows.append({"key": t.key, "name": t.name, "category": t.category, "accounts": total,
                         "customers": count(uses, Account.account_type == "customer"),
                         "on_website": db.scalar(select(func.count(func.distinct(AccountTechnology.account_id)))
                                                 .where(AccountTechnology.technology == t.key,
                                                        AccountTechnology.source == "website"))})
    rows.sort(key=lambda r: -r["accounts"])
    return {
        "accounts": count(),
        "pending": count(Account.tech_check_pending.is_(True)),
        "checked": count(Account.tech_checked_at.is_not(None)),
        "no_website": count(Account.tech_check_note.like("No website%")),
        "unreachable": count(Account.tech_check_note.like("website not reachable%")),
        "last_checked_at": db.scalar(select(func.max(Account.tech_checked_at))),
        "with_any": count(tech.uses_filter([t.key for t in tech.CATALOG])),
        "by_technology": rows,
    }


@router.post("/technologies/check-all")
def check_all(data: CheckAllIn, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    """Queue the website check for every account (or those never checked). The API works through it in the
    background, a few accounts at a time."""
    stmt = update(Account).where(Account.account_type.not_in(tech.PARTNER_TYPES)).values(tech_check_pending=True)
    if data.only_unchecked:
        stmt = stmt.where(Account.tech_checked_at.is_(None))
    n = db.execute(stmt.execution_options(synchronize_session=False)).rowcount
    audit(db, user, "technologies", 0, "check_all", {"accounts": n, "only_unchecked": data.only_unchecked})
    db.commit()
    return {"queued": n}


@router.get("/accounts/{account_id}/technologies", response_model=AccountTechOut)
def account_technologies(account_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return _out(db, get_or_404(db, Account, account_id))


@router.post("/accounts/{account_id}/technologies/check", response_model=AccountTechOut)
def check_now(account_id: int, db: Session = Depends(get_db), user: User = Depends(require_writer)):
    """Check the account's website now (takes a few seconds)."""
    acc = get_or_404(db, Account, account_id)
    if acc.account_type in tech.PARTNER_TYPES:
        raise HTTPException(422, "Platform partners are not checked: their website shows their own tools")
    tech.check_account(db, acc)
    audit(db, user, "account", acc.id, "technology_check", {"result": acc.tech_check_note})
    db.commit()
    db.refresh(acc)
    return _out(db, acc)


@router.put("/accounts/{account_id}/technologies/{key}", response_model=AccountTechOut)
def set_manual(account_id: int, key: str, data: ManualIn, db: Session = Depends(get_db),
               user: User = Depends(require_writer)):
    """Confirm a platform, mark it as not used, or (status null) go back to what the evidence says."""
    acc = get_or_404(db, Account, account_id)
    if key not in tech.BY_KEY:
        raise HTTPException(422, f"Unknown platform {key}")
    row = db.scalar(select(AccountTechnology).where(AccountTechnology.account_id == acc.id,
                                                    AccountTechnology.technology == key,
                                                    AccountTechnology.source == "manual"))
    if data.status is None:
        if row:
            db.delete(row)
    else:
        if row is None:
            row = AccountTechnology(account_id=acc.id, technology=key, source="manual")
            db.add(row)
        row.status, row.detail, row.user_id = data.status, (data.note or "").strip() or None, user.id
        row.created_at = dt.datetime.now(dt.UTC)
    audit(db, user, "account", acc.id, "technology", {"technology": key, "status": data.status, "note": data.note})
    db.commit()
    db.refresh(acc)
    return _out(db, acc)
