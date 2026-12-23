"""BMC install base: import the report, show subscriptions, compare with the CRM's licences (see app/install_base.py)."""
import dataclasses
import datetime as dt
import json
import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import install_base as ib
from ..crud import audit, get_or_404
from ..db import get_db
from ..models import Account, BmcSku, InstallBaseImport, User
from ..security import get_current_user, require_admin

router = APIRouter(prefix="/api", tags=["install base"])
log = logging.getLogger("crm.install_base")
MAX_BYTES = 20 * 1024 * 1024


@router.post("/install-base/import")
def import_install_base(file: UploadFile = File(...), commit: bool = Form(False), overrides: str = Form("{}"),
                        report_date: dt.date | None = Form(None), db: Session = Depends(get_db),
                        user: User = Depends(require_admin)):
    """Read BMC's install base report. Dry run unless commit=true: it lists each BMC customer and the account it
    goes to (known customer number, same name, or a new account). overrides: JSON {csn: account id, or null to
    create a new account}."""
    raw = file.file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "File too large (max 20 MB)")
    try:
        chosen = {str(k): (int(v) if v else None) for k, v in json.loads(overrides or "{}").items()}
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(422, "overrides must be a JSON object of customer number to account id") from None
    for acc_id in {v for v in chosen.values() if v}:
        get_or_404(db, Account, acc_id)
    try:
        report = ib.parse(raw, file.filename or "", report_date)
    except ib.ReportError as e:
        raise HTTPException(422, str(e)) from None
    except Exception:  # noqa: BLE001 - a malformed file must never become a 500
        log.exception("Could not read install base %s", file.filename)
        raise HTTPException(422, "Could not read this file. Is it BMC's install base report (.xlsx)?") from None
    res = ib.import_report(db, report, file.filename or "install base", overrides=chosen, dry_run=not commit,
                           user_id=user.id)
    if commit:
        audit(db, user, "install_base", 0, "import", {"file": file.filename, "report_date": str(report.report_date),
                                                       "created": res.created, "updated": res.updated,
                                                       "dropped": res.dropped,
                                                       "accounts_created": res.accounts_created})
        db.commit()
        res.renewal_opportunities = ib.open_renewal_opportunities(db).created
    return dataclasses.asdict(res)


@router.get("/install-base/summary")
def summary(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return ib.summary(db)


@router.get("/install-base/compare")
def compare(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return ib.compare(db)


@router.get("/install-base/migration")
def migration(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return ib.migration_targets(db)


@router.get("/install-base/skus")
def skus(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    rows = db.scalars(select(BmcSku).order_by(BmcSku.product_name, BmcSku.marketing_name)).all()
    return [{c: getattr(s, c) for c in ("smart_number", "product_smart_number", "product_name", "marketing_name",
                                        "product_line", "product_family", "segment", "sub_segment", "status",
                                        "schedule_status", "obsolete_on", "code")} for s in rows]


@router.get("/install-base/imports")
def imports(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    rows = db.scalars(select(InstallBaseImport).order_by(InstallBaseImport.created_at.desc()).limit(20)).all()
    return [{c: getattr(r, c) for c in ("id", "filename", "report_date", "rows", "customers", "subscriptions",
                                        "created", "updated", "dropped", "accounts_created", "skus", "created_at")}
            for r in rows]


class RenewalsIn(BaseModel):
    dry_run: bool = True


@router.post("/install-base/renewal-opportunities")
def renewal_opportunities(data: RenewalsIn, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    """Open renewal opportunities now for BMC subscriptions ending soon (it also runs daily on its own)."""
    res = ib.open_renewal_opportunities(db, dry_run=data.dry_run)
    if not data.dry_run and (res.created or res.added or res.noted):
        audit(db, user, "opportunity", 0, "install_base_renewals", {"created": res.created, "added": res.added})
        db.commit()
    return dataclasses.asdict(res)


@router.get("/accounts/{account_id}/install-base")
def account_install_base(account_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    get_or_404(db, Account, account_id)
    return ib.account_view(db, account_id)
