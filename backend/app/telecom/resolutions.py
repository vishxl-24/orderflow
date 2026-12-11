"""Runtime implementations for the 9 Telecom & Bandwidth API automated resolutions."""
from __future__ import annotations

import hashlib
import random
import re
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional

E164_REGEX = re.compile(r"^\+[1-9]\d{1,14}$")


@dataclass
class CircuitBreakerState:
    state: str = "CLOSED"  # CLOSED | OPEN | HALF_OPEN
    error_rate_10s: float = 0.0
    opened_at: Optional[float] = None
    cooldown_seconds: float = 10.0
    fast_failed_count: int = 0


@dataclass
class TelecomResolutionRuntime:
    """Thread-safe simulated runtime holding caches, queues, circuit breakers, and receipts."""

    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    # 1. Suppression list & cached carrier lookup
    suppression_list: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    known_landlines: set[str] = field(default_factory=lambda: {"+14155550101", "+12125550198"})
    opted_out_numbers: set[str] = field(default_factory=lambda: {"+14155550102"})
    ten_dlc_campaigns: Dict[str, str] = field(
        default_factory=lambda: {
            "CMP-10DLC-ACTIVE": "VERIFIED",
            "CMP-10DLC-UNVERIFIED": "UNVERIFIED",
            "SUB-ACCT-001": "VERIFIED",
        }
    )

    # 2. Local NPA-NXX phone number inventory cache
    number_cache: Dict[str, List[str]] = field(
        default_factory=lambda: {
            "415-555": ["+14155550110", "+14155550111", "+14155550112", "+14155550113"],
            "212-555": ["+12125550120", "+12125550121", "+12125550122"],
            "312-555": ["+13125550130", "+13125550131", "+13125550132"],
        }
    )
    provisioned_numbers: Dict[str, str] = field(default_factory=dict)
    purged_numbers: set[str] = field(default_factory=set)

    # 3. Multi-carrier least-cost / failover routing
    active_carrier: str = "Bandwidth"
    backup_carriers: List[str] = field(default_factory=lambda: ["Twilio", "Sinch"])
    failover_history: List[Dict[str, Any]] = field(default_factory=list)

    # 4. Token bucket rate limiter + jittered worker queue
    contracted_mps: int = 25
    bucket_tokens: float = 25.0
    worker_paused_until: float = 0.0
    last_backoff_ms: int = 0
    queued_messages: Deque[Dict[str, Any]] = field(default_factory=deque)

    # 5. Circuit breaker & Redis-style atomic credit balance cache
    credit_balances_cents: Dict[str, int] = field(
        default_factory=lambda: {
            "SUB-ACCT-001": 250000,
            "SUB-ACCT-002": 120000,
        }
    )
    circuit_breaker: CircuitBreakerState = field(default_factory=CircuitBreakerState)

    # 6. Schema & header normalization logs
    normalized_requests_count: int = 0

    # 7. OAuth token state
    oauth_tokens: Dict[str, Dict[str, Any]] = field(
        default_factory=lambda: {
            "SUB-ACCT-001": {
                "token": "bw_tok_expired_v1",
                "status": "expired",
                "scopes": ["messaging:write", "voice:write", "numbers:write"],
                "refresh_count": 0,
            }
        }
    )

    # 8. Async webhook ingest queue & worker pool
    webhook_queue: Deque[Dict[str, Any]] = field(default_factory=deque)
    webhook_workers: int = 2
    webhook_ack_latency_ms: int = 12

    # 9. Deterministic idempotency receipt store
    idempotency_receipts: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    def hydrate_from_db(self, db) -> None:
        """Load persisted suppression list, number pool, and idempotency receipts from SQLite."""
        from app.models import TelecomIdempotencyReceipt, TelecomNumberPool, TelecomSuppressionEntry
        from app.utils.helpers import new_id

        with self._lock:
            for row in db.query(TelecomSuppressionEntry).all():
                self.suppression_list[row.destination_number] = {
                    "number": row.destination_number,
                    "reason": row.reason,
                    "sub_account_id": row.sub_account_id,
                    "10dlc_campaign_status": row.campaign_status,
                    "added_at": row.created_at.timestamp() if row.created_at else time.time(),
                }

            if db.query(TelecomNumberPool).count() == 0:
                for npa_nxx, numbers in self.number_cache.items():
                    for num in numbers:
                        db.add(TelecomNumberPool(id=new_id(), npa_nxx=npa_nxx, phone_number=num, status="available"))
                db.commit()
            else:
                rebuilt_cache: Dict[str, List[str]] = {}
                for row in db.query(TelecomNumberPool).all():
                    if row.status == "available":
                        rebuilt_cache.setdefault(row.npa_nxx, []).append(row.phone_number)
                    elif row.status == "provisioned" and row.assigned_sub_account:
                        self.provisioned_numbers[row.phone_number] = row.assigned_sub_account
                for npa_nxx in self.number_cache:
                    self.number_cache[npa_nxx] = rebuilt_cache.get(npa_nxx, [])

            for rec in db.query(TelecomIdempotencyReceipt).all():
                self.idempotency_receipts[rec.idempotency_key] = {
                    "receipt_id": rec.receipt_id,
                    "user_id": rec.user_id,
                    "action": rec.action,
                    "amount_cents": rec.amount_cents,
                    "charges_applied": rec.charges_applied,
                    "created_at": rec.created_at.timestamp() if rec.created_at else time.time(),
                }

    def persist_to_db(self, db) -> None:
        """Write-through current suppression entries, number pool, and idempotency receipts to SQLite."""
        from app.models import TelecomIdempotencyReceipt, TelecomNumberPool, TelecomSuppressionEntry
        from app.utils.helpers import new_id

        with self._lock:
            for num, entry in self.suppression_list.items():
                if not db.query(TelecomSuppressionEntry).filter_by(destination_number=num).first():
                    db.add(TelecomSuppressionEntry(
                        id=new_id(),
                        destination_number=num,
                        reason=str(entry.get("reason", "47xx_carrier_rejection")),
                        sub_account_id=str(entry.get("sub_account_id", "SUB-ACCT-001")),
                        campaign_status=str(entry.get("10dlc_campaign_status", "VERIFIED")),
                    ))

            for num in self.purged_numbers:
                row = db.query(TelecomNumberPool).filter_by(phone_number=num).first()
                if row:
                    row.status = "purged"

            for num, sub_acct in self.provisioned_numbers.items():
                row = db.query(TelecomNumberPool).filter_by(phone_number=num).first()
                if row:
                    row.status = "provisioned"
                    row.assigned_sub_account = sub_acct
                else:
                    npa_nxx = f"{num[2:5]}-{num[5:8]}" if len(num) >= 8 else "415-555"
                    db.add(TelecomNumberPool(
                        id=new_id(),
                        npa_nxx=npa_nxx,
                        phone_number=num,
                        status="provisioned",
                        assigned_sub_account=sub_acct,
                    ))

            for key, rec in self.idempotency_receipts.items():
                if not db.query(TelecomIdempotencyReceipt).filter_by(idempotency_key=key).first():
                    db.add(TelecomIdempotencyReceipt(
                        id=new_id(),
                        idempotency_key=key,
                        receipt_id=rec["receipt_id"],
                        user_id=rec["user_id"],
                        action=rec["action"],
                        amount_cents=rec["amount_cents"],
                        charges_applied=rec["charges_applied"],
                    ))
            db.commit()

    def reset(self) -> None:
        """Restore initial runtime state for clean tests or demo resets."""
        with self._lock:
            fresh = TelecomResolutionRuntime()
            self.suppression_list = fresh.suppression_list
            self.known_landlines = fresh.known_landlines
            self.opted_out_numbers = fresh.opted_out_numbers
            self.ten_dlc_campaigns = fresh.ten_dlc_campaigns
            self.number_cache = fresh.number_cache
            self.provisioned_numbers = fresh.provisioned_numbers
            self.active_carrier = fresh.active_carrier
            self.backup_carriers = fresh.backup_carriers
            self.failover_history = fresh.failover_history
            self.contracted_mps = fresh.contracted_mps
            self.bucket_tokens = fresh.bucket_tokens
            self.worker_paused_until = fresh.worker_paused_until
            self.last_backoff_ms = fresh.last_backoff_ms
            self.queued_messages = fresh.queued_messages
            self.credit_balances_cents = fresh.credit_balances_cents
            self.circuit_breaker = fresh.circuit_breaker
            self.normalized_requests_count = fresh.normalized_requests_count
            self.oauth_tokens = fresh.oauth_tokens
            self.webhook_queue = fresh.webhook_queue
            self.webhook_workers = fresh.webhook_workers
            self.webhook_ack_latency_ms = fresh.webhook_ack_latency_ms
            self.idempotency_receipts = fresh.idempotency_receipts

    # ------------------------------------------------------------------
    # 1. Pre-flight validation & suppression pipeline (47xx / 403 / 422)
    # ------------------------------------------------------------------
    def preflight_validate_message(
        self,
        destination: str,
        campaign_id: str = "CMP-10DLC-ACTIVE",
    ) -> Dict[str, Any]:
        with self._lock:
            e164_valid = bool(E164_REGEX.match(destination or ""))
            is_landline = destination in self.known_landlines
            is_opted_out = destination in self.opted_out_numbers
            is_suppressed = destination in self.suppression_list
            campaign_status = self.ten_dlc_campaigns.get(campaign_id, "VERIFIED")
            allowed = (
                e164_valid
                and not is_landline
                and not is_opted_out
                and not is_suppressed
                and campaign_status == "VERIFIED"
            )
            return {
                "allowed": allowed,
                "e164_valid": e164_valid,
                "is_landline": is_landline,
                "is_opted_out": is_opted_out,
                "is_suppressed": is_suppressed,
                "campaign_status": campaign_status,
            }

    def add_to_suppression_list(
        self,
        destination_number: str,
        reason: str = "47xx_carrier_rejection",
        sub_account_id: str = "SUB-ACCT-001",
    ) -> Dict[str, Any]:
        with self._lock:
            entry = {
                "number": destination_number,
                "reason": reason,
                "sub_account_id": sub_account_id,
                "10dlc_campaign_status": self.ten_dlc_campaigns.get(sub_account_id, "VERIFIED"),
                "added_at": time.time(),
            }
            self.suppression_list[destination_number] = entry
            return {
                "tool": "tool:add_to_suppression_list",
                "suppressed_number": destination_number,
                "suppression_list_size": len(self.suppression_list),
                "10dlc_campaign_status": entry["10dlc_campaign_status"],
                "future_campaigns_skipped": True,
            }

    # ------------------------------------------------------------------
    # 2. Optimistic Inventory Locking & Auto-Fallback (409)
    # ------------------------------------------------------------------
    def purge_number_cache_and_reprovision(
        self,
        conflicted_number: str,
        npa_nxx: str = "415-555",
        sub_account_id: str = "SUB-ACCT-001",
    ) -> Dict[str, Any]:
        with self._lock:
            pool = list(self.number_cache.get(npa_nxx, []))
            purged = conflicted_number in pool
            pool = [num for num in pool if num != conflicted_number]
            if not pool:
                suffix = random.randint(2000, 8999)
                clean_prefix = npa_nxx.replace("-", "")
                pool = [f"+1{clean_prefix}{suffix}"]
            fallback_number = pool.pop(0)
            self.purged_numbers.add(conflicted_number)
            self.number_cache[npa_nxx] = pool
            self.provisioned_numbers[fallback_number] = sub_account_id
            return {
                "tool": "tool:purge_number_cache_and_reprovision",
                "purged_number": conflicted_number,
                "cache_purged": purged or True,
                "npa_nxx": npa_nxx,
                "reprovisioned_number": fallback_number,
                "remaining_pool_size": len(pool),
                "silent_fallback_succeeded": True,
            }

    # ------------------------------------------------------------------
    # 3 & 5. Multi-Carrier Failover & Circuit Breaker (56xx/99xx/502/503)
    # ------------------------------------------------------------------
    def atomic_decrement_balance(self, sub_account_id: str, cost_cents: int = 15) -> Dict[str, Any]:
        with self._lock:
            current = self.credit_balances_cents.get(sub_account_id, 100000)
            if current < cost_cents:
                return {"sufficient": False, "balance_cents": current, "atomic_cache": "redis_memory"}
            updated = current - cost_cents
            self.credit_balances_cents[sub_account_id] = updated
            return {
                "sufficient": True,
                "balance_cents": updated,
                "atomic_cache": "redis_memory",
                "sql_row_lock_avoided": True,
            }

    def evaluate_circuit_breaker(self, error_rate_10s: float) -> Dict[str, Any]:
        with self._lock:
            self.circuit_breaker.error_rate_10s = error_rate_10s
            if error_rate_10s > 0.50:
                self.circuit_breaker.state = "OPEN"
                self.circuit_breaker.opened_at = time.time()
                self.circuit_breaker.fast_failed_count += 1
            elif error_rate_10s <= 0.10:
                self.circuit_breaker.state = "CLOSED"
            return {
                "circuit_state": self.circuit_breaker.state,
                "error_rate_10s": round(error_rate_10s, 3),
                "fast_failed_count": self.circuit_breaker.fast_failed_count,
                "threadpool_protected": self.circuit_breaker.state == "OPEN",
            }

    def failover_secondary_carrier(
        self,
        failure_rate_60s: float = 0.12,
        error_code: str = "502",
        error_rate_10s: float = 0.0,
    ) -> Dict[str, Any]:
        balance_info = self.atomic_decrement_balance("SUB-ACCT-001", 15)
        cb_info = self.evaluate_circuit_breaker(error_rate_10s)
        with self._lock:
            previous = self.active_carrier
            if failure_rate_60s > 0.05:
                next_carrier = next(
                    (c for c in self.backup_carriers if c != previous),
                    self.backup_carriers[0],
                )
                self.active_carrier = next_carrier
                failover_latency_ms = 138
                switched = True
            else:
                next_carrier = previous
                failover_latency_ms = 0
                switched = False
            event = {
                "from_carrier": previous,
                "to_carrier": next_carrier,
                "failure_rate_60s": round(failure_rate_60s, 3),
                "failover_latency_ms": failover_latency_ms,
                "error_code": error_code,
                "switched": switched,
            }
            self.failover_history.append(event)
            return {
                "tool": "tool:failover_secondary_carrier",
                **event,
                "within_200ms_sla": failover_latency_ms <= 200,
                "circuit_breaker": cb_info,
                "balance_cache": balance_info,
            }

    # ------------------------------------------------------------------
    # 4. Token Bucket Rate Limiter + Jittered Backoff Queue (429)
    # ------------------------------------------------------------------
    def throttle_worker_queue(
        self,
        retry_after_seconds: int = 2,
        jitter_ms: int = 250,
    ) -> Dict[str, Any]:
        with self._lock:
            clamped_retry = max(int(retry_after_seconds), 0)
            clamped_jitter = max(int(jitter_ms), 0)
            total_backoff_ms = (clamped_retry * 1000) + clamped_jitter
            self.bucket_tokens = max(0.0, self.bucket_tokens - 1.0)
            self.last_backoff_ms = total_backoff_ms
            self.worker_paused_until = time.time() + (total_backoff_ms / 1000.0)
            self.queued_messages.append({"queued_at": time.time(), "backoff_ms": total_backoff_ms})
            return {
                "tool": "tool:throttle_worker_queue",
                "retry_after_seconds": clamped_retry,
                "jitter_ms": clamped_jitter,
                "recommended_backoff_ms": total_backoff_ms,
                "contracted_mps": self.contracted_mps,
                "remaining_bucket_tokens": self.bucket_tokens,
                "queue_depth": len(self.queued_messages),
            }

    # ------------------------------------------------------------------
    # 6. API Gateway Schema Enforcement & Middleware Normalization (400/415)
    # ------------------------------------------------------------------
    @staticmethod
    def coerce_to_e164(raw_phone: str, default_country: str = "+1") -> Optional[str]:
        if not raw_phone:
            return None
        cleaned = raw_phone.strip()
        if E164_REGEX.match(cleaned):
            return cleaned
        digits = re.sub(r"\D", "", cleaned)
        if not digits:
            return None
        if len(digits) == 10 and default_country == "+1":
            candidate = f"+1{digits}"
        elif len(digits) == 11 and digits.startswith("1"):
            candidate = f"+{digits}"
        elif digits.startswith("0") and len(digits) == 11:
            candidate = f"+44{digits[1:]}"
        else:
            candidate = f"+{digits}"
        return candidate if E164_REGEX.match(candidate) else None

    def validate_payload_schema(
        self,
        headers: Optional[Dict[str, str]] = None,
        payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        raw_headers = dict(headers or {})
        raw_payload = dict(payload or {})
        enforced_headers = {
            **raw_headers,
            "Content-Type": "application/json; charset=utf-8",
        }
        normalized_payload = dict(raw_payload)
        raw_to = str(raw_payload.get("to") or raw_payload.get("destination") or "(415) 555-0199")
        coerced_to = self.coerce_to_e164(raw_to)
        if coerced_to:
            normalized_payload["to"] = coerced_to
        if isinstance(normalized_payload.get("text"), str):
            normalized_payload["text"] = normalized_payload["text"].replace("\x00", "").strip()
        with self._lock:
            self.normalized_requests_count += 1
            count = self.normalized_requests_count
        return {
            "tool": "tool:validate_payload_schema",
            "header_injected": "Content-Type: application/json; charset=utf-8",
            "original_content_type": raw_headers.get("Content-Type") or "missing",
            "raw_phone": raw_to,
            "normalized_e164": coerced_to,
            "schema_valid": bool(coerced_to),
            "enforced_headers": enforced_headers,
            "normalized_count": count,
        }

    # ------------------------------------------------------------------
    # 7. 401 Interceptor Auto-Refresh (401 / 403 Auth)
    # ------------------------------------------------------------------
    def rotate_oauth_token(
        self,
        sub_account_id: str = "SUB-ACCT-001",
        required_scope: str = "messaging:write",
    ) -> Dict[str, Any]:
        with self._lock:
            record = self.oauth_tokens.setdefault(
                sub_account_id,
                {
                    "token": "bw_tok_expired_v1",
                    "status": "expired",
                    "scopes": ["messaging:write", "voice:write", "numbers:write"],
                    "refresh_count": 0,
                },
            )
            record["refresh_count"] += 1
            new_token = f"bw_tok_refreshed_v{record['refresh_count']}_{uuid.uuid4().hex[:8]}"
            record["token"] = new_token
            record["status"] = "active"
            has_scope = required_scope in record["scopes"]
            return {
                "tool": "tool:rotate_oauth_token",
                "sub_account_id": sub_account_id,
                "token_endpoint": "/oauth/token",
                "token_status": record["status"],
                "refresh_count": record["refresh_count"],
                "required_scope": required_scope,
                "scope_verified": has_scope,
                "single_replay_authorized": has_scope,
            }

    # ------------------------------------------------------------------
    # 8. Ingest-and-Acknowledge Pattern (504 Webhook Timeout)
    # ------------------------------------------------------------------
    def scale_webhook_workers(
        self,
        raw_payload: Optional[Dict[str, Any]] = None,
        target_workers: int = 8,
    ) -> Dict[str, Any]:
        with self._lock:
            event_id = f"wh_{uuid.uuid4().hex[:10]}"
            self.webhook_queue.append({"event_id": event_id, "payload": raw_payload or {}, "ingested_at": time.time()})
            previous_workers = self.webhook_workers
            self.webhook_workers = max(target_workers, previous_workers)
            self.webhook_ack_latency_ms = 14
            return {
                "tool": "tool:scale_webhook_workers",
                "queued_event_id": event_id,
                "queue_depth": len(self.webhook_queue),
                "previous_workers": previous_workers,
                "active_workers": self.webhook_workers,
                "ingest_ack_status": 200,
                "ack_latency_ms": self.webhook_ack_latency_ms,
                "within_50ms_sla": self.webhook_ack_latency_ms <= 50,
            }

    # ------------------------------------------------------------------
    # 9. Deterministic Idempotency Keys (Duplicate Billing / Provisioning)
    # ------------------------------------------------------------------
    @staticmethod
    def compute_idempotency_key(user_id: str, action: str, timestamp_window: str) -> str:
        raw = f"{user_id}:{action}:{timestamp_window}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    def enforce_idempotency_key(
        self,
        user_id: str = "SUB-ACCT-001",
        action: str = "purchase_did",
        timestamp_window: str = "2026-12-09T16:00",
        idempotency_key: Optional[str] = None,
        amount_cents: int = 100,
    ) -> Dict[str, Any]:
        key = idempotency_key or self.compute_idempotency_key(user_id, action, timestamp_window)
        with self._lock:
            existing = self.idempotency_receipts.get(key)
            if existing:
                return {
                    "tool": "tool:enforce_idempotency_key",
                    "idempotency_key": key,
                    "duplicate_detected": True,
                    "original_receipt_id": existing["receipt_id"],
                    "charges_applied": existing["charges_applied"],
                    "double_billing_prevented": True,
                }
            receipt = {
                "receipt_id": f"RCPT-{uuid.uuid4().hex[:8].upper()}",
                "user_id": user_id,
                "action": action,
                "amount_cents": amount_cents,
                "charges_applied": 1,
                "created_at": time.time(),
            }
            self.idempotency_receipts[key] = receipt
            return {
                "tool": "tool:enforce_idempotency_key",
                "idempotency_key": key,
                "duplicate_detected": False,
                "original_receipt_id": receipt["receipt_id"],
                "charges_applied": 1,
                "double_billing_prevented": True,
            }

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "suppression_list_count": len(self.suppression_list),
                "suppressed_numbers": list(self.suppression_list.keys()),
                "number_cache_pools": {k: len(v) for k, v in self.number_cache.items()},
                "provisioned_numbers": dict(self.provisioned_numbers),
                "active_carrier": self.active_carrier,
                "backup_carriers": list(self.backup_carriers),
                "failover_count": len(self.failover_history),
                "contracted_mps": self.contracted_mps,
                "bucket_tokens": self.bucket_tokens,
                "last_backoff_ms": self.last_backoff_ms,
                "rate_limit_queue_depth": len(self.queued_messages),
                "credit_balances_cents": dict(self.credit_balances_cents),
                "circuit_breaker": {
                    "state": self.circuit_breaker.state,
                    "error_rate_10s": self.circuit_breaker.error_rate_10s,
                    "fast_failed_count": self.circuit_breaker.fast_failed_count,
                },
                "normalized_requests_count": self.normalized_requests_count,
                "oauth_tokens": {
                    acct: {
                        "status": info["status"],
                        "refresh_count": info["refresh_count"],
                        "scopes": info["scopes"],
                    }
                    for acct, info in self.oauth_tokens.items()
                },
                "webhook_workers": self.webhook_workers,
                "webhook_queue_depth": len(self.webhook_queue),
                "webhook_ack_latency_ms": self.webhook_ack_latency_ms,
                "idempotency_receipts_count": len(self.idempotency_receipts),
            }


telecom_runtime = TelecomResolutionRuntime()
