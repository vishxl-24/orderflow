"""Seed the database with demo data for OrderFlow Sentinel."""
from __future__ import annotations
import json
import random
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import (
    Order, OrderEvent, Incident, RecoveryAction, Approval,
    AuditRecord, CustomerNotification, ServiceHealth, RecoveryPolicy, Feedback,
)
from app.recovery.policies import DEFAULT_POLICIES
from app.utils.helpers import new_id, now, sla_deadline


# ---------------------------------------------------------------------------
# Products
# ---------------------------------------------------------------------------
PRODUCTS = [
    ("Broadband Starter", 29.99),
    ("Broadband Premium", 49.99),
    ("Wi-Fi Router", 79.99),
    ("Smart Home Bundle", 149.99),
    ("Fibre Booster", 19.99),
]

# ---------------------------------------------------------------------------
# UK Customers
# ---------------------------------------------------------------------------
CUSTOMERS = [
    ("James Whitfield", "james.whitfield@email.co.uk", "14 Birchwood Lane, Manchester, M14 5QR"),
    ("Sophie Hargreaves", "s.hargreaves@gmail.com", "7 Oakfield Road, Bristol, BS6 2QZ"),
    ("Liam Patel", "liam.patel@outlook.com", "23 Elm Street, Birmingham, B15 1QT"),
    ("Emily Thompson", "emily.t@hotmail.co.uk", "9 Rose Avenue, Leeds, LS2 9HF"),
    ("Oliver Bennett", "o.bennett@email.co.uk", "52 Victoria Terrace, Edinburgh, EH1 2BJ"),
    ("Charlotte Davies", "c.davies@gmail.com", "3 Maple Drive, Cardiff, CF24 3QP"),
    ("Noah Williams", "n.williams@outlook.com", "17 Chestnut Close, Liverpool, L18 1LD"),
    ("Amelia Johnson", "a.johnson@email.co.uk", "88 Park Lane, London, W1K 7TN"),
    ("Harry Evans", "harry.e@hotmail.co.uk", "6 Poplar Row, Nottingham, NG1 5AS"),
    ("Isabella Clarke", "i.clarke@gmail.com", "31 Willow Way, Sheffield, S1 2GG"),
    ("George Wilson", "g.wilson@email.co.uk", "45 Cedar Close, Newcastle, NE1 4QL"),
    ("Mia Moore", "mia.m@outlook.com", "12 Birch Lane, Leicester, LE1 6QD"),
    ("Jack Taylor", "jack.t@email.co.uk", "77 Elm Avenue, Southampton, SO14 7FH"),
    ("Poppy Anderson", "p.anderson@gmail.com", "19 Ash Street, Plymouth, PL4 6RF"),
    ("Ethan Martin", "e.martin@hotmail.co.uk", "5 Oak Row, Brighton, BN1 3QZ"),
]

STAGES = ["created", "payment", "inventory", "warehouse", "logistics", "provisioning", "completed"]


def _make_dt(days_ago: int = 0, hours_ago: int = 0) -> datetime:
    return datetime.utcnow() - timedelta(days=days_ago, hours=hours_ago)


def _j(val) -> str:
    return json.dumps(val)


def seed_database():
    """Idempotent seed – skips if data already exists."""
    db: Session = SessionLocal()
    try:
        # Idempotency check
        if db.query(Order).count() > 0:
            print("Database already seeded. Skipping.")
            return

        print("Seeding database…")
        _seed_service_health(db)
        _seed_policies(db)
        orders = _seed_orders(db)
        _seed_incidents(db, orders)
        db.commit()
        print("Seeding complete.")
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Service Health
# ---------------------------------------------------------------------------

def _seed_service_health(db: Session):
    services = [
        ("OMS",          "online",   85,  0.01),
        ("Payment",      "online",   210, 0.03),
        ("Inventory",    "degraded", 450, 0.12),
        ("Warehouse",    "online",   120, 0.02),
        ("Logistics",    "online",   95,  0.01),
        ("Provisioning", "online",   180, 0.02),
    ]
    for name, status, rt, er in services:
        sh = ServiceHealth(
            id=new_id(),
            service_name=name,
            status=status,
            response_time_ms=rt,
            error_rate=er,
            last_checked=now(),
        )
        sh.metadata_ = _j({})
        db.add(sh)
    db.flush()


