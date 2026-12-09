"""Telecom & Bandwidth API SRE Ingestion, Classification, and Scenario Simulation Endpoints."""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.incidents import diagnose_incident
from app.api.orders import create_order as create_order_record
from app.api.recovery import evaluate_recovery
from app.api.serializers import serialize_event, serialize_incident, serialize_order
from app.database import get_db
from app.diagnosis.scenarios import SCENARIOS, get_scenario
from app.models import AuditRecord, Incident, Order, OrderEvent, RecoveryAction
from app.schemas import OrderCreate
from app.services.order_processing import advance_order_stage
from app.telecom.resolutions import telecom_runtime
from app.telecom.sre_agent import classify_and_remediate_log
from app.utils.helpers import incident_number_from_id, new_id, now

router = APIRouter(prefix="/telecom", tags=["Telecom SRE"])


class SRELiveLogIngestRequest(BaseModel):
    http_status: Optional[int] = None
    provider_error_code: Optional[str] = None
    endpoint: str = "/api/v2/users/SUB-ACCT-001/messages"
    method: str = "POST"
    sub_account_id: str = "SUB-ACCT-001"
    destination_number_masked: str = "+1415555****"
    headers: Dict[str, Any] = Field(default_factory=lambda: {"X-Request-Id": "req-bw-90210"})
    failure_rate_60s: float = Field(default=0.14, ge=0.0, le=1.0)
    error_rate_10s: float = Field(default=0.65, ge=0.0, le=1.0)
    is_auth_error: Optional[bool] = None
    npa_nxx: str = "415-555"
    idempotency_key: Optional[str] = None
    payload: Dict[str, Any] = Field(default_factory=dict)


class PreflightCheckRequest(BaseModel):
    destination: str = "(415) 555-0199"
    campaign_id: str = "CMP-10DLC-ACTIVE"
    headers: Dict[str, str] = Field(default_factory=dict)
    text: str = "Your verification code is 482910"


class TelecomScenarioRunRequest(BaseModel):
    scenario_id: str
    http_status: Optional[int] = None
    provider_error_code: Optional[str] = None
    retry_after_seconds: int = Field(default=2, ge=0, le=300)
    failure_rate_60s: float = Field(default=0.14, ge=0.0, le=1.0)
    error_rate_10s: float = Field(default=0.65, ge=0.0, le=1.0)
    raw_phone: str = "(415) 555-0199"
    npa_nxx: str = "415-555"
    destination_number_masked: str = "+1415555****"
    sub_account_id: str = "SUB-ACCT-001"
    idempotency_key: Optional[str] = None


@router.get("/scenarios")
def list_telecom_scenarios():
    return {
        "scenarios": SCENARIOS,
        "runtime_state": telecom_runtime.snapshot(),
    }


@router.get("/state")
def get_telecom_runtime_state():
    return telecom_runtime.snapshot()


@router.post("/reset-runtime")
def reset_telecom_runtime():
    telecom_runtime.reset()
    return telecom_runtime.snapshot()


@router.post("/preflight-check")
def run_preflight_check(payload: PreflightCheckRequest):
    normalized = telecom_runtime.validate_payload_schema(
        headers=payload.headers,
        payload={"to": payload.destination, "text": payload.text},
    )
    e164_target = normalized.get("normalized_e164") or payload.destination
    validation = telecom_runtime.preflight_validate_message(
        destination=e164_target,
        campaign_id=payload.campaign_id,
    )
    return {
        "middleware_normalization": normalized,
        "preflight_validation": validation,
        "runtime_state": telecom_runtime.snapshot(),
    }


@router.post("/ingest-log")
def ingest_api_error_log(payload: SRELiveLogIngestRequest):
    result = classify_and_remediate_log(
        http_status=payload.http_status,
        provider_error_code=payload.provider_error_code,
        endpoint=payload.endpoint,
        method=payload.method,
        sub_account_id=payload.sub_account_id,
        destination_number_masked=payload.destination_number_masked,
        headers=payload.headers,
        failure_rate_60s=payload.failure_rate_60s,
        error_rate_10s=payload.error_rate_10s,
        is_auth_error=payload.is_auth_error,
        npa_nxx=payload.npa_nxx,
        idempotency_key=payload.idempotency_key,
        payload=payload.payload,
    )
    return {
        "sre_output": result.to_strict_json(),
        "execution_details": result.execution_details,
        "runtime_state": telecom_runtime.snapshot(),
    }


