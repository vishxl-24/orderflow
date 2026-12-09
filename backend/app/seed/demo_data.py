"""Seed the database with Telecom & Bandwidth API demo data for OrderFlow Sentinel."""
from __future__ import annotations
import json
import random
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import (
    Order, OrderEvent, Incident, RecoveryAction,
    AuditRecord, CustomerNotification, ServiceHealth, RecoveryPolicy, Feedback,
)
from app.recovery.policies import DEFAULT_POLICIES
from app.utils.helpers import new_id, now


PRODUCTS = [
    ("10DLC A2P Campaign", 29.99),
    ("DID Number Provisioning", 14.99),
    ("SIP Trunk Failover Route", 79.99),
    ("High-MPS Messaging Burst", 149.99),
    ("Webhook DLR Pipeline", 19.99),
]

CUSTOMERS = [
    ("Apex FinTech Alerts", "ops@apexfintech.io", "SUB-ACCT-001"),
    ("Veloce Logistics SMS", "platform@velocelogistics.com", "SUB-ACCT-002"),
    ("NovaHealth Reminders", "infra@novahealth.org", "SUB-ACCT-003"),
    ("MetroRide Dispatch", "sre@metroride.io", "SUB-ACCT-004"),
    ("CloudCart Notifications", "dev@cloudcart.co", "SUB-ACCT-005"),
    ("PulsePay OTP", "alerts@pulsepay.io", "SUB-ACCT-006"),
    ("Skyline Telecom Portal", "noc@skylinetelecom.net", "SUB-ACCT-007"),
    ("Beacon Support Desk", "api@beaconsupport.io", "SUB-ACCT-008"),
    ("Harbor Freight Voice", "voice@harborfreight.co", "SUB-ACCT-009"),
]

STAGES = ["created", "payment", "inventory", "warehouse", "logistics", "provisioning", "completed"]


def _make_dt(days_ago: int = 0, hours_ago: int = 0) -> datetime:
    return now() - timedelta(days=days_ago, hours=hours_ago)


def _j(val) -> str:
    return json.dumps(val)


def seed_database():
    """Idempotent seed – skips if data already exists."""
    db: Session = SessionLocal()
    try:
        if db.query(Order).count() > 0:
            print("Database already seeded. Skipping.")
            return

        print("Seeding Telecom SRE database…")
        _seed_service_health(db)
        _seed_policies(db)
        orders = _seed_orders(db)
        _seed_incidents(db, orders)
        db.commit()
        print("Seeding complete.")
    finally:
        db.close()


