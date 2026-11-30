"""Audit and learning history API endpoints."""
from datetime import datetime, timedelta
from typing import Optional
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import AuditRecord, Feedback, Incident, RecoveryAction
from app.schemas import FeedbackCreate
from app.utils.helpers import new_id, now
from app.api.serializers import serialize_audit, serialize_feedback

router = APIRouter(prefix="/audit", tags=["Audit"])


@router.get("")
@router.get("/")
def list_audit_records(
    incident_id: Optional[str] = None,
    order_id: Optional[str] = None,
    actor: Optional[str] = None,
    db: Session = Depends(get_db),
):
    q = db.query(AuditRecord)
    if incident_id:
        q = q.filter(AuditRecord.incident_id == incident_id)
    if order_id:
        q = q.filter(AuditRecord.order_id == order_id)
    if actor and actor != "all":
        q = q.filter(AuditRecord.actor == actor)
    records = q.order_by(AuditRecord.created_at.desc()).limit(200).all()
    return [serialize_audit(r) for r in records]


@router.post("/feedback")
def submit_feedback(payload: FeedbackCreate, db: Session = Depends(get_db)):
    fb = Feedback(
        id=new_id(),
        incident_id=payload.incident_id,
        diagnosis_correct=payload.diagnosis_correct,
        recovery_successful=payload.recovery_successful,
        notes=payload.notes or "",
        created_at=now(),
    )
    db.add(fb)
    db.add(AuditRecord(
        id=new_id(),
        incident_id=payload.incident_id,
        action="operator_feedback_recorded",
        actor="human",
        description=f"Feedback recorded (diagnosis_correct={payload.diagnosis_correct}, recovery_successful={payload.recovery_successful}).",
        created_at=now(),
    ))
    db.commit()
    db.refresh(fb)
    return serialize_feedback(fb)


@router.get("/feedback")
def list_feedback(db: Session = Depends(get_db)):
    items = db.query(Feedback).order_by(Feedback.created_at.desc()).all()
    return [serialize_feedback(f) for f in items]


@router.get("/resolution-trends")
def get_resolution_trends(db: Session = Depends(get_db)):
    incidents = db.query(Incident).all()
    actions = db.query(RecoveryAction).all()
    today = datetime.utcnow().date()
    trends = []
    for i in range(6, -1, -1):
        d = today - timedelta(days=i)
        day_str = d.strftime("%b %d")
        resolved = sum(1 for inc in incidents if inc.resolved_at and inc.resolved_at.date() == d)
        escalated = sum(1 for inc in incidents if inc.status == "escalated" and inc.updated_at and inc.updated_at.date() == d)
        auto = sum(1 for a in actions if a.automatic and a.status == "succeeded" and a.created_at and a.created_at.date() == d)
        trends.append({
            "date": day_str,
            "resolved": resolved,
            "escalated": escalated,
            "auto": auto,
        })
    return trends
