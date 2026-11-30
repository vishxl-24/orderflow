"""Pre-defined simulation scenarios for demo / testing purposes."""
from __future__ import annotations
from typing import Any, Dict, List

SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "A",
        "name": "Payment Timeout (HTTP 504)",
        "description": (
            "The payment gateway returns a 504 Gateway Timeout. The charge status is "
            "unknown — the system must reconcile before proceeding."
        ),
        "failure_type": "timeout",
        "service": "payment",
        "severity": "high",
        "http_status": 504,
        "risk_level": "medium",
        "recovery_policy": "payment_reconciliation",
        "recommended_action": "verify_payment_status",
        "demo_steps": [
            "Order reaches payment stage",
            "Payment API call times out after 30s",
            "Sentinel detects no payment event within SLA window",
            "DiagnosisEngine classifies: timeout / payment / medium risk",
            "RecoveryOrchestrator: verify_payment_status (conditional)",
            "Simulated payment check: charge already applied",
            "RecoveryOrchestrator: reconcile — mark payment as confirmed",
            "Order advances to inventory stage",
            "Customer notification: 'Payment confirmed, order processing'",
            "Audit record created",
        ],
    },
    {
        "id": "B",
        "name": "Inventory Service Unavailable (HTTP 503)",
        "description": (
            "Inventory service is temporarily down. A bounded retry with exponential "
            "backoff is safe — no side-effects have occurred."
        ),
        "failure_type": "api_error",
        "service": "inventory",
        "severity": "medium",
        "http_status": 503,
        "risk_level": "low",
        "recovery_policy": "bounded_retry",
        "recommended_action": "retry_with_backoff",
        "demo_steps": [
            "Order reaches inventory stage",
            "Inventory API returns 503 Service Unavailable",
            "Sentinel creates incident INC-XXXX",
            "DiagnosisEngine: api_error / inventory / low risk",
            "RecoveryOrchestrator: auto-recover (low risk, high confidence)",
            "Execute bounded_retry_inventory",
            "Retry 1: 503 — wait 5s",
            "Retry 2: 200 — inventory confirmed",
            "Order advances to warehouse stage",
            "Audit: 2 retries, resolved automatically",
        ],
    },
    {
        "id": "C",
        "name": "Missing Warehouse Event",
        "description": (
            "No warehouse acknowledgement received within 10 minutes. Likely a "
            "message-queue delivery failure."
        ),
        "failure_type": "missing_event",
        "service": "warehouse",
        "severity": "medium",
        "http_status": None,
        "risk_level": "medium",
        "recovery_policy": "event_replay",
        "recommended_action": "reconcile_warehouse_event",
        "demo_steps": [
            "Order stuck at warehouse stage for >10 min",
            "Sentinel raises missing_event incident",
            "DiagnosisEngine: missing_event / warehouse / medium risk",
            "RecoveryOrchestrator: conditional — check SLA margin",
            "SLA margin OK — execute event replay",
            "Warehouse event reprocessed successfully",
            "Order advances to logistics stage",
            "Audit: event replayed",
        ],
    },
    {
        "id": "D",
        "name": "SLA Breach",
        "description": "Order has exceeded its SLA deadline. Escalation required.",
        "failure_type": "sla_breach",
        "service": "oms",
        "severity": "high",
        "http_status": None,
        "risk_level": "medium",
        "recovery_policy": "sla_escalation",
        "recommended_action": "escalate_sla_breach",
        "demo_steps": [
            "SLA monitor detects order past deadline",
            "Sentinel raises sla_breach incident",
            "DiagnosisEngine: sla_breach / oms / medium risk",
            "RecoveryOrchestrator: escalate_sla_breach",
            "Escalation ticket created for ops team",
            "Order placed on_hold",
            "Customer notification: 'We are investigating a delay'",
            "Audit: escalated",
        ],
    },
    {
        "id": "E",
        "name": "Invalid Address Rejection",
        "description": (
            "Logistics provider rejects the delivery address. Customer correction required."
        ),
        "failure_type": "business_rejection",
        "service": "logistics",
        "severity": "high",
        "http_status": 422,
        "risk_level": "high",
        "recovery_policy": "customer_correction",
        "recommended_action": "request_customer_correction",
        "demo_steps": [
            "Order reaches logistics stage",
            "Logistics API returns 422 Unprocessable Entity",
            "Sentinel creates incident",
            "DiagnosisEngine: business_rejection / logistics / high risk",
            "RecoveryOrchestrator: requires_approval",
            "Human approves customer correction request",
            "Customer notification sent requesting address update",
            "Order placed on_hold pending customer response",
        ],
    },
    {
        "id": "F",
        "name": "Rate Limit (HTTP 429)",
        "description": "Payment API is throttling requests. Retry after delay.",
        "failure_type": "rate_limit",
        "service": "payment",
        "severity": "low",
        "http_status": 429,
        "risk_level": "low",
        "recovery_policy": "rate_limit_retry",
        "recommended_action": "rate_limit_backoff",
        "demo_steps": [
            "Payment API returns 429 Too Many Requests",
            "Sentinel creates rate_limit incident",
            "DiagnosisEngine: rate_limit / payment / low risk",
            "RecoveryOrchestrator: auto-recover",
            "Apply Retry-After backoff (10s)",
            "Retry: 200 — payment successful",
            "Order continues",
        ],
    },
    {
        "id": "G",
        "name": "Duplicate Order Detection",
        "description": (
            "A duplicate order is detected for the same customer within a 1-hour window."
        ),
        "failure_type": "duplicate_order",
        "service": "oms",
        "severity": "high",
        "http_status": None,
        "risk_level": "high",
        "recovery_policy": "duplicate_resolution",
        "recommended_action": "duplicate_order_check",
        "demo_steps": [
            "New order submitted — matches existing order",
            "Sentinel raises duplicate_order incident",
            "DiagnosisEngine: duplicate_order / oms / high risk",
            "RecoveryOrchestrator: requires_approval",
            "Human reviews: cancel duplicate or fulfil both",
            "Duplicate order cancelled",
            "Audit: duplicate resolved",
        ],
    },
    {
        "id": "I",
        "name": "Order Stuck in a Stage",
        "description": "Detect an order that has not advanced from its current stage within the processing threshold.",
        "failure_type": "order_delay",
        "service": "oms",
        "severity": "medium",
        "http_status": None,
        "risk_level": "medium",
        "recovery_policy": "order_delay_recovery",
        "recommended_action": "escalate_sla_breach",
        "demo_steps": [
            "Order remains in the same service stage longer than 60 minutes",
            "Sentinel detects the stalled order",
            "Diagnosis identifies an operational delay",
            "Order is held while Operations investigates",
            "Detection and escalation are recorded in the audit trail",
        ],
    },
]


def get_scenario(scenario_id: str):
    for s in SCENARIOS:
        if s["id"].upper() == scenario_id.upper():
            return s
    return None