# ---------------------------------------------------------------------------
# Policies
# ---------------------------------------------------------------------------

def _seed_policies(db: Session):
    for p in DEFAULT_POLICIES:
        policy = RecoveryPolicy(
            id=new_id(),
            name=p["name"],
            failure_type=p["failure_type"],
            risk_level=p["risk_level"],
            auto_recover=p["auto_recover"],
            max_retries=p["max_retries"],
            retry_delay_seconds=p["retry_delay_seconds"],
            backoff_multiplier=p["backoff_multiplier"],
            confidence_threshold=p["confidence_threshold"],
            require_approval=p["require_approval"],
            sla_threshold_minutes=p["sla_threshold_minutes"],
            enabled=p["enabled"],
            description=p["description"],
            created_at=_make_dt(30),
            updated_at=_make_dt(0),
        )
        db.add(policy)
    db.flush()


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------

def _seed_orders(db: Session):
    order_specs = [
        # (ord_num, customer_idx, product_idx, status, stage, days_ago)
        (1,  0,  0, "completed",        "completed",    14),
        (2,  1,  2, "completed",        "completed",    10),
        (3,  2,  1, "completed",        "completed",    8),
        (4,  3,  3, "completed",        "completed",    6),
        (5,  4,  0, "on_hold",          "warehouse",    5),
        (6,  5,  4, "completed",        "completed",    4),
        (7,  6,  1, "on_hold",          "logistics",    7),
        (8,  7,  2, "inventory",        "inventory",    2),
        (9,  8,  3, "on_hold",          "logistics",    3),
        (10, 9,  0, "completed",        "completed",    1),
        (11, 10, 4, "payment",          "payment",      1),
        (12, 11, 1, "completed",        "completed",    0),
        (13, 12, 0, "on_hold",          "created",      0),
        (14, 13, 2, "provisioning",     "provisioning", 0),
        (15, 14, 3, "diagnosing",       "inventory",    0),
    ]

    orders = {}
    for ord_num, cust_idx, prod_idx, status, stage, days_ago in order_specs:
        name, email, addr = CUSTOMERS[cust_idx]
        prod, price = PRODUCTS[prod_idx]
        qty = random.randint(1, 2)
        created = _make_dt(days_ago, random.randint(0, 6))
        sla = created + timedelta(hours=48)

        o = Order(
            id=new_id(),
            order_number=f"ORD-{ord_num:04d}",
            customer_name=name,
            customer_email=email,
            product=prod,
            quantity=qty,
            delivery_address=addr,
            status=status,
            current_stage=stage,
            total_amount=round(price * qty, 2),
            created_at=created,
            updated_at=_make_dt(max(days_ago - 1, 0)),
            sla_deadline=sla,
            is_demo=False,
        )
        o.metadata_ = _j({"source": "web", "promo_code": None})
        db.add(o)
        orders[ord_num] = o

    db.flush()

    # Add events for each order
    for ord_num, o in orders.items():
        _add_order_events(db, o, ord_num)

    db.flush()
    return orders


def _add_order_events(db: Session, order: Order, ord_num: int):
    base = order.created_at
    stages_done = STAGES[:STAGES.index(order.current_stage) + 1] if order.current_stage in STAGES else STAGES[:1]

    for i, stage in enumerate(stages_done):
        status = "success" if order.status not in ("failed", "on_hold") or stage != order.current_stage else "failure"
        # Special cases for failed orders
        if ord_num == 1 and stage == "payment":
            status = "failure"
            _add_event(db, order, "api_call", stage, "Payment", f"Payment API returned HTTP 504 Gateway Timeout", status, 504, 30000, base + timedelta(hours=i))
            _add_event(db, order, "reconciliation", stage, "Payment", "Payment reconciliation: charge confirmed in ledger", "success", 200, 450, base + timedelta(hours=i, minutes=5))
        elif ord_num == 3 and stage == "inventory":
            status = "failure"
            _add_event(db, order, "api_call", stage, "Inventory", "Inventory check failed: HTTP 503 Service Unavailable", status, 503, 5000, base + timedelta(hours=i))
            _add_event(db, order, "retry", stage, "Inventory", "Retry 1: HTTP 503 — waiting 5s", "failure", 503, 5100, base + timedelta(hours=i, minutes=1))
            _add_event(db, order, "retry", stage, "Inventory", "Retry 2: HTTP 200 — inventory confirmed", "success", 200, 320, base + timedelta(hours=i, minutes=2))
        else:
            svc = {
                "created": "OMS", "payment": "Payment", "inventory": "Inventory",
                "warehouse": "Warehouse", "logistics": "Logistics",
                "provisioning": "Provisioning", "completed": "OMS",
            }.get(stage, "OMS")
            _add_event(db, order, "stage_transition", stage, svc,
                       f"Order {order.order_number} reached {stage} stage", status,
                       200 if status == "success" else 500,
                       random.randint(80, 400), base + timedelta(hours=i))

    db.flush()


