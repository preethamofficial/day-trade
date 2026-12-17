"""Daily reports and audit trail routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.audit import service as audit_service
from backend.config.settings import Settings
from backend.database.db import iso_utc
from backend.database.models import ConfigAudit, User
from backend.errors import AppError, NotFoundError
from backend.reporting import service as reporting
from .deps import client_ip, get_current_user, get_db, get_settings, rate_limit
from .schemas import ReportGenerateRequest

router = APIRouter(tags=["reports"])


@router.get("/reports")
def list_reports(request: Request, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    return {"reports": reporting.list_reports(db, user.id)}


@router.post("/reports/generate")
def generate_report(payload: ReportGenerateRequest, request: Request, db: Session = Depends(get_db),
                    settings: Settings = Depends(get_settings),
                    user: User = Depends(get_current_user)):
    rate_limit(request, "report_generate", 30, 60)
    try:
        report = reporting.generate_daily_report(db, user, settings, payload.date)
    except ValueError as exc:
        raise AppError(str(exc), "INVALID_REPORT_DATE", 422)
    db.flush()
    return {"report": report}


@router.get("/reports/{date}")
def get_report(date: str, request: Request, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    report = reporting.get_report(db, user.id, date)
    if report is None:
        raise NotFoundError("No report exists for %s. Generate it first." % date, "REPORT_NOT_FOUND")
    return {"report": report}


@router.get("/audit")
def get_audit(request: Request, db: Session = Depends(get_db),
              user: User = Depends(get_current_user)):
    config_rows = db.scalars(select(ConfigAudit).where(ConfigAudit.user_id == user.id)
                             .order_by(ConfigAudit.id.desc()).limit(50)).all()
    return {
        "audit": audit_service.recent_audit(db, user.id, 150),
        "config_audit": [{
            "id": r.id, "version": r.version, "changed_at": iso_utc(r.changed_at),
            "changed_by": r.changed_by, "summary": r.summary or [],
        } for r in config_rows],
    }
