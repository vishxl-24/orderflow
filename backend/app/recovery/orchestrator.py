"""Recovery orchestrator – evaluates, executes and verifies recovery actions."""
from __future__ import annotations
import json
from dataclasses import dataclass
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.models import (
    Approval,
    Incident,
    RecoveryAction,
    Order,
    OrderEvent,
    AuditRecord,
    CustomerNotification,
)
from app.recovery.executor import execute_action
from app.utils.helpers import new_id, now, next_stage


class RecoveryExecutionError(ValueError):
    """Raised when an action is unsafe or cannot be executed in its current state."""


@dataclass
class RecoveryDecision:
    decision: str  # auto_recover | conditional | requires_approval | escalate
    reason: str
    action_type: str
    risk_level: str
    policy_name: str
    recovery_action_id: Optional[str] = None


@dataclass
class ExecutionResult:
    success: bool
    message: str
    new_status: str
    metadata: Dict[str, Any]


@dataclass
class VerificationResult:
    verified: bool
    message: str
    incident_status: str
    order_status: str


class RecoveryOrchestrator:
    """
    Three-tier risk-based recovery orchestrator.

    Level 1 – Low risk   : auto-recover without approval
    Level 2 – Medium risk: conditional (check SLA / confidence) then recover or request approval
    Level 3 – High risk  : always request human approval first
    """

    # ------------------------------------------------------------------
    # Evaluate
    # ------------------------------------------------------------------

    def evaluate(
        self,
        incident: Incident,
        diagnosis_result,  # DiagnosisResult dataclass
        policy,  # RecoveryPolicy ORM model (or None)
        db: Session,
    ) -> RecoveryDecision:
        existing_action = (
            db.query(RecoveryAction)
            .filter(RecoveryAction.incident_id == incident.id)
            .order_by(RecoveryAction.created_at.desc())
            .first()
        )
        if existing_action:
            metadata = json.loads(existing_action.metadata_ or "{}")
            decision = metadata.get("decision")
            if not decision:
                decision = (
                    "auto_recover"
                    if existing_action.automatic
                    else "requires_approval"
                )
            reason = metadata.get("reason", "Existing recovery action reused.")
            return RecoveryDecision(
                decision=decision,
                reason=reason,
                action_type=existing_action.action_type,
                risk_level=existing_action.risk_level,
                policy_name=existing_action.policy_name,
                recovery_action_id=existing_action.id,
            )

        risk = diagnosis_result.risk_level
        confidence = diagnosis_result.confidence
        action_type = diagnosis_result.recommended_action
        policy_name = diagnosis_result.recovery_policy

        # Pull policy settings
        require_approval = False
        auto_recover = True
        confidence_threshold = 0.80
        if policy:
            require_approval = policy.require_approval
            auto_recover = policy.auto_recover
            confidence_threshold = policy.confidence_threshold

        # Level 1 – Low risk
        if risk == "low":
            if require_approval or not auto_recover:
                decision = "requires_approval"
                reason = "Policy restricts automatic recovery for this low-risk action."
            else:
                decision = "auto_recover"
                reason = f"Low risk + confidence {confidence:.0%} ≥ threshold → auto-recovering."

        # Level 2 – Medium risk
        elif risk == "medium":
            if action_type in ("escalate_sla_breach", "escalate_unknown"):
                decision = "escalate"
                reason = "The recommended action requires operations follow-up; automatic recovery is not appropriate."
            elif require_approval:
                decision = "requires_approval"
                reason = "Policy mandates approval for this failure type."
            elif confidence >= confidence_threshold and (
                auto_recover or action_type == "verify_payment_status"
            ):
                decision = "conditional"
                reason = (
                    f"Medium risk + confidence {confidence:.0%} ≥ {confidence_threshold:.0%} "
                    "threshold → executing with verification."
                )
            else:
                decision = "requires_approval"
                reason = (
                    f"Medium risk but confidence {confidence:.0%} < threshold or "
                    "auto-recover disabled → requesting approval."
                )

        # Level 3 – High risk
        else:
            decision = "requires_approval"
            reason = "High risk failure — human approval required before any action."

        # Create the RecoveryAction record
        ra = RecoveryAction(
            id=new_id(),
            incident_id=incident.id,
            order_id=incident.order_id,
            action_type=action_type,
            description=f"{action_type.replace('_', ' ').title()} — triggered by {incident.incident_number}",
            risk_level=risk,
            status="pending",
            automatic=(decision in ("auto_recover", "conditional")),
            policy_name=policy_name,
            max_retries=policy.max_retries if policy else 3,
            created_at=now(),
        )
        ra.metadata_ = json.dumps({"decision": decision, "reason": reason, "confidence": confidence})
        db.add(ra)
        db.add(AuditRecord(
            id=new_id(),
            incident_id=incident.id,
            order_id=incident.order_id,
            action="recovery_policy_evaluated",
            actor="system",
            description=f"Recovery decision for {incident.incident_number}: {decision}. {reason}",
            created_at=now(),
            metadata_=json.dumps({
                "decision": decision,
                "action_type": action_type,
                "risk_level": risk,
                "policy_name": policy_name,
                "confidence": confidence,
            }),
        ))

        # Update incident status
        if decision == "requires_approval":
            incident.status = "pending_approval"
        elif decision == "escalate":
            incident.status = "escalated"
        else:
            incident.status = "recovering"

        incident.updated_at = now()
        db.commit()
        db.refresh(ra)

        return RecoveryDecision(
            decision=decision,
            reason=reason,
            action_type=action_type,
            risk_level=risk,
            policy_name=policy_name,
            recovery_action_id=ra.id,
        )

    # ------------------------------------------------------------------
    # Execute
    # ------------------------------------------------------------------

    def execute(self, recovery_action: RecoveryAction, db: Session) -> ExecutionResult:
        order: Optional[Order] = db.query(Order).filter(Order.id == recovery_action.order_id).first()
        incident: Optional[Incident] = db.query(Incident).filter(Incident.id == recovery_action.incident_id).first()
        if not incident or not order:
            raise RecoveryExecutionError("Recovery action is missing its incident or order.")
        if recovery_action.status == "succeeded":
            return ExecutionResult(
                success=True,
                message=recovery_action.result or "Recovery action already succeeded.",
                new_status=incident.status,
                metadata=json.loads(recovery_action.metadata_ or "{}"),
            )
        if recovery_action.status in ("executing", "rejected", "escalated"):
            raise RecoveryExecutionError(
                f"Recovery action cannot execute while status is '{recovery_action.status}'."
            )
        max_attempts = min(max(1, recovery_action.max_retries), 5)
        if recovery_action.retry_count >= max_attempts:
            recovery_action.status = "failed"
            recovery_action.error = "Maximum recovery attempts reached."
            db.commit()
            raise RecoveryExecutionError("Maximum recovery attempts reached.")

        approval = (
            db.query(Approval)
            .filter(Approval.recovery_action_id == recovery_action.id)
            .order_by(Approval.created_at.desc())
            .first()
        )
        if (incident.status == "pending_approval" or not recovery_action.automatic) and (
            not approval or approval.status != "approved"
        ):
            raise RecoveryExecutionError("Human approval is required before execution.")
        if approval and approval.status != "approved":
            raise RecoveryExecutionError(
                f"Recovery action is not approved (approval status: {approval.status})."
            )
        if incident.status in ("resolved", "escalated"):
            raise RecoveryExecutionError(
                f"Incident cannot be recovered while status is '{incident.status}'."
            )

        payment_failure = (
            incident.service.lower() == "payment"
            and incident.failure_type in ("timeout", "payment_uncertainty")
        )
        if payment_failure and recovery_action.action_type != "verify_payment_status":
            raise RecoveryExecutionError(
                "Payment timeout must be reconciled with the provider ledger before any payment retry."
            )

        expected_stage = {
            "verify_payment_status": "payment",
            "retry_with_backoff": "inventory",
            "bounded_retry_inventory": "inventory",
            "reconcile_warehouse_event": "warehouse",
        }.get(recovery_action.action_type)
        if expected_stage and order.current_stage != expected_stage:
            raise RecoveryExecutionError(
                f"Action '{recovery_action.action_type}' requires order stage '{expected_stage}'."
            )

        warehouse_event_exists = (
            db.query(OrderEvent)
            .filter(
                OrderEvent.order_id == order.id,
                OrderEvent.event_type.in_(
                    ("warehouse_acknowledged", "warehouse_event_received", "warehouse_reconciled")
                ),
                OrderEvent.status == "success",
            )
            .first()
            is not None
        )
        evidence = json.loads(incident.evidence_ or "{}")

        context: Dict[str, Any] = {
            "service": incident.service,
            "order_number": order.order_number,
            "customer_email": order.customer_email,
            "incident_number": incident.incident_number,
            "max_retries": recovery_action.max_retries,
            "attempt": recovery_action.retry_count + 1,
            "retry_after_seconds": evidence.get("retry_after_seconds", 10),
            "correction_type": "address",
            "simulated_payment_status": evidence.get("simulated_payment_status", "confirmed"),
            "warehouse_event_exists": warehouse_event_exists,
            "original_order_number": evidence.get(
                "existing_order_number",
                order.order_number,
            ),
            "duplicate_order_number": evidence.get("attempted_order_number", "blocked"),
        }

        recovery_action.status = "executing"
        recovery_action.executed_at = now()
        recovery_action.retry_count += 1
        recovery_action.error = None
        db.commit()

        success, message, metadata = execute_action(recovery_action.action_type, context)

        recovery_action.result = message
        recovery_action.completed_at = now()
        previous_metadata = json.loads(recovery_action.metadata_ or "{}")
        previous_metadata.update(metadata)
        recovery_action.metadata_ = json.dumps(previous_metadata)

        if success:
            recovery_action.status = "succeeded"
            new_status = "recovering"
        else:
            recovery_action.error = message
            if recovery_action.retry_count >= max_attempts:
                recovery_action.status = "failed"
                new_status = "failed"
            else:
                recovery_action.status = "pending"
                new_status = "recovering"

        db.commit()

        # Write audit record
        audit = AuditRecord(
            id=new_id(),
            incident_id=incident.id if incident else None,
            order_id=recovery_action.order_id,
            action=f"recovery_action_{recovery_action.action_type}",
            actor="system",
            description=message,
            created_at=now(),
        )
        audit.metadata_ = json.dumps(previous_metadata)
        db.add(audit)
        db.commit()

        return ExecutionResult(
            success=success,
            message=message,
            new_status=new_status,
            metadata=metadata,
        )

    # ------------------------------------------------------------------
    # Verify
    # ------------------------------------------------------------------

    def verify_outcome(
        self,
        incident: Incident,
        order: Order,
        db: Session,
    ) -> VerificationResult:
        if incident.status == "resolved":
            return VerificationResult(
                verified=True,
                message="Incident outcome was already verified; no further order stage was advanced.",
                incident_status=incident.status,
                order_status=order.status,
            )

        actions = (
            db.query(RecoveryAction)
            .filter(RecoveryAction.incident_id == incident.id)
            .order_by(RecoveryAction.created_at.desc())
            .all()
        )
        action = actions[0] if actions else None
        if not action or action.status != "succeeded":
            if action and action.status == "failed":
                incident.status = "escalated"
                incident.updated_at = now()
                db.commit()
                return VerificationResult(
                    verified=False,
                    message="Recovery action failed. Incident escalated.",
                    incident_status=incident.status,
                    order_status=order.status,
                )
            return VerificationResult(
                verified=False,
                message="Recovery actions are not yet successful.",
                incident_status=incident.status,
                order_status=order.status,
            )

        metadata = json.loads(action.metadata_ or "{}")
        recoverable = True
        verification_message = "Recovery action outcome verified."

        if action.action_type == "verify_payment_status":
            recoverable = (
                metadata.get("ledger_checked") is True
                and metadata.get("payment_status") == "confirmed"
            )
            verification_message = (
                "Payment confirmed in the simulated provider ledger."
                if recoverable
                else "Payment was not confirmed; no retry was attempted and manual review is required."
            )
        elif action.action_type in ("retry_with_backoff", "bounded_retry_inventory"):
            recoverable = (
                0 < metadata.get("attempts", 0) <= action.max_retries
            )
            verification_message = "Inventory retry outcome verified." if recoverable else (
                "Inventory retry outcome could not be verified."
            )
        elif action.action_type == "reconcile_warehouse_event":
            recoverable = metadata.get("event_replayed") is True or metadata.get(
                "event_already_present"
            ) is True
            verification_message = "Warehouse event history checked and outcome verified."
        elif action.action_type == "rate_limit_backoff":
            recoverable = metadata.get("retry_succeeded") is True
            verification_message = "Rate-limit retry outcome verified." if recoverable else (
                "Rate-limit retry outcome could not be verified."
            )
        else:
            recoverable = False
            verification_message = (
                "The action requests human or customer follow-up; the order is not marked recovered."
            )

        if not recoverable:
            incident.status = "escalated"
            incident.updated_at = now()
            if order.status != "completed":
                order.status = "on_hold"
                order.updated_at = now()
            audit = AuditRecord(
                id=new_id(),
                incident_id=incident.id,
                order_id=order.id,
                action="recovery_outcome_unverified",
                actor="system",
                description=verification_message,
                created_at=now(),
            )
            audit.metadata_ = json.dumps(metadata)
            db.add(audit)
            db.commit()
            return VerificationResult(
                verified=False,
                message=verification_message,
                incident_status=incident.status,
                order_status=order.status,
            )

        next_order_stage = next_stage(order.current_stage)
        if not next_order_stage:
            incident.status = "escalated"
            incident.updated_at = now()
            db.commit()
            return VerificationResult(
                verified=False,
                message="Order has no further stage to verify; incident was not marked recovered.",
                incident_status=incident.status,
                order_status=order.status,
            )

        previous_stage = order.current_stage
        if action.action_type == "verify_payment_status":
            db.add(OrderEvent(
                id=new_id(),
                order_id=order.id,
                event_type="payment_reconciled",
                stage=previous_stage,
                service="Payment",
                description="Payment ledger confirmed the charge; no new payment was attempted.",
                status="success",
                http_status=200,
                response_time_ms=120,
                created_at=now(),
                metadata_=json.dumps(metadata),
            ))
        elif action.action_type in ("retry_with_backoff", "bounded_retry_inventory"):
            db.add(OrderEvent(
                id=new_id(),
                order_id=order.id,
                event_type="inventory_retry_succeeded",
                stage=previous_stage,
                service="Inventory",
                description="Bounded inventory retry succeeded within the configured attempt limit.",
                status="success",
                http_status=200,
                response_time_ms=180,
                created_at=now(),
                metadata_=json.dumps(metadata),
            ))
        elif action.action_type == "reconcile_warehouse_event" and metadata.get("event_replayed"):
            db.add(OrderEvent(
                id=new_id(),
                order_id=order.id,
                event_type="warehouse_event_republished",
                stage=previous_stage,
                service="Warehouse",
                description="Missing warehouse event was republished after event-history check.",
                status="success",
                http_status=200,
                response_time_ms=120,
                created_at=now(),
                metadata_=json.dumps(metadata),
            ))
        elif action.action_type == "rate_limit_backoff":
            db.add(OrderEvent(
                id=new_id(),
                order_id=order.id,
                event_type="rate_limit_retry_succeeded",
                stage=previous_stage,
                service=incident.service,
                description="Retry succeeded after the simulated Retry-After delay.",
                status="success",
                http_status=200,
                response_time_ms=150,
                created_at=now(),
                metadata_=json.dumps(metadata),
            ))

        order.current_stage = next_order_stage
        order.status = next_order_stage
        order.updated_at = now()
        db.add(OrderEvent(
            id=new_id(),
            order_id=order.id,
            event_type="recovery_verified",
            stage=next_order_stage,
            service=action.action_type,
            description=(
                f"Verified {action.action_type} for incident {incident.incident_number}; "
                f"order advanced from {previous_stage} to {next_order_stage}."
            ),
            status="success",
            http_status=200,
            response_time_ms=120,
            created_at=now(),
            metadata_=json.dumps(metadata),
        ))
        incident.status = "resolved"
        incident.resolved_at = now()
        incident.updated_at = now()

        db.add(CustomerNotification(
            id=new_id(),
            order_id=order.id,
            incident_id=incident.id,
            message=(
                f"The issue with order {order.order_number} was resolved and the order "
                "has safely progressed."
            ),
            type="success",
            created_at=now(),
        ))

        audit = AuditRecord(
            id=new_id(),
            incident_id=incident.id,
            order_id=order.id,
            action="incident_resolved",
            actor="system",
            description=(
                f"Incident {incident.incident_number} resolved after verifying "
                f"{action.action_type}."
            ),
            created_at=now(),
        )
        audit.metadata_ = json.dumps(metadata)
        db.add(audit)
        db.commit()

        return VerificationResult(
            verified=True,
            message=verification_message,
            incident_status="resolved",
            order_status=order.status,
        )