def _add_event(db: Session, order: Order, event_type: str, stage: str, service: str,
               description: str, status: str, http_status: Optional[int],
               response_time_ms: int, created_at: datetime):
    ev = OrderEvent(
        id=new_id(),
        order_id=order.id,
        event_type=event_type,
        stage=stage,
        service=service,
        description=description,
        status=status,
        http_status=http_status,
        response_time_ms=response_time_ms,
        created_at=created_at,
    )
    ev.metadata_ = _j({})
    db.add(ev)


# ---------------------------------------------------------------------------
# Incidents
# ---------------------------------------------------------------------------

def _seed_incidents(db: Session, orders: dict):
    _inc_payment_timeout(db, orders[1])      # INC-0001 resolved
    _inc_inventory_503(db, orders[3])        # INC-0002 resolved
    _inc_missing_warehouse(db, orders[5])    # INC-0003 recovering
    _inc_sla_breach(db, orders[7])           # INC-0004 escalated
    _inc_invalid_address(db, orders[9])      # INC-0005 pending_approval
    _inc_rate_limit(db, orders[11])          # INC-0006 open
    _inc_duplicate_order(db, orders[13])     # INC-0007 pending_approval
    _inc_unknown_failure(db, orders[15])     # INC-0008 diagnosing
    db.flush()


def _add_audit(db, incident_id, order_id, action, description, actor="system", meta=None):
    a = AuditRecord(
        id=new_id(), incident_id=incident_id, order_id=order_id,
        action=action, actor=actor, description=description, created_at=now(),
    )
    a.metadata_ = _j(meta or {})
    db.add(a)


def _add_notif(db, order_id, incident_id, message, ntype="info"):
    n = CustomerNotification(
        id=new_id(), order_id=order_id, incident_id=incident_id,
        message=message, type=ntype, created_at=now(), is_read=False,
    )
    db.add(n)


# INC-0001: Payment Timeout – resolved
def _inc_payment_timeout(db, order):
    inc = Incident(
        id=new_id(), incident_number="INC-0001", order_id=order.id,
        service="Payment", failure_type="timeout", failure_category="technical",
        severity="high", risk_level="medium", status="resolved",
        root_cause="Payment API timed out before returning a response. Transaction outcome was uncertain.",
        ai_confidence=0.91,
        recommended_action="verify_payment_status",
        recovery_policy="payment_reconciliation",
        created_at=_make_dt(14, 2), updated_at=_make_dt(14, 1),
        resolved_at=_make_dt(14, 1), http_status_code=504,
        error_message="Gateway Timeout — no response from payment processor within 30s",
        is_demo=False,
    )
    inc.evidence_ = _j({
        "http_status": 504, "timeout_seconds": 30,
        "payment_provider": "StripeSimulated",
        "ledger_check": "charge_confirmed",
    })
    db.add(inc)
    db.flush()

    ra = RecoveryAction(
        id=new_id(), incident_id=inc.id, order_id=order.id,
        action_type="verify_payment_status",
        description="Verify payment status with payment provider ledger",
        risk_level="medium", status="succeeded", automatic=True,
        policy_name="payment_reconciliation",
        retry_count=1, max_retries=1,
        result="Payment verification complete. Status: confirmed.",
        created_at=_make_dt(14, 2), executed_at=_make_dt(14, 1, ), completed_at=_make_dt(14, 1),
    )
    ra.metadata_ = _j({"payment_status": "confirmed", "ledger_checked": True})
    db.add(ra)

    _add_audit(db, inc.id, order.id, "incident_created", "INC-0001 created: payment timeout detected")
    _add_audit(db, inc.id, order.id, "diagnosis_run", "DiagnosisEngine: timeout/payment/medium-risk (confidence 0.91)")
    _add_audit(db, inc.id, order.id, "recovery_executed", "verify_payment_status executed — charge confirmed")
    _add_audit(db, inc.id, order.id, "incident_resolved", "INC-0001 resolved automatically")
    _add_notif(db, order.id, inc.id,
               f"Great news! Your payment for order {order.order_number} has been confirmed and your order is now processing.",
               "success")
    fb = Feedback(id=new_id(), incident_id=inc.id, diagnosis_correct=True, recovery_successful=True,
                  notes="Automated resolution worked perfectly.", created_at=_make_dt(13))
    db.add(fb)


