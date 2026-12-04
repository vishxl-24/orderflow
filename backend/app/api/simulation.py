"""Simulation, failure injection, and live guided demo endpoints."""
import json
import threading
from datetime import timedelta
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, sessionmaker

from app.database import get_db
from app.models import (
    Order, OrderEvent, Incident, RecoveryAction, Approval,
    AuditRecord, ServiceHealth,
)
from app.schemas import (
    BroadbandScenarioRunRequest,
    BusinessOutcomeObservation,
    DemoRunRequest,
    InjectFailureRequest,
    OrderCreate,
)
from app.diagnosis.scenarios import SCENARIOS
from app.diagnosis.engine import DiagnosisEngine
from app.utils.helpers import new_id, now, next_stage, sla_deadline, order_number_from_id, incident_number_from_id
from app.api.serializers import (
    serialize_order,
    serialize_incident,
    serialize_event,
)
from app.api.orders import process_order as advance_order_stage, create_order as create_order_record

router = APIRouter(prefix="/simulation", tags=["Simulation"])
diagnosis_engine = DiagnosisEngine()

# In-memory guided demo state
_demo_lock = threading.Lock()
_demo_state = {
    "status": "idle",
    "current_step": 0,
    "steps": [],
    "order_id": None,
    "incident_id": None,
    "started_at": None,
    "completed_at": None,
    "final_result": None,
    "result": {},
}

_STAGE_EVIDENCE_KEYS = {
    "payment": {
        "transaction_id",
        "transaction_reference",
        "payment_gateway",
        "request_timestamp",
        "payment_status",
        "ledger_result",
        "payment_state",
        "new_charge_attempts_recorded",
    },
    "inventory": {
        "router_sku",
        "requested_quantity",
        "warehouse_id",
        "original_warehouse_id",
        "original_available_quantity",
        "available_quantity",
        "alternate_warehouse_result",
        "alternate_warehouses_searched",
        "eligible_warehouse_quantities",
        "reserved_quantity",
        "reservation_result",
        "selected_alternate_warehouse_id",
        "updated_delivery_estimate",
    },
    "created": {
        "transaction_id",
        "original_order_id",
        "duplicate_request_id",
        "duplicate_detection_result",
        "duplicate_creation_blocked",
    },
    "warehouse": {
        "warehouse_id",
        "dispatch_reference",
        "expected_event_type",
        "event_search_result",
        "last_recorded_event_timestamp",
        "event_replayed",
        "event_already_present",
        "replay_operation_id",
        "dispatch_result",
        "dispatch_confirmation",
    },
    "logistics": {
        "validated_postcode",
        "serviceability_api_response",
        "rejection_reason",
        "eligible_serviceability_zone",
        "alternative_verified_option",
        "address_unchanged",
    },
    "provisioning": {
        "connection_reference",
        "provisioning_gateway",
        "gateway_health",
        "provisioning_result",
        "activation_status",
        "attempts",
    },
}

_EVIDENCE_LABELS = {
    "transaction_id": "Transaction ID",
    "transaction_reference": "Transaction reference",
    "payment_gateway": "Payment gateway",
    "request_timestamp": "Request timestamp",
    "payment_status": "Payment status",
    "ledger_result": "Ledger result",
    "payment_state": "Reconciled payment state",
    "new_charge_attempts_recorded": "Additional charge attempts",
    "router_sku": "Router SKU",
    "requested_quantity": "Requested quantity",
    "warehouse_id": "Warehouse ID",
    "original_warehouse_id": "Original warehouse ID",
    "original_available_quantity": "Original warehouse available quantity",
    "available_quantity": "Available quantity",
    "alternate_warehouse_result": "Alternate warehouse result",
    "alternate_warehouses_searched": "Alternate warehouses searched",
    "eligible_warehouse_quantities": "Eligible warehouse quantities",
    "reserved_quantity": "Reserved quantity",
    "reservation_result": "Reservation result",
    "selected_alternate_warehouse_id": "Selected alternate warehouse",
    "updated_delivery_estimate": "Updated delivery estimate",
    "original_order_id": "Original order ID",
    "duplicate_request_id": "Duplicate request ID",
    "duplicate_detection_result": "Duplicate detection result",
    "duplicate_creation_blocked": "Duplicate creation blocked",
    "dispatch_reference": "Dispatch reference",
    "expected_event_type": "Expected event type",
    "event_search_result": "Event search result",
    "last_recorded_event_timestamp": "Last recorded event",
    "event_replayed": "Event replayed",
    "event_already_present": "Event already present",
    "replay_operation_id": "Replay operation ID",
    "dispatch_result": "Dispatch result",
    "dispatch_confirmation": "Dispatch confirmation",
    "validated_postcode": "Validated PIN code",
    "serviceability_api_response": "Serviceability API response",
    "rejection_reason": "Rejection reason",
    "eligible_serviceability_zone": "Eligible serviceability zone",
    "alternative_verified_option": "Alternative verified option",
    "address_unchanged": "Submitted address unchanged",
    "connection_reference": "Connection reference",
    "provisioning_gateway": "Provisioning gateway",
    "gateway_health": "Gateway health",
    "provisioning_result": "Provisioning response",
    "activation_status": "Activation status",
    "attempts": "Retry count",
}


def _evidence_item(
    label: str,
    value,
    source: str,
    classification: str = "observed",
    timestamp: Optional[str] = None,
) -> dict:
    if value is None or value == "" or value == [] or value == {}:
        value = "Not recorded"
        classification = "not_recorded"
    elif isinstance(value, (dict, list)):
        value = json.dumps(value, sort_keys=True)
    item = {
        "label": label,
        "value": value,
        "source": source,
        "classification": classification,
    }
    if timestamp:
        item["timestamp"] = timestamp
    return item


def _event_evidence_items(event: OrderEvent) -> list:
    allowed = _STAGE_EVIDENCE_KEYS.get(event.stage, set())
    metadata = event.metadata_dict
    return [
        _evidence_item(
            _EVIDENCE_LABELS[key],
            metadata[key],
            "Persisted event",
            timestamp=event.created_at.isoformat() if event.created_at else None,
        )
        for key in sorted(allowed)
        if key in metadata and metadata[key] is not None
    ]


