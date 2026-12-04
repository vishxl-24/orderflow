"""Approvals API endpoints."""
import json
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Approval, Incident, Order, RecoveryAction, AuditRecord
from app.recovery.orchestrator import (
    RecoveryExecutionError,
    RecoveryOrchestrator,
    ensure_investigation_task,
)
from app.utils.helpers import new_id, now
from app.api.serializers import serialize_approval

router = APIRouter(prefix="/approvals", tags=["Approvals"])
orchestrator = RecoveryOrchestrator()


class ApprovalActionBody(BaseModel):
    notes: Optional[str] = ""
    reviewer: Optional[str] = "ops_lead"


@router.get("")
@router.get("/")
def list_approvals(db: Session = Depends(get_db)):
    approvals = db.query(Approval).order_by(Approval.created_at.desc()).all()
    return [serialize_approval(a, include_relations=True) for a in approvals]


@router.get("/{approval_id}")
def get_approval(approval_id: str, db: Session = Depends(get_db)):
    ap = db.query(Approval).filter(Approval.id == approval_id).first()
    if not ap:
        raise HTTPException(status_code=404, detail="Approval not found")
    return serialize_approval(ap, include_relations=True)


@router.post("/{approval_id}/approve")
def approve_action(
    approval_id: str,
    body: Optional[ApprovalActionBody] = None,
    db: Session = Depends(get_db),
):
    ap = db.query(Approval).filter(Approval.id == approval_id).first()
    if not ap:
        raise HTTPException(status_code=404, detail="Approval not found")
    if ap.status != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Approval has already been reviewed (status: {ap.status}).",
        )

    reviewer = (body.reviewer if body and body.reviewer else "ops_lead")
    notes = (body.notes if body and body.notes else "Approved via Approval Center.")

    ap.status = "approved"
    ap.reviewer = reviewer
    ap.reviewer_notes = notes
    ap.reviewed_at = now()

    inc = db.query(Incident).filter(Incident.id == ap.incident_id).first()
    ra = db.query(RecoveryAction).filter(RecoveryAction.id == ap.recovery_action_id).first()
    order = db.query(Order).filter(Order.id == ap.order_id).first()

    if not inc or not ra or not order:
        raise HTTPException(status_code=409, detail="Approval is missing its incident, action, or order.")

    audit = AuditRecord(
        id=new_id(),
        incident_id=ap.incident_id,
        order_id=ap.order_id,
        action="human_approval_granted",
        actor="human",
        description=f"Approved by {reviewer}: {notes}",
        created_at=now(),
    )
    audit.metadata_ = json.dumps({"approval_id": ap.id, "reviewer": reviewer})
    db.add(audit)
    db.commit()

    # Trigger recovery execution and verification
    if ra:
        try:
            orchestrator.execute(ra, db)
        except RecoveryExecutionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    if inc and order:
        orchestrator.verify_outcome(inc, order, db)

    db.refresh(ap)
    return serialize_approval(ap, include_relations=True)


@router.post("/{approval_id}/reject")
def reject_action(
    approval_id: str,
    body: Optional[ApprovalActionBody] = None,
    db: Session = Depends(get_db),
):
    ap = db.query(Approval).filter(Approval.id == approval_id).first()
    if not ap:
        raise HTTPException(status_code=404, detail="Approval not found")
    if ap.status != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Approval has already been reviewed (status: {ap.status}).",
        )

    reviewer = (body.reviewer if body and body.reviewer else "ops_lead")
    notes = (body.notes if body and body.notes else "Rejected via Approval Center.")

    ap.status = "rejected"
    ap.reviewer = reviewer
    ap.reviewer_notes = notes
    ap.reviewed_at = now()

    ra = db.query(RecoveryAction).filter(RecoveryAction.id == ap.recovery_action_id).first()
    if ra:
        ra.status = "rejected"
        ra.error = f"Rejected by {reviewer}: {notes}"
        ra.completed_at = now()

    inc = db.query(Incident).filter(Incident.id == ap.incident_id).first()
    if inc:
        ensure_investigation_task(
            db,
            inc,
            f"Approval rejected by {reviewer}: {notes}",
            evidence={"approval_id": ap.id, "reviewer": reviewer, "reviewer_notes": notes},
            missing_information="Resolve the reviewer's concern or gather additional business evidence.",
            recommended_investigation="Review the proposed action and record evidence before re-evaluation.",
            assigned_to=reviewer,
        )

    audit = AuditRecord(
        id=new_id(),
        incident_id=ap.incident_id,
        order_id=ap.order_id,
        action="human_approval_rejected",
        actor="human",
        description=f"Rejected by {reviewer}: {notes}",
        created_at=now(),
    )
    db.add(audit)
    db.commit()
    db.refresh(ap)
    return serialize_approval(ap, include_relations=True)


@router.post("/{approval_id}/escalate")
def escalate_approval(approval_id: str, db: Session = Depends(get_db)):
    ap = db.query(Approval).filter(Approval.id == approval_id).first()
    if not ap:
        raise HTTPException(status_code=404, detail="Approval not found")
    if ap.status != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Approval has already been reviewed (status: {ap.status}).",
        )

    ap.status = "escalated"
    ap.reviewed_at = now()

    inc = db.query(Incident).filter(Incident.id == ap.incident_id).first()
    if inc:
        ensure_investigation_task(
            db,
            inc,
            "Approval requires further investigation before a safe decision can be made.",
            evidence={"approval_id": ap.id, "approval_evidence": ap.evidence},
            missing_information="Additional evidence is required to assess the proposed action.",
            recommended_investigation="Review linked order events, policy constraints, and service observations.",
        )

    audit = AuditRecord(
        id=new_id(),
        incident_id=ap.incident_id,
        order_id=ap.order_id,
        action="approval_investigation_requested",
        actor="human",
        description=f"Approval {ap.id} escalated to senior operations.",
        created_at=now(),
    )
    db.add(audit)
    db.commit()
    db.refresh(ap)
    return serialize_approval(ap, include_relations=True)


@router.post("/{approval_id}/assign")
def assign_approval(
    approval_id: str,
    body: Optional[ApprovalActionBody] = None,
    db: Session = Depends(get_db),
):
    ap = db.query(Approval).filter(Approval.id == approval_id).first()
    if not ap:
        raise HTTPException(status_code=404, detail="Approval not found")
    if ap.status != "pending":
        raise HTTPException(status_code=409, detail=f"Approval has already been reviewed (status: {ap.status}).")
    reviewer = body.reviewer.strip() if body and body.reviewer else ""
    if not reviewer:
        raise HTTPException(status_code=422, detail="A reviewer name is required.")
    ap.reviewer = reviewer
    db.add(AuditRecord(
        id=new_id(),
        incident_id=ap.incident_id,
        order_id=ap.order_id,
        action="approval_assigned",
        actor="human",
        description=f"Approval assigned to {reviewer}.",
        created_at=now(),
        metadata_=json.dumps({"approval_id": ap.id, "reviewer": reviewer}),
    ))
    db.commit()
    db.refresh(ap)
    return serialize_approval(ap, include_relations=True)