# INC-0002: Inventory 503 – resolved
def _inc_inventory_503(db, order):
    inc = Incident(
        id=new_id(), incident_number="INC-0002", order_id=order.id,
        service="Inventory", failure_type="api_error", failure_category="technical",
        severity="medium", risk_level="low", status="resolved",
        root_cause="Inventory service temporarily unavailable (HTTP 503).",
        ai_confidence=0.95, recommended_action="retry_with_backoff",
        recovery_policy="bounded_retry",
        created_at=_make_dt(8, 3), updated_at=_make_dt(8, 2),
        resolved_at=_make_dt(8, 2), http_status_code=503,
        error_message="Service Unavailable",
        is_demo=False,
    )
    inc.evidence_ = _j({"http_status": 503, "retries": 2, "total_wait_seconds": 15})
    db.add(inc)
    db.flush()

    ra = RecoveryAction(
        id=new_id(), incident_id=inc.id, order_id=order.id,
        action_type="bounded_retry_inventory",
        description="Bounded retry with exponential backoff",
        risk_level="low", status="succeeded", automatic=True,
        policy_name="bounded_retry", retry_count=2, max_retries=3,
        result="Inventory check succeeded on attempt 2/3.",
        created_at=_make_dt(8, 3), executed_at=_make_dt(8, 2), completed_at=_make_dt(8, 2),
    )
    ra.metadata_ = _j({"attempts": 2, "max_retries": 3})
    db.add(ra)

    _add_audit(db, inc.id, order.id, "incident_created", "INC-0002 created: inventory 503")
    _add_audit(db, inc.id, order.id, "recovery_executed", "Bounded retry: 2 attempts, resolved")
    _add_audit(db, inc.id, order.id, "incident_resolved", "INC-0002 auto-resolved")
    _add_notif(db, order.id, inc.id,
               f"Your order {order.order_number} is back on track after a brief inventory system hiccup.",
               "info")
    fb = Feedback(id=new_id(), incident_id=inc.id, diagnosis_correct=True, recovery_successful=True,
                  notes="Quick auto-recovery, no customer impact.", created_at=_make_dt(7))
    db.add(fb)


# INC-0003: Missing Warehouse Event – recovering
def _inc_missing_warehouse(db, order):
    inc = Incident(
        id=new_id(), incident_number="INC-0003", order_id=order.id,
        service="Warehouse", failure_type="missing_event", failure_category="operational",
        severity="medium", risk_level="medium", status="recovering",
        root_cause="No warehouse acknowledgement event received within expected window.",
        ai_confidence=0.87, recommended_action="reconcile_warehouse_event",
        recovery_policy="event_replay",
        created_at=_make_dt(5, 4), updated_at=_make_dt(0, 1),
        http_status_code=None, error_message="Missing warehouse.ack event after 10 minutes",
        is_demo=False,
    )
    inc.evidence_ = _j({"expected_event": "warehouse.ack", "wait_minutes": 10, "queue": "warehouse.events"})
    db.add(inc)
    db.flush()

    ra = RecoveryAction(
        id=new_id(), incident_id=inc.id, order_id=order.id,
        action_type="reconcile_warehouse_event",
        description="Replay warehouse event to unblock order pipeline",
        risk_level="medium", status="executing", automatic=True,
        policy_name="event_replay", retry_count=1, max_retries=2,
        created_at=_make_dt(5, 3), executed_at=_make_dt(0, 1),
    )
    ra.metadata_ = _j({"event_replayed": False, "in_progress": True})
    db.add(ra)

    _add_audit(db, inc.id, order.id, "incident_created", "INC-0003 created: missing warehouse event")
    _add_audit(db, inc.id, order.id, "recovery_started", "Event replay initiated for warehouse.ack")


