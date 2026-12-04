"""Diagnosis rules – deterministic rule engine for failure classification."""
from __future__ import annotations
from typing import Any, Dict, List, Optional


RULES: List[Dict[str, Any]] = [
    # -----------------------------------------------------------------------
    # Payment timeout (HTTP 504)
    # -----------------------------------------------------------------------
    {
        "id": "R001",
        "failure_type": "timeout",
        "service": "payment",
        "http_status": 504,
        "failure_category": "technical",
        "severity": "high",
        "risk_level": "medium",
        "root_cause": (
            "Payment API timed out before returning a response. "
            "Transaction outcome is uncertain — the charge may or may not have been applied."
        ),
        "recommended_action": "verify_payment_status",
        "recovery_policy": "payment_reconciliation",
        "confidence": 0.91,
        "explanation": (
            "HTTP 504 Gateway Timeout from the payment service means the upstream processor "
            "did not respond within the configured timeout window. The transaction may have been "
            "processed or not. Charging again without verification risks a duplicate charge."
        ),
    },
    # -----------------------------------------------------------------------
    # Inventory unavailable (HTTP 503)
    # -----------------------------------------------------------------------
    {
        "id": "R002",
        "failure_type": "api_error",
        "service": "inventory",
        "http_status": 503,
        "failure_category": "technical",
        "severity": "medium",
        "risk_level": "low",
        "root_cause": "Inventory service is temporarily unavailable (HTTP 503 Service Unavailable).",
        "recommended_action": "retry_with_backoff",
        "recovery_policy": "bounded_retry",
        "confidence": 0.95,
        "explanation": (
            "HTTP 503 indicates the inventory service is overloaded or restarting. "
            "A bounded retry with exponential backoff is safe — no side-effects occurred."
        ),
    },
    # -----------------------------------------------------------------------
    # Missing warehouse event
    # -----------------------------------------------------------------------
    {
        "id": "R003",
        "failure_type": "missing_event",
        "service": "warehouse",
        "http_status": None,
        "failure_category": "operational",
        "severity": "medium",
        "risk_level": "medium",
        "root_cause": (
            "No warehouse acknowledgement event received within the expected window. "
            "The warehouse system may have dropped the message."
        ),
        "recommended_action": "reconcile_warehouse_event",
        "recovery_policy": "event_replay",
        "confidence": 0.87,
        "explanation": (
            "The order progressed past the inventory stage but no warehouse event arrived. "
            "This is likely a message-queue delivery failure. Replaying the event is safe."
        ),
    },
    # -----------------------------------------------------------------------
    # SLA breach
    # -----------------------------------------------------------------------
    {
        "id": "R004",
        "failure_type": "sla_breach",
        "service": "oms",
        "http_status": None,
        "failure_category": "operational",
        "severity": "high",
        "risk_level": "medium",
        "root_cause": (
            "Order has exceeded its SLA deadline without reaching the completed state."
        ),
        "recommended_action": "resume_order_processing",
        "recovery_policy": "order_delay_recovery",
        "confidence": 0.98,
        "explanation": (
            "The order SLA deadline has passed. Sentinel checks persisted stage history, "
            "unresolved incidents, and current/next service health before permitting one "
            "normal order transition; otherwise it routes the case for investigation."
        ),
    },
    # -----------------------------------------------------------------------
    # Business rejection – invalid address
    # -----------------------------------------------------------------------
    {
        "id": "R005",
        "failure_type": "business_rejection",
        "service": "logistics",
        "http_status": 422,
        "failure_category": "business",
        "severity": "high",
        "risk_level": "high",
        "root_cause": (
            "Logistics provider rejected the delivery address as unserviceable or invalid."
        ),
        "recommended_action": "request_customer_correction",
        "recovery_policy": "customer_correction",
        "confidence": 0.93,
        "explanation": (
            "The logistics API returned HTTP 422 Unprocessable Entity indicating the address "
            "cannot be matched to a serviceable zone. Customer must supply a corrected address."
        ),
    },
    # -----------------------------------------------------------------------
    # Rate limit (HTTP 429)
    # -----------------------------------------------------------------------
    {
        "id": "R006",
        "failure_type": "rate_limit",
        "service": "payment",
        "http_status": 429,
        "failure_category": "technical",
        "severity": "low",
        "risk_level": "low",
        "root_cause": "Payment API rate limit exceeded (HTTP 429 Too Many Requests).",
        "recommended_action": "rate_limit_backoff",
        "recovery_policy": "rate_limit_retry",
        "confidence": 0.97,
        "explanation": (
            "The payment gateway is throttling requests. Applying a Retry-After delay "
            "and retrying is safe and standard practice."
        ),
    },
    # -----------------------------------------------------------------------
    # Duplicate order
    # -----------------------------------------------------------------------
    {
        "id": "R007",
        "failure_type": "duplicate_order",
        "service": "oms",
        "http_status": None,
        "failure_category": "business",
        "severity": "high",
        "risk_level": "high",
        "root_cause": (
            "A duplicate order was detected for the same customer, product, and time window."
        ),
        "recommended_action": "duplicate_order_check",
        "recovery_policy": "duplicate_resolution",
        "confidence": 0.88,
        "explanation": (
            "The system detected an order that matches a recently submitted order on key fields. "
            "Human review is required to determine whether to cancel or fulfil both orders."
        ),
    },
    # -----------------------------------------------------------------------
    # Unknown / generic API failure
    # -----------------------------------------------------------------------
    {
        "id": "R008",
        "failure_type": "unknown",
        "service": "*",
        "http_status": None,
        "failure_category": "technical",
        "severity": "high",
        "risk_level": "high",
        "root_cause": "An unrecognised failure occurred. Manual investigation is required.",
        "recommended_action": "escalate_unknown",
        "recovery_policy": "manual_escalation",
        "confidence": None,
        "explanation": (
            "No deterministic rule matched this failure. There is not enough evidence to assign "
            "a diagnosis confidence or authorize automatic recovery."
        ),
    },
    # -----------------------------------------------------------------------
    # Inventory rejection (business)
    # -----------------------------------------------------------------------
    {
        "id": "R009",
        "failure_type": "inventory_rejection",
        "service": "inventory",
        "http_status": 409,
        "failure_category": "business",
        "severity": "high",
        "risk_level": "high",
        "root_cause": "Inventory service reports insufficient stock to fulfil the order.",
        "recommended_action": "reroute_inventory",
        "recovery_policy": "alternate_warehouse_routing",
        "confidence": 0.94,
        "explanation": (
            "HTTP 409 Conflict from the assigned inventory source indicates the requested "
            "quantity is unavailable. Rerouting is safe only when another warehouse confirms stock."
        ),
    },
    # -----------------------------------------------------------------------
    # Payment uncertainty (non-timeout, e.g. network drop mid-request)
    # -----------------------------------------------------------------------
    {
        "id": "R010",
        "failure_type": "payment_uncertainty",
        "service": "payment",
        "http_status": None,
        "failure_category": "technical",
        "severity": "high",
        "risk_level": "medium",
        "root_cause": (
            "Payment request was lost mid-flight — no response received. "
            "Charge status is indeterminate."
        ),
        "recommended_action": "verify_payment_status",
        "recovery_policy": "payment_reconciliation",
        "confidence": 0.85,
        "explanation": (
            "A network disruption dropped the payment request before a response was received. "
            "Verification against the payment provider ledger is required before proceeding."
        ),
    },
    # -----------------------------------------------------------------------
    # Order delay (stuck in stage)
    # -----------------------------------------------------------------------
    {
        "id": "R011",
        "failure_type": "order_delay",
        "service": "oms",
        "http_status": None,
        "failure_category": "operational",
        "severity": "medium",
        "risk_level": "medium",
        "root_cause": "Order has been stuck in a processing stage longer than expected.",
        "recommended_action": "resume_order_processing",
        "recovery_policy": "order_delay_recovery",
        "confidence": 0.80,
        "explanation": (
            "The order has not advanced stages within the expected time. "
            "A single normal stage transition may unblock the order only when persisted "
            "stage history, service health, and incident checks make it safe."
        ),
    },
    # -----------------------------------------------------------------------
    # Generic rate limit (non-payment service)
    # -----------------------------------------------------------------------
    {
        "id": "R012",
        "failure_type": "rate_limit",
        "service": "*",
        "http_status": 429,
        "failure_category": "technical",
        "severity": "low",
        "risk_level": "low",
        "root_cause": "API rate limit exceeded on a downstream service (HTTP 429).",
        "recommended_action": "rate_limit_backoff",
        "recovery_policy": "rate_limit_retry",
        "confidence": 0.96,
        "explanation": (
            "Applying the Retry-After delay from the response header and retrying is safe."
        ),
    },
    {
        "id": "R013",
        "failure_type": "inventory_rejection",
        "service": "inventory",
        "http_status": 409,
        "failure_category": "business",
        "severity": "medium",
        "risk_level": "low",
        "root_cause": (
            "The assigned warehouse has no router available; an alternate warehouse "
            "must confirm stock before the order can be rerouted."
        ),
        "recommended_action": "reroute_inventory",
        "recovery_policy": "alternate_warehouse_routing",
        "confidence": 0.94,
        "explanation": (
            "The assigned warehouse reported no router stock. Sentinel checks alternate "
            "warehouse availability and reroutes only when a reservation is confirmed."
        ),
    },
    {
        "id": "R014",
        "failure_type": "provisioning_failure",
        "service": "provisioning",
        "http_status": 503,
        "failure_category": "technical",
        "severity": "high",
        "risk_level": "low",
        "root_cause": "The broadband activation service returned HTTP 503 during provisioning.",
        "recommended_action": "retry_provisioning_activation",
        "recovery_policy": "provisioning_retry",
        "confidence": 0.93,
        "explanation": (
            "The activation service is temporarily unavailable. Sentinel performs a "
            "bounded idempotent retry and verifies the persisted activation result."
        ),
    },
]


def find_rule(
    failure_type: str,
    service: str,
    http_status: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Return the best matching rule for the given failure signature."""
    # 1. Exact match on failure_type + service + http_status
    for rule in RULES:
        if (
            rule["failure_type"] == failure_type
            and rule["service"] == service
            and rule["http_status"] == http_status
        ):
            return rule

    # 2. Match on failure_type + service (ignore http_status)
    for rule in RULES:
        if rule["failure_type"] == failure_type and rule["service"] == service:
            return rule

    # 3. Match on failure_type + wildcard service
    for rule in RULES:
        if rule["failure_type"] == failure_type and rule["service"] == "*":
            return rule

    # 4. Fallback to unknown rule
    return next((r for r in RULES if r["failure_type"] == "unknown"), None)