def _broadband_evidence(
    scenario_id: str,
    order: Order,
    incident: Incident,
    events: list,
    action: Optional[RecoveryAction],
    verification: Optional[dict],
    db: Session,
) -> tuple:
    incident_evidence = incident.evidence
    action_metadata = action.metadata_dict if action else {}
    verify_evidence = (
        (verification or {}).get("actual_evidence")
        or (verification or {}).get("evidence")
        or {}
    )
    by_type = {}
    for event in events:
        by_type.setdefault(event.event_type, event)

    def event(*event_types):
        return next((by_type[name] for name in event_types if name in by_type), None)

    def add(items: list, label: str, value, source: str, timestamp=None, classification="observed"):
        items.append(_evidence_item(label, value, source, classification, timestamp))

    diagnostic = []
    recovery = []
    failure = event(f"injected_{incident.failure_type}")

    if scenario_id == "payment-timeout":
        request = event("payment_request_submitted")
        ledger = event("payment_ledger_observed")
        reconciled = event("payment_reconciled")
        ledger_data = ledger.metadata_dict if ledger else {}
        add(diagnostic, "Order ID", order.id, "Persisted order")
        add(diagnostic, "Payment transaction ID", incident_evidence.get("transaction_reference"), "Payment request")
        add(diagnostic, "Payment gateway", incident_evidence.get("payment_gateway") or (failure.service if failure else None), "Payment failure event")
        add(diagnostic, "HTTP status", failure.http_status if failure else incident.http_status_code, "Payment failure event", failure.created_at.isoformat() if failure and failure.created_at else None)
        add(diagnostic, "Request timestamp", request.created_at.isoformat() if request and request.created_at else None, "Payment request")
        add(diagnostic, "Timeout duration (ms)", failure.response_time_ms if failure else None, "Payment failure event")
        ledger_outcome = ledger_data.get("ledger_result") or ledger_data.get("outcome")
        add(recovery, "Ledger lookup result", ledger_outcome, "Payment ledger observation", ledger.created_at.isoformat() if ledger and ledger.created_at else None)
        add(recovery, "Ledger transaction reference", ledger_data.get("transaction_reference"), "Payment ledger observation")
        add(recovery, "Payment reconciliation result", reconciled.metadata_dict.get("payment_state") if reconciled else None, "Payment reconciliation event", reconciled.created_at.isoformat() if reconciled and reconciled.created_at else None)
        charge_attempts = verify_evidence.get("new_charge_attempts_recorded")
        add(recovery, "Idempotency verification", "No additional charge attempt recorded" if charge_attempts == 0 else charge_attempts, "Independent verification")
    elif scenario_id == "router-out-of-stock":
        observation = event("inventory_reservation_observed")
        observed_data = observation.metadata_dict if observation else {}
        add(diagnostic, "Order ID", order.id, "Persisted order")
        add(diagnostic, "Router product / SKU", incident_evidence.get("router_sku"), "Inventory failure evidence")
        add(diagnostic, "Requested quantity", incident_evidence.get("requested_quantity", order.quantity), "Persisted order")
        add(diagnostic, "Original warehouse ID", incident_evidence.get("original_warehouse_id"), "Inventory failure evidence")
        add(diagnostic, "Original warehouse available quantity", incident_evidence.get("original_available_quantity"), "Inventory failure evidence")
        add(diagnostic, "HTTP status", failure.http_status if failure else incident.http_status_code, "Inventory failure event")
        searched = incident_evidence.get("alternate_warehouses_searched")
        add(diagnostic, "Alternate warehouses searched", searched, "Inventory routing evidence")
        quantities = incident_evidence.get("eligible_warehouse_quantities")
        add(diagnostic, "Available quantity at eligible warehouses", quantities, "Inventory routing evidence")
        add(recovery, "Selected alternate warehouse", observed_data.get("selected_alternate_warehouse_id"), "Reservation observation")
        add(recovery, "Stock reservation result", observed_data.get("reservation_result") or observed_data.get("alternate_warehouse_result"), "Reservation observation", observation.created_at.isoformat() if observation and observation.created_at else None)
        add(recovery, "Reserved quantity", observed_data.get("reserved_quantity"), "Reservation observation")
        add(recovery, "Updated delivery estimate", observed_data.get("updated_delivery_estimate"), "Reservation observation")
    elif scenario_id == "duplicate-order":
        blocked = event("duplicate_order_blocked")
        blocked_data = blocked.metadata_dict if blocked else {}
        payment_events = [
            item for item in events
            if item.event_type in ("payment_ledger_observed", "payment_reconciled")
        ]
        charge_events = [
            item for item in events
            if item.event_type in ("payment_charge_attempted", "payment_charged")
            and item.created_at >= incident.created_at
        ]
        customer_ref = incident_evidence.get("customer_reference")
        masked_customer_ref = f"{customer_ref[:10]}****" if customer_ref else None
        payment_data = payment_events[-1].metadata_dict if payment_events else {}
        add(diagnostic, "Customer reference", masked_customer_ref, "Duplicate request", classification="masked")
        add(diagnostic, "Original order ID", order.id, "Persisted order")
        add(diagnostic, "Duplicate request ID", incident_evidence.get("duplicate_request_id") or blocked_data.get("duplicate_request_id"), "Duplicate block event")
        add(diagnostic, "Idempotency key", incident_evidence.get("transaction_id") or blocked_data.get("transaction_id"), "Duplicate block event")
        add(diagnostic, "Duplicate detection result", "Blocked" if blocked else "Not recorded", "Persisted duplicate event")
        add(
            diagnostic,
            "Original payment status",
            payment_data.get("payment_state") or payment_data.get("payment_status"),
            "Persisted payment event",
        )
        add(recovery, "Duplicate payment prevention", "No duplicate charge event recorded" if not charge_events else f"{len(charge_events)} charge event(s) recorded", "Persisted order event history")
        add(recovery, "Final linked order status", order.status, "Persisted order")
    elif scenario_id == "provisioning-failure":
        observation = event("provisioning_activation_observed")
        observed_data = observation.metadata_dict if observation else {}
        service_health = next(
            (row for row in db.query(ServiceHealth).all() if row.service_name.lower() == "provisioning"),
            None,
        )
        add(diagnostic, "Order ID", order.id, "Persisted order")
        add(diagnostic, "Broadband connection / reference ID", incident_evidence.get("connection_reference"), "Provisioning request")
        add(diagnostic, "Provisioning gateway", incident_evidence.get("provisioning_gateway") or incident.service, "Provisioning failure event")
        add(diagnostic, "HTTP response", failure.http_status if failure else incident.http_status_code, "Provisioning failure event")
        add(diagnostic, "Gateway health", service_health.status if service_health else None, "Persisted service health")
        add(recovery, "Retry count", action.retry_count if action else None, "Recovery action")
        add(recovery, "Latest provisioning response", observed_data.get("activation_status") or observed_data.get("result"), "Provisioning observation", observation.created_at.isoformat() if observation and observation.created_at else None)
        add(recovery, "Activation verification result", (verification or {}).get("status"), "Independent verification")
    elif scenario_id == "missing-dispatch-event":
        observation = event("warehouse_replay_observed")
        observed_data = observation.metadata_dict if observation else {}
        add(diagnostic, "Order ID", order.id, "Persisted order")
        add(diagnostic, "Warehouse ID", incident_evidence.get("warehouse_id"), "Warehouse assignment")
        add(diagnostic, "Dispatch reference", incident_evidence.get("dispatch_reference"), "Dispatch request")
        add(diagnostic, "Expected event type", incident_evidence.get("expected_event_type"), "Dispatch policy")
        add(diagnostic, "Event search result", incident_evidence.get("event_search_result"), "Persisted warehouse history")
        add(diagnostic, "Last recorded event timestamp", incident_evidence.get("last_recorded_event_timestamp"), "Persisted order event history")
        add(recovery, "Replay operation ID", action.id if action else None, "Recovery action")
        replayed = action_metadata.get("event_replayed")
        already_present = action_metadata.get("event_already_present")
        replay_result = "Already present; no replay" if already_present else "Replayed" if replayed else None
        add(recovery, "Event replay result", replay_result, "Recovery action")
        add(recovery, "Dispatch confirmation", observed_data.get("dispatch_confirmation") or observed_data.get("dispatch_result") or (observation.status if observation else None), "Dispatch observation", observation.created_at.isoformat() if observation and observation.created_at else None)
    elif scenario_id == "address-serviceability":
        correction = event("customer_correction_requested")
        add(diagnostic, "Order ID", order.id, "Persisted order")
        add(diagnostic, "Validated PIN code", incident_evidence.get("validated_postcode"), "Serviceability request")
        add(diagnostic, "Serviceability API response", incident_evidence.get("serviceability_api_response"), "Serviceability failure event")
        add(diagnostic, "HTTP status", failure.http_status if failure else incident.http_status_code, "Serviceability failure event")
        add(diagnostic, "Rejection reason", incident_evidence.get("rejection_reason") or incident.error_message, "Serviceability failure event")
        add(diagnostic, "Eligible serviceability zone", incident_evidence.get("eligible_serviceability_zone"), "Serviceability response")
        add(diagnostic, "Alternative verified option", incident_evidence.get("alternative_verified_option"), "Serviceability response")
        add(recovery, "Correction request", correction.description if correction else None, "Persisted customer correction event")
        add(recovery, "Submitted address unchanged", verify_evidence.get("address_unchanged"), "Independent verification")
        add(recovery, "Final validation result", (verification or {}).get("status"), "Independent verification")

    if action:
        add(recovery, "Recovery action", action.action_type, "Recovery record")
        add(recovery, "Execution status", action.status, "Recovery record")
        add(recovery, "Execution response", action.result or action.error, "Recovery record", action.completed_at.isoformat() if action.completed_at else None)
    if verification:
        add(recovery, "Business verification", verification.get("status"), "Independent verification", verification.get("timestamp"))
        add(recovery, "Verification result", verification.get("message"), "Independent verification")

    def snapshot(source: Optional[dict], stage_key: str) -> dict:
        source = source or {}
        stage_state = source.get(stage_key) if isinstance(source.get(stage_key), dict) else {}
        return {
            "status": source.get("status", "Not recorded"),
            "current_stage": source.get("current_stage", "Not recorded"),
            "business_state": (
                source.get("status", "Not recorded")
                if stage_key == "status"
                else stage_state.get("status", "Not recorded")
            ),
            "observed_at": None if stage_key == "status" else stage_state.get("observed_at"),
        }

    stage_key = {
        "payment-timeout": "payment",
        "router-out-of-stock": "inventory",
        "duplicate-order": "status",
        "provisioning-failure": "status",
        "missing-dispatch-event": "warehouse",
        "address-serviceability": "status",
    }[scenario_id]
    before = snapshot(action_metadata.get("before_order_state"), stage_key)
    after = snapshot(
        (verification or {}).get("after_order_state") or action_metadata.get("after_order_state"),
        stage_key,
    )
    return diagnostic, recovery, before, after