# INC-0004: SLA Breach – escalated
def _inc_sla_breach(db, order):
    inc = Incident(
        id=new_id(), incident_number="INC-0004", order_id=order.id,
        service="OMS", failure_type="sla_breach", failure_category="operational",
        severity="high", risk_level="medium", status="escalated",
        root_cause="Order exceeded SLA deadline of 48 hours without reaching completed state.",
        ai_confidence=0.98, recommended_action="escalate_sla_breach",
        recovery_policy="sla_escalation",
        created_at=_make_dt(5, 2), updated_at=_make_dt(0, 2),
        http_status_code=None, error_message="SLA deadline passed — order still in logistics stage",
        is_demo=False,
    )
    inc.evidence_ = _j({"sla_deadline": str(_make_dt(5)), "hours_overdue": 5, "current_stage": "logistics"})
    db.add(inc)
    db.flush()

    ra = RecoveryAction(
        id=new_id(), incident_id=inc.id, order_id=order.id,
        action_type="escalate_sla_breach",
        description="Escalate SLA breach to operations team",
        risk_level="medium", status="succeeded", automatic=False,
        policy_name="sla_escalation", retry_count=0, max_retries=0,
        result="SLA breach escalated to operations team for ORD-0007.",
        created_at=_make_dt(5, 2), executed_at=_make_dt(5, 1), completed_at=_make_dt(5, 1),
    )
    ra.metadata_ = _j({"escalation_team": "operations", "priority": "high"})
    db.add(ra)

    _add_audit(db, inc.id, order.id, "incident_created", "INC-0004 created: SLA breach")
    _add_audit(db, inc.id, order.id, "escalation_created", "Escalated to operations team", actor="system")
    _add_notif(db, order.id, inc.id,
               f"We apologise for the delay with order {order.order_number}. Our team is investigating urgently.",
               "warning")


# INC-0005: Invalid Address – pending_approval
def _inc_invalid_address(db, order):
    inc = Incident(
        id=new_id(), incident_number="INC-0005", order_id=order.id,
        service="Logistics", failure_type="business_rejection", failure_category="business",
        severity="high", risk_level="high", status="pending_approval",
        root_cause="Logistics provider rejected the delivery address as unserviceable.",
        ai_confidence=0.93, recommended_action="request_customer_correction",
        recovery_policy="customer_correction",
        created_at=_make_dt(3, 1), updated_at=_make_dt(3, 0),
        http_status_code=422, error_message="Unprocessable Entity: address not in serviceable zone",
        is_demo=False,
    )
    inc.evidence_ = _j({"http_status": 422, "rejected_address": order.delivery_address, "provider": "LogisticsAPI"})
    db.add(inc)
    db.flush()

    ra = RecoveryAction(
        id=new_id(), incident_id=inc.id, order_id=order.id,
        action_type="request_customer_correction",
        description="Request customer to provide a corrected delivery address",
        risk_level="high", status="pending", automatic=False,
        policy_name="customer_correction", retry_count=0, max_retries=0,
        created_at=_make_dt(3, 1),
    )
    ra.metadata_ = _j({"correction_type": "address"})
    db.add(ra)
    db.flush()

    appr = Approval(
        id=new_id(), incident_id=inc.id, recovery_action_id=ra.id, order_id=order.id,
        proposed_action="request_customer_correction",
        reason="High-risk business rejection — human must approve before contacting customer.",
        risk_level="high", status="pending",
        created_at=_make_dt(3, 1),
    )
    appr.evidence_ = _j({"rejected_address": order.delivery_address, "http_status": 422})
    db.add(appr)

    _add_audit(db, inc.id, order.id, "incident_created", "INC-0005 created: invalid address rejection")
    _add_audit(db, inc.id, order.id, "approval_requested", "Approval requested for customer address correction")


