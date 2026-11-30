"""Simulation, failure injection, and live guided demo endpoints."""
import json
import threading
import time
from datetime import timedelta
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db, SessionLocal
from app.models import (
    Order, OrderEvent, Incident, RecoveryAction, Approval,
    AuditRecord, CustomerNotification, ServiceHealth, RecoveryPolicy,
)
from app.schemas import InjectFailureRequest
from app.diagnosis.scenarios import SCENARIOS
from app.diagnosis.engine import DiagnosisEngine
from app.utils.helpers import new_id, now, sla_deadline, order_number_from_id, incident_number_from_id
from app.api.serializers import serialize_order, serialize_incident, serialize_event
from app.api.orders import process_order as advance_order_stage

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
}

DEMO_STEP_TEMPLATES = [
    (1, "Create Broadband Order", "Creating a new Broadband Premium order in OMS..."),
    (2, "Inject Payment Timeout (HTTP 504)", "Simulating HTTP 504 Gateway Timeout from Payment service..."),
    (3, "Detect Failure", "Sentinel detects timeout and creates incident alert..."),
    (4, "AI / Rule-Based Diagnosis", "Diagnosing root cause from order timeline and service health..."),
    (5, "Policy Evaluation", "Evaluating Intelligent Recovery Orchestrator policy (Medium Risk)..."),
    (6, "Verify Payment Status", "Checking payment provider ledger before retrying charge..."),
    (7, "Execute Reconciliation", "Payment already confirmed! Reconciling order without duplicate charge..."),
    (8, "Verify Business Outcome", "Confirming order advances safely to Inventory stage..."),
    (9, "Customer Notification", "Sending confirmation update to customer..."),
    (10, "Audit & Learning Record", "Recording verified outcome and audit trail..."),
]