DEMO_STEP_TEMPLATES = [
    (1, "Create Order", "Create a persisted demo order through the existing order workflow."),
    (2, "Inject Payment Timeout", "Inject HTTP 504 through Failure Lab's incident workflow."),
    (3, "Diagnose Failure", "Run the existing deterministic diagnosis service."),
    (4, "Evaluate Policy", "Use the normal recovery policy and approval decision."),
    (5, "Record Ledger Observation", "Record the selected synthetic provider-ledger observation."),
    (6, "Execute Permitted Action", "Execute the action returned by the normal policy workflow."),
    (7, "Verify Business Outcome", "Verify persisted ledger evidence and actual order state independently."),
    (8, "Audit Result", "Record and display the final workflow outcome and audit evidence."),
]


def _run_demo_worker(payment_outcome: str, bind):
    demo_session_factory = sessionmaker(autocommit=False, autoflush=False, bind=bind)
    db = demo_session_factory()
    try:
        from app.api.incidents import diagnose_incident
        from app.api.recovery import evaluate_recovery, execute_recovery, verify_recovery

        def update_step(step_num: int, status: str, desc: Optional[str] = None, data: Optional[dict] = None):
            with _demo_lock:
                _demo_state["current_step"] = step_num
                for s in _demo_state["steps"]:
                    if s["step"] == step_num:
                        s["status"] = status
                        if desc:
                            s["description"] = desc
                        if data:
                            s["data"] = data
                        s["timestamp"] = now().isoformat()

        # These in-process API calls use the same persistence and domain services as normal requests.
        update_step(1, "running")
        created_order = create_demo_order(db)
        order = db.query(Order).filter(Order.id == created_order["id"]).first()
        with _demo_lock:
            _demo_state["order_id"] = order.id
        update_step(
            1,
            "completed",
            f"Created persisted order {order.order_number}.",
            {"order_id": order.id, "order_number": order.order_number, "created_at": order.created_at.isoformat()},
        )

        update_step(2, "running")
        injected = inject_failure(
            InjectFailureRequest(
                order_id=order.id,
                failure_type="timeout",
                service="Payment",
                severity="high",
                http_status=504,
                description="Guided demo payment gateway timeout (HTTP 504).",
            ),
            db,
        )
        incident = db.query(Incident).filter(Incident.id == injected["incident"]["id"]).first()
        with _demo_lock:
            _demo_state["incident_id"] = incident.id
        update_step(
            2,
            "completed",
            f"Created incident {incident.incident_number} for order {order.order_number}.",
            {"incident_id": incident.id, "incident_number": incident.incident_number, "created_at": incident.created_at.isoformat()},
        )

        update_step(3, "running")
        diagnosis = diagnose_incident(incident.id, db)
        update_step(
            3,
            "completed",
            diagnosis.get("root_cause", "Diagnosis completed."),
            {"root_cause": diagnosis.get("root_cause"), "recommended_action": diagnosis.get("recommended_action"), "confidence": diagnosis.get("confidence")},
        )

        update_step(4, "running")
        evaluation = evaluate_recovery(incident.id, db)
        update_step(
            4,
            "completed",
            f"Policy decision: {evaluation['decision']} — {evaluation['reason']}",
            {
                "decision": evaluation["decision"],
                "reason": evaluation["reason"],
                "recovery_action_id": (evaluation.get("recovery_action") or {}).get("id"),
            },
        )

        update_step(5, "running")
        recorded = record_business_outcome(
            incident.id,
            BusinessOutcomeObservation(outcome=payment_outcome),
            db,
        )
        update_step(
            5,
            "completed",
            f"Recorded explicit simulated ledger observation: {payment_outcome}.",
            {"event_id": recorded["id"], "outcome": payment_outcome, "observed_at": recorded["created_at"]},
        )

        update_step(6, "running")
        if evaluation["decision"] not in ("auto_recover", "conditional"):
            result = {
                "status": "ESCALATED",
                "message": "Policy did not permit automatic execution; human approval or operations follow-up is required.",
                "order_status": order.status,
                "incident_status": incident.status,
            }
            update_step(6, "completed", result["message"], {"decision": evaluation["decision"]})
        else:
            executed = execute_recovery(incident.id, db)
            update_step(
                6,
                "completed",
                executed.get("result") or executed.get("status", "Action execution completed."),
                {"action_id": executed.get("id"), "action_status": executed.get("status"), "executed_at": executed.get("executed_at")},
            )
            update_step(7, "running")
            result = verify_recovery(incident.id, db)
            update_step(
                7,
                "completed",
                f"{result['status']}: {result['message']}",
                {
                    "status": result["status"],
                    "evidence": result["evidence"],
                    "verified_at": result["verified_at"],
                    "order_status": result["order_status"],
                    "incident_status": result["incident_status"],
                },
            )

        order = db.query(Order).filter(Order.id == order.id).first()
        incident = db.query(Incident).filter(Incident.id == incident.id).first()
        final_action = (
            db.query(RecoveryAction)
            .filter(RecoveryAction.incident_id == incident.id)
            .order_by(RecoveryAction.created_at.desc())
            .first()
        )
        final_metadata = final_action.metadata_dict if final_action else {}
        final_result = result.get("status", "UNKNOWN")
        audit = AuditRecord(
            id=new_id(),
            incident_id=incident.id,
            order_id=order.id,
            action="guided_demo_finished",
            actor="system",
            description=f"Guided demo finished with business verification status {final_result}.",
            created_at=now(),
            metadata_=json.dumps({
                "order_id": order.id,
                "incident_id": incident.id,
                "final_result": final_result,
                "verification": result,
            }),
        )
        db.add(audit)
        db.commit()
        update_step(
            8,
            "completed",
            f"Persisted final audit record {audit.id}.",
            {
                "audit_id": audit.id,
                "final_result": final_result,
                "before_order_state": final_metadata.get("before_order_state"),
                "after_order_state": final_metadata.get("after_order_state"),
                "order_id": order.id,
                "incident_id": incident.id,
            },
        )

        with _demo_lock:
            _demo_state["status"] = "completed"
            _demo_state["completed_at"] = now().isoformat()
            _demo_state["final_result"] = final_result
            _demo_state["result"] = {
                "order_id": order.id,
                "order_number": order.order_number,
                "incident_id": incident.id,
                "incident_number": incident.incident_number,
                "audit_id": audit.id,
                "order_status": order.status,
                "current_stage": order.current_stage,
                "verification": result,
                "before_order_state": final_metadata.get("before_order_state"),
                "after_order_state": final_metadata.get("after_order_state"),
            }
    except Exception as exc:
        with _demo_lock:
            _demo_state["status"] = "failed"
            _demo_state["final_result"] = "FAILED"
            _demo_state["error"] = str(exc)
            for s in _demo_state["steps"]:
                if s["status"] == "running":
                    s["status"] = "failed"
                    s["description"] = str(exc)
    finally:
        db.close()