def _seed_service_health(db: Session):
    services = [
        ("10dlc_compliance", "online", 72, 0.01),
        ("number_provisioning", "online", 110, 0.02),
        ("carrier_router", "degraded", 215, 0.14),
        ("messaging_gateway", "online", 64, 0.03),
        ("billing_cache", "online", 24, 0.01),
        ("api_gateway", "online", 19, 0.01),
        ("oauth_auth", "online", 45, 0.01),
        ("webhook_consumer", "online", 14, 0.01),
        ("billing_ledger", "online", 55, 0.00),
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


def _seed_orders(db: Session):
    order_specs = [
        (1, 0, 0, "completed", "completed", 6),
        (2, 1, 1, "completed", "completed", 5),
        (3, 2, 2, "completed", "completed", 4),
        (4, 3, 3, "completed", "completed", 3),
        (5, 4, 3, "completed", "completed", 2),
        (6, 5, 0, "completed", "completed", 2),
        (7, 6, 1, "completed", "completed", 1),
        (8, 7, 4, "warehouse", "warehouse", 0),
        (9, 8, 2, "payment", "payment", 0),
    ]

    orders = {}
    for ord_num, cust_idx, prod_idx, status, stage, days_ago in order_specs:
        name, email, sub_acct = CUSTOMERS[cust_idx]
        prod, price = PRODUCTS[prod_idx]
        created = _make_dt(days_ago, random.randint(1, 5))
        o = Order(
            id=new_id(),
            order_number=f"ORD-{ord_num:04d}",
            customer_name=name,
            customer_email=email,
            product=prod,
            quantity=1,
            delivery_address=f"{sub_acct} · US-WEST-1",
            status=status,
            current_stage=stage,
            total_amount=price,
            created_at=created,
            updated_at=_make_dt(max(days_ago - 1, 0)),
            sla_deadline=created + timedelta(hours=24),
            is_demo=False,
        )
        o.metadata_ = _j({"sub_account_id": sub_acct, "provider": "Bandwidth"})
        db.add(o)
        orders[ord_num] = o

    db.flush()
    for ord_num, o in orders.items():
        _add_event(
            db, o, "order_created", "created", "api_gateway",
            f"Telecom workflow {o.order_number} initialized for {o.customer_name}",
            "success", 201, 35, o.created_at,
        )
    db.flush()
    return orders


def _add_event(
    db: Session, order: Order, event_type: str, stage: str, service: str,
    description: str, status: str, http_status: Optional[int],
    response_time_ms: int, created_at: datetime,
):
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


def _seed_incidents(db: Session, orders: dict):
    specs = [
        (
            "INC-0001", orders[1], "10dlc_compliance", "carrier_rejection", "telecom_carrier",
            "high", "resolved", 422, "4720",
            "Carrier rejected SMS with 4720 (unverified 10DLC / landline).",
            "add_to_suppression_list", "preflight_suppression_pipeline", 0.97,
            {"provider_error_code": "4720", "destination_number_masked": "+1415555****", "future_campaigns_skipped": True},
        ),
        (
            "INC-0002", orders[2], "number_provisioning", "number_provisioning_conflict", "telecom_carrier",
            "medium", "resolved", 409, "409",
            "Concurrent DID order triggered HTTP 409 Conflict.",
            "purge_number_cache_and_reprovision", "optimistic_inventory_fallback", 0.96,
            {"npa_nxx": "415-555", "reprovisioned_number": "+14155550111", "silent_fallback_succeeded": True},
        ),
        (
            "INC-0003", orders[3], "carrier_router", "carrier_downstream_failure", "telecom_carrier",
            "high", "resolved", 502, "5601",
            "Upstream carrier switch returned 502 / 5601; failed over to Twilio in 138ms.",
            "failover_secondary_carrier", "multi_carrier_failover", 0.94,
            {"provider_error_code": "5601", "to_carrier": "Twilio", "within_200ms_sla": True},
        ),
        (
            "INC-0004", orders[4], "messaging_gateway", "rate_limit", "rate_limiting",
            "medium", "resolved", 429, "429",
            "Throughput exceeded contracted MPS (HTTP 429); throttled queue with 250ms jitter.",
            "throttle_worker_queue", "rate_limit_retry", 0.98,
            {"retry_after_seconds": 2, "recommended_backoff_ms": 2250},
        ),
        (
            "INC-0005", orders[5], "billing_cache", "threadpool_starvation", "rate_limiting",
            "high", "resolved", 503, "503",
            "Threadpool starvation (HTTP 503); circuit breaker opened and atomic Redis balance cache engaged.",
            "failover_secondary_carrier", "circuit_breaker_balance_cache", 0.95,
            {"error_rate_10s": 0.65, "within_200ms_sla": True},
        ),
        (
            "INC-0006", orders[6], "api_gateway", "schema_mismatch", "payload_auth_integration",
            "medium", "resolved", 415, "415",
            "Missing UTF-8 Content-Type header and non-E.164 phone format (HTTP 415).",
            "validate_payload_schema", "schema_middleware_normalization", 0.97,
            {"raw_phone": "(415) 555-0199", "normalized_e164": "+14155550199", "schema_valid": True},
        ),
        (
            "INC-0007", orders[7], "oauth_auth", "auth_token_expired", "payload_auth_integration",
            "high", "resolved", 401, "401",
            "OAuth bearer token expired mid-batch (HTTP 401); refreshed once via /oauth/token.",
            "rotate_oauth_token", "oauth_auto_refresh", 0.96,
            {"single_replay_authorized": True},
        ),
        (
            "INC-0008", orders[8], "webhook_consumer", "webhook_timeout", "payload_auth_integration",
            "high", "open", 504, "504",
            "Webhook DLR endpoint timed out (HTTP 504) during synchronous DB writes.",
            "scale_webhook_workers", "ingest_and_acknowledge", 0.95,
            {"endpoint": "/webhooks/dlr"},
        ),
        (
            "INC-0009", orders[9], "billing_ledger", "duplicate_billing", "payload_auth_integration",
            "high", "resolved", 409, "DUPLICATE_TX",
            "Retried POST /billing/topup after timeout safely returned original receipt via Idempotency-Key.",
            "enforce_idempotency_key", "deterministic_idempotency", 0.99,
            {"double_billing_prevented": True, "charges_applied": 1},
        ),
    ]

    for idx, (
        inc_num, order, service, ftype, fcat, sev, status, http_st, err_code,
        root_cause, action_type, policy_name, conf, ev_meta
    ) in enumerate(specs, start=1):
        created = _make_dt(max(6 - idx // 2, 0), idx)
        inc = Incident(
            id=new_id(),
            incident_number=inc_num,
            order_id=order.id,
            service=service,
            failure_type=ftype,
            failure_category=fcat,
            severity=sev,
            risk_level="low",
            status=status,
            root_cause=root_cause,
            ai_confidence=conf,
            recommended_action=action_type,
            recovery_policy=policy_name,
            created_at=created,
            updated_at=created,
            resolved_at=created if status == "resolved" else None,
            http_status_code=http_st,
            error_message=f"HTTP {http_st} ({err_code}) on {service}",
            is_demo=False,
        )
        inc.evidence_ = _j({"http_status": http_st, "provider_error_code": err_code, **ev_meta})
        db.add(inc)
        db.flush()

        if status == "resolved":
            ra = RecoveryAction(
                id=new_id(),
                incident_id=inc.id,
                order_id=order.id,
                action_type=action_type,
                description=f"{action_type} executed automatically",
                risk_level="low",
                status="succeeded",
                automatic=True,
                policy_name=policy_name,
                retry_count=1,
                max_retries=2,
                result=root_cause,
                created_at=created,
                executed_at=created,
                completed_at=created,
            )
            ra.metadata_ = _j({
                "automation_eligible": True,
                "verification": {
                    "status": "VERIFIED",
                    "message": f"Verified {action_type}",
                    "actual_evidence": ev_meta,
                    "timestamp": created.isoformat(),
                },
            })
            db.add(ra)
            _add_audit(db, inc.id, order.id, "incident_resolved", f"{inc_num} resolved via {action_type}")
            _add_notif(db, order.id, inc.id, f"Automated SRE remediation succeeded for {order.order_number}.", "success")
            db.add(Feedback(
                id=new_id(),
                incident_id=inc.id,
                diagnosis_correct=True,
                recovery_successful=True,
                notes="Verified automated telecom API remediation.",
                created_at=created,
            ))
        else:
            _add_audit(db, inc.id, order.id, "incident_created", f"{inc_num} detected: {root_cause}")
