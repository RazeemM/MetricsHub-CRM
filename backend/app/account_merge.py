"""Merging duplicate accounts, and finding likely duplicates (same company spelled differently).

A merge moves everything that points to the dropped account to the kept one (contacts, opportunities, licences,
install base, activities, current activities, platforms, child accounts...), found from the database's foreign keys
so that new tables are covered too. The user picks which value of each field survives; the dropped account's name is
remembered in extra.aka so that later imports (MarketZone reports, install base, Excel) find the kept account.
"""
from __future__ import annotations

import collections
import datetime as dt
import difflib
import re

from sqlalchemy import Table, delete, func, select, update
from sqlalchemy.orm import Session

from .db import Base
from .entitlements import norm_name
from .models import Account, AccountTechnology, Activity, Contact, Entitlement, Opportunity, User

FIELDS = ("name", "account_type", "domain", "website", "industry", "country", "region", "city", "address", "phone",
          "vat_number", "owner_id", "parent_id", "notes")


class MergeError(ValueError):
    pass


def references() -> list[tuple[Table, str]]:
    """Every (table, column) with a foreign key to accounts.id."""
    out = []
    for t in Base.metadata.sorted_tables:
        for c in t.columns:
            if any(fk.column.table.name == "accounts" and fk.column.name == "id" for fk in c.foreign_keys):
                out.append((t, c.name))
    return out


LABELS = {  # what the preview calls each reference
    ("contacts", "account_id"): "contacts", ("opportunities", "account_id"): "opportunities",
    ("opportunities", "referring_platform_id"): "deals it referred", ("opportunities", "reseller_id"): "deals it resold",
    ("entitlements", "account_id"): "licence lines", ("entitlements", "reseller_id"): "licence lines it resold",
    ("install_base_lines", "account_id"): "install base lines", ("bmc_customers", "account_id"): "BMC customer numbers",
    ("activities", "account_id"): "activities", ("inquiries", "account_id"): "current activities",
    ("inquiries", "referring_platform_id"): "current activities it referred",
    ("account_technologies", "account_id"): "observability platform entries", ("accounts", "parent_id"): "child accounts",
}


def counts(db: Session, account_id: int) -> dict[str, int]:
    out = {}
    for t, col in references():
        n = db.scalar(select(func.count()).select_from(t).where(t.c[col] == account_id))
        if n:
            out[LABELS.get((t.name, col), f"{t.name}.{col}")] = n
    return out


