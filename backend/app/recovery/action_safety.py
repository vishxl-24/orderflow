"""Deterministic safety classification for Telecom & Bandwidth recovery actions."""

ACTION_SAFETY = {
    "add_to_suppression_list": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Appends rejected destination to suppression cache without mutating billing or retrying blocked traffic.",
    },
    "purge_number_cache_and_reprovision": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Purges stale DID from local cache and silently reprovisions next available number in the same NPA-NXX.",
    },
    "failover_secondary_carrier": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Shifts traffic to healthy backup carrier (Twilio/Sinch) within 200ms and trips circuit breaker if 10s error rate > 50%.",
    },
    "throttle_worker_queue": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Respects Retry-After header plus 250ms jitter and drains token bucket strictly at contracted MPS.",
    },
    "validate_payload_schema": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Normalizes phone numbers to strict E.164 and injects UTF-8 Content-Type header without blind retries.",
    },
    "rotate_oauth_token": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Refreshes /oauth/token once in memory, verifies sub-account scopes, and replays the failed request once.",
    },
    "scale_webhook_workers": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Enqueues raw webhook JSON for async processing, ACKs 200 OK within 50ms, and scales background workers.",
    },
    "enforce_idempotency_key": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Validates deterministic Idempotency-Key hash and returns original receipt to prevent double billing.",
    },
    "resume_order_processing": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Advances one normal order stage only when persisted stage, service-health, and incident evidence permit it.",
    },
    "escalate_sla_breach": {
        "risk_level": "high",
        "automatable": False,
        "rationale": "A breach needs investigation; escalation alone is not a recovery action.",
    },
    "escalate_unknown": {
        "risk_level": "high",
        "automatable": False,
        "rationale": "Insufficient evidence for a safe automated action; SRE investigation is required.",
    },
}


def action_safety(action_type: str):
    return ACTION_SAFETY.get(
        action_type,
        {
            "risk_level": "high",
            "automatable": False,
            "rationale": "No deterministic safety policy is defined for this action.",
        },
    )