def _build_telecom_evidence(
    scenario: Dict[str, Any],
    order: Order,
    incident: Incident,
    action: Optional[RecoveryAction],
    verification: Optional[dict],
    sre_json: Dict[str, Any],
) -> tuple[list, list]:
    inc_ev = incident.evidence
    act_meta = action.metadata_dict if action else {}
    ver_ev = (verification or {}).get("evidence") or {}

    diagnostic = [
        {"label": "Order ID", "value": order.order_number, "source": "Persisted order", "classification": "observed"},
        {"label": "Incident Category", "value": sre_json["incident_category"], "source": "SRE Classifier", "classification": "observed"},
        {"label": "HTTP / Provider Code", "value": f"HTTP {incident.http_status_code or '—'} · {inc_ev.get('provider_error_code', '—')}", "source": "API error log", "classification": "observed"},
        {"label": "Sub-Account ID", "value": inc_ev.get("sub_account_id", "SUB-ACCT-001"), "source": "API error log", "classification": "observed"},
        {"label": "Endpoint", "value": inc_ev.get("endpoint", f"/api/v2/{scenario['service']}"), "source": "API error log", "classification": "observed"},
        {"label": "Retryable", "value": "Yes" if sre_json["is_retryable"] else "No (Fix before retry)", "source": "SRE Execution Rules", "classification": "verified"},
    ]

    recovery = [
        {"label": "Automated Tool", "value": sre_json["automated_action_triggered"], "source": "SRE Router", "classification": "verified"},
        {"label": "Recommended Backoff", "value": f"{sre_json['recommended_backoff_ms']} ms", "source": "SRE Router", "classification": "observed"},
    ]
    for key in (
        "suppressed_number",
        "10dlc_campaign_status",
        "purged_number",
        "reprovisioned_number",
        "from_carrier",
        "to_carrier",
        "failover_latency_ms",
        "recommended_backoff_ms",
        "contracted_mps",
        "header_injected",
        "normalized_e164",
        "token_status",
        "refresh_count",
        "queued_event_id",
        "ack_latency_ms",
        "active_workers",
        "idempotency_key",
        "original_receipt_id",
        "charges_applied",
    ):
        val = ver_ev.get(key) if key in ver_ev else act_meta.get(key)
        if val is not None and val != "":
            recovery.append({
                "label": key.replace("_", " ").title(),
                "value": val,
                "source": "Remediation runtime",
                "classification": "observed",
            })

    cb = act_meta.get("circuit_breaker") or ver_ev.get("circuit_breaker")
    if isinstance(cb, dict):
        recovery.append({
            "label": "Circuit Breaker State",
            "value": f"{cb.get('circuit_state')} (10s err: {int(cb.get('error_rate_10s', 0) * 100)}%)",
            "source": "Circuit breaker",
            "classification": "observed",
        })

    if verification:
        recovery.append({
            "label": "Verification Status",
            "value": verification.get("status", "UNKNOWN"),
            "source": "Independent verification",
            "classification": "verified" if verification.get("status") == "VERIFIED" else "observed",
        })

    return diagnostic, recovery


