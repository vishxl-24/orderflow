"""Deterministic safety classification for recovery actions."""

ACTION_SAFETY = {
    "resume_order_processing": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Advances one normal order stage only when persisted stage, service-health, and incident evidence permit it.",
    },
    "verify_payment_status": {
        "risk_level": "medium",
        "automatable": True,
        "rationale": "Reads payment status only; it never charges or retries payment.",
    },
    "retry_with_backoff": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Uses bounded retries and requires a persisted reservation observation to verify recovery.",
    },
    "bounded_retry_inventory": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Uses bounded retries and requires a persisted reservation observation to verify recovery.",
    },
    "reconcile_warehouse_event": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Checks warehouse history before an idempotent replay and requires processing evidence.",
    },
    "rate_limit_backoff": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Honors Retry-After and the configured attempt limit.",
    },
    "request_customer_correction": {
        "risk_level": "medium",
        "automatable": False,
        "rationale": "Customer-sensitive address issues require approval before requesting correction; data is never changed automatically.",
    },
    "reroute_inventory": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Reroutes only after an alternate warehouse confirms the full order quantity.",
    },
    "retry_provisioning_activation": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Uses a bounded idempotent activation retry and requires a persisted active-state observation.",
    },
    "duplicate_order_check": {
        "risk_level": "low",
        "automatable": True,
        "rationale": "Automatically retain the original and block duplicate processing when persisted idempotency evidence proves no second order was created.",
    },
    "escalate_sla_breach": {
        "risk_level": "high",
        "automatable": False,
        "rationale": "A breach needs investigation; escalation alone is not a recovery action.",
    },
    "escalate_unknown": {
        "risk_level": "high",
        "automatable": False,
        "rationale": "Insufficient evidence for a safe automated action; operations investigation is required.",
    },
}


def action_safety(action_type: str):
    return ACTION_SAFETY.get(action_type, {
        "risk_level": "high",
        "automatable": False,
        "rationale": "No deterministic safety policy is defined for this action.",
    })
