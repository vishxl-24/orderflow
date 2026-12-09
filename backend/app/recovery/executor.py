"""Recovery executor – executes Telecom & Bandwidth SRE automated remediation actions."""
from __future__ import annotations
from typing import Any, Dict, Tuple

from app.telecom.resolutions import telecom_runtime


def add_to_suppression_list_action(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    dest = context.get("destination_number_masked", "+1415555****")
    reason = context.get("rejection_reason", "4720_carrier_rejection")
    sub_account = context.get("sub_account_id", "SUB-ACCT-001")
    result = telecom_runtime.add_to_suppression_list(dest, reason=reason, sub_account_id=sub_account)
    return (
        True,
        f"Destination {dest} added to suppression list; 10DLC status {result['10dlc_campaign_status']}.",
        result,
    )


def purge_number_cache_and_reprovision_action(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    conflicted = context.get("conflicted_number", "+14155550110")
    npa_nxx = context.get("npa_nxx", "415-555")
    sub_account = context.get("sub_account_id", "SUB-ACCT-001")
    result = telecom_runtime.purge_number_cache_and_reprovision(
        conflicted_number=conflicted,
        npa_nxx=npa_nxx,
        sub_account_id=sub_account,
    )
    return (
        True,
        f"Purged conflicted DID {conflicted} from cache and silently reprovisioned {result['reprovisioned_number']}.",
        result,
    )


def failover_secondary_carrier_action(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    failure_rate_60s = float(context.get("failure_rate_60s", 0.14))
    error_rate_10s = float(context.get("error_rate_10s", 0.65 if context.get("http_status") == 503 else 0.18))
    error_code = str(context.get("provider_error_code") or context.get("http_status") or "502")
    result = telecom_runtime.failover_secondary_carrier(
        failure_rate_60s=failure_rate_60s,
        error_code=error_code,
        error_rate_10s=error_rate_10s,
    )
    return (
        True,
        f"Traffic routed to {result['to_carrier']} in {result['failover_latency_ms']}ms (circuit breaker: {result['circuit_breaker']['circuit_state']}).",
        result,
    )


def throttle_worker_queue_action(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    retry_after = int(context.get("retry_after_seconds", 2))
    jitter_ms = int(context.get("jitter_ms", 250))
    result = telecom_runtime.throttle_worker_queue(retry_after_seconds=retry_after, jitter_ms=jitter_ms)
    return (
        True,
        f"Worker queue paused for {result['recommended_backoff_ms']}ms ({retry_after}s + {jitter_ms}ms jitter) and draining at {result['contracted_mps']} MPS.",
        result,
    )


def validate_payload_schema_action(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    headers = context.get("headers") or {}
    payload = context.get("payload") or {"to": context.get("raw_phone", "(415) 555-0199")}
    result = telecom_runtime.validate_payload_schema(headers=headers, payload=payload)
    return (
        bool(result["schema_valid"]),
        f"Enforced UTF-8 Content-Type header and normalized phone {result['raw_phone']} -> {result['normalized_e164']}.",
        result,
    )


def rotate_oauth_token_action(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    sub_account = context.get("sub_account_id", "SUB-ACCT-001")
    required_scope = context.get("required_scope", "messaging:write")
    result = telecom_runtime.rotate_oauth_token(sub_account_id=sub_account, required_scope=required_scope)
    return (
        bool(result["scope_verified"]),
        f"Refreshed OAuth bearer token via /oauth/token (refresh #{result['refresh_count']}) and authorized single replay.",
        result,
    )


def scale_webhook_workers_action(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    raw_payload = context.get("payload") or {"event": "dlr", "status": "delivered"}
    target_workers = int(context.get("target_workers", 8))
    result = telecom_runtime.scale_webhook_workers(raw_payload=raw_payload, target_workers=target_workers)
    return (
        True,
        f"Webhook payload queued ({result['queued_event_id']}) with {result['ack_latency_ms']}ms 200 OK ACK; workers scaled to {result['active_workers']}.",
        result,
    )


def enforce_idempotency_key_action(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    sub_account = context.get("sub_account_id", "SUB-ACCT-001")
    action_name = context.get("idempotent_action", "purchase_did")
    idempotency_key = context.get("idempotency_key")
    result = telecom_runtime.enforce_idempotency_key(
        user_id=sub_account,
        action=action_name,
        idempotency_key=idempotency_key,
    )
    return (
        True,
        f"Idempotency-Key {result['idempotency_key'][:12]}... returned receipt {result['original_receipt_id']} (charges applied: {result['charges_applied']}).",
        result,
    )


def escalate_sla_breach(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    order_number = context.get("order_number", "ORD-XXXX")
    return (
        True,
        f"SLA breach escalated to operations team for {order_number}.",
        {
            "escalation_created": True,
            "escalation_team": "operations",
            "priority": "high",
            "order_number": order_number,
        },
    )


def escalate_unknown(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    incident_number = context.get("incident_number", "INC-XXXX")
    return (
        True,
        f"Unknown failure {incident_number} escalated to SRE operations team.",
        {
            "escalated_to": "operations",
            "priority": "high",
            "incident_number": incident_number,
        },
    )


ACTION_EXECUTORS = {
    "add_to_suppression_list": add_to_suppression_list_action,
    "purge_number_cache_and_reprovision": purge_number_cache_and_reprovision_action,
    "failover_secondary_carrier": failover_secondary_carrier_action,
    "throttle_worker_queue": throttle_worker_queue_action,
    "validate_payload_schema": validate_payload_schema_action,
    "rotate_oauth_token": rotate_oauth_token_action,
    "scale_webhook_workers": scale_webhook_workers_action,
    "enforce_idempotency_key": enforce_idempotency_key_action,
    "escalate_sla_breach": escalate_sla_breach,
    "escalate_unknown": escalate_unknown,
}


def execute_action(action_type: str, context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    """Dispatch a known action; unknown actions must never become blind API retries."""
    executor = ACTION_EXECUTORS.get(action_type)
    if executor is None:
        return False, f"Unsupported recovery action: {action_type}.", {
            "unsupported_action": action_type,
        }
    return executor(context)