@router.get("/scenarios")
def get_scenarios():
    extra = {
        "id": "H",
        "name": "Unknown API Failure",
        "description": "An unrecognized upstream error occurs with low diagnosis confidence. Requires escalation.",
        "failure_type": "unknown",
        "service": "provisioning",
        "severity": "high",
        "http_status": 520,
        "blocked_stage": "provisioning",
        "error_code": "520",
        "expected_behavior": "An unknown upstream failure is recorded without assuming a transient cause.",
        "business_impact": "The order may remain incomplete; an unsafe retry could repeat unknown side effects.",
        "expected_diagnosis": "Collect available evidence and escalate because no specific rule matches.",
        "recovery_policy": "manual_escalation",
        "verification_condition": "Evidence and escalation are recorded; no automatic recovery is claimed.",
    }
    return SCENARIOS + [extra]


@router.post("/broadband/run")
def run_broadband_scenario(
    payload: BroadbandScenarioRunRequest,
    db: Session = Depends(get_db),
):
    from app.api.incidents import diagnose_incident
    from app.api.recovery import verify_recovery

    scenarios = {
        "payment-timeout": ("Broadband Payment Gateway Timeout", "timeout", "Payment", "payment", 504),
        "router-out-of-stock": ("Router Out of Stock at Assigned Warehouse", "inventory_rejection", "Inventory", "inventory", 409),
        "duplicate-order": ("Duplicate Broadband Order Submission", "duplicate_order", "OMS", "created", 409),
        "provisioning-failure": ("Broadband Activation / Provisioning Failure", "provisioning_failure", "Provisioning", "provisioning", 503),
        "missing-dispatch-event": ("Missing Router Dispatch Event", "missing_event", "Warehouse", "warehouse", 404),
        "address-serviceability": ("Broadband Address and Serviceability Failure", "business_rejection", "Logistics", "logistics", 422),
    }
    title, failure_type, service, target_stage, http_status = scenarios[payload.scenario_id]
    transaction_id = f"BBD-{new_id()}"
    customer_reference = f"DEMO-CUST-{new_id()[-8:].upper()}"
    duplicate_request_id = new_id()
    connection_reference = f"BB-CONN-{new_id()[-10:].upper()}"
    dispatch_reference = f"DISP-{new_id()[-10:].upper()}"
    order_data = create_order_record(
        OrderCreate(
            customer_name="Broadband Demo Customer",
            customer_email="broadband-demo@example.test",
            product="Broadband Premium",
            quantity=1,
            delivery_address="42 Demo Street, Exampletown",
            is_demo=True,
            metadata={
                "transaction_id": transaction_id,
                "customer_reference": customer_reference,
            },
        ),
        db,
    )
    order = db.query(Order).filter(Order.id == order_data["id"]).first()
    if not order:
        raise HTTPException(status_code=500, detail="Broadband demo order was not persisted.")

    stages = ("created", "payment", "inventory", "warehouse", "logistics", "provisioning")
    while order.current_stage != target_stage:
        if stages.index(order.current_stage) > stages.index(target_stage):
            raise HTTPException(status_code=409, detail="Order is beyond the requested failure stage.")
        advance_order_stage(order.id, db)
        db.refresh(order)

    scenario_evidence = {"scenario_id": payload.scenario_id}
    if payload.scenario_id == "payment-timeout":
        scenario_evidence.update({
            "transaction_reference": transaction_id,
            "payment_gateway": "simulated-payment-gateway",
        })
    if payload.scenario_id == "router-out-of-stock":
        eligible_result = payload.alternate_warehouse_result
        alternate_id = "WH-DEMO-ALT-01"
        scenario_evidence.update({
            "router_sku": "RTR-BB-AX3000",
            "requested_quantity": order.quantity,
            "original_warehouse_id": "WH-DEMO-01",
            "original_available_quantity": 0,
            "alternate_warehouses_searched": [alternate_id],
            "eligible_warehouse_quantities": (
                [{"warehouse_id": alternate_id, "available_quantity": order.quantity if eligible_result == "available" else 0}]
                if eligible_result != "unknown"
                else []
            ),
            "alternate_warehouse_result": eligible_result,
            **(
                {
                    "selected_alternate_warehouse_id": alternate_id,
                    "updated_delivery_estimate": (now() + timedelta(days=2)).isoformat(),
                }
                if eligible_result == "available"
                else {}
            ),
        })
    elif payload.scenario_id == "duplicate-order":
        scenario_evidence.update({
            "transaction_id": transaction_id,
            "customer_reference": customer_reference,
            "duplicate_request_id": duplicate_request_id,
        })
    elif payload.scenario_id == "provisioning-failure":
        health = next(
            (row for row in db.query(ServiceHealth).all() if row.service_name.lower() == "provisioning"),
            None,
        )
        scenario_evidence.update({
            "connection_reference": connection_reference,
            "provisioning_gateway": "simulated-provisioning-gateway",
            "provisioning_result": payload.provisioning_result,
            **({"gateway_health": health.status} if health else {}),
        })
    elif payload.scenario_id == "missing-dispatch-event":
        existing_dispatch = (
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
        last_recorded = (
            db.query(OrderEvent)
            .filter(OrderEvent.order_id == order.id)
            .order_by(OrderEvent.created_at.desc())
            .first()
        )
        scenario_evidence.update({
            "warehouse_id": "WH-DEMO-01",
            "dispatch_reference": dispatch_reference,
            "expected_event_type": "router_dispatch_confirmed",
            "event_search_result": "Found" if existing_dispatch else "Not found",
            **(
                {"last_recorded_event_timestamp": last_recorded.created_at.isoformat()}
                if last_recorded and last_recorded.created_at
                else {}
            ),
            "dispatch_result": payload.dispatch_result,
        })
    elif payload.scenario_id == "address-serviceability":
        scenario_evidence.update({
            "serviceability_api_response": "rejected",
            "rejection_reason": "Address is not serviceable at the submitted location.",
        })

    if payload.scenario_id == "payment-timeout":
        payment_request_at = now()
        db.add(OrderEvent(
            id=new_id(), order_id=order.id, event_type="payment_request_submitted",
            stage="payment", service="Payment",
            description="Payment request submitted to the simulated gateway.",
            status="success", http_status=202, created_at=payment_request_at,
            metadata_=json.dumps({
                "transaction_reference": transaction_id,
                "payment_gateway": scenario_evidence["payment_gateway"],
                "request_timestamp": payment_request_at.isoformat(),
            }),
        ))
        db.commit()
    elif payload.scenario_id == "provisioning-failure":
        db.add(OrderEvent(
            id=new_id(), order_id=order.id, event_type="provisioning_request_submitted",
            stage="provisioning", service="Provisioning",
            description="Provisioning activation request submitted to the simulator.",
            status="success", http_status=202, created_at=now(),
            metadata_=json.dumps({
                "connection_reference": connection_reference,
                "provisioning_gateway": scenario_evidence["provisioning_gateway"],
            }),
        ))
        db.commit()

    if payload.scenario_id == "duplicate-order":
        try:
            create_order_record(
                OrderCreate(
                    customer_name="Broadband Demo Customer",
                    customer_email="broadband-demo@example.test",
                    product="Broadband Premium",
                    quantity=1,
                    delivery_address="42 Demo Street, Exampletown",
                    is_demo=True,
                    metadata={
                        "transaction_id": transaction_id,
                        "request_id": duplicate_request_id,
                        "customer_reference": customer_reference,
                    },
                ),
                db,
            )
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
        incident = (
            db.query(Incident)
            .filter(Incident.order_id == order.id, Incident.failure_type == "duplicate_order")
            .order_by(Incident.created_at.desc())
            .first()
        )
        if not incident:
            raise HTTPException(status_code=500, detail="Duplicate submission did not create an incident.")
    else:
        description = {
            "timeout": "Payment gateway timed out after the charge request was submitted.",
            "inventory_rejection": "The assigned warehouse has no router available for this order.",
            "provisioning_failure": "The provisioning service did not activate broadband service.",
            "missing_event": "Expected router dispatch acknowledgement is missing from event history.",
            "business_rejection": "The submitted address could not be validated for broadband service.",
        }[failure_type]
        injected = inject_failure(
            InjectFailureRequest(
                order_id=order.id,
                failure_type=failure_type,
                service=service,
                severity="high" if payload.scenario_id in (
                    "payment-timeout", "provisioning-failure"
                ) else "medium",
                http_status=http_status,
                description=description,
                scenario_evidence=scenario_evidence,
            ),
            db,
        )
        incident = db.query(Incident).filter(Incident.id == injected["incident"]["id"]).first()
        if not incident:
            raise HTTPException(status_code=500, detail="Failure injection did not persist an incident.")
        incident_evidence = incident.evidence

        result_spec = None
        result_name = None
        result_event_type = None
        result_stage = target_stage
        if payload.scenario_id == "payment-timeout":
            db.add(OrderEvent(
                id=new_id(), order_id=order.id, event_type="payment_ledger_lookup_started",
                stage="payment", service="Payment Ledger",
                description="Ledger reconciliation started before any further charge attempt.",
                status="pending", http_status=202, created_at=now(),
                metadata_=json.dumps({"transaction_reference": transaction_id}),
            ))
            db.commit()
            result_spec = {
                "captured": "payment_confirmed",
                "not_found": "payment_not_found",
                "unknown": "payment_unknown",
            }[payload.payment_ledger_result]
            _record_business_outcome(
                incident.id,
                BusinessOutcomeObservation(outcome=result_spec),
                db,
                source="simulated_payment_ledger",
            )
        elif payload.scenario_id == "router-out-of-stock":
            result_spec = payload.alternate_warehouse_result
            result_event_type = "inventory_reservation_observed"
            result_name = "Alternate Warehouse"
        elif payload.scenario_id == "missing-dispatch-event":
            result_spec = payload.dispatch_result
            result_event_type = "warehouse_replay_observed"
            result_name = "Warehouse Dispatch"
        elif payload.scenario_id == "provisioning-failure":
            result_spec = payload.provisioning_result
            result_event_type = "provisioning_activation_observed"
            result_name = "Provisioning"

        if result_event_type:
            action = (
                db.query(RecoveryAction)
                .filter(RecoveryAction.incident_id == incident.id)
                .order_by(RecoveryAction.created_at.desc())
                .first()
            )
            if action and action.status in ("succeeded", "failed"):
                succeeded_value = result_spec in ("available", "processed", "active")
                failed_value = result_spec in ("unavailable", "not_processed", "inactive")
                observation = OrderEvent(
                    id=new_id(),
                    order_id=order.id,
                    event_type=result_event_type,
                    stage=result_stage,
                    service=result_name,
                    description=f"Simulated {result_name.lower()} response: {result_spec}.",
                    status="success" if succeeded_value else "failure" if failed_value else "pending",
                    http_status=200 if succeeded_value else 409 if failed_value else 202,
                    created_at=now(),
                    metadata_=json.dumps({
                        "source": f"simulated_{payload.scenario_id}",
                        "result": result_spec,
                        **(
                            {
                                "router_sku": incident_evidence.get("router_sku"),
                                "requested_quantity": order.quantity,
                                "warehouse_id": incident_evidence.get("original_warehouse_id"),
                                "selected_alternate_warehouse_id": incident_evidence.get("selected_alternate_warehouse_id"),
                                "alternate_warehouse_result": result_spec,
                                "available_quantity": (
                                    order.quantity if result_spec == "available"
                                    else 0 if result_spec == "unavailable"
                                    else None
                                ),
                                "reserved_quantity": order.quantity if succeeded_value else 0,
                                "reservation_result": (
                                    "confirmed" if succeeded_value
                                    else "rejected" if failed_value
                                    else "unknown"
                                ),
                                "updated_delivery_estimate": incident_evidence.get("updated_delivery_estimate"),
                            }
                            if payload.scenario_id == "router-out-of-stock"
                            else {}
                        ),
                        **(
                            {
                                "warehouse_id": incident_evidence.get("warehouse_id"),
                                "dispatch_reference": incident_evidence.get("dispatch_reference"),
                                "expected_event_type": incident_evidence.get("expected_event_type"),
                                "replay_operation_id": action.id,
                                "event_replayed": action.metadata_dict.get("event_replayed", False),
                                "event_already_present": action.metadata_dict.get("event_already_present", False),
                                "dispatch_result": result_spec,
                                "dispatch_confirmation": (
                                    "confirmed" if succeeded_value
                                    else "not_confirmed" if failed_value
                                    else "unknown"
                                ),
                            }
                            if payload.scenario_id == "missing-dispatch-event"
                            else {}
                        ),
                        **(
                            {
                                "connection_reference": incident_evidence.get("connection_reference"),
                                "gateway_health": incident_evidence.get("gateway_health"),
                                "activation_status": result_spec,
                                "attempts": action.retry_count,
                            }
                            if payload.scenario_id == "provisioning-failure"
                            else {}
                        ),
                    }),
                )
                db.add(observation)
                db.add(AuditRecord(
                    id=new_id(),
                    incident_id=incident.id,
                    order_id=order.id,
                    action="simulated_business_outcome_recorded",
                    actor="system",
                    description=observation.description,
                    created_at=observation.created_at,
                    metadata_=observation.metadata_,
                ))
                db.commit()
                verify_recovery(incident.id, db)

    db.refresh(incident)
    db.refresh(order)
    diagnosis = diagnose_incident(incident.id, db)
    db.refresh(incident)
    action = (
        db.query(RecoveryAction)
        .filter(RecoveryAction.incident_id == incident.id)
        .order_by(RecoveryAction.created_at.desc())
        .first()
    )
    stored_verification = action.metadata_dict.get("verification") if action else None
    verification = (
        {
            "status": stored_verification.get("status", "UNKNOWN"),
            "message": stored_verification.get("message", ""),
            "expected_business_condition": stored_verification.get("expected_business_condition"),
            "evidence": stored_verification.get("actual_evidence", {}),
            "verified_at": stored_verification.get("timestamp"),
            "before_order_state": stored_verification.get("before_order_state"),
            "after_order_state": stored_verification.get("after_order_state"),
        }
        if stored_verification
        else None
    )
    timeline = (
        db.query(OrderEvent)
        .filter(OrderEvent.order_id == order.id)
        .order_by(OrderEvent.created_at.asc(), OrderEvent.id.asc())
        .all()
    )
    audit = (
        db.query(AuditRecord)
        .filter(AuditRecord.order_id == order.id)
        .order_by(AuditRecord.created_at.asc(), AuditRecord.id.asc())
        .all()
    )
    diagnostic_evidence, recovery_evidence, before_state, after_state = _broadband_evidence(
        payload.scenario_id,
        order,
        incident,
        timeline,
        action,
        verification,
        db,
    )

    def observed_status(event_types: tuple) -> str:
        for item in reversed(timeline):
            if item.event_type not in event_types:
                continue
            metadata = item.metadata_dict
            value = (
                metadata.get("payment_state")
                or metadata.get("payment_status")
                or metadata.get("reservation_result")
                or metadata.get("activation_status")
                or metadata.get("dispatch_confirmation")
                or metadata.get("result")
                or item.status
            )
            return str(value)
        return "Not recorded"

    verification_response = {
        "status": (verification or {}).get("status", "PENDING"),
        "message": (verification or {}).get(
            "message", "No independent business verification has completed."
        ),
        "expected_business_condition": (verification or {}).get(
            "expected_business_condition"
        ),
        "verified_at": (verification or {}).get("verified_at"),
    }

    return {
        "scenario_id": payload.scenario_id,
        "scenario_title": title,
        "order": {
            "id": order.id,
            "order_number": order.order_number,
            "status": order.status,
            "current_stage": order.current_stage,
            "payment_status": observed_status((
                "payment_ledger_observed",
                "payment_reconciled",
            )),
            "inventory_status": observed_status((
                "inventory_reservation_observed",
                "inventory_reserved",
                "alternate_warehouse_reservation_observed",
            )),
            "is_demo": order.is_demo,
        },
        "incident": {
            "id": incident.id,
            "incident_number": incident.incident_number,
            "order_id": incident.order_id,
            "service": incident.service,
            "failure_type": incident.failure_type,
            "failure_category": incident.failure_category,
            "severity": incident.severity,
            "risk_level": incident.risk_level,
            "status": incident.status,
            "root_cause": incident.root_cause,
            "ai_confidence": incident.ai_confidence,
            "recommended_action": incident.recommended_action,
            "recovery_policy": incident.recovery_policy,
            "created_at": incident.created_at.isoformat() if incident.created_at else None,
            "http_status_code": incident.http_status_code,
            "error_message": incident.error_message,
        },
        "diagnosis": {
            "failure_category": diagnosis.get("failure_category"),
            "root_cause": diagnosis.get("root_cause"),
            "severity": diagnosis.get("severity"),
            "risk_level": diagnosis.get("risk_level"),
            "recommended_action": diagnosis.get("recommended_action"),
            "recovery_policy": diagnosis.get("recovery_policy"),
            "confidence": diagnosis.get("confidence"),
            "cause_status": diagnosis.get("cause_status"),
            "affected_dependency": diagnosis.get("affected_dependency"),
            "action_safety": diagnosis.get("action_safety"),
            "explanation": diagnosis.get("explanation"),
            "is_llm_generated": diagnosis.get("is_llm_generated", False),
        },
        "diagnostic_evidence": diagnostic_evidence,
        "recovery_evidence": recovery_evidence,
        "recovery_action": (
            {
                "id": action.id,
                "incident_id": action.incident_id,
                "order_id": action.order_id,
                "action_type": action.action_type,
                "description": action.description,
                "risk_level": action.risk_level,
                "status": action.status,
                "automatic": action.automatic,
                "policy_name": action.policy_name,
                "retry_count": action.retry_count,
                "max_retries": action.max_retries,
                "result": action.result,
                "error": action.error,
                "created_at": action.created_at.isoformat() if action.created_at else None,
                "executed_at": action.executed_at.isoformat() if action.executed_at else None,
                "completed_at": action.completed_at.isoformat() if action.completed_at else None,
            }
            if action
            else None
        ),
        "verification": verification_response,
        "before_order_state": before_state,
        "after_order_state": after_state,
        "timeline": [
            {
                "id": item.id,
                "event_type": item.event_type,
                "stage": item.stage,
                "service": item.service,
                "description": item.description,
                "status": item.status,
                "http_status": item.http_status,
                "response_time_ms": item.response_time_ms,
                "created_at": item.created_at.isoformat() if item.created_at else None,
                "evidence": _event_evidence_items(item),
            }
            for item in timeline
        ],
        "audit": [
            {
                "id": record.id,
                "incident_id": record.incident_id,
                "order_id": record.order_id,
                "action": record.action,
                "actor": record.actor,
                "description": record.description,
                "created_at": record.created_at.isoformat() if record.created_at else None,
            }
            for record in audit
        ],
    }


@router.post("/detect-sla")
def detect_sla_breaches(db: Session = Depends(get_db)):
    current_time = now()
    stuck_before = current_time - timedelta(minutes=60)
    candidates = (
        db.query(Order)
        .filter(Order.status.notin_(("completed", "failed", "on_hold")))
        .all()
    )
    created = []
    scan_results = []
    service_by_stage = {
        "payment": "Payment",
        "inventory": "Inventory",
        "warehouse": "Warehouse",
        "logistics": "Logistics",
        "provisioning": "Provisioning",
    }
    for order in candidates:
        failure_type = None
        if order.sla_deadline and order.sla_deadline <= current_time:
            failure_type = "sla_breach"
        elif order.updated_at and order.updated_at <= stuck_before:
            failure_type = "order_delay"
        if not failure_type:
            continue

        existing = (
            db.query(Incident)
            .filter(
                Incident.order_id == order.id,
                Incident.failure_type == failure_type,
                Incident.status != "resolved",
            )
            .first()
        )
        if failure_type == "sla_breach" and order.sla_deadline:
            delayed_seconds = max((current_time - order.sla_deadline).total_seconds(), 0)
        else:
            delayed_seconds = max((current_time - order.updated_at).total_seconds(), 0)
        expected_stage = next_stage(order.current_stage)
        expected_event = f"stage_{expected_stage}" if expected_stage else None
        last_event = (
            db.query(OrderEvent)
            .filter(OrderEvent.order_id == order.id)
            .order_by(OrderEvent.created_at.desc())
            .first()
        )
        blocker = service_by_stage.get(order.current_stage, "OMS")
        recommendation = (
            "Evaluate one normal stage transition only if event history and current/next service health pass policy checks; otherwise investigate."
            if failure_type == "order_delay"
            else "Escalate the SLA breach for Operations review; do not change the order automatically."
        )

        if existing:
            incident = existing
        else:
            event = OrderEvent(
                id=new_id(),
                order_id=order.id,
                event_type=failure_type,
                stage=order.current_stage,
                service=blocker,
                description=f"Sentinel detected {failure_type.replace('_', ' ')} for {order.order_number}.",
                status="failure",
                created_at=current_time,
                metadata_=json.dumps({
                    "delay_seconds": round(delayed_seconds),
                    "expected_next_event": expected_event,
                    "last_event_id": last_event.id if last_event else None,
                }),
            )
            db.add(event)
            incident_count = db.query(Incident).count() + 1
            incident_number = incident_number_from_id(incident_count)
            while db.query(Incident).filter(Incident.incident_number == incident_number).first():
                incident_count += 1
                incident_number = incident_number_from_id(incident_count)

            incident = Incident(
                id=new_id(),
                incident_number=incident_number,
                order_id=order.id,
                service="OMS",
                failure_type=failure_type,
                failure_category="operational",
                severity="high" if failure_type == "sla_breach" else "medium",
                risk_level="medium",
                status="open",
                root_cause=(
                    "Order exceeded its SLA deadline."
                    if failure_type == "sla_breach"
                    else "Order has not advanced from its current stage within 60 minutes."
                ),
                recommended_action=(
                    "resume_order_processing"
                    if failure_type == "order_delay"
                    else "escalate_sla_breach"
                ),
                recovery_policy="sla_escalation" if failure_type == "sla_breach" else "order_delay_recovery",
                error_message=f"Automated monitoring detected {failure_type}.",
                created_at=current_time,
                updated_at=current_time,
            )
            db.add(incident)
            created.append(incident)

        incident.evidence = {
            **(incident.evidence or {}),
            "current_stage": order.current_stage,
            "order_status": order.status,
            "updated_at": order.updated_at.isoformat() if order.updated_at else None,
            "sla_deadline": order.sla_deadline.isoformat() if order.sla_deadline else None,
            "delay_seconds": round(delayed_seconds),
            "expected_next_stage": expected_stage,
            "expected_next_event": expected_event,
            "last_event": last_event.event_type if last_event else None,
            "likely_blocking_service": blocker,
            "recommended_action": recommendation,
            "detection": "operator_triggered_sla_scan",
        }
        if not existing:
            db.add(AuditRecord(
                id=new_id(),
                incident_id=incident.id,
                order_id=order.id,
                action="sla_failure_detected",
                actor="system",
                description=f"Detected {failure_type} for order {order.order_number}.",
                created_at=current_time,
                metadata_=json.dumps({
                    "delay_seconds": round(delayed_seconds),
                    "stage": order.current_stage,
                    "expected_next_event": expected_event,
                    "blocking_service": blocker,
                }),
            ))
        scan_results.append({
            "order_id": order.id,
            "order_number": order.order_number,
            "order_status": order.status,
            "current_stage": order.current_stage,
            "failure_type": failure_type,
            "delay_seconds": round(delayed_seconds),
            "expected_next_event": expected_event,
            "likely_blocking_service": blocker,
            "recommended_action": recommendation,
            "incident_id": incident.id,
            "incident_number": incident.incident_number,
            "incident_status": incident.status,
            "created": not bool(existing),
        })

    db.commit()
    if created:
        from app.api.incidents import diagnose_incident
        from app.api.recovery import evaluate_recovery

        for incident in created:
            diagnose_incident(incident.id, db)
            evaluate_recovery(incident.id, db)
            db.refresh(incident)
            for result in scan_results:
                if result["incident_id"] == incident.id:
                    result["incident_status"] = incident.status
    return {
        "detected": len(created),
        "incidents": [serialize_incident(incident, include_order=True) for incident in created],
        "scan_results": scan_results,
    }


@router.post("/inject-failure")
def inject_failure(payload: InjectFailureRequest, db: Session = Depends(get_db)):
    order = db.query(Order).filter(Order.id == payload.order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status == "completed":
        raise HTTPException(status_code=409, detail="Cannot inject a failure into a completed order.")
    if order.status == "on_hold":
        raise HTTPException(status_code=409, detail="Cannot inject a failure into an order already on hold.")

    unresolved_duplicate = (
        db.query(Incident)
        .filter(
            Incident.order_id == order.id,
            Incident.failure_type == "duplicate_order",
            Incident.status != "resolved",
        )
        .first()
    )
    if unresolved_duplicate:
        raise HTTPException(
            status_code=409,
            detail=f"Order is blocked by unresolved duplicate incident {unresolved_duplicate.incident_number}.",
        )

    required_stage = {
        ("timeout", "payment"): "payment",
        ("rate_limit", "payment"): "payment",
        ("api_error", "inventory"): "inventory",
        ("inventory_rejection", "inventory"): "inventory",
        ("missing_event", "warehouse"): "warehouse",
        ("business_rejection", "logistics"): "logistics",
        ("unknown", "provisioning"): "provisioning",
        ("provisioning_failure", "provisioning"): "provisioning",
    }.get((payload.failure_type, payload.service.lower()))
    if required_stage and order.current_stage != required_stage:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Scenario requires order stage '{required_stage}', but this order is at "
                f"'{order.current_stage}'. Advance it through the normal workflow first."
            ),
        )

    existing_incident = (
        db.query(Incident)
        .filter(
            Incident.order_id == order.id,
            Incident.failure_type == payload.failure_type,
            Incident.status.notin_(("resolved", "escalated")),
        )
        .order_by(Incident.created_at.desc())
        .first()
    )
    if existing_incident:
        return {
            "incident": serialize_incident(existing_incident, include_order=True),
            "order": serialize_order(order),
            "duplicate_injection": True,
        }

    # Run diagnosis immediately to populate initial fields
    health_rows = db.query(ServiceHealth).all()
    health_map = {
        h.service_name.lower(): {
            "status": h.status,
            "error_rate": h.error_rate,
            "response_time_ms": h.response_time_ms,
        }
        for h in health_rows
    }

    events = db.query(OrderEvent).filter(OrderEvent.order_id == order.id).all()
    failure_detected_at = now()
    ev = OrderEvent(
        id=new_id(),
        order_id=order.id,
        event_type=f"injected_{payload.failure_type}",
        stage=order.current_stage,
        service=payload.service,
        description=payload.description or f"Injected {payload.failure_type} on {payload.service}",
        status="failure",
        http_status=payload.http_status,
        response_time_ms=30000 if payload.failure_type == "timeout" else 420,
        created_at=failure_detected_at,
        metadata_=json.dumps({
            **(
                {"retry_after_seconds": payload.retry_after_seconds}
                if payload.failure_type == "rate_limit"
                else {}
            ),
            **payload.scenario_evidence,
        }),
    )
    db.add(ev)

    # Keep recoverable technical failures at their current stage; business
    # exceptions and unknown outcomes remain held until their safe path is clear.
    order.status = (
        "on_hold"
        if payload.failure_type in (
            "business_rejection",
            "duplicate_order",
            "sla_breach",
            "unknown",
        )
        else order.current_stage
    )
    order.updated_at = now()

    inc_count = db.query(Incident).count() + 1
    inc_num = incident_number_from_id(inc_count)
    while db.query(Incident).filter(Incident.incident_number == inc_num).first():
        inc_count += 1
        inc_num = incident_number_from_id(inc_count)

    diag = diagnosis_engine.diagnose(
        {
            "failure_type": payload.failure_type,
            "service": payload.service.lower(),
            "http_status_code": payload.http_status,
            "error_message": payload.description or f"{payload.failure_type} in {payload.service}",
            "evidence": {
                "injected": True,
                "http_status": payload.http_status,
                "retry_after_seconds": payload.retry_after_seconds,
            },
        },
        [serialize_event(e) for e in events] + [serialize_event(ev)],
        health_map,
    )

    inc = Incident(
        id=new_id(),
        incident_number=inc_num,
        order_id=order.id,
        service=payload.service,
        failure_type=payload.failure_type,
        failure_category=diag.failure_category,
        severity=payload.severity or diag.severity,
        risk_level=diag.risk_level,
        status="open",
        root_cause=diag.root_cause,
        evidence_=json.dumps({**diag.evidence, **payload.scenario_evidence}),
        ai_confidence=diag.confidence,
        recommended_action=diag.recommended_action,
        recovery_policy=diag.recovery_policy,
        http_status_code=payload.http_status,
        error_message=payload.description or f"Simulated {payload.failure_type} on {payload.service}",
        created_at=failure_detected_at,
        updated_at=failure_detected_at,
        is_demo=True,
    )
    db.add(inc)

    db.add(AuditRecord(
        id=new_id(),
        incident_id=inc.id,
        order_id=order.id,
        action="failure_injected",
        actor="human",
        description=f"Injected {payload.failure_type} on {order.order_number} ({payload.service}) -> {inc_num}.",
        created_at=failure_detected_at,
    ))
    db.commit()
    db.refresh(inc)
    db.refresh(order)

    from app.api.incidents import diagnose_incident
    from app.api.recovery import evaluate_recovery

    diagnosis = diagnose_incident(inc.id, db)
    recovery = evaluate_recovery(inc.id, db)
    db.refresh(inc)
    db.refresh(order)

    return {
        "incident": serialize_incident(inc, include_order=True),
        "order": serialize_order(order),
        "automation": {
            "status": (
                recovery["verification"]["status"]
                if recovery.get("verification")
                else recovery["decision"]
            ),
            "diagnosis": diagnosis,
            "recovery": recovery,
        },
    }


