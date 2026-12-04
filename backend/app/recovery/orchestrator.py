"""Recovery orchestrator – evaluates, executes and verifies recovery actions."""
from __future__ import annotations
import json
from dataclasses import dataclass
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.models import (
    Approval,
    Incident,
    InvestigationTask,
    RecoveryAction,
    Order,
    OrderEvent,
    AuditRecord,
    CustomerNotification,
    ServiceHealth,
)
from app.recovery.executor import execute_action
from app.recovery.action_safety import ACTION_SAFETY, action_safety
from app.services.order_processing import STAGE_SERVICE_MAP, OrderTransitionError, advance_order_stage
from app.utils.helpers import new_id, now, next_stage


class RecoveryExecutionError(ValueError):
    """Raised when an action is unsafe or cannot be executed in its current state."""


@dataclass
class RecoveryDecision:
    decision: str  # auto_recover | conditional | requires_approval | investigation_required
    reason: str
    action_type: str
    risk_level: str
    policy_name: str
    recovery_action_id: Optional[str] = None
    diagnosis_risk_level: str = "unknown"
    automation_eligible: bool = False
    eligibility_evidence: Optional[Dict[str, Any]] = None
    safety: Optional[Dict[str, Any]] = None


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
    status: str
    evidence: Dict[str, Any]
    verified_at: Any


