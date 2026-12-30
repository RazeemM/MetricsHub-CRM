"""Custom reports: build, preview, download (PDF, Excel), email now or on a schedule (see app/reports.py)."""
import datetime as dt
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import reports as rp
from ..crud import audit, get_or_404
from ..db import get_db
from ..models import Report, ReportRun, User
from ..security import get_current_user, require_writer

router = APIRouter(prefix="/api/reports", tags=["reports"])


class SectionIn(BaseModel):
    key: str
    options: dict = {}


class DefinitionIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    period: str = "last_7_days"
    brand_id: int | None = None
    owner_ids: list[int] = []
    sections: list[SectionIn] = Field(min_length=1, max_length=30)
    timezone: str = "UTC"


class ReportIn(DefinitionIn):
    shared: bool = False
    frequency: Literal["none", "daily", "weekdays", "weekly", "monthly"] = "none"
    weekday: int | None = Field(default=None, ge=0, le=6)
    month_day: int | None = Field(default=None, ge=1, le=31)
    hour: int = Field(default=8, ge=0, le=23)
    recipient_ids: list[int] = []
    attach_pdf: bool = True
    attach_xlsx: bool = True
    enabled: bool = True


FIELDS = list(ReportIn.model_fields)


def _definition(d: DefinitionIn) -> rp.Definition:
    out = rp.Definition(name=d.name, description=d.description, period=d.period, brand_id=d.brand_id,
                        owner_ids=d.owner_ids, sections=[s.model_dump() for s in d.sections], timezone=d.timezone)
    try:
        rp.validate(out)
    except rp.ReportError as e:
        raise HTTPException(422, str(e)) from None
    return out


def _out(db: Session, r: Report) -> dict:
    d = {f: getattr(r, f) for f in FIELDS}
    d.update(id=r.id, owner_id=r.owner_id, owner=r.owner.full_name if r.owner else None, next_run_at=r.next_run_at,
             last_sent_at=r.last_sent_at, last_error=r.last_error, created_at=r.created_at, updated_at=r.updated_at,
             recipients=[{"id": u.id, "full_name": u.full_name, "email": u.email} for u in rp.recipients(db, r)])
    return d


def _visible(r: Report, user: User) -> bool:
    return r.shared or r.owner_id == user.id or user.role == "admin"


def _editable(r: Report, user: User) -> bool:
    return r.owner_id == user.id or user.role == "admin"


def _get(db: Session, report_id: int, user: User, edit: bool = False) -> Report:
    r = get_or_404(db, Report, report_id)
    if not _visible(r, user):
        raise HTTPException(404, "Report not found")
    if edit and not _editable(r, user):
        raise HTTPException(403, "Only its owner or an administrator can change this report")
    return r


def _apply(db: Session, r: Report, data: ReportIn) -> None:
    _definition(data)
    users = {u.id for u in db.scalars(select(User).where(User.id.in_(data.recipient_ids), User.is_active.is_(True)))}
    unknown = [i for i in data.recipient_ids if i not in users]
    if unknown:
        raise HTTPException(422, "Reports are sent to CRM users only: pick active users as recipients")
    if data.frequency != "none" and not data.recipient_ids:
        raise HTTPException(422, "A scheduled report needs at least one recipient")
    for f in FIELDS:
        setattr(r, f, [s.model_dump() for s in data.sections] if f == "sections" else getattr(data, f))
    if r.frequency == "weekly" and r.weekday is None:
        r.weekday = 0
    if r.frequency == "monthly" and r.month_day is None:
        r.month_day = 1
    r.next_run_at = rp.next_run(r)


@router.get("/catalog")
def catalog(_: User = Depends(get_current_user)):
    return {"categories": rp.CATEGORIES, "sections": rp.SECTIONS, "periods": rp.PERIODS,
            "frequencies": rp.FREQUENCIES}


@router.get("")
def list_reports(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = select(Report).order_by(Report.name)
    if user.role != "admin":
        q = q.where(or_(Report.owner_id == user.id, Report.shared.is_(True)))
    return [_out(db, r) for r in db.scalars(q)]


@router.post("", status_code=201)
def create_report(data: ReportIn, db: Session = Depends(get_db), user: User = Depends(require_writer)):
    r = Report(owner_id=user.id)
    _apply(db, r, data)
    db.add(r)
    db.flush()
    audit(db, user, "report", r.id, "create", {"name": r.name, "frequency": r.frequency})
    db.commit()
    return _out(db, r)


@router.post("/preview")
def preview(data: DefinitionIn, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """The report as HTML, before or without saving it."""
    built = rp.build(db, _definition(data))
    return {"html": rp.to_html(built, page=False), "css": rp.CSS, "period": built.period_label,
            "rows": {t.key: len(t.rows) + t.truncated for t in built.tables}}


@router.post("/download")
def download_unsaved(data: DefinitionIn, format: Literal["pdf", "xlsx"] = "pdf", db: Session = Depends(get_db),
                     _: User = Depends(get_current_user)):
    return _file(rp.build(db, _definition(data)), format)


def _file(built: rp.Built, format: str) -> Response:
    stem = f"{built.name} {built.generated_at:%Y-%m-%d}".replace("/", "-").replace('"', "")
    if format == "pdf":
        return Response(rp.to_pdf(built), media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{stem}.pdf"'})
    return Response(rp.to_xlsx(built), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{stem}.xlsx"'})


@router.get("/{report_id}")
def get_report(report_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    r = _get(db, report_id, user)
    return _out(db, r) | {"editable": _editable(r, user)}


@router.put("/{report_id}")
def update_report(report_id: int, data: ReportIn, db: Session = Depends(get_db), user: User = Depends(require_writer)):
    r = _get(db, report_id, user, edit=True)
    _apply(db, r, data)
    audit(db, user, "report", r.id, "update", {"name": r.name, "frequency": r.frequency})
    db.commit()
    db.refresh(r)
    return _out(db, r)


@router.delete("/{report_id}", status_code=204)
def delete_report(report_id: int, db: Session = Depends(get_db), user: User = Depends(require_writer)):
    r = _get(db, report_id, user, edit=True)
    audit(db, user, "report", r.id, "delete", {"name": r.name})
    db.delete(r)
    db.commit()


@router.get("/{report_id}/download")
def download(report_id: int, format: Literal["pdf", "xlsx"] = "pdf", db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    r = _get(db, report_id, user)
    return _file(rp.build(db, rp.Definition.of(r)), format)


class SendIn(BaseModel):
    test: bool = False  # True: only to me


@router.post("/{report_id}/send")
def send_now(report_id: int, data: SendIn, db: Session = Depends(get_db), user: User = Depends(require_writer)):
    """Email the report now: to its recipients, or (test) only to me."""
    r = _get(db, report_id, user, edit=not data.test)
    run = rp.send(db, r, "test" if data.test else "manual", by=user, only=[user] if data.test else None)
    db.commit()
    if run.status != "sent":
        raise HTTPException(422, f"Not sent: {run.error}")
    return {"sent_to": run.recipients}


@router.get("/{report_id}/runs")
def runs(report_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _get(db, report_id, user)
    users = {u.id: u.full_name for u in db.scalars(select(User))}
    return [{"id": x.id, "at": x.created_at, "trigger": x.trigger, "status": x.status, "recipients": x.recipients,
             "error": x.error, "by": users.get(x.by_id)} for x in db.scalars(
        select(ReportRun).where(ReportRun.report_id == report_id).order_by(ReportRun.created_at.desc()).limit(30))]
