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
from app.diagnosis.engine import DiagnosisEngine
from app.recovery.orchestrator import (
    RecoveryExecutionError,
    RecoveryOrchestrator,
    ensure_investigation_task,
)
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
    if inc.status == "resolved":
        raise HTTPException(
            status_code=409,
            detail="A verified resolved incident cannot be evaluated again.",
        )
    if inc.status in ("investigation_required", "investigating", "recovery_failed", "escalated"):
        raise HTTPException(
            status_code=409,
            detail="Complete or reopen the linked investigation before re-evaluating recovery.",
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
    policy = (
        db.query(RecoveryPolicy)
        .filter(RecoveryPolicy.name == diag.recovery_policy)
        .first()
    )
    if not policy:
        policy = (
            db.query(RecoveryPolicy)
            .filter(RecoveryPolicy.failure_type == inc.failure_type)
            .first()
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

    execution_result = None
    verification_result = None
    payment_observation = (
        db.query(OrderEvent)
        .filter(
            OrderEvent.order_id == inc.order_id,
            OrderEvent.event_type == "payment_ledger_observed",
        )
        .first()
        if ra and ra.action_type == "verify_payment_status"
        else None
    )
    payment_reconciliation_waiting = bool(
        ra
        and ra.action_type == "verify_payment_status"
        and not payment_observation
    )
    if (
        decision.decision in ("auto_recover", "conditional")
        and ra
        and not payment_reconciliation_waiting
    ):
        try:
            execution_result = orchestrator.execute(ra, db)
        except RecoveryExecutionError as exc:
            raise HTTPException(
                status_code=409,
                detail=f"Policy allowed this action, but execution failed: {exc}",
            ) from exc
        db.refresh(ra)

        has_business_observation = False
        if ra.action_type == "resume_order_processing":
            has_business_observation = True
        elif ra.action_type == "duplicate_order_check":
            has_business_observation = True
        elif ra.action_type == "verify_payment_status":
            has_business_observation = (
                db.query(OrderEvent)
                .filter(
                    OrderEvent.order_id == inc.order_id,
                    OrderEvent.event_type == "payment_ledger_observed",
                )
                .first()
                is not None
            )
        elif ra.action_type in ("retry_with_backoff", "bounded_retry_inventory"):
            has_business_observation = (
                db.query(OrderEvent)
                .filter(
                    OrderEvent.order_id == inc.order_id,
                    OrderEvent.event_type == "inventory_reservation_observed",
                    OrderEvent.created_at >= ra.executed_at,
                )
                .first()
                is not None
            )
        elif ra.action_type == "reroute_inventory":
            has_business_observation = (
                db.query(OrderEvent)
                .filter(
                    OrderEvent.order_id == inc.order_id,
                    OrderEvent.event_type == "inventory_reservation_observed",
                    OrderEvent.created_at >= ra.executed_at,
                )
                .first()
                is not None
            )
        elif ra.action_type == "retry_provisioning_activation":
            has_business_observation = (
                db.query(OrderEvent)
                .filter(
                    OrderEvent.order_id == inc.order_id,
                    OrderEvent.event_type == "provisioning_activation_observed",
                    OrderEvent.created_at >= ra.executed_at,
                )
                .first()
                is not None
            )
        elif ra.action_type == "request_customer_correction":
            has_business_observation = (
                db.query(OrderEvent)
                .filter(
                    OrderEvent.order_id == inc.order_id,
                    OrderEvent.event_type == "customer_correction_requested",
                    OrderEvent.created_at >= ra.executed_at,
                )
                .first()
                is not None
            )
        elif ra.action_type == "reconcile_warehouse_event":
            has_business_observation = (
                db.query(OrderEvent)
                .filter(
                    OrderEvent.order_id == inc.order_id,
                    OrderEvent.event_type.in_((
                        "warehouse_acknowledged",
                        "warehouse_event_received",
                        "warehouse_reconciled",
                        "warehouse_replay_observed",
                    )),
                    OrderEvent.status == "success",
                )
                .first()
                is not None
            )
        elif ra.action_type == "rate_limit_backoff":
            has_business_observation = (
                db.query(OrderEvent)
                .filter(
                    OrderEvent.order_id == inc.order_id,
                    OrderEvent.event_type == "rate_limit_retry_observed",
                    OrderEvent.created_at >= ra.executed_at,
                )
                .first()
                is not None
            )
        if has_business_observation:
            order = db.query(Order).filter(Order.id == inc.order_id).first()
            if order:
                verification_result = orchestrator.verify_outcome(inc, order, db)

    conditions_checked = [
        f"Diagnosis risk: {decision.diagnosis_risk_level.upper()}",
        f"Recovery action risk: {decision.risk_level.upper()}",
        (
            f"Diagnosis confidence: {diag.confidence:.0%} "
            f"(threshold: {(policy.confidence_threshold if policy else 0.80):.0%})"
            if diag.confidence is not None
            else "Diagnosis confidence: unavailable; additional evidence is required."
        ),
        f"Policy matched: {policy.name if policy else decision.policy_name}",
        f"Automation eligible: {'Yes' if decision.automation_eligible else 'No'}",
        f"Action safety: {decision.safety.get('rationale', '')}",
    ]
    if decision.eligibility_evidence.get("reason"):
        conditions_checked.append(f"Eligibility: {decision.eligibility_evidence['reason']}")
    if payment_reconciliation_waiting:
        conditions_checked.append(
            "Payment ledger observation is unavailable; reconciliation was not executed and no payment retry is authorized."
        )
    conditions_met = (
        decision.decision in ("auto_recover", "conditional")
        and decision.automation_eligible
    )

    return {
        "incident_id": inc.id,
        "risk_level": decision.risk_level,
        "diagnosis_risk_level": decision.diagnosis_risk_level,
        "decision": decision.decision,
        "reason": decision.reason,
        "automation_eligible": decision.automation_eligible,
        "eligibility_evidence": decision.eligibility_evidence,
        "action_safety": decision.safety,
        "diagnosis": {
            "rule_id": diag.rule_id,
            "cause_status": diag.cause_status,
            "affected_dependency": diag.affected_dependency,
            "confidence": diag.confidence,
            "evidence": diag.evidence,
        },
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
        "execution": {
            "success": execution_result.success,
            "message": execution_result.message,
            "metadata": execution_result.metadata,
        } if execution_result else None,
        "verification": {
            "status": verification_result.status,
            "message": verification_result.message,
            "evidence": verification_result.evidence,
            "incident_status": verification_result.incident_status,
            "order_status": verification_result.order_status,
            "verified_at": verification_result.verified_at.isoformat() if verification_result.verified_at else None,
        } if verification_result else None,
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
        "status": res.status,
        "evidence": res.evidence,
        "verified_at": res.verified_at.isoformat() if res.verified_at else None,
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
    reason = body.reason if body and body.reason else "Escalated to operations team for manual intervention."
    ensure_investigation_task(
        db,
        inc,
        reason,
        evidence={"incident_evidence": inc.evidence},
        missing_information=reason,
        recommended_investigation="Review incident evidence and determine whether a policy-authorized action is safe.",
    )
    audit = AuditRecord(
        id=new_id(),
        incident_id=inc.id,
        order_id=inc.order_id,
        action="incident_investigation_requested",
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
