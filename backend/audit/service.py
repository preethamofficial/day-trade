"""Audit log and AI activity feed helpers. All details are redacted before storage."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from trader_core.workspace import redact_secrets

from backend.database.db import iso_utc
from backend.database.models import ActivityEvent, AuditLog


def audit(db: Session, user_id: Optional[int], action: str, entity_type: Optional[str] = None,
          entity_id: Optional[str] = None, details: Optional[Dict[str, Any]] = None,
          ip: Optional[str] = None) -> AuditLog:
    row = AuditLog(
        user_id=user_id,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        details_json=redact_secrets(details or {}),
        ip_address=ip,
    )
    db.add(row)
    return row


def activity(db: Session, user_id: int, kind: str, message: str, severity: str = "info",
             data: Optional[Dict[str, Any]] = None) -> ActivityEvent:
    row = ActivityEvent(
        user_id=user_id,
        kind=kind,
        severity=severity,
        message=str(message)[:500],
        data_json=redact_secrets(data or {}),
    )
    db.add(row)
    return row


def serialize_activity(row: ActivityEvent) -> Dict[str, Any]:
    return {
        "id": row.id,
        "timestamp": iso_utc(row.created_at),
        "kind": row.kind,
        "severity": row.severity,
        "message": row.message,
        "data": row.data_json or {},
    }


def serialize_audit(row: AuditLog) -> Dict[str, Any]:
    return {
        "id": row.id,
        "timestamp": iso_utc(row.created_at),
        "user_id": row.user_id,
        "action": row.action,
        "entity_type": row.entity_type,
        "entity_id": row.entity_id,
        "details": row.details_json or {},
        "ip_address": row.ip_address,
    }


def recent_activity(db: Session, user_id: int, limit: int = 60) -> List[Dict[str, Any]]:
    rows = db.scalars(select(ActivityEvent).where(ActivityEvent.user_id == user_id)
                      .order_by(ActivityEvent.id.desc()).limit(min(limit, 200))).all()
    return [serialize_activity(r) for r in reversed(rows)]


def recent_audit(db: Session, user_id: int, limit: int = 100) -> List[Dict[str, Any]]:
    rows = db.scalars(select(AuditLog).where(AuditLog.user_id == user_id)
                      .order_by(AuditLog.id.desc()).limit(min(limit, 300))).all()
    return [serialize_audit(r) for r in rows]
