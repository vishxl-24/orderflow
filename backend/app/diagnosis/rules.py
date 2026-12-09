"""Diagnosis rules – deterministic rule engine for Telecom & Bandwidth API failure classification."""
from __future__ import annotations
from typing import Any, Dict, List, Optional


RULES: List[Dict[str, Any]] = [
    # 1. Carrier Rejections (47xx / 403 / 422)
    {
        "id": "R001",
        "failure_type": "carrier_rejection",
        "service": "10dlc_compliance",
        "http_status": 422,
        "failure_category": "telecom_carrier",
        "severity": "high",
        "risk_level": "low",
        "root_cause": (
            "Downstream wireless carrier rejected traffic (47xx / 403 / 422) due to unverified 10DLC campaign, "
            "landline destination, opt-out, or spam filtering."
        ),
        "recommended_action": "add_to_suppression_list",
        "recovery_policy": "preflight_suppression_pipeline",
        "confidence": 0.97,
        "explanation": (
            "Carrier compliance rejections must not be retried blindly. The destination number is added to the "
            "suppression list, 10DLC campaign status is verified, and pre-flight validation skips future sends."
        ),
    },
    # 2. Number Provisioning Conflicts (409 Conflict)
    {
        "id": "R002",
        "failure_type": "number_provisioning_conflict",
        "service": "number_provisioning",
        "http_status": 409,
        "failure_category": "telecom_carrier",
        "severity": "medium",
        "risk_level": "low",
        "root_cause": (
            "Concurrent provisioning race condition (HTTP 409 Conflict): requested phone number was already claimed "
            "by another tenant request."
        ),
        "recommended_action": "purge_number_cache_and_reprovision",
        "recovery_policy": "optimistic_inventory_fallback",
        "confidence": 0.96,
        "explanation": (
            "Optimistic inventory locking catches the 409 conflict, purges the claimed number from local cache, "
            "and silently re-provisions the next available number in the same NPA-NXX area code."
        ),
    },
    # 3. Carrier Downstream & Ambiguous Failures (56xx / 99xx / 502)
    {
        "id": "R003",
        "failure_type": "carrier_downstream_failure",
        "service": "carrier_router",
        "http_status": 502,
        "failure_category": "telecom_carrier",
        "severity": "high",
        "risk_level": "low",
        "root_cause": (
            "Upstream carrier switch dropped SIP invite / SMPP packet (56xx / 99xx) or timed out connecting to MNO (502)."
        ),
        "recommended_action": "failover_secondary_carrier",
        "recovery_policy": "multi_carrier_failover",
        "confidence": 0.94,
        "explanation": (
            "When 60-second failure rate exceeds 5%, the least-cost router automatically fails over traffic from "
            "Bandwidth to a secondary backup carrier (Twilio or Sinch) within 200ms."
        ),
    },
    # 4. Throughput Throttling (429 Too Many Requests) & Retry Storms
    {
        "id": "R004",
        "failure_type": "rate_limit",
        "service": "*",
        "http_status": 429,
        "failure_category": "rate_limiting",
        "severity": "medium",
        "risk_level": "low",
        "root_cause": (
            "Contracted MPS/CPS throughput exceeded (HTTP 429 Too Many Requests); unthrottled retries risk a retry storm."
        ),
        "recommended_action": "throttle_worker_queue",
        "recovery_policy": "rate_limit_retry",
        "confidence": 0.98,
        "explanation": (
            "Extract the Retry-After header, add 250ms randomized jitter, and drain the token bucket worker queue "
            "strictly at the contracted MPS rate."
        ),
    },
    # 5. Threadpool Starvation (503 Service Unavailable)
    {
        "id": "R005",
        "failure_type": "threadpool_starvation",
        "service": "billing_cache",
        "http_status": 503,
        "failure_category": "rate_limiting",
        "severity": "high",
        "risk_level": "low",
        "root_cause": (
            "Synchronous SQL balance checks exhausted web worker threads during spike (HTTP 503 Service Unavailable)."
        ),
        "recommended_action": "failover_secondary_carrier",
        "recovery_policy": "circuit_breaker_balance_cache",
        "confidence": 0.95,
        "explanation": (
            "Credit balances are decremented atomically in Redis memory without SQL row locks, while the circuit "
            "breaker opens above 50% error rate over 10s to fail fast and failover safely."
        ),
    },
    # 6. Strict Header & Schema Validation (400 / 415)
    {
        "id": "R006",
        "failure_type": "schema_mismatch",
        "service": "api_gateway",
        "http_status": 415,
        "failure_category": "payload_auth_integration",
        "severity": "medium",
        "risk_level": "low",
        "root_cause": (
            "API gateway rejected request (HTTP 400 / 415) due to missing UTF-8 Content-Type header or non-E.164 phone format."
        ),
        "recommended_action": "validate_payload_schema",
        "recovery_policy": "schema_middleware_normalization",
        "confidence": 0.97,
        "explanation": (
            "Client schema/header mismatches are non-retryable as-is; middleware normalizes phone numbers to E.164 "
            "and enforces Content-Type: application/json; charset=utf-8 before future transmissions."
        ),
    },
    # 7. Token Expiration & Scope Mismatches (401 / 403)
    {
        "id": "R007",
        "failure_type": "auth_token_expired",
        "service": "oauth_auth",
        "http_status": 401,
        "failure_category": "payload_auth_integration",
        "severity": "high",
        "risk_level": "low",
        "root_cause": (
            "OAuth bearer token expired or sub-account key lacked required read/write scope (HTTP 401 / 403)."
        ),
        "recommended_action": "rotate_oauth_token",
        "recovery_policy": "oauth_auto_refresh",
        "confidence": 0.96,
        "explanation": (
            "The 401 response interceptor pauses outgoing requests, refreshes /oauth/token once in memory, verifies "
            "sub-account scopes, and replays the failed request once."
        ),
    },
    # 8. Webhook Delivery Timeouts (504 Gateway Timeout)
    {
        "id": "R009",
        "failure_type": "webhook_timeout",
        "service": "webhook_consumer",
        "http_status": 504,
        "failure_category": "payload_auth_integration",
        "severity": "high",
        "risk_level": "low",
        "root_cause": (
            "Webhook controller performed synchronous DB/API work and exceeded provider timeout (HTTP 504 Gateway Timeout)."
        ),
        "recommended_action": "scale_webhook_workers",
        "recovery_policy": "ingest_and_acknowledge",
        "confidence": 0.95,
        "explanation": (
            "Adopt the Ingest-and-Acknowledge pattern: push raw JSON onto the async queue, return 200 OK within 50ms, "
            "and scale background webhook workers."
        ),
    },
    # 9. Duplicate Billing or Provisioning
    {
        "id": "R010",
        "failure_type": "duplicate_billing",
        "service": "billing_ledger",
        "http_status": 409,
        "failure_category": "payload_auth_integration",
        "severity": "high",
        "risk_level": "low",
        "root_cause": (
            "Retried mutating POST after network timeout risked duplicate billing or double provisioning."
        ),
        "recommended_action": "enforce_idempotency_key",
        "recovery_policy": "deterministic_idempotency",
        "confidence": 0.99,
        "explanation": (
            "Deterministic Idempotency-Key hash ensures retried POST requests safely return the original persisted "
            "receipt without charging the sub-account twice."
        ),
    },
    # Operational SLA / Order delay support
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
        "confidence": 0.85,
        "explanation": (
            "The order has not advanced stages within the expected time. A single normal stage transition may "
            "unblock the order only when persisted stage history, service health, and incident checks make it safe."
        ),
    },
    {
        "id": "R012",
        "failure_type": "sla_breach",
        "service": "oms",
        "http_status": None,
        "failure_category": "operational",
        "severity": "high",
        "risk_level": "medium",
        "root_cause": "Order has exceeded its SLA deadline without reaching the completed state.",
        "recommended_action": "resume_order_processing",
        "recovery_policy": "order_delay_recovery",
        "confidence": 0.98,
        "explanation": (
            "The order SLA deadline has passed. Sentinel checks persisted stage history, unresolved incidents, and "
            "service health before permitting one normal order transition; otherwise it routes for investigation."
        ),
    },
    # Unknown fallback
    {
        "id": "R008",
        "failure_type": "unknown",
        "service": "*",
        "http_status": None,
        "failure_category": "technical",
        "severity": "high",
        "risk_level": "high",
        "root_cause": "An unrecognised telecom API failure occurred. Manual investigation is required.",
        "recommended_action": "escalate_unknown",
        "recovery_policy": "manual_escalation",
        "confidence": None,
        "explanation": (
            "No deterministic rule matched this failure. There is not enough evidence to assign "
            "a diagnosis confidence or authorize automatic recovery."
        ),
    },
]


def find_rule(
    failure_type: str,
    service: str,
    http_status: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Return the best matching rule for the given failure signature."""
    for rule in RULES:
        if (
            rule["failure_type"] == failure_type
            and rule["service"] == service
            and rule["http_status"] == http_status
        ):
            return rule

    for rule in RULES:
        if rule["failure_type"] == failure_type and rule["service"] == service:
            return rule

    for rule in RULES:
        if rule["failure_type"] == failure_type and rule["service"] == "*":
            return rule

    for rule in RULES:
        if rule["failure_type"] == failure_type:
            return rule

    return next((r for r in RULES if r["failure_type"] == "unknown"), None)
