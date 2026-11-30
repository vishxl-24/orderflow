"""Recovery Orchestrator API endpoints."""
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Incident, Order, OrderEvent, RecoveryAction, RecoveryPolicy,
    Approval, AuditRecord, ServiceHealth,
)
from app.diagnosis.engine import DiagnosisEngine, DiagnosisResult
from app.recovery.orchestrator import RecoveryExecutionError, RecoveryOrchestrator
from app.utils.helpers import new_id, now
from app.api.serializers import (
    serialize_incident, serialize_recovery_action, serialize_policy,
    serialize_approval, serialize_event,
)

router = APIRouter(prefix="/recovery", tags=["Recovery"])
orchestrator = RecoveryOrchestrator()
diagnosis_engine = DiagnosisEngine()


class EscalateBody(BaseModel):
    reason: Optional[str] = None


@router.post("/evaluate/{incident_id}")
def evaluate_recovery(incident_id: str, db: Session = Depends(get_db)):
    inc = db.query(Incident).filter(Incident.id == incident_id).first()
    if not inc:
        raise HTTPException(status_code=404, detail="Incident not found")
    if inc.status in ("resolved", "escalated"):
        raise HTTPException(
            status_code=409,
            detail=f"Incident in '{inc.status}' state cannot be evaluated for recovery.",
        )

    policy = (
        db.query(RecoveryPolicy)
        .filter(RecoveryPolicy.failure_type == inc.failure_type, RecoveryPolicy.enabled == True)
        .first()
    )

    events = db.query(OrderEvent).filter(OrderEvent.order_id == inc.order_id).all()
    health_rows = db.query(ServiceHealth).all()
    health_map = {
        h.service_name.lower(): {
            "status": h.status,
            "error_rate": h.error_rate,
            "response_time_ms": h.response_time_ms,
        }
        for h in health_rows
    }

    diag = diagnosis_engine.diagnose(
        {
            "failure_type": inc.failure_type,
            "service": inc.service.lower(),
            "http_status_code": inc.http_status_code,
            "error_message": inc.error_message,
            "evidence": inc.evidence,
        },
        [serialize_event(e) for e in events],
        health_map,
    )

    decision = orchestrator.evaluate(inc, diag, policy, db)
    ra = db.query(RecoveryAction).filter(RecoveryAction.id == decision.recovery_action_id).first()

    approval_obj = None
    if decision.decision == "requires_approval":
        existing_ap = (
            db.query(Approval)
            .filter(Approval.recovery_action_id == ra.id)
            .order_by(Approval.created_at.desc())
            .first()
        )
        if not existing_ap:
            existing_ap = Approval(
                id=new_id(),
                incident_id=inc.id,
                recovery_action_id=ra.id,
                order_id=inc.order_id,
                proposed_action=f"{diag.recommended_action.replace('_', ' ').title()}",
                reason=decision.reason,
                risk_level=decision.risk_level,
                evidence_=inc.evidence_,
                status="pending",
                created_at=now(),
            )
            db.add(existing_ap)
            db.commit()
            db.refresh(existing_ap)
        approval_obj = serialize_approval(existing_ap)

    conditions_checked = [
        f"Risk level evaluated: {decision.risk_level.upper()}",
        f"Diagnosis confidence: {diag.confidence:.0%} (threshold: {(policy.confidence_threshold if policy else 0.80):.0%})",
        f"Policy matched: {policy.name if policy else decision.policy_name}",
        f"Auto-recover allowed: {'Yes' if (policy and policy.auto_recover) else 'No'}",
    ]
    conditions_met = decision.decision in ("auto_recover", "conditional")

    return {
        "incident_id": inc.id,
        "risk_level": decision.risk_level,
        "decision": decision.decision,
        "reason": decision.reason,
        "policy": serialize_policy(policy) if policy else {
            "id": "default",
            "name": decision.policy_name,
            "failure_type": inc.failure_type,
            "risk_level": decision.risk_level,
            "auto_recover": decision.decision in ("auto_recover", "conditional"),
            "max_retries": 3,
            "retry_delay_seconds": 5,
            "backoff_multiplier": 2.0,
            "confidence_threshold": 0.8,
            "require_approval": decision.decision == "requires_approval",
            "sla_threshold_minutes": 30,
            "enabled": True,
            "description": "Default fallback policy",
            "created_at": now().isoformat(),
            "updated_at": now().isoformat(),
        },
        "conditions_met": conditions_met,
        "conditions_checked": conditions_checked,
        "recovery_action": serialize_recovery_action(ra) if ra else None,
        "approval": approval_obj,
    }


@router.post("/execute/{incident_id}")
def execute_recovery(incident_id: str, db: Session = Depends(get_db)):
    inc = db.query(Incident).filter(Incident.id == incident_id).first()
    if not inc:
        raise HTTPException(status_code=404, detail="Incident not found")

    ra = (
        db.query(RecoveryAction)
        .filter(RecoveryAction.incident_id == inc.id)
        .order_by(RecoveryAction.created_at.desc())
        .first()
    )
    if not ra:
        raise HTTPException(
            status_code=409,
            detail="Evaluate the recovery policy before executing any action.",
        )

    try:
        orchestrator.execute(ra, db)
    except RecoveryExecutionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    db.refresh(ra)
    return serialize_recovery_action(ra)


@router.post("/retry/{incident_id}")
def retry_recovery(incident_id: str, db: Session = Depends(get_db)):
    return execute_recovery(incident_id, db)


@router.post("/verify/{incident_id}")
def verify_recovery(incident_id: str, db: Session = Depends(get_db)):
    inc = db.query(Incident).filter(Incident.id == incident_id).first()
    if not inc:
        raise HTTPException(status_code=404, detail="Incident not found")
    order = db.query(Order).filter(Order.id == inc.order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    res = orchestrator.verify_outcome(inc, order, db)
    return {
        "success": res.verified,
        "message": res.message,
        "order_status": res.order_status,
        "incident_status": res.incident_status,
    }


@router.post("/escalate/{incident_id}")
def escalate_incident(
    incident_id: str,
    body: Optional[EscalateBody] = None,
    db: Session = Depends(get_db),
):
    inc = db.query(Incident).filter(Incident.id == incident_id).first()
    if not inc:
        raise HTTPException(status_code=404, detail="Incident not found")
    inc.status = "escalated"
    inc.updated_at = now()

    reason = body.reason if body and body.reason else "Escalated to operations team for manual intervention."
    audit = AuditRecord(
        id=new_id(),
        incident_id=inc.id,
        order_id=inc.order_id,
        action="incident_escalated",
        actor="human",
        description=reason,
        created_at=now(),
    )
    db.add(audit)
    db.commit()
    db.refresh(inc)
    return serialize_incident(inc, include_order=True)


@router.get("/{incident_id}/actions")
def get_recovery_actions(incident_id: str, db: Session = Depends(get_db)):
    actions = (
        db.query(RecoveryAction)
        .filter(RecoveryAction.incident_id == incident_id)
        .order_by(RecoveryAction.created_at.desc())
        .all()
    )
    return [serialize_recovery_action(a) for a in actions]