def _run_demo_worker():
    db = SessionLocal()
    try:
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

        # Step 1: Create broadband order
        update_step(1, "running")
        time.sleep(0.8)
        count = db.query(Order).count() + 1
        ord_num = order_number_from_id(count)
        while db.query(Order).filter(Order.order_number == ord_num).first():
            count += 1
            ord_num = order_number_from_id(count)

        order = Order(
            id=new_id(),
            order_number=ord_num,
            customer_name="Alex Mercer (Live Demo)",
            customer_email="alex.mercer@demo.co.uk",
            product="Broadband Premium",
            quantity=1,
            delivery_address="221B Baker Street, London, NW1 6XE",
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
            description=f"Demo order {ord_num} created for Broadband Premium.",
            status="success", http_status=201, response_time_ms=70, created_at=now(),
        ))
        db.commit()
        with _demo_lock:
            _demo_state["order_id"] = order.id
        update_step(1, "completed", f"Created order {ord_num} (Broadband Premium, £49.99).", {"order_number": ord_num})

        # Step 2: Inject HTTP 504 Payment Timeout
        update_step(2, "running")
        time.sleep(0.8)
        db.add(OrderEvent(
            id=new_id(), order_id=order.id, event_type="payment_timeout",
            stage="payment", service="Payment",
            description="HTTP 504 Gateway Timeout after 30,000ms waiting for Payment Gateway.",
            status="failure", http_status=504, response_time_ms=30012, created_at=now(),
        ))
        order.status = "failed"
        order.updated_at = now()
        db.commit()
        update_step(2, "completed", f"Injected HTTP 504 Payment Timeout on {ord_num}.")

        # Step 3: Detect failure
        update_step(3, "running")
        time.sleep(0.8)
        inc_count = db.query(Incident).count() + 1
        inc_num = incident_number_from_id(inc_count)
        while db.query(Incident).filter(Incident.incident_number == inc_num).first():
            inc_count += 1
            inc_num = incident_number_from_id(inc_count)

        inc = Incident(
            id=new_id(), incident_number=inc_num, order_id=order.id,
            service="Payment", failure_type="timeout", failure_category="technical",
            severity="high", risk_level="medium", status="open",
            http_status_code=504,
            error_message="HTTP 504 Gateway Timeout from Payment Service",
            created_at=now(), updated_at=now(), is_demo=True,
        )
        db.add(inc)
        db.commit()
        with _demo_lock:
            _demo_state["incident_id"] = inc.id
        update_step(3, "completed", f"Incident {inc_num} created for {ord_num} (Payment Timeout).", {"incident_number": inc_num})

        # Step 4: Diagnose
        update_step(4, "running")
        time.sleep(0.8)
        inc.status = "diagnosing"
        inc.root_cause = "Payment response timed out. Transaction outcome is uncertain."
        inc.ai_confidence = 0.91
        inc.recommended_action = "verify_payment_status"
        inc.recovery_policy = "payment_reconciliation"
        inc.evidence = {
            "http_status": 504,
            "response_time_ms": 30012,
            "service": "Payment",
            "stage": "payment",
        }
        inc.updated_at = now()
        db.commit()
        update_step(4, "completed", "Root cause: Payment response timed out. Transaction outcome is uncertain (91% confidence).")

        # Step 5: Policy evaluation
        update_step(5, "running")
        time.sleep(0.8)
        ra = RecoveryAction(
            id=new_id(), incident_id=inc.id, order_id=order.id,
            action_type="verify_payment_status",
            description="Verify payment provider ledger before retrying charge",
            risk_level="medium", status="executing", automatic=True,
            policy_name="payment_reconciliation", max_retries=2,
            created_at=now(), executed_at=now(),
        )
        db.add(ra)
        inc.status = "recovering"
        db.commit()
        update_step(5, "completed", "Policy: Medium Risk → Payment Reconciliation (never blindly retry payment).")

        # Step 6: Simulated payment status check
        update_step(6, "running")
        time.sleep(0.8)
        update_step(6, "completed", "Payment ledger checked: Transaction TXN-98412 is already PAID. Duplicate charge prevented.")

        # Step 7: Reconciliation
        update_step(7, "running")
        time.sleep(0.8)
        ra.status = "succeeded"
        ra.result = "Payment reconciled without charging customer again."
        ra.completed_at = now()
        db.add(OrderEvent(
            id=new_id(), order_id=order.id, event_type="payment_reconciled",
            stage="payment", service="Payment",
            description="Payment reconciled via ledger verification. No duplicate charge.",
            status="success", http_status=200, response_time_ms=140, created_at=now(),
        ))
        db.commit()
        update_step(7, "completed", "Reconciled payment on order without duplicate charge.")

        # Step 8: Verification
        update_step(8, "running")
        time.sleep(0.8)
        order.current_stage = "inventory"
        order.status = "inventory"
        order.updated_at = now()
        inc.status = "resolved"
        inc.resolved_at = now()
        inc.updated_at = now()
        db.add(OrderEvent(
            id=new_id(), order_id=order.id, event_type="stage_inventory",
            stage="inventory", service="Inventory",
            description=f"Order {ord_num} verified and moved to Inventory stage.",
            status="success", http_status=200, response_time_ms=95, created_at=now(),
        ))
        db.commit()
        update_step(8, "completed", f"Outcome verified: {ord_num} moved to Inventory stage. Incident {inc_num} resolved.")

        # Step 9: Customer notification
        update_step(9, "running")
        time.sleep(0.7)
        db.add(CustomerNotification(
            id=new_id(), order_id=order.id, incident_id=inc.id,
            message="Your payment has been confirmed and your order is now processing.",
            type="success", created_at=now(),
        ))
        db.commit()
        update_step(9, "completed", "Customer notified: 'Your payment has been confirmed and your order is now processing.'")

        # Step 10: Audit
        update_step(10, "running")
        time.sleep(0.7)
        db.add(AuditRecord(
            id=new_id(), incident_id=inc.id, order_id=order.id,
            action="demo_recovery_completed", actor="system",
            description=f"Guided demo completed: {inc_num} auto-reconciled & verified on {ord_num}.",
            created_at=now(),
        ))
        db.commit()
        update_step(10, "completed", "Audit trail recorded. Self-healing cycle complete!")

        with _demo_lock:
            _demo_state["status"] = "completed"
            _demo_state["completed_at"] = now().isoformat()
    except Exception as exc:
        with _demo_lock:
            _demo_state["status"] = "failed"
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
    }
    return SCENARIOS + [extra]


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
        if existing:
            continue

        event = OrderEvent(
            id=new_id(),
            order_id=order.id,
            event_type=failure_type,
            stage=order.current_stage,
            service="OMS",
            description=f"Sentinel detected {failure_type.replace('_', ' ')} for {order.order_number}.",
            status="failure",
            created_at=current_time,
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
            recommended_action="escalate_sla_breach" if failure_type == "sla_breach" else "reconcile_warehouse_event",
            recovery_policy="sla_escalation" if failure_type == "sla_breach" else "order_delay_recovery",
            error_message=f"Automated monitoring detected {failure_type}.",
            created_at=current_time,
            updated_at=current_time,
        )
        incident.evidence = {
            "current_stage": order.current_stage,
            "updated_at": order.updated_at.isoformat() if order.updated_at else None,
            "sla_deadline": order.sla_deadline.isoformat() if order.sla_deadline else None,
            "detection": "scheduled_sla_scan",
        }
        order.status = "on_hold"
        order.updated_at = current_time
        db.add(incident)
        db.add(AuditRecord(
            id=new_id(),
            incident_id=incident.id,
            order_id=order.id,
            action="sla_failure_detected",
            actor="system",
            description=f"Detected {failure_type} for order {order.order_number}.",
            created_at=current_time,
        ))
        created.append(incident)

    db.commit()
    return {
        "detected": len(created),
        "incidents": [serialize_incident(incident, include_order=True) for incident in created],
    }


@router.post("/inject-failure")
def inject_failure(payload: InjectFailureRequest, db: Session = Depends(get_db)):
    order = db.query(Order).filter(Order.id == payload.order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status == "completed":
        raise HTTPException(status_code=409, detail="Cannot inject a failure into a completed order.")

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
        created_at=now(),
        metadata_=json.dumps(
            {"retry_after_seconds": payload.retry_after_seconds}
            if payload.failure_type == "rate_limit"
            else {}
        ),
    )
    db.add(ev)

    # Update order status
    order.status = "on_hold" if payload.failure_type in ("business_rejection", "duplicate_order", "sla_breach") else "failed"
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
        evidence_=json.dumps(diag.evidence),
        ai_confidence=diag.confidence,
        recommended_action=diag.recommended_action,
        recovery_policy=diag.recovery_policy,
        http_status_code=payload.http_status,
        error_message=payload.description or f"Simulated {payload.failure_type} on {payload.service}",
        created_at=now(),
        updated_at=now(),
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
        created_at=now(),
    ))
    db.commit()
    db.refresh(inc)
    db.refresh(order)

    return {"incident": serialize_incident(inc, include_order=True), "order": serialize_order(order)}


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
def run_demo():
    with _demo_lock:
        _demo_state["status"] = "running"
        _demo_state["current_step"] = 0
        _demo_state["order_id"] = None
        _demo_state["incident_id"] = None
        _demo_state["started_at"] = now().isoformat()
        _demo_state["completed_at"] = None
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
    t = threading.Thread(target=_run_demo_worker, daemon=True)
    t.start()
    with _demo_lock:
        return dict(_demo_state)


@router.get("/demo-status")
def get_demo_status():
    with _demo_lock:
        return dict(_demo_state)