@router.post("/incidents/{incident_id}/business-outcome")
def record_business_outcome(
    incident_id: str,
    payload: BusinessOutcomeObservation,
    db: Session = Depends(get_db),
):
    return _record_business_outcome(
        incident_id,
        payload,
        db,
        source="operator_recorded_simulation",
    )


def _record_business_outcome(
    incident_id: str,
    payload: BusinessOutcomeObservation,
    db: Session,
    source: str,
):
    incident = db.query(Incident).filter(Incident.id == incident_id).first()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    order = db.query(Order).filter(Order.id == incident.order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    outcome_specs = {
        "payment_confirmed": ("timeout", "payment_ledger_observed", "success"),
        "payment_unknown": ("timeout", "payment_ledger_observed", "pending"),
        "payment_not_found": ("timeout", "payment_ledger_observed", "failure"),
        "inventory_reserved": ("api_error", "inventory_reservation_observed", "success"),
        "inventory_unavailable": ("api_error", "inventory_reservation_observed", "failure"),
        "warehouse_event_processed": ("missing_event", "warehouse_replay_observed", "success"),
        "warehouse_event_missing": ("missing_event", "warehouse_replay_observed", "failure"),
        "rate_limit_retry_succeeded": ("rate_limit", "rate_limit_retry_observed", "success"),
        "rate_limit_retry_failed": ("rate_limit", "rate_limit_retry_observed", "failure"),
    }
    expected_failure, event_type, event_status = outcome_specs[payload.outcome]
    if incident.failure_type != expected_failure:
        raise HTTPException(
            status_code=409,
            detail=f"Outcome '{payload.outcome}' does not apply to a '{incident.failure_type}' incident.",
        )

    if payload.outcome not in ("payment_confirmed", "payment_unknown", "payment_not_found"):
        action = (
            db.query(RecoveryAction)
            .filter(RecoveryAction.incident_id == incident.id)
            .order_by(RecoveryAction.created_at.desc())
            .first()
        )
        if not action or action.status != "succeeded":
            raise HTTPException(
                status_code=409,
                detail="Execute the permitted recovery action before recording its business outcome.",
            )
        required_action = {
            "inventory_reserved": ("retry_with_backoff", "bounded_retry_inventory", "reroute_inventory"),
            "inventory_unavailable": ("retry_with_backoff", "bounded_retry_inventory", "reroute_inventory"),
            "warehouse_event_processed": ("reconcile_warehouse_event",),
            "warehouse_event_missing": ("reconcile_warehouse_event",),
            "rate_limit_retry_succeeded": ("rate_limit_backoff",),
            "rate_limit_retry_failed": ("rate_limit_backoff",),
        }[payload.outcome]
        if action.action_type not in required_action:
            raise HTTPException(
                status_code=409,
                detail=f"Outcome cannot be recorded for recovery action '{action.action_type}'.",
            )

    evidence = {"outcome": payload.outcome, "source": source}
    if payload.outcome.startswith("payment_"):
        evidence["payment_status"] = payload.outcome[len("payment_"):]
        evidence["transaction_reference"] = incident.evidence.get("transaction_reference")
        evidence["ledger_result"] = {
            "payment_confirmed": "captured",
            "payment_not_found": "not_found",
            "payment_unknown": "unknown",
        }[payload.outcome]
    elif payload.outcome.startswith("inventory_"):
        evidence["reserved_quantity"] = order.quantity if payload.outcome == "inventory_reserved" else 0
    elif payload.outcome.startswith("rate_limit_"):
        evidence["delay_seconds"] = payload.delay_seconds
        evidence["retry_after_seconds"] = incident.evidence.get("retry_after_seconds")
        latest_action = (
            db.query(RecoveryAction)
            .filter(RecoveryAction.incident_id == incident.id)
            .order_by(RecoveryAction.created_at.desc())
            .first()
        )
        evidence["attempts"] = latest_action.retry_count if latest_action else 0

    previous = (
        db.query(OrderEvent)
        .filter(
            OrderEvent.order_id == order.id,
            OrderEvent.event_type == event_type,
        )
        .order_by(OrderEvent.created_at.desc())
        .first()
    )
    if previous and previous.metadata_dict == evidence:
        serialized = serialize_event(previous)
        serialized["automation"] = {"status": incident.status}
        return serialized
    if incident.status == "resolved":
        raise HTTPException(
            status_code=409,
            detail="Business outcome cannot be changed after independent verification resolves the incident.",
        )

    http_status_by_outcome = {
        "payment_confirmed": 200,
        "payment_unknown": 202,
        "payment_not_found": 404,
        "inventory_reserved": 200,
        "inventory_unavailable": 409,
        "warehouse_event_processed": 200,
        "warehouse_event_missing": 404,
        "rate_limit_retry_succeeded": 200,
        "rate_limit_retry_failed": 429,
    }
    event = OrderEvent(
        id=new_id(),
        order_id=order.id,
        event_type=event_type,
        stage=order.current_stage,
        service=incident.service,
        description=(
            f"Simulated service returned {payload.outcome}."
            if source.startswith("simulated_")
            else f"Operator recorded simulated business outcome: {payload.outcome}."
        ),
        status=event_status,
        http_status=http_status_by_outcome[payload.outcome],
        created_at=now(),
        metadata_=json.dumps(evidence),
    )
    db.add(event)
    db.add(AuditRecord(
        id=new_id(),
        incident_id=incident.id,
        order_id=order.id,
        action="simulated_business_outcome_recorded",
        actor="system" if source.startswith("simulated_") else "human",
        description=f"Recorded {payload.outcome} from {source} as explicit synthetic business evidence.",
        created_at=event.created_at,
        metadata_=json.dumps({"event_id": event.id, **evidence}),
    ))
    db.commit()
    db.refresh(event)

    from app.api.recovery import evaluate_recovery

    automation_status = incident.status
    if incident.status not in (
        "investigation_required",
        "investigating",
        "recovery_failed",
        "escalated",
    ):
        recovery = evaluate_recovery(incident.id, db)
        automation_status = (
            recovery["verification"]["status"]
            if recovery.get("verification")
            else recovery["decision"]
        )
    serialized = serialize_event(event)
    serialized["automation"] = {"status": automation_status}
    return serialized


@router.post("/reset-incident/{incident_id}")
def reset_incident(incident_id: str, db: Session = Depends(get_db)):
    inc = db.query(Incident).filter(Incident.id == incident_id).first()
    if not inc:
        raise HTTPException(status_code=404, detail="Incident not found")
    if (
        db.query(RecoveryAction).filter(RecoveryAction.incident_id == inc.id).first()
        or db.query(Approval).filter(Approval.incident_id == inc.id).first()
    ):
        raise HTTPException(
            status_code=409,
            detail="Incident with recovery or approval history cannot be reset; history is immutable.",
        )
    inc.status = "open"
    inc.resolved_at = None
    inc.updated_at = now()
    db.add(AuditRecord(
        id=new_id(),
        incident_id=inc.id,
        order_id=inc.order_id,
        action="incident_reopened",
        actor="human",
        description=f"Incident {inc.incident_number} reset for another simulation attempt.",
        created_at=now(),
    ))
    db.commit()
    db.refresh(inc)
    return serialize_incident(inc, include_order=True)


@router.post("/create-demo-order")
def create_demo_order(db: Session = Depends(get_db)):
    count = db.query(Order).count() + 1
    ord_num = order_number_from_id(count)
    while db.query(Order).filter(Order.order_number == ord_num).first():
        count += 1
        ord_num = order_number_from_id(count)

    order = Order(
        id=new_id(),
        order_number=ord_num,
        customer_name="Demo Test Customer",
        customer_email="demo.test@example.co.uk",
        product="Broadband Premium",
        quantity=1,
        delivery_address="10 Downing Street, London, SW1A 2AA",
        status="payment",
        current_stage="payment",
        total_amount=49.99,
        created_at=now(),
        updated_at=now(),
        sla_deadline=sla_deadline(24),
        is_demo=True,
    )
    db.add(order)
    db.add(OrderEvent(
        id=new_id(), order_id=order.id, event_type="order_created",
        stage="created", service="OMS",
        description=f"Test order {ord_num} created for Failure Injection Lab.",
        status="success", http_status=201, response_time_ms=80, created_at=now(),
    ))
    db.commit()
    db.refresh(order)
    return serialize_order(order)


@router.post("/process-order/{order_id}")
def process_order_sim(order_id: str, db: Session = Depends(get_db)):
    return advance_order_stage(order_id, db)


@router.post("/run-demo")
def run_demo(payload: DemoRunRequest, db: Session = Depends(get_db)):
    with _demo_lock:
        if _demo_state["status"] == "running":
            raise HTTPException(status_code=409, detail="A guided demo is already running.")
        _demo_state["status"] = "running"
        _demo_state["current_step"] = 0
        _demo_state["order_id"] = None
        _demo_state["incident_id"] = None
        _demo_state["started_at"] = now().isoformat()
        _demo_state["completed_at"] = None
        _demo_state["final_result"] = None
        _demo_state["result"] = {}
        _demo_state.pop("error", None)
        _demo_state["steps"] = [
            {
                "step": num,
                "title": title,
                "description": desc,
                "status": "pending",
                "data": {},
                "timestamp": None,
            }
            for num, title, desc in DEMO_STEP_TEMPLATES
        ]
    t = threading.Thread(
        target=_run_demo_worker,
        args=(payload.payment_outcome, db.get_bind()),
        daemon=True,
    )
    t.start()
    with _demo_lock:
        return dict(_demo_state)


@router.get("/demo-status")
def get_demo_status():
    with _demo_lock:
        return dict(_demo_state)


@router.post("/reset-demo")
def reset_demo():
    with _demo_lock:
        if _demo_state["status"] == "running":
            raise HTTPException(status_code=409, detail="Wait for the current guided demo to finish before resetting its display.")
        _demo_state.update({
            "status": "idle",
            "current_step": 0,
            "steps": [],
            "order_id": None,
            "incident_id": None,
            "started_at": None,
            "completed_at": None,
            "final_result": None,
            "result": {},
        })
        _demo_state.pop("error", None)
        return dict(_demo_state)
