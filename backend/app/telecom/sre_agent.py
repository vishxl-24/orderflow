"""Automated Telecom & API SRE Agent: deterministic classification, tool routing, and strict JSON output."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Optional

from app.telecom.resolutions import TelecomResolutionRuntime, telecom_runtime


@dataclass
class SREClassificationResult:
    incident_category: str
    is_retryable: bool
    recommended_backoff_ms: int
    automated_action_triggered: str
    customer_facing_message: str
    execution_details: Dict[str, Any]

    def to_strict_json(self) -> Dict[str, Any]:
        return {
            "incident_category": self.incident_category,
            "is_retryable": self.is_retryable,
            "recommended_backoff_ms": self.recommended_backoff_ms,
            "automated_action_triggered": self.automated_action_triggered,
            "customer_facing_message": self.customer_facing_message,
        }


def _parse_retry_after_seconds(headers: Dict[str, Any]) -> int:
    for key, val in headers.items():
        if key.lower() == "retry-after":
            try:
                return max(int(float(str(val).strip())), 0)
            except (TypeError, ValueError):
                return 2
    return 2


def _is_47xx(provider_error_code: Optional[str]) -> bool:
    return bool(provider_error_code and re.match(r"^47\d{2}$", str(provider_error_code).strip()))


def _is_56xx_or_99xx(provider_error_code: Optional[str]) -> bool:
    return bool(
        provider_error_code and re.match(r"^(56|99)\d{2}$", str(provider_error_code).strip())
    )


def classify_and_remediate_log(
    *,
    http_status: Optional[int],
    provider_error_code: Optional[str] = None,
    endpoint: str = "/api/v2/users/SUB-ACCT-001/messages",
    method: str = "POST",
    sub_account_id: str = "SUB-ACCT-001",
    destination_number_masked: str = "+1415555****",
    headers: Optional[Dict[str, Any]] = None,
    failure_rate_60s: float = 0.12,
    error_rate_10s: float = 0.65,
    is_auth_error: Optional[bool] = None,
    npa_nxx: str = "415-555",
    idempotency_key: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
    runtime: TelecomResolutionRuntime = telecom_runtime,
) -> SREClassificationResult:
    """
    Classify an incoming Bandwidth/Telecom API error log according to deterministic SRE rules,
    trigger the corresponding automated remediation tool, and emit the strict JSON response.
    """
    hdrs = dict(headers or {})
    code_str = str(provider_error_code or "").strip()
    ep_lower = endpoint.lower()

    # 1. HTTP 400 or 415 -> Client Schema/Header Mismatch (no retry)
    if http_status in (400, 415):
        details = runtime.validate_payload_schema(headers=hdrs, payload=payload)
        return SREClassificationResult(
            incident_category="Client Schema/Header Mismatch",
            is_retryable=False,
            recommended_backoff_ms=0,
            automated_action_triggered="tool:validate_payload_schema",
            customer_facing_message=(
                "Your request could not be sent due to a formatting issue and has been queued for automatic normalization."
            ),
            execution_details=details,
        )

    # 2. HTTP 401 or 403 (Auth) -> Token/Scope Failure (replay once)
    auth_403 = http_status == 403 and (
        is_auth_error is True
        or "oauth" in ep_lower
        or "token" in ep_lower
        or (not _is_47xx(code_str) and is_auth_error is not False and "message" not in ep_lower)
    )
    if http_status == 401 or auth_403:
        details = runtime.rotate_oauth_token(sub_account_id=sub_account_id)
        return SREClassificationResult(
            incident_category="Token/Scope Failure",
            is_retryable=True,
            recommended_backoff_ms=100,
            automated_action_triggered="tool:rotate_oauth_token",
            customer_facing_message=(
                "Your session credentials are being refreshed automatically so your request can complete without interruption."
            ),
            execution_details=details,
        )

    # 3. HTTP 403/422 or Provider Code 47xx -> Carrier Compliance Rejection
    if http_status in (403, 422) or _is_47xx(code_str):
        details = runtime.add_to_suppression_list(
            destination_number=destination_number_masked,
            reason=f"HTTP {http_status or 'N/A'} / {code_str or '47xx'}",
            sub_account_id=sub_account_id,
        )
        return SREClassificationResult(
            incident_category="Carrier Compliance Rejection",
            is_retryable=False,
            recommended_backoff_ms=0,
            automated_action_triggered="tool:add_to_suppression_list",
            customer_facing_message=(
                "Delivery to this number was declined by the receiving carrier and the number has been added to your suppression list."
            ),
            execution_details=details,
        )

    # 9. Duplicate Billing / Provisioning Idempotency Guard (when idempotency_key is supplied on 409/timeout)
    if idempotency_key and (
        "billing" in ep_lower
        or "topup" in ep_lower
        or "idempotency" in code_str.lower()
        or code_str == "DUPLICATE_TX"
    ):
        details = runtime.enforce_idempotency_key(
            user_id=sub_account_id,
            action=f"{method}:{endpoint}",
            idempotency_key=idempotency_key,
        )
        return SREClassificationResult(
            incident_category="Duplicate Billing Prevention",
            is_retryable=False,
            recommended_backoff_ms=0,
            automated_action_triggered="tool:enforce_idempotency_key",
            customer_facing_message=(
                "Your transaction was safely deduplicated using its idempotency key so you were not billed twice."
            ),
            execution_details=details,
        )

    # 4. HTTP 409 -> Provisioning Race Condition
    if http_status == 409:
        conflicted = (payload or {}).get("phone_number") or f"+1{npa_nxx.replace('-', '')}0110"
        details = runtime.purge_number_cache_and_reprovision(
            conflicted_number=conflicted,
            npa_nxx=npa_nxx,
            sub_account_id=sub_account_id,
        )
        return SREClassificationResult(
            incident_category="Provisioning Race Condition",
            is_retryable=True,
            recommended_backoff_ms=50,
            automated_action_triggered="tool:purge_number_cache_and_reprovision",
            customer_facing_message=(
                "The requested phone number was just claimed, so we automatically assigned the next available number in your area code."
            ),
            execution_details=details,
        )

    # 5. HTTP 429 -> Rate Limit Exceeded (Retry-After + 250ms jitter)
    if http_status == 429:
        retry_after_s = _parse_retry_after_seconds(hdrs)
        details = runtime.throttle_worker_queue(retry_after_seconds=retry_after_s, jitter_ms=250)
        return SREClassificationResult(
            incident_category="Rate Limit Exceeded",
            is_retryable=True,
            recommended_backoff_ms=details["recommended_backoff_ms"],
            automated_action_triggered="tool:throttle_worker_queue",
            customer_facing_message=(
                "Traffic temporarily exceeded your messaging throughput limit and has been queued for paced delivery."
            ),
            execution_details=details,
        )

    # 6. HTTP 502, 503, or Provider Code 56xx/99xx -> Upstream Carrier Degradation
    if http_status in (502, 503) or _is_56xx_or_99xx(code_str):
        effective_cb_rate = error_rate_10s if http_status == 503 else min(error_rate_10s, 0.25)
        details = runtime.failover_secondary_carrier(
            failure_rate_60s=failure_rate_60s,
            error_code=code_str or str(http_status or "502"),
            error_rate_10s=effective_cb_rate,
        )
        return SREClassificationResult(
            incident_category="Upstream Carrier Degradation",
            is_retryable=True,
            recommended_backoff_ms=150,
            automated_action_triggered="tool:failover_secondary_carrier",
            customer_facing_message=(
                "We detected a temporary carrier route issue and automatically switched your traffic to a healthy backup carrier."
            ),
            execution_details=details,
        )

    # 7. HTTP 504 on Webhook Endpoint -> Slow Webhook Consumer
    if http_status == 504 and ("webhook" in ep_lower or "dlr" in ep_lower or "callback" in ep_lower):
        details = runtime.scale_webhook_workers(raw_payload=payload, target_workers=8)
        return SREClassificationResult(
            incident_category="Slow Webhook Consumer",
            is_retryable=True,
            recommended_backoff_ms=500,
            automated_action_triggered="tool:scale_webhook_workers",
            customer_facing_message=(
                "Delivery receipt processing experienced a brief delay and was moved to high-capacity background queues."
            ),
            execution_details=details,
        )

    # Fallback: HTTP 504 generic idempotency / timeout guard
    if http_status == 504:
        details = runtime.enforce_idempotency_key(
            user_id=sub_account_id,
            action=f"{method}:{endpoint}",
            idempotency_key=idempotency_key,
        )
        return SREClassificationResult(
            incident_category="Duplicate Billing Prevention",
            is_retryable=False,
            recommended_backoff_ms=0,
            automated_action_triggered="tool:enforce_idempotency_key",
            customer_facing_message=(
                "Your request timed out after submission, and we are verifying the original receipt before taking any further action."
            ),
            execution_details=details,
        )

    # Generic unknown fallback
    return SREClassificationResult(
        incident_category="Unclassified Telecom API Error",
        is_retryable=False,
        recommended_backoff_ms=0,
        automated_action_triggered="tool:escalate_unknown",
        customer_facing_message=(
            "We encountered an unexpected carrier response and our engineering team is reviewing the request."
        ),
        execution_details={"http_status": http_status, "provider_error_code": code_str},
    )