@router.post("/run-scenario")
def run_telecom_scenario(
    payload: TelecomScenarioRunRequest,
    db: Session = Depends(get_db),
):
    scenario = get_scenario(payload.scenario_id)
    if not scenario:
        raise HTTPException(status_code=404, detail=f"Unknown telecom scenario '{payload.scenario_id}'.")

    http_status = payload.http_status if payload.http_status is not None else scenario["http_status"]
    provider_code = payload.provider_error_code or scenario.get("provider_error_code")
    endpoint_by_id = {
        "carrier-rejection": f"/api/v2/users/{payload.sub_account_id}/messages",
        "number-provisioning-conflict": f"/api/v2/users/{payload.sub_account_id}/orders",
        "carrier-downstream-failover": f"/api/v2/users/{payload.sub_account_id}/calls",
        "throughput-throttling": f"/api/v2/users/{payload.sub_account_id}/messages",
        "threadpool-starvation": f"/api/v2/users/{payload.sub_account_id}/messages",
        "schema-header-mismatch": f"/api/v2/users/{payload.sub_account_id}/messages",
        "token-expiration-auth": f"/api/v2/users/{payload.sub_account_id}/messages",
        "webhook-delivery-timeout": "/webhooks/bandwidth/dlr",
        "duplicate-billing-idempotency": f"/api/v2/users/{payload.sub_account_id}/billing/topup",
    }
    endpoint = endpoint_by_id.get(scenario["id"], f"/api/v2/{scenario['service']}")

    headers: Dict[str, Any] = {"X-Request-Id": f"req-{new_id()[:8]}"}
    if scenario["id"] == "throughput-throttling":
        headers["Retry-After"] = str(payload.retry_after_seconds)
    if scenario["id"] == "schema-header-mismatch":
        headers["Content-Type"] = "text/plain"

    idem_key = payload.idempotency_key or (
        telecom_runtime.compute_idempotency_key(
            payload.sub_account_id,
            "billing_topup",
            "2026-12-09T16:00",
        )
        if scenario["id"] == "duplicate-billing-idempotency"
        else None
    )
    if scenario["id"] == "duplicate-billing-idempotency":
        # Seed initial charge receipt so retry demonstrates duplicate prevention
        telecom_runtime.enforce_idempotency_key(
            user_id=payload.sub_account_id,
            action="billing_topup",
            idempotency_key=idem_key,
        )

    order_data = create_order_record(
        OrderCreate(
            customer_name=f"Telecom Tenant ({payload.sub_account_id})",
            customer_email="sre-alerts@telecom-portal.test",
            product=scenario["short_label"],
            quantity=1,
            delivery_address=f"{payload.sub_account_id} · {payload.npa_nxx}",
            is_demo=True,
            metadata={"sub_account_id": payload.sub_account_id, "scenario_id": scenario["id"]},
        ),
        db,
    )
    order = db.query(Order).filter(Order.id == order_data["id"]).first()
    if not order:
        raise HTTPException(status_code=500, detail="Telecom demo order was not persisted.")

    stages = ("created", "payment", "inventory", "warehouse", "logistics", "provisioning")
    target_stage = scenario["blocked_stage"]
    while order.current_stage != target_stage:
        if stages.index(order.current_stage) > stages.index(target_stage):
            break
        advance_order_stage(order, db)
        db.refresh(order)

    before_snapshot = {
        "status": order.status,
        "current_stage": order.current_stage,
        "active_carrier": telecom_runtime.active_carrier,
    }

    failure_at = now()
    scenario_evidence = {
        "scenario_id": scenario["id"],
        "endpoint": endpoint,
        "method": "POST",
        "sub_account_id": payload.sub_account_id,
        "destination_number_masked": payload.destination_number_masked,
        "provider_error_code": provider_code,
        "headers": headers,
        "retry_after_seconds": payload.retry_after_seconds,
        "failure_rate_60s": payload.failure_rate_60s,
        "error_rate_10s": payload.error_rate_10s,
        "raw_phone": payload.raw_phone,
        "npa_nxx": payload.npa_nxx,
        "idempotency_key": idem_key,
        "idempotent_action": "billing_topup",
        "payload": {"to": payload.raw_phone, "text": "Telecom alert dispatch"},
    }

    db.add(OrderEvent(
        id=new_id(),
        order_id=order.id,
        event_type=f"injected_{scenario['failure_type']}",
        stage=order.current_stage,
        service=scenario["service"],
        description=scenario["expected_behavior"],
        status="failure",
        http_status=http_status,
        response_time_ms=30000 if http_status == 504 else 380,
        created_at=failure_at,
        metadata_=json.dumps(scenario_evidence),
    ))

    inc_count = db.query(Incident).count() + 1
    inc_num = incident_number_from_id(inc_count)
    while db.query(Incident).filter(Incident.incident_number == inc_num).first():
        inc_count += 1
        inc_num = incident_number_from_id(inc_count)

    incident = Incident(
        id=new_id(),
        incident_number=inc_num,
        order_id=order.id,
        service=scenario["service"],
        failure_type=scenario["failure_type"],
        failure_category=scenario["category_key"],
        severity=scenario["severity"],
        risk_level=scenario["risk_level"],
        status="open",
        root_cause=scenario["expected_diagnosis"],
        evidence_=json.dumps(scenario_evidence),
        ai_confidence=0.96,
        recommended_action=scenario["recommended_action"],
        recovery_policy=scenario["recovery_policy"],
        http_status_code=http_status,
        error_message=f"HTTP {http_status} ({provider_code}) on {endpoint}",
        created_at=failure_at,
        updated_at=failure_at,
        is_demo=True,
    )
    db.add(incident)
    db.add(AuditRecord(
        id=new_id(),
        incident_id=incident.id,
        order_id=order.id,
        action="telecom_error_ingested",
        actor="system",
        description=f"Ingested {scenario['name']} on {endpoint} -> {inc_num}.",
        created_at=failure_at,
    ))
    db.commit()
    db.refresh(incident)

    diagnosis = diagnose_incident(incident.id, db)
    evaluation = evaluate_recovery(incident.id, db)
    db.refresh(incident)
    db.refresh(order)

    # Produce the strict SRE Agent JSON output matching the exact Execution Rules
    sre_classification = classify_and_remediate_log(
        http_status=http_status,
        provider_error_code=provider_code,
        endpoint=endpoint,
        method="POST",
        sub_account_id=payload.sub_account_id,
        destination_number_masked=payload.destination_number_masked,
        headers=headers,
        failure_rate_60s=payload.failure_rate_60s,
        error_rate_10s=payload.error_rate_10s,
        is_auth_error=(scenario["id"] == "token-expiration-auth"),
        npa_nxx=payload.npa_nxx,
        idempotency_key=idem_key,
        payload={"to": payload.raw_phone},
    )
    sre_json = sre_classification.to_strict_json()

    action = (
        db.query(RecoveryAction)
        .filter(RecoveryAction.incident_id == incident.id)
        .order_by(RecoveryAction.created_at.desc())
        .first()
    )
    timeline = (
        db.query(OrderEvent)
        .filter(OrderEvent.order_id == order.id)
        .order_by(OrderEvent.created_at.asc(), OrderEvent.id.asc())
        .all()
    )
    audit = (
        db.query(AuditRecord)
        .filter(AuditRecord.order_id == order.id)
        .order_by(AuditRecord.created_at.asc(), AuditRecord.id.asc())
        .all()
    )
    verification = evaluation.get("verification")
    diagnostic_evidence, recovery_evidence = _build_telecom_evidence(
        scenario=scenario,
        order=order,
        incident=incident,
        action=action,
        verification=verification,
        sre_json=sre_json,
    )

    after_snapshot = {
        "status": order.status,
        "current_stage": order.current_stage,
        "active_carrier": telecom_runtime.active_carrier,
    }

    return {
        "scenario_id": scenario["id"],
        "scenario": scenario,
        "sre_output": sre_json,
        "order": serialize_order(order),
        "incident": serialize_incident(incident),
        "diagnosis": diagnosis,
        "recovery_action": evaluation.get("recovery_action"),
        "verification": verification or {
            "status": "PENDING",
            "message": "Verification pending.",
            "evidence": {},
        },
        "before_order_state": before_snapshot,
        "after_order_state": after_snapshot,
        "diagnostic_evidence": diagnostic_evidence,
        "recovery_evidence": recovery_evidence,
        "timeline": [serialize_event(ev) for ev in timeline],
        "audit": [
            {
                "id": rec.id,
                "incident_id": rec.incident_id,
                "order_id": rec.order_id,
                "action": rec.action,
                "actor": rec.actor,
                "description": rec.description,
                "created_at": rec.created_at.isoformat() if rec.created_at else None,
            }
            for rec in audit
        ],
        "runtime_state": telecom_runtime.snapshot(),
    }