def _empty(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def merge(db: Session, keep: Account, drop: Account, choose: dict[str, str] | None, user: User | None) -> dict:
    """Merge `drop` into `keep` and delete `drop`. choose: field -> "keep" or "drop"; a field not chosen keeps the
    kept account's value, or takes the other's when the kept one is empty (notes are joined)."""
    if keep.id == drop.id:
        raise MergeError("Pick two different accounts")
    choose = choose or {}
    bad = [f for f in choose if f not in FIELDS or choose[f] not in ("keep", "drop")]
    if bad:
        raise MergeError(f"Unknown choice for: {', '.join(bad)}")
    moved = counts(db, drop.id)
    before = {f: getattr(keep, f) for f in FIELDS}
    for f in FIELDS:
        if f == "notes" and f not in choose:
            keep.notes = "\n\n".join(n for n in (keep.notes, drop.notes) if not _empty(n)) or None
        elif choose.get(f) == "drop" or (f not in choose and _empty(getattr(keep, f)) and not _empty(getattr(drop, f))):
            setattr(keep, f, getattr(drop, f))
    if keep.parent_id in (keep.id, drop.id):
        keep.parent_id = drop.parent_id if drop.parent_id not in (keep.id, drop.id) else None
    # remember the other spelling, for the next imports
    names = [n for n in (drop.name, before["name"]) if n and n != keep.name]
    extra = {**(drop.extra or {}), **(keep.extra or {})}
    aka = list(dict.fromkeys([*(keep.extra or {}).get("aka", []), *(drop.extra or {}).get("aka", []), *names]))
    aka = [n for n in aka if n.strip().lower() != keep.name.strip().lower()]
    extra["aka"], extra["aka_lower"] = aka, sorted({n.strip().lower() for n in aka})
    extra["merged"] = [*(keep.extra or {}).get("merged", []),
                       {"id": drop.id, "name": drop.name, "at": dt.date.today().isoformat(),
                        "by": user.full_name if user else None}]
    keep.extra = extra
    if not keep.external_id and drop.external_id:  # unique together: free it on the dropped account first
        ref = (drop.external_source, drop.external_id)
        drop.external_source = drop.external_id = None
        db.flush()
        keep.external_source, keep.external_id = ref
    elif drop.external_id:
        keep.extra = {**keep.extra, "merged_external": [*keep.extra.get("merged_external", []),
                                                         f"{drop.external_source}:{drop.external_id}"]}
    db.flush()
    # observability platform rows are unique per account, platform and source: keep's win
    mine = set(db.execute(select(AccountTechnology.technology, AccountTechnology.source)
                          .where(AccountTechnology.account_id == keep.id)).all())
    for r in db.scalars(select(AccountTechnology).where(AccountTechnology.account_id == drop.id)).all():
        if (r.technology, r.source) in mine:
            db.delete(r)
    db.flush()
    for t, col in references():
        stmt = update(t).where(t.c[col] == drop.id).values({col: keep.id})
        if t.name == "accounts":
            stmt = stmt.where(t.c.id != keep.id)
        db.execute(stmt)
    db.expire_all()
    db.add(Activity(type="note", subject=f"Merged with {drop.name}", account_id=keep.id,
                    created_by_id=user.id if user else None, completed_at=dt.datetime.now(dt.UTC),
                    body=f"Account #{drop.id} \"{drop.name}\" was merged into this one"
                         + (f" by {user.full_name}" if user else "") + ". Moved: "
                         + (", ".join(f"{n} {k}" for k, n in moved.items()) or "nothing") + "."))
    db.execute(delete(Account).where(Account.id == drop.id))
    db.flush()
    return moved


# ---------------------------------------------------------------- likely duplicates
def compact(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", norm_name(name))


def _similar(a: str, b: str) -> float:
    ca, cb = compact(a), compact(b)
    if not ca or not cb:
        return 0.0
    if ca == cb:
        return 1.0
    short, long_ = sorted((ca, cb), key=len)
    if len(short) >= 6 and long_.startswith(short):
        return 0.92  # "Bank of India" / "Bank of India Ltd Mumbai"
    return difflib.SequenceMatcher(None, ca, cb).ratio()


def _pairs_ignored(acc: Account) -> set[int]:
    return set((acc.extra or {}).get("not_duplicates", []))


def duplicate_groups(db: Session, threshold: float = 0.88, account_id: int | None = None) -> list[dict]:
    """Groups of accounts that look like the same company: same name once accents, punctuation, spaces and legal
    forms are ignored, very similar names, or the same web domain. Pairs marked "not duplicates" are left out."""
    from .services import FREE_EMAIL_DOMAINS

    accounts = db.scalars(select(Account)).all()
    by_id = {a.id: a for a in accounts}
    blocks: dict[str, list[Account]] = collections.defaultdict(list)
    for a in accounts:
        c = compact(a.name)
        if len(c) >= 3:
            blocks["n:" + c[:4]].append(a)
        words = norm_name(a.name).split()
        if words and len(words[0]) >= 4:
            blocks["w:" + words[0]].append(a)
        d = (a.domain or "").lower().removeprefix("www.")
        if d and d not in FREE_EMAIL_DOMAINS:
            blocks["d:" + d].append(a)
    parent = {a.id: a.id for a in accounts}
    why: dict[frozenset, str] = {}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for key, members in blocks.items():
        if len(members) < 2 or len(members) > 200:
            continue
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                if a.id == b.id or b.id in _pairs_ignored(a) or a.id in _pairs_ignored(b):
                    continue
                if account_id is not None and account_id not in (a.id, b.id):
                    continue
                if key.startswith("d:"):
                    reason = f"same domain {key[2:]}"
                else:
                    s = _similar(a.name, b.name)
                    if s < threshold:
                        continue
                    reason = "same name" if s == 1.0 else f"similar names ({round(s * 100)}%)"
                pair = frozenset((a.id, b.id))
                why.setdefault(pair, reason)
                parent[find(a.id)] = find(b.id)
    groups: dict[int, set[int]] = collections.defaultdict(set)
    for pair in why:
        for x in pair:
            groups[find(x)].add(x)
    if not groups:
        return []
    ids = {i for g in groups.values() for i in g}
    contacts = dict(db.execute(select(Contact.account_id, func.count()).where(Contact.account_id.in_(ids))
                               .group_by(Contact.account_id)).all())
    opps = dict(db.execute(select(Opportunity.account_id, func.count()).where(Opportunity.account_id.in_(ids))
                           .group_by(Opportunity.account_id)).all())
    lics = dict(db.execute(select(Entitlement.account_id, func.count()).where(Entitlement.account_id.in_(ids))
                           .group_by(Entitlement.account_id)).all())
    out = []
    for members in groups.values():
        accs = sorted((by_id[i] for i in members), key=lambda a: (-(contacts.get(a.id, 0) + opps.get(a.id, 0)
                                                                    + lics.get(a.id, 0)), a.id))
        reasons = sorted({r for p, r in why.items() if p <= members})
        out.append({"reasons": reasons, "accounts": [{
            "id": a.id, "name": a.name, "account_type": a.account_type, "domain": a.domain, "country": a.country,
            "created_at": a.created_at, "contacts": contacts.get(a.id, 0), "opportunities": opps.get(a.id, 0),
            "licence_lines": lics.get(a.id, 0)} for a in accs]})
    out.sort(key=lambda g: (-max(x["contacts"] + x["opportunities"] + x["licence_lines"] for x in g["accounts"]),
                            g["accounts"][0]["name"].lower()))
    return out


def not_duplicates(db: Session, a: Account, b: Account) -> None:
    for x, y in ((a, b), (b, a)):
        x.extra = {**(x.extra or {}), "not_duplicates": sorted({*_pairs_ignored(x), y.id})}
