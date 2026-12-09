"""Pre-defined Telecom & Bandwidth API error scenarios across the 3 core error domains."""
from __future__ import annotations
from typing import Any, Dict, List

SCENARIOS: List[Dict[str, Any]] = [
    # -----------------------------------------------------------------------
    # 1. Telecom & Carrier-Specific Errors
    # -----------------------------------------------------------------------
    {
        "id": "carrier-rejection",
        "code": "01",
        "short_label": "Carrier Rejection",
        "category": "1. Telecom & Carrier-Specific Errors",
        "category_key": "telecom_carrier",
        "name": "Carrier Rejections (47xx / 403 / 422)",
        "description": (
            "Downstream wireless carriers reject traffic before delivery due to missing 10DLC campaign "
            "registration, unverified toll-free numbers, invalid destination numbers (e.g., landlines receiving SMS), "
            "or spam filtering."
        ),
        "failure_type": "carrier_rejection",
        "service": "10dlc_compliance",
        "severity": "high",
        "http_status": 422,
        "provider_error_code": "4720",
        "risk_level": "low",
        "recovery_policy": "preflight_suppression_pipeline",
        "recommended_action": "add_to_suppression_list",
        "sre_tool": "tool:add_to_suppression_list",
        "blocked_stage": "provisioning",
        "error_code": "4720 / 422",
        "resolution_name": "Pre-Flight Validation & Suppression Pipeline",
        "expected_behavior": (
            "Downstream carrier rejects SMS/call with provider code 4720 (or HTTP 403/422) due to landline, "
            "opt-out, or unverified 10DLC status."
        ),
        "business_impact": "Campaign delivery drops and repeated attempts damage sender reputation and carrier trust scores.",
        "expected_diagnosis": "Carrier Compliance Rejection — flag destination number for suppression and verify 10DLC campaign.",
        "verification_condition": "Destination number is persisted in the suppression list and pre-flight validation skips it on future sends.",
    },
    {
        "id": "number-provisioning-conflict",
        "code": "02",
        "short_label": "Number Conflict",
        "category": "1. Telecom & Carrier-Specific Errors",
        "category_key": "telecom_carrier",
        "name": "Number Provisioning Conflicts (409 Conflict)",
        "description": (
            "In multi-tenant portals, two users or automated scripts query available phone numbers at the same "
            "millisecond and submit a POST order for the same number. The first succeeds, and the second fails with a 409 state conflict."
        ),
        "failure_type": "number_provisioning_conflict",
        "service": "number_provisioning",
        "severity": "medium",
        "http_status": 409,
        "provider_error_code": "409",
        "risk_level": "low",
        "recovery_policy": "optimistic_inventory_fallback",
        "recommended_action": "purge_number_cache_and_reprovision",
        "sre_tool": "tool:purge_number_cache_and_reprovision",
        "blocked_stage": "inventory",
        "error_code": "409",
        "resolution_name": "Optimistic Inventory Locking & Auto-Fallback",
        "expected_behavior": "Concurrent number purchase triggers HTTP 409 Conflict for the second tenant request.",
        "business_impact": "End users see failed DID provisioning errors unless silent fallback selects another number.",
        "expected_diagnosis": "Provisioning Race Condition — purge stale DID from cache and silently reprovision in same NPA-NXX.",
        "verification_condition": "Conflicted DID is purged from local cache and an alternate number in the same NPA-NXX is provisioned.",
    },
    {
        "id": "carrier-downstream-failover",
        "code": "03",
        "short_label": "Carrier Failover",
        "category": "1. Telecom & Carrier-Specific Errors",
        "category_key": "telecom_carrier",
        "name": "Carrier Downstream & Ambiguous Failures (56xx / 99xx / 502)",
        "description": (
            "An upstream carrier switch drops a SIP invite or SMPP packet without returning a clean reason code (99xx), "
            "or the provider's connection to a specific mobile network operator times out (502)."
        ),
        "failure_type": "carrier_downstream_failure",
        "service": "carrier_router",
        "severity": "high",
        "http_status": 502,
        "provider_error_code": "5601",
        "risk_level": "low",
        "recovery_policy": "multi_carrier_failover",
        "recommended_action": "failover_secondary_carrier",
        "sre_tool": "tool:failover_secondary_carrier",
        "blocked_stage": "logistics",
        "error_code": "56xx / 99xx / 502",
        "resolution_name": "Least-Cost / Multi-Carrier Failover Routing",
        "expected_behavior": "Primary route returns 502 or 56xx/99xx when upstream carrier switch drops SIP/SMPP traffic.",
        "business_impact": "Calls or messages fail across the affected MNO unless traffic fails over immediately.",
        "expected_diagnosis": "Upstream Carrier Degradation — trigger multi-carrier failover within 200ms when 60s error rate > 5%.",
        "verification_condition": "Gateway switches active route from Bandwidth to backup carrier (Twilio/Sinch) within 200ms.",
    },
    # -----------------------------------------------------------------------
    # 2. Rate Limiting & Traffic Spike Errors
    # -----------------------------------------------------------------------
    {
        "id": "throughput-throttling",
        "code": "04",
        "short_label": "Rate Throttling",
        "category": "2. Rate Limiting & Traffic Spike Errors",
        "category_key": "rate_limiting",
        "name": "Throughput Throttling (429 Too Many Requests) & Retry Storms",
        "description": (
            "Your application sends bursts of messages or provisioning calls faster than your account's allowed MPS/CPS. "
            "Naive retry loops immediately re-send failed requests, multiplying traffic and causing a self-inflicted DDoS."
        ),
        "failure_type": "rate_limit",
        "service": "messaging_gateway",
        "severity": "medium",
        "http_status": 429,
        "provider_error_code": "429",
        "risk_level": "low",
        "recovery_policy": "rate_limit_retry",
        "recommended_action": "throttle_worker_queue",
        "sre_tool": "tool:throttle_worker_queue",
        "blocked_stage": "payment",
        "error_code": "429",
        "resolution_name": "Token Bucket Rate Limiter + Jittered Backoff Queue",
        "expected_behavior": "Burst exceeds contracted MPS/CPS; API responds with 429 and Retry-After header.",
        "business_impact": "Unbounded retries amplify load and prolong carrier throttling across the entire sub-account.",
        "expected_diagnosis": "Rate Limit Exceeded — extract Retry-After, add 250ms jitter, and throttle worker queue at contracted MPS.",
        "verification_condition": "Worker pauses for Retry-After + 250ms jitter and drains queued requests at contracted MPS.",
    },
    {
        "id": "threadpool-starvation",
        "code": "05",
        "short_label": "Threadpool Guard",
        "category": "2. Rate Limiting & Traffic Spike Errors",
        "category_key": "rate_limiting",
        "name": "Threadpool Starvation (503 Service Unavailable)",
        "description": (
            "Slow synchronous database queries (such as checking user credit balances before every API call) tie up web "
            "server worker threads during traffic spikes, causing the portal to drop incoming requests with 503 errors."
        ),
        "failure_type": "threadpool_starvation",
        "service": "billing_cache",
        "severity": "high",
        "http_status": 503,
        "provider_error_code": "503",
        "risk_level": "low",
        "recovery_policy": "circuit_breaker_balance_cache",
        "recommended_action": "failover_secondary_carrier",
        "sre_tool": "tool:failover_secondary_carrier",
        "blocked_stage": "inventory",
        "error_code": "503",
        "resolution_name": "Circuit Breakers & Asynchronous Balance Caching",
        "expected_behavior": "Synchronous SQL row locks exhaust worker threads; portal returns 503 with >50% error rate.",
        "business_impact": "Portal becomes unresponsive across all tenants during traffic spikes.",
        "expected_diagnosis": "Upstream Carrier Degradation / Threadpool Starvation — open circuit breaker (>50% over 10s), use Redis atomic balance decrement, and failover.",
        "verification_condition": "Balance checks execute atomically in memory, circuit breaker opens to fail fast, and traffic routes to healthy carrier.",
    },
    # -----------------------------------------------------------------------
    # 3. Payload, Auth & Portal Integration Errors
    # -----------------------------------------------------------------------
    {
        "id": "schema-header-mismatch",
        "code": "06",
        "short_label": "Schema & Headers",
        "category": "3. Payload, Auth & Portal Integration Errors",
        "category_key": "payload_auth_integration",
        "name": "Strict Header & Schema Validation (400 / 415)",
        "description": (
            "Production API gateways reject requests missing strict headers like Content-Type: application/json; charset=utf-8 "
            "(415) or containing unescaped characters and local phone formats instead of +1XXXXXXXXXX (400)."
        ),
        "failure_type": "schema_mismatch",
        "service": "api_gateway",
        "severity": "medium",
        "http_status": 415,
        "provider_error_code": "415",
        "risk_level": "low",
        "recovery_policy": "schema_middleware_normalization",
        "recommended_action": "validate_payload_schema",
        "sre_tool": "tool:validate_payload_schema",
        "blocked_stage": "created",
        "error_code": "400 / 415",
        "resolution_name": "API Gateway Schema Enforcement & Middleware Normalization",
        "expected_behavior": "Gateway rejects payload with missing charset header or unformatted local number like (415) 555-0199.",
        "business_impact": "Requests fail deterministically on every blind retry unless normalized before transmission.",
        "expected_diagnosis": "Client Schema/Header Mismatch — inject strict UTF-8 Content-Type header and coerce numbers to E.164; do NOT blind-retry.",
        "verification_condition": "Middleware injects Content-Type: application/json; charset=utf-8 and normalizes phone numbers to strict E.164.",
    },
    {
        "id": "token-expiration-auth",
        "code": "07",
        "short_label": "Auth Lifecycle",
        "category": "3. Payload, Auth & Portal Integration Errors",
        "category_key": "payload_auth_integration",
        "name": "Token Expiration & Scope Mismatches (401 / 403)",
        "description": (
            "Long-running background jobs or active dashboard sessions fail mid-operation when an OAuth bearer token "
            "expires or when a sub-account key lacks read/write scopes for specific endpoints."
        ),
        "failure_type": "auth_token_expired",
        "service": "oauth_auth",
        "severity": "high",
        "http_status": 401,
        "provider_error_code": "401",
        "risk_level": "low",
        "recovery_policy": "oauth_auto_refresh",
        "recommended_action": "rotate_oauth_token",
        "sre_tool": "tool:rotate_oauth_token",
        "blocked_stage": "payment",
        "error_code": "401 / 403",
        "resolution_name": "401 Interceptor Auto-Refresh",
        "expected_behavior": "Worker receives HTTP 401 Unauthorized mid-batch when OAuth bearer token expires.",
        "business_impact": "Long-running jobs abort and drop pending customer dispatches.",
        "expected_diagnosis": "Token/Scope Failure — pause outgoing requests, refresh /oauth/token once, verify scopes, and replay once.",
        "verification_condition": "Bearer token is refreshed in memory, required scope is verified, and single request replay succeeds.",
    },
    {
        "id": "webhook-delivery-timeout",
        "code": "08",
        "short_label": "Webhook Timeout",
        "category": "3. Payload, Auth & Portal Integration Errors",
        "category_key": "payload_auth_integration",
        "name": "Webhook Delivery Timeouts (504 Gateway Timeout)",
        "description": (
            "When the bandwidth provider pushes an inbound SMS or Delivery Receipt (DLR) to your webhook URL, your server "
            "executes heavy database writes or third-party API calls before returning 200 OK, causing the provider to time out "
            "and flood your server with duplicate retries."
        ),
        "failure_type": "webhook_timeout",
        "service": "webhook_consumer",
        "severity": "high",
        "http_status": 504,
        "provider_error_code": "504",
        "risk_level": "low",
        "recovery_policy": "ingest_and_acknowledge",
        "recommended_action": "scale_webhook_workers",
        "sre_tool": "tool:scale_webhook_workers",
        "blocked_stage": "warehouse",
        "error_code": "504",
        "resolution_name": "Ingest-and-Acknowledge Pattern",
        "expected_behavior": "Synchronous DB writes on /webhooks/dlr exceed provider timeout, returning 504 and triggering retry floods.",
        "business_impact": "Duplicate webhook storms overwhelm web servers and delay delivery receipts.",
        "expected_diagnosis": "Slow Webhook Consumer — push raw payload to async queue, ACK 200 OK within 50ms, and scale background workers.",
        "verification_condition": "Webhook payload is queued asynchronously with <50ms 200 OK acknowledgment and worker pool scaled.",
    },
    {
        "id": "duplicate-billing-idempotency",
        "code": "09",
        "short_label": "Billing Guard",
        "category": "3. Payload, Auth & Portal Integration Errors",
        "category_key": "payload_auth_integration",
        "name": "Duplicate Billing or Provisioning",
        "description": (
            "A network timeout occurs after the provider processes a number purchase or account top-up, causing the client "
            "to retry the POST request and bill the user twice."
        ),
        "failure_type": "duplicate_billing",
        "service": "billing_ledger",
        "severity": "high",
        "http_status": 409,
        "provider_error_code": "DUPLICATE_TX",
        "risk_level": "low",
        "recovery_policy": "deterministic_idempotency",
        "recommended_action": "enforce_idempotency_key",
        "sre_tool": "tool:enforce_idempotency_key",
        "blocked_stage": "payment",
        "error_code": "IDEMPOTENCY",
        "resolution_name": "Deterministic Idempotency Keys",
        "expected_behavior": "Client retries mutating POST /billing/topup after network timeout without knowing original charge succeeded.",
        "business_impact": "Customer is billed or provisioned twice for a single transaction.",
        "expected_diagnosis": "Duplicate Billing Prevention — enforce deterministic Idempotency-Key hash and return original receipt.",
        "verification_condition": "Retry returns the original persisted receipt with exactly 1 charge applied.",
    },
]


def get_scenario(scenario_id: str):
    for s in SCENARIOS:
        if s["id"].upper() == scenario_id.upper():
            return s
    return None