def _json_dict(value: Optional[str]) -> Dict[str, Any]:
    try:
        parsed = json.loads(value or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def ensure_investigation_task(
    db: Session,
    incident: Incident,
    reason: str,
    evidence: Optional[Dict[str, Any]] = None,
    missing_information: str = "",
    recommended_investigation: str = "",
    assigned_to: str = "operations",
) -> InvestigationTask:
    task = (
        db.query(InvestigationTask)
        .filter(
            InvestigationTask.incident_id == incident.id,
            InvestigationTask.status.in_(("open", "in_progress")),
        )
        .order_by(InvestigationTask.created_at.desc())
        .first()
    )
    if task:
        incident.status = "investigating" if task.status == "in_progress" else "investigation_required"
        incident.updated_at = now()
        return task

    task = InvestigationTask(
        id=new_id(),
        incident_id=incident.id,
        order_id=incident.order_id,
        reason=reason,
        evidence_=json.dumps(evidence or {}),
        missing_information=missing_information,
        recommended_investigation=recommended_investigation,
        assigned_to=assigned_to,
        status="open",
        created_at=now(),
        updated_at=now(),
    )
    incident.status = "investigation_required"
    incident.updated_at = now()
    db.add(task)
    db.add(AuditRecord(
        id=new_id(),
        incident_id=incident.id,
        order_id=incident.order_id,
        action="investigation_task_created",
        actor="system",
        description=f"Investigation required for {incident.incident_number}: {reason}",
        created_at=now(),
        metadata_=json.dumps({"task_id": task.id, "missing_information": missing_information}),
    ))
    return task


class RecoveryOrchestrator:
    """
    Policy-based recovery with separate diagnosis risk and action safety.

    Safe, eligible actions can run automatically. Business-sensitive actions
    require approval, and insufficient evidence creates an investigation task.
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
        completed_investigation = (
            incident.status == "open"
            and db.query(InvestigationTask)
            .filter(
                InvestigationTask.incident_id == incident.id,
                InvestigationTask.status == "completed",
            )
            .first()
            is not None
        )
        if existing_action and not completed_investigation:
            metadata = _json_dict(existing_action.metadata_)
            order = db.query(Order).filter(Order.id == incident.order_id).first()
            if order and "before_order_state" not in metadata:
                metadata["before_order_state"] = self._order_snapshot(order, db)
                existing_action.metadata_ = json.dumps(metadata)
                db.commit()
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
                diagnosis_risk_level=metadata.get("diagnosis_risk_level", incident.risk_level),
                automation_eligible=metadata.get("automation_eligible", existing_action.automatic),
                eligibility_evidence=metadata.get("eligibility_evidence") or {},
                safety=metadata.get("action_safety") or action_safety(existing_action.action_type),
            )

        diagnosis_risk = diagnosis_result.risk_level
        confidence = diagnosis_result.confidence
        action_type = diagnosis_result.recommended_action
        policy_name = diagnosis_result.recovery_policy
        safety = action_safety(action_type)
        action_risk = safety["risk_level"]

        require_approval = bool(policy.require_approval) if policy else False
        auto_recover = bool(policy.auto_recover) if policy else True
        confidence_threshold = policy.confidence_threshold if policy else 0.80
        policy_enabled = policy is None or bool(policy.enabled)
        eligibility_evidence: Dict[str, Any] = {}
        eligible = policy_enabled and action_type in ACTION_SAFETY

        if action_type == "resume_order_processing":
            eligible, eligibility_evidence = self._order_delay_eligibility(incident, db)
            eligible = eligible and policy_enabled
            if eligible and safety["automatable"] and not require_approval:
                auto_recover = True
        elif action_type == "duplicate_order_check":
            eligible, eligibility_evidence = self._duplicate_order_eligibility(incident, db)
            eligible = eligible and policy_enabled
            if eligible:
                # Blocking a duplicate before creating any second business transaction
                # is safe even when an older persisted policy still requests approval.
                require_approval = False
                auto_recover = True
        elif action_type == "reroute_inventory":
            alternate_result = incident.evidence.get("alternate_warehouse_result", "unknown")
            eligible = policy_enabled and alternate_result == "available"
            eligibility_evidence = {
                "alternate_warehouse_result": alternate_result,
                "reason": (
                    "Alternate warehouse stock was confirmed."
                    if eligible
                    else "Alternate warehouse availability is not confirmed; rerouting is not authorized."
                ),
            }
        elif (
            action_type == "request_customer_correction"
            and incident.failure_type == "business_rejection"
            and incident.service.lower() == "logistics"
            and incident.evidence.get("scenario_id") == "address-serviceability"
        ):
            safety = {
                **safety,
                "automatable": True,
                "rationale": "The predefined demo only records a correction request; it does not change customer address data.",
            }
            require_approval = False
            auto_recover = True
        elif action_type in ("escalate_sla_breach", "escalate_unknown"):
            eligible = False
            eligibility_evidence = {"reason": "This recommendation routes to investigation; it is not an executable recovery."}

        automation_eligible = (
            eligible
            and bool(safety["automatable"])
            and not require_approval
            and action_risk != "high"
        )
        if action_type == "verify_payment_status" and eligible and not require_approval:
            automation_eligible = True

        confidence_ok = confidence is not None and confidence >= confidence_threshold
        if not policy_enabled:
            decision = "investigation_required"
            reason = f"Policy '{policy.name}' is disabled; no recovery action was authorized."
        elif not eligible:
            decision = "investigation_required"
            reason = eligibility_evidence.get(
                "reason",
                safety["rationale"],
            )
        elif not confidence_ok:
            decision = "investigation_required"
            observed = "unavailable" if confidence is None else f"{confidence:.0%}"
            reason = (
                f"Diagnosis confidence {observed} does not meet the {confidence_threshold:.0%} "
                "policy threshold; evidence gathering is required."
            )
        elif require_approval or action_risk == "high" or not safety["automatable"]:
            decision = "requires_approval"
            reason = "The action is business-sensitive or the policy requires human approval."
        elif auto_recover and automation_eligible:
            decision = "auto_recover" if action_risk == "low" else "conditional"
            reason = (
                f"Policy permits automation and the {action_risk}-risk action passed its "
                f"eligibility and confidence checks ({confidence:.0%})."
            )
        elif action_type == "verify_payment_status" and automation_eligible:
            decision = "conditional"
            reason = (
                "Payment reconciliation is read-only and cannot charge or retry payment; "
                "the result must still be independently verified."
            )
        else:
            decision = "requires_approval"
            reason = "Policy does not permit automatic execution; human approval is required."

        # Create the RecoveryAction record
        ra = RecoveryAction(
            id=new_id(),
            incident_id=incident.id,
            order_id=incident.order_id,
            action_type=action_type,
            description=f"{action_type.replace('_', ' ').title()} — triggered by {incident.incident_number}",
            risk_level=action_risk,
            status="pending",
            automatic=(decision in ("auto_recover", "conditional")),
            policy_name=policy_name,
            max_retries=policy.max_retries if policy else 3,
            created_at=now(),
        )
        order = db.query(Order).filter(Order.id == incident.order_id).first()
        ra.metadata_ = json.dumps({
            "decision": decision,
            "reason": reason,
            "confidence": confidence,
            "diagnosis_risk_level": diagnosis_risk,
            "action_risk_level": action_risk,
            "automation_eligible": automation_eligible,
            "eligibility_evidence": eligibility_evidence,
            "action_safety": safety,
            "before_order_state": self._order_snapshot(order, db) if order else None,
            "incident_details": {
                "id": incident.id,
                "incident_number": incident.incident_number,
                "failure_type": incident.failure_type,
                "service": incident.service,
                "severity": incident.severity,
                "diagnosis_risk_level": diagnosis_risk,
                "evidence": incident.evidence,
            },
            "expected_business_condition": self._expected_condition(action_type),
            "policy_decision": {
                "decision": decision,
                "reason": reason,
                "risk_level": action_risk,
                "policy_name": policy_name,
                "eligibility_evidence": eligibility_evidence,
            },
        })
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
                "risk_level": action_risk,
                "policy_name": policy_name,
                "confidence": confidence,
                "diagnosis_risk_level": diagnosis_risk,
                "automation_eligible": automation_eligible,
            }),
        ))

        # Update incident status
        if decision == "requires_approval":
            incident.status = "pending_approval"
        elif decision == "investigation_required":
            ensure_investigation_task(
                db,
                incident,
                reason,
                evidence={
                    "diagnosis": getattr(diagnosis_result, "evidence", {}),
                    "policy": policy_name,
                    "action_type": action_type,
                    "eligibility": eligibility_evidence,
                },
                missing_information=eligibility_evidence.get(
                    "reason",
                    "Additional evidence is required before a safe recovery can be selected.",
                ),
                recommended_investigation=safety["rationale"],
            )
        else:
            incident.status = "recovering"

        incident.updated_at = now()
        db.commit()
        db.refresh(ra)

        return RecoveryDecision(
            decision=decision,
            reason=reason,
            action_type=action_type,
            risk_level=action_risk,
            policy_name=policy_name,
            recovery_action_id=ra.id,
            diagnosis_risk_level=diagnosis_risk,
            automation_eligible=automation_eligible,
            eligibility_evidence=eligibility_evidence,
            safety=safety,
        )

    def _order_delay_eligibility(
        self,
        incident: Incident,
        db: Session,
    ):
        order = db.query(Order).filter(Order.id == incident.order_id).first()
        if not order:
            return False, {"reason": "The linked order no longer exists."}
        if incident.failure_type not in ("order_delay", "sla_breach"):
            return False, {"reason": "Stage resumption is only permitted for a detected order delay or SLA breach."}
        if order.status in ("on_hold", "failed", "completed"):
            return False, {"reason": f"Order status '{order.status}' is not eligible for automatic stage resumption."}
        target_stage = next_stage(order.current_stage)
        if not target_stage:
            return False, {"reason": "There is no expected next stage to resume."}

        blockers = (
            db.query(Incident)
            .filter(Incident.order_id == order.id, Incident.status != "resolved")
            .all()
        )
        blocker = next((item for item in blockers if item.id != incident.id), None)
        if blocker:
            return False, {
                "reason": f"Another unresolved incident ({blocker.incident_number}) blocks order processing."
            }

        events = (
            db.query(OrderEvent)
            .filter(OrderEvent.order_id == order.id)
            .order_by(OrderEvent.created_at.asc())
            .all()
        )
        stage_entry = next(
            (
                event for event in reversed(events)
                if event.stage == order.current_stage
                and event.status == "success"
                and (
                    event.event_type == "order_created"
                    or event.event_type == f"stage_{order.current_stage}"
                )
            ),
            None,
        )
        if not stage_entry:
            return False, {
                "reason": f"No successful persisted event confirms that order stage '{order.current_stage}' was reached."
            }

        stage_outcomes = [
            event for event in events
            if event.stage == order.current_stage
            and event.event_type not in (
                "injected_order_delay",
                "injected_sla_breach",
                "order_delay",
                "sla_breach",
            )
            and (not stage_entry.created_at or event.created_at >= stage_entry.created_at)
        ]
        latest_stage_outcome = max(stage_outcomes, key=lambda event: event.created_at) if stage_outcomes else None
        if latest_stage_outcome and latest_stage_outcome.status == "failure":
            return False, {
                "reason": (
                    f"Stage '{order.current_stage}' has an unresolved failed event "
                    f"({latest_stage_outcome.event_type}); resuming could skip required work."
                ),
                "failed_event_id": latest_stage_outcome.id,
                "failed_event_type": latest_stage_outcome.event_type,
            }

        current_service = STAGE_SERVICE_MAP.get(order.current_stage, "OMS")
        target_service = STAGE_SERVICE_MAP.get(target_stage, "OMS")
        health_by_name = {
            row.service_name.lower(): row
            for row in db.query(ServiceHealth).all()
        }
        checked_health = {}
        for service_name in {current_service, target_service}:
            health = health_by_name.get(service_name.lower())
            if not health:
                return False, {
                    "reason": f"No persisted health observation exists for {service_name}; safe resumption cannot be established.",
                    "service_health": checked_health,
                }
            checked_health[service_name] = {
                "status": health.status,
                "observed_at": health.last_checked.isoformat() if health.last_checked else None,
            }
            if health.status != "online":
                return False, {
                    "reason": f"{service_name} is {health.status}; the delayed order requires investigation rather than automatic resumption.",
                    "service_health": checked_health,
                }

        return True, {
            "reason": "Persisted stage entry, clear incident state, and online current/next services permit one normal stage transition.",
            "current_stage": order.current_stage,
            "expected_next_stage": target_stage,
            "stage_entry_event_id": stage_entry.id,
            "service_health": checked_health,
        }

    @staticmethod
    def _duplicate_order_eligibility(incident: Incident, db: Session):
        order = db.query(Order).filter(Order.id == incident.order_id).first()
        evidence = incident.evidence
        transaction_id = evidence.get("transaction_id")
        if not order or not transaction_id or not evidence.get("duplicate_creation_blocked"):
            return False, {
                "reason": "Persisted idempotency evidence does not prove that duplicate creation was blocked."
            }
        matching_orders = [
            item for item in db.query(Order).all()
            if str(item.metadata_dict.get("transaction_id") or item.metadata_dict.get("idempotency_key") or "")
            == str(transaction_id)
        ]
        blocked_event = (
            db.query(OrderEvent)
            .filter(
                OrderEvent.order_id == order.id,
                OrderEvent.event_type == "duplicate_order_blocked",
                OrderEvent.status == "failure",
            )
            .order_by(OrderEvent.created_at.desc())
            .first()
        )
        if len(matching_orders) != 1 or matching_orders[0].id != order.id or not blocked_event:
            return False, {
                "reason": "The original order and persisted duplicate-block event do not prove a single retained transaction.",
                "matching_order_count": len(matching_orders),
                "blocked_event_id": blocked_event.id if blocked_event else None,
            }
        if blocked_event.metadata_dict.get("transaction_id") != transaction_id:
            return False, {
                "reason": "The duplicate-block event does not match the transaction identifier.",
                "blocked_event_id": blocked_event.id,
            }
        return True, {
            "reason": "The original is the only persisted order for this idempotency key and the duplicate-block event is recorded.",
            "transaction_id": transaction_id,
            "original_order_id": order.id,
            "blocked_event_id": blocked_event.id,
            "matching_order_count": len(matching_orders),
        }

    # ------------------------------------------------------------------
    # Execute
    # ------------------------------------------------------------------

    @staticmethod
    def _expected_condition(action_type: str) -> str:
        conditions = {
            "verify_payment_status": "An explicit payment-ledger observation confirms payment and no new charge attempt is recorded.",
            "resume_order_processing": "The order advances exactly one normal stage and a persisted stage event matches this recovery action.",
            "retry_with_backoff": "A persisted inventory observation confirms the full order quantity is reserved within the retry limit.",
            "bounded_retry_inventory": "A persisted inventory observation confirms the full order quantity is reserved within the retry limit.",
            "reroute_inventory": "An alternate warehouse confirms the full router quantity is reserved and the order advances normally.",
            "retry_provisioning_activation": "A post-retry provisioning observation confirms service activation before the order advances.",
            "reconcile_warehouse_event": "Warehouse history already contains the acknowledgement, or a post-recovery event observation confirms processing.",
            "rate_limit_backoff": "A post-recovery observation confirms retry success after at least Retry-After and within the retry limit.",
            "duplicate_order_check": "The original order remains the sole order for its idempotency key and a duplicate-block event is persisted.",
            "request_customer_correction": "A correction request is persisted, customer data remains unchanged, and the order stays on hold pending customer input.",
        }
        return conditions.get(
            action_type,
            "The required human or customer follow-up is completed and independently recorded.",
        )

    @staticmethod
    def _order_snapshot(order: Order, db: Session) -> Dict[str, Any]:
        events = (
            db.query(OrderEvent)
            .filter(OrderEvent.order_id == order.id)
            .order_by(OrderEvent.created_at.desc())
            .all()
        )

        def latest_evidence(event_types):
            event = next((item for item in events if item.event_type in event_types), None)
            if not event:
                return {"status": "unknown", "event_type": None}
            return {
                "status": event.status,
                "event_type": event.event_type,
                "observed_at": event.created_at.isoformat() if event.created_at else None,
                "details": event.metadata_dict,
            }

        return {
            "order_id": order.id,
            "order_number": order.order_number,
            "status": order.status,
            "current_stage": order.current_stage,
            "quantity": order.quantity,
            "delivery_address": order.delivery_address,
            "payment": latest_evidence(("payment_ledger_observed", "payment_reconciled")),
            "inventory": latest_evidence((
                "inventory_reservation_observed",
                "inventory_reserved",
                "alternate_warehouse_reservation_observed",
            )),
            "warehouse": latest_evidence((
                "warehouse_acknowledged",
                "warehouse_event_received",
                "warehouse_reconciled",
                "warehouse_replay_observed",
            )),
            "updated_at": order.updated_at.isoformat() if order.updated_at else None,
        }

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
            metadata = _json_dict(recovery_action.metadata_)
            metadata["execution"] = {
                "status": "failed",
                "result": recovery_action.error,
                "timestamp": now().isoformat(),
            }
            metadata["after_order_state"] = self._order_snapshot(order, db)
            recovery_action.metadata_ = json.dumps(metadata)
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
        if incident.status in ("resolved", "escalated", "investigation_required", "recovery_failed"):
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
            "reroute_inventory": "inventory",
            "reconcile_warehouse_event": "warehouse",
            "retry_provisioning_activation": "provisioning",
        }.get(recovery_action.action_type)
        if expected_stage and order.current_stage != expected_stage:
            raise RecoveryExecutionError(
                f"Action '{recovery_action.action_type}' requires order stage '{expected_stage}'."
            )
        if recovery_action.action_type == "resume_order_processing":
            eligible, details = self._order_delay_eligibility(incident, db)
            if not eligible:
                raise RecoveryExecutionError(details.get("reason", "Order is not eligible for safe stage resumption."))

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
        payment_observation = (
            db.query(OrderEvent)
            .filter(
                OrderEvent.order_id == order.id,
                OrderEvent.event_type == "payment_ledger_observed",
            )
            .order_by(OrderEvent.created_at.desc())
            .first()
        )
        observed_payment_status = (
            payment_observation.metadata_dict.get("payment_status")
            if payment_observation
            else "unknown"
        )

        context: Dict[str, Any] = {
            "service": incident.service,
            "order_number": order.order_number,
            "customer_email": order.customer_email,
            "incident_number": incident.incident_number,
            "max_retries": recovery_action.max_retries,
            "attempt": recovery_action.retry_count + 1,
            "retry_after_seconds": evidence.get("retry_after_seconds", 10),
            "correction_type": "address",
            "simulated_payment_status": observed_payment_status,
            "warehouse_event_exists": warehouse_event_exists,
            "alternate_warehouse_result": evidence.get("alternate_warehouse_result", "unknown"),
            "provisioning_result": evidence.get("provisioning_result", "unknown"),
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

        if recovery_action.action_type == "resume_order_processing":
            try:
                transition = advance_order_stage(
                    order,
                    db,
                    allowed_incident_id=incident.id,
                    recovery_action_id=recovery_action.id,
                )
            except OrderTransitionError as exc:
                failed_at = now()
                recovery_action.status = "failed"
                recovery_action.error = str(exc)
                recovery_action.result = str(exc)
                recovery_action.completed_at = failed_at
                failure_metadata = _json_dict(recovery_action.metadata_)
                failure_metadata["execution"] = {
                    "status": "failed",
                    "result": str(exc),
                    "attempt": recovery_action.retry_count,
                    "timestamp": failed_at.isoformat(),
                }
                failure_metadata["after_order_state"] = self._order_snapshot(order, db)
                recovery_action.metadata_ = json.dumps(failure_metadata)
                audit = AuditRecord(
                    id=new_id(),
                    incident_id=incident.id,
                    order_id=order.id,
                    action=f"recovery_action_{recovery_action.action_type}",
                    actor="system",
                    description=str(exc),
                    created_at=failed_at,
                    metadata_=json.dumps(failure_metadata),
                )
                db.add(audit)
                db.commit()
                raise RecoveryExecutionError(str(exc)) from exc
            success = transition is not None
            message = (
                f"Order advanced through its normal workflow to {order.current_stage}."
                if success
                else "Order did not advance; it is already terminal."
            )
            metadata = {
                "transition_event_id": transition.id if transition else None,
                "transition_stage": transition.stage if transition else None,
                "eligibility": details,
            }
        else:
            success, message, metadata = execute_action(recovery_action.action_type, context)
            if recovery_action.action_type == "request_customer_correction" and success:
                correction_event = OrderEvent(
                    id=new_id(),
                    order_id=order.id,
                    event_type="customer_correction_requested",
                    stage=order.current_stage,
                    service=incident.service,
                    description=(
                        "A simulated customer correction request was recorded; "
                        "the submitted address was not changed."
                    ),
                    status="success",
                    http_status=202,
                    created_at=now(),
                    metadata_=json.dumps({
                        "correction_type": "address",
                        "address_unchanged": True,
                        "source": "simulated_customer_notification",
                    }),
                )
                db.add(correction_event)
                db.add(CustomerNotification(
                    id=new_id(),
                    order_id=order.id,
                    incident_id=incident.id,
                    message=f"Please confirm or correct the service address for order {order.order_number}.",
                    type="warning",
                    created_at=correction_event.created_at,
                ))
                metadata["correction_event_id"] = correction_event.id
                metadata["notification_recorded"] = True
                message = (
                    "A simulated customer correction request was recorded; "
                    "the submitted address was not changed."
                )

        recovery_action.result = message
        recovery_action.completed_at = now()
        previous_metadata = json.loads(recovery_action.metadata_ or "{}")
        previous_metadata.update(metadata)
        previous_metadata["execution"] = {
            "status": "succeeded" if success else "failed",
            "result": message,
            "attempt": recovery_action.retry_count,
            "timestamp": recovery_action.completed_at.isoformat(),
        }
        previous_metadata["after_order_state"] = self._order_snapshot(order, db)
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
        actions = (
            db.query(RecoveryAction)
            .filter(RecoveryAction.incident_id == incident.id)
            .order_by(RecoveryAction.created_at.desc())
            .all()
        )
        action = actions[0] if actions else None
        checked_at = now()
        metadata = _json_dict(action.metadata_) if action else {}
        previous_verification = metadata.get("verification") or {}
        if incident.status == "resolved" and previous_verification.get("status") == "VERIFIED":
            return VerificationResult(
                verified=True,
                message=previous_verification.get("message", "The persisted business outcome is verified."),
                incident_status=incident.status,
                order_status=order.status,
                status="VERIFIED",
                evidence=previous_verification,
                verified_at=checked_at,
            )
        previously_resolved_without_proof = incident.status == "resolved"
        before_state = metadata.get("before_order_state")
        expected = metadata.get(
            "expected_business_condition",
            self._expected_condition(action.action_type) if action else "A permitted recovery action and independent business evidence are required.",
        )
        evidence: Dict[str, Any] = {}
        result_status = "UNKNOWN"
        message = "Business outcome is not independently observable; the order remains on hold."
        target_stage = next_stage(before_state.get("current_stage")) if before_state else None
        is_verified = False

        if incident.status == "escalated" and (not action or action.status != "succeeded"):
            result_status = "ESCALATED"
            message = "Incident is escalated for human follow-up; no automatic recovery is claimed."
        elif not action:
            result_status = "PENDING"
            message = "Evaluate the recovery policy before outcome verification."
        elif action.status == "failed":
            result_status = "FAILED"
            message = action.error or action.result or "Recovery execution failed."
        elif action.status != "succeeded":
            result_status = "PENDING"
            message = "Recovery action has not completed successfully."
        elif not before_state or not target_stage:
            result_status = "UNKNOWN"
            message = "A before-recovery snapshot or expected next stage is missing; outcome cannot be proven."
        else:
            executed_at = action.executed_at
            observed = None

            def latest_event(event_type: str, after_execution: bool = False):
                query = db.query(OrderEvent).filter(
                    OrderEvent.order_id == order.id,
                    OrderEvent.event_type == event_type,
                )
                if after_execution and executed_at:
                    query = query.filter(OrderEvent.created_at >= executed_at)
                return query.order_by(OrderEvent.created_at.desc()).first()

            if action.action_type == "resume_order_processing":
                transition = (
                    db.query(OrderEvent)
                    .filter(
                        OrderEvent.id == metadata.get("transition_event_id"),
                        OrderEvent.order_id == order.id,
                        OrderEvent.event_type == f"stage_{target_stage}",
                        OrderEvent.status == "success",
                    )
                    .first()
                )
                transition_metadata = transition.metadata_dict if transition else {}
                is_verified = bool(
                    transition
                    and transition_metadata.get("recovery_action_id") == action.id
                    and transition_metadata.get("recovery_incident_id") == incident.id
                    and order.current_stage == target_stage
                )
                evidence = {
                    "event_id": transition.id if transition else None,
                    "event_type": transition.event_type if transition else None,
                    "stage": transition.stage if transition else None,
                    "observed_at": transition.created_at.isoformat() if transition and transition.created_at else None,
                    "order_current_stage": order.current_stage,
                    "action_id": action.id,
                }
                if is_verified:
                    result_status = "VERIFIED"
                    message = (
                        f"Persisted order state and transition event confirm the order advanced "
                        f"from {before_state['current_stage']} to {target_stage}."
                    )
                else:
                    result_status = "FAILED"
                    message = "The expected persisted order transition for this recovery action is missing or inconsistent."
            elif action.action_type == "duplicate_order_check":
                eligible, duplicate_evidence = self._duplicate_order_eligibility(incident, db)
                is_verified = bool(
                    eligible
                    and before_state.get("order_id") == order.id
                    and before_state.get("current_stage") == order.current_stage
                )
                evidence = {
                    **duplicate_evidence,
                    "order_stage_unchanged": order.current_stage == before_state.get("current_stage"),
                    "action_id": action.id,
                }
                if is_verified:
                    result_status = "VERIFIED"
                    message = "Persisted idempotency and duplicate-block evidence confirm the original order was retained without duplicate processing."
                else:
                    result_status = "FAILED"
                    message = duplicate_evidence.get(
                        "reason",
                        "The original order state changed or duplicate prevention could not be independently verified.",
                    )
            elif action.action_type == "verify_payment_status":
                observed = latest_event("payment_ledger_observed")
                if observed:
                    observed_data = observed.metadata_dict
                    evidence = {
                        "event_id": observed.id,
                        "event_type": observed.event_type,
                        "event_status": observed.status,
                        "observed_at": observed.created_at.isoformat() if observed.created_at else None,
                        **observed_data,
                    }
                    payment_confirmed = (
                        observed.status == "success"
                        and observed_data.get("payment_status") == "confirmed"
                    )
                    charge_attempt = (
                        db.query(OrderEvent)
                        .filter(
                            OrderEvent.order_id == order.id,
                            OrderEvent.event_type.in_(("payment_charge_attempted", "payment_charged")),
                            OrderEvent.status == "success",
                            OrderEvent.created_at >= executed_at,
                        )
                        .first()
                        if executed_at else None
                    )
                    evidence["new_charge_attempts_recorded"] = 1 if charge_attempt else 0
                    is_verified = payment_confirmed and charge_attempt is None
                    if not payment_confirmed:
                        result_status = "UNKNOWN"
                        message = "Payment is not confirmed by an explicit ledger observation; no charge retry was authorized."
                        order.status = "on_hold"
                        order.updated_at = checked_at
                    elif charge_attempt:
                        result_status = "FAILED"
                        message = "A new charge attempt was recorded during reconciliation; order recovery is not verified."
                    else:
                        result_status = "VERIFIED"
                        message = "Explicit payment-ledger evidence confirms payment; no new charge attempt is recorded."
                else:
                    message = "No persisted payment-ledger observation exists; payment remains unknown and no retry is authorized."
            elif action.action_type in (
                "retry_with_backoff",
                "bounded_retry_inventory",
                "reroute_inventory",
            ):
                observed = latest_event("inventory_reservation_observed", after_execution=True)
                if observed:
                    observed_data = observed.metadata_dict
                    evidence = {
                        "event_id": observed.id,
                        "event_type": observed.event_type,
                        "event_status": observed.status,
                        "observed_at": observed.created_at.isoformat() if observed.created_at else None,
                        **observed_data,
                    }
                    reserved = observed_data.get("reserved_quantity", 0)
                    attempts = action.retry_count
                    is_verified = (
                        observed.status == "success"
                        and isinstance(reserved, int)
                        and reserved >= order.quantity
                        and 0 < attempts <= action.max_retries
                    )
                    if observed.status == "failure":
                        result_status = "FAILED"
                        message = "The inventory observation reports reservation failure."
                    elif is_verified:
                        result_status = "VERIFIED"
                        message = f"Persisted evidence confirms {reserved} unit(s) reserved within the retry limit."
                    elif observed.status == "success" and isinstance(reserved, int):
                        result_status = "FAILED"
                        message = f"Inventory observation confirms only {reserved} of {order.quantity} required unit(s) reserved."
                    else:
                        message = "Inventory reservation evidence does not confirm the requested quantity within policy limits."
                else:
                    message = "No post-recovery inventory reservation observation exists."
            elif action.action_type == "retry_provisioning_activation":
                observed = latest_event("provisioning_activation_observed", after_execution=True)
                if observed:
                    observed_data = observed.metadata_dict
                    evidence = {
                        "event_id": observed.id,
                        "event_type": observed.event_type,
                        "event_status": observed.status,
                        "observed_at": observed.created_at.isoformat() if observed.created_at else None,
                        **observed_data,
                    }
                    is_verified = (
                        observed.status == "success"
                        and observed_data.get("activation_status") == "active"
                    )
                    if is_verified:
                        result_status = "VERIFIED"
                        message = "Persisted provisioning evidence confirms broadband service is active."
                    elif observed.status == "pending":
                        result_status = "UNKNOWN"
                        message = "Provisioning response did not confirm whether broadband service is active."
                    else:
                        result_status = "FAILED"
                        message = "The provisioning response did not confirm an active service."
                else:
                    message = "No post-retry activation observation exists; service remains unverified."
            elif action.action_type == "request_customer_correction":
                observed = latest_event("customer_correction_requested", after_execution=True)
                address_unchanged = order.delivery_address == before_state.get("delivery_address")
                evidence = {
                    "event_id": observed.id if observed else None,
                    "event_type": observed.event_type if observed else None,
                    "address_unchanged": address_unchanged,
                    "order_status": order.status,
                }
                if observed and observed.status == "success" and address_unchanged:
                    result_status = "PENDING"
                    message = (
                        "Customer correction request is recorded. The address remains unchanged "
                        "and the order is on hold pending customer input."
                    )
                    incident.status = (
                        "awaiting_customer"
                        if incident.evidence.get("scenario_id") == "address-serviceability"
                        else "investigation_required"
                    )
                    order.status = "on_hold"
                    incident.updated_at = checked_at
                else:
                    result_status = "FAILED"
                    message = "Correction request evidence is missing or customer address data changed."
            elif action.action_type == "reconcile_warehouse_event":
                existing_ack = (
                    db.query(OrderEvent)
                    .filter(
                        OrderEvent.order_id == order.id,
                        OrderEvent.event_type.in_((
                            "warehouse_acknowledged",
                            "warehouse_event_received",
                            "warehouse_reconciled",
                        )),
                        OrderEvent.status == "success",
                    )
                    .order_by(OrderEvent.created_at.desc())
                    .first()
                )
                observed = latest_event("warehouse_replay_observed", after_execution=True)
                if existing_ack:
                    evidence = {
                        "event_id": existing_ack.id,
                        "event_type": existing_ack.event_type,
                        "event_status": existing_ack.status,
                        "observed_at": existing_ack.created_at.isoformat() if existing_ack.created_at else None,
                        "source": "existing_warehouse_history",
                    }
                    is_verified = True
                elif observed:
                    evidence = {
                        "event_id": observed.id,
                        "event_type": observed.event_type,
                        "event_status": observed.status,
                        "observed_at": observed.created_at.isoformat() if observed.created_at else None,
                        **observed.metadata_dict,
                    }
                    is_verified = observed.status == "success"
                    if observed.status == "failure":
                        result_status = "FAILED"
                        message = "Post-recovery warehouse evidence reports that the event was not processed."
                    elif observed.status == "pending":
                        result_status = "UNKNOWN"
                        message = "Dispatch processing is not confirmed by the simulated warehouse response."
                    else:
                        result_status = "FAILED"
                        message = "The explicitly recorded warehouse outcome does not confirm successful processing."
                else:
                    message = "Warehouse replay response is not proof of processing; no independent event observation exists."
                if is_verified:
                    result_status = "VERIFIED"
                    message = "Persisted warehouse history confirms the required event was processed."
            elif action.action_type == "rate_limit_backoff":
                observed = latest_event("rate_limit_retry_observed", after_execution=True)
                if observed:
                    observed_data = observed.metadata_dict
                    retry_after = observed_data.get("retry_after_seconds")
                    delay = observed_data.get("delay_seconds")
                    attempts = observed_data.get("attempts")
                    evidence = {
                        "event_id": observed.id,
                        "event_type": observed.event_type,
                        "event_status": observed.status,
                        "observed_at": observed.created_at.isoformat() if observed.created_at else None,
                        **observed_data,
                    }
                    is_verified = (
                        observed.status == "success"
                        and isinstance(retry_after, (int, float))
                        and isinstance(delay, (int, float))
                        and delay >= retry_after
                        and isinstance(attempts, int)
                        and 0 < attempts <= action.max_retries
                    )
                    if observed.status == "failure":
                        result_status = "FAILED"
                        message = "The post-retry observation reports the rate-limited request still failed."
                    elif is_verified:
                        result_status = "VERIFIED"
                        message = "Persisted evidence confirms retry success after Retry-After and within the attempt limit."
                    else:
                        result_status = "FAILED"
                        message = "The observed retry did not satisfy the required Retry-After delay or attempt limit."
                else:
                    message = "No post-recovery rate-limit outcome observation exists."
            elif action.action_type in ("escalate_sla_breach", "escalate_unknown", "duplicate_order_check"):
                result_status = "ESCALATED"
                message = "This action requires human or customer follow-up; the order is not marked recovered."
                evidence = {"action_type": action.action_type, "result": action.result}
            else:
                message = f"No independent business verifier is defined for '{action.action_type}'."

            if is_verified:
                if action.action_type == "verify_payment_status" and not latest_event("payment_reconciled"):
                    db.add(OrderEvent(
                        id=new_id(),
                        order_id=order.id,
                        event_type="payment_reconciled",
                        stage="payment",
                        service="Payment",
                        description=(
                            "Payment state reconciled to PAYMENT_SUCCESS; "
                            "no additional charge attempt was recorded."
                        ),
                        status="success",
                        http_status=200,
                        created_at=checked_at,
                        metadata_=json.dumps({
                            "ledger_event_id": evidence.get("event_id"),
                            "payment_state": "PAYMENT_SUCCESS",
                            "new_charge_attempts_recorded": 0,
                        }),
                    ))
                current_stage = order.current_stage
                if action.action_type == "duplicate_order_check":
                    pass
                elif current_stage == before_state["current_stage"]:
                    order.current_stage = target_stage
                    order.status = target_stage
                    order.updated_at = checked_at
                    db.add(OrderEvent(
                        id=new_id(),
                        order_id=order.id,
                        event_type="recovery_verified",
                        stage=target_stage,
                        service=action.action_type,
                        description=(
                            f"Independent evidence verified {action.action_type}; order advanced "
                            f"from {before_state['current_stage']} to {target_stage}."
                        ),
                        status="success",
                        created_at=checked_at,
                        metadata_=json.dumps(evidence),
                    ))
                elif current_stage != target_stage:
                    is_verified = False
                    result_status = "FAILED"
                    message = (
                        f"Order stage changed unexpectedly from its before-recovery value; "
                        f"expected '{target_stage}', observed '{current_stage}'."
                    )
                if is_verified:
                    incident.status = "resolved"
                    incident.resolved_at = incident.resolved_at or checked_at
                    incident.updated_at = checked_at
                    db.add(CustomerNotification(
                        id=new_id(),
                        order_id=order.id,
                        incident_id=incident.id,
                        message=(
                            f"The issue with order {order.order_number} was resolved after "
                            "independent business verification."
                        ),
                        type="success",
                        created_at=checked_at,
                    ))

        if result_status in ("UNKNOWN", "FAILED", "ESCALATED") or (
            result_status == "PENDING" and previously_resolved_without_proof
        ):
            if previously_resolved_without_proof and result_status == "PENDING":
                message = "Incident had been marked resolved without a persisted VERIFIED outcome; it has been reopened for investigation."
            ensure_investigation_task(
                db,
                incident,
                message,
                evidence={
                    "verification_status": result_status,
                    "expected_business_condition": expected,
                    "actual_evidence": evidence,
                    "recovery_action_id": action.id if action else None,
                },
                missing_information=message,
                recommended_investigation="Review the recorded business evidence and determine whether recovery can be safely re-evaluated.",
            )
            incident.status = "recovery_failed" if result_status == "FAILED" else "investigation_required"
            incident.updated_at = checked_at
            if order.status != "completed":
                order.status = "on_hold"
                order.updated_at = checked_at

        after_state = self._order_snapshot(order, db)
        verification_record = {
            "status": result_status,
            "message": message,
            "expected_business_condition": expected,
            "actual_evidence": evidence,
            "timestamp": checked_at.isoformat(),
            "before_order_state": before_state,
            "after_order_state": after_state,
        }
        if action:
            metadata["verification"] = verification_record
            metadata["after_order_state"] = after_state
            action.metadata_ = json.dumps(metadata)

        audit = AuditRecord(
            id=new_id(),
            incident_id=incident.id,
            order_id=order.id,
            action=(
                "incident_resolved"
                if result_status == "VERIFIED"
                else f"recovery_verification_{result_status.lower()}"
            ),
            actor="system",
            description=message,
            created_at=checked_at,
            metadata_=json.dumps(verification_record),
        )
        db.add(audit)
        db.commit()

        return VerificationResult(
            verified=result_status == "VERIFIED",
            message=message,
            incident_status=incident.status,
            order_status=order.status,
            status=result_status,
            evidence=verification_record,
            verified_at=checked_at,
        )