# INC-0006: Rate Limit – open
def _inc_rate_limit(db, order):
    inc = Incident(
        id=new_id(), incident_number="INC-0006", order_id=order.id,
        service="Payment", failure_type="rate_limit", failure_category="technical",
        severity="low", risk_level="low", status="open",
        root_cause="Payment API rate limit exceeded (HTTP 429 Too Many Requests).",
        ai_confidence=0.97, recommended_action="rate_limit_backoff",
        recovery_policy="rate_limit_retry",
        created_at=_make_dt(0, 1), updated_at=_make_dt(0, 1),
        http_status_code=429, error_message="Too Many Requests — Retry-After: 10s",
        is_demo=False,
    )
    inc.evidence_ = _j({"http_status": 429, "retry_after_seconds": 10, "rate_limit_window": "60s"})
    db.add(inc)
    db.flush()

    _add_audit(db, inc.id, order.id, "incident_created", "INC-0006 created: rate limit 429")


# INC-0007: Duplicate Order – pending_approval
def _inc_duplicate_order(db, order):
    inc = Incident(
        id=new_id(), incident_number="INC-0007", order_id=order.id,
        service="OMS", failure_type="duplicate_order", failure_category="business",
        severity="high", risk_level="high", status="pending_approval",
        root_cause="Duplicate order detected matching ORD-0012 on customer, product and time window.",
        ai_confidence=0.88, recommended_action="duplicate_order_check",
        recovery_policy="duplicate_resolution",
        created_at=_make_dt(0, 2), updated_at=_make_dt(0, 1),
        http_status_code=None, error_message="Duplicate order: matches ORD-0012 within 1-hour window",
        is_demo=False,
    )
    inc.evidence_ = _j({
        "original_order": "ORD-0012",
        "duplicate_order": "ORD-0013",
        "match_fields": ["customer_email", "product", "quantity"],
        "window_minutes": 60,
    })
    db.add(inc)
    db.flush()

    ra = RecoveryAction(
        id=new_id(), incident_id=inc.id, order_id=order.id,
        action_type="duplicate_order_check",
        description="Human review — cancel duplicate or fulfil both orders",
        risk_level="high", status="pending", automatic=False,
        policy_name="duplicate_resolution", retry_count=0, max_retries=0,
        created_at=_make_dt(0, 2),
    )
    ra.metadata_ = _j({"original": "ORD-0012", "duplicate": "ORD-0013"})
    db.add(ra)
    db.flush()

    appr = Approval(
        id=new_id(), incident_id=inc.id, recovery_action_id=ra.id, order_id=order.id,
        proposed_action="duplicate_order_check",
        reason="Duplicate order detected — business decision required.",
        risk_level="high", status="pending",
        created_at=_make_dt(0, 2),
    )
    appr.evidence_ = _j({"original": "ORD-0012", "duplicate": "ORD-0013"})
    db.add(appr)

    _add_audit(db, inc.id, order.id, "incident_created", "INC-0007 created: duplicate order detected")
    _add_audit(db, inc.id, order.id, "approval_requested", "Approval requested for duplicate resolution")


# INC-0008: Unknown API Failure – diagnosing
def _inc_unknown_failure(db, order):
    inc = Incident(
        id=new_id(), incident_number="INC-0008", order_id=order.id,
        service="Inventory", failure_type="unknown", failure_category="technical",
        severity="high", risk_level="high", status="diagnosing",
        root_cause="",
        ai_confidence=0.0, recommended_action="",
        recovery_policy="",
        created_at=_make_dt(0, 0), updated_at=_make_dt(0, 0),
        http_status_code=500, error_message="Internal Server Error — unexpected response from Inventory service",
        is_demo=False,
    )
    inc.evidence_ = _j({"http_status": 500, "raw_error": "Internal Server Error", "service": "Inventory"})
    db.add(inc)
    db.flush()

    _add_audit(db, inc.id, order.id, "incident_created", "INC-0008 created: unknown inventory failure — awaiting diagnosis")
