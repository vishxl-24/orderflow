"""Incidents API endpoints."""
import logging
import os
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Incident, OrderEvent, ServiceHealth, AuditRecord
from app.schemas import IncidentStatusUpdate
from app.diagnosis.engine import DiagnosisEngine
from app.utils.helpers import new_id, now
from app.api.serializers import serialize_incident, serialize_event

router = APIRouter(prefix="/incidents", tags=["Incidents"])
diagnosis_engine = DiagnosisEngine()
logger = logging.getLogger(__name__)


@router.get("")
@router.get("/")
def list_incidents(
    status: Optional[str] = None,
    severity: Optional[str] = None,
    service: Optional[str] = None,
    failure_type: Optional[str] = None,
    risk_level: Optional[str] = None,
    db: Session = Depends(get_db),
):
    q = db.query(Incident)
    if status and status != "all":
        q = q.filter(Incident.status == status)
    if severity and severity != "all":
        q = q.filter(Incident.severity == severity)
    if service and service != "all":
        q = q.filter(Incident.service.ilike(service))
    if failure_type and failure_type != "all":
        q = q.filter(Incident.failure_type == failure_type)
    if risk_level and risk_level != "all":
        q = q.filter(Incident.risk_level == risk_level)

    incidents = q.order_by(Incident.created_at.desc()).all()
    return [serialize_incident(inc, include_order=True) for inc in incidents]


@router.get("/{incident_id}")
def get_incident(incident_id: str, db: Session = Depends(get_db)):
    inc = db.query(Incident).filter(Incident.id == incident_id).first()
    if not inc:
        raise HTTPException(status_code=404, detail="Incident not found")
    return serialize_incident(inc, include_order=True)


@router.get("/{incident_id}/timeline")
def get_incident_timeline(incident_id: str, db: Session = Depends(get_db)):
    inc = db.query(Incident).filter(Incident.id == incident_id).first()
    if not inc:
        raise HTTPException(status_code=404, detail="Incident not found")
    events = (
        db.query(OrderEvent)
        .filter(OrderEvent.order_id == inc.order_id)
        .order_by(OrderEvent.created_at.asc())
        .all()
    )
    return [serialize_event(e) for e in events]


@router.post("/{incident_id}/diagnose")
def diagnose_incident(incident_id: str, db: Session = Depends(get_db)):
    inc = db.query(Incident).filter(Incident.id == incident_id).first()
    if not inc:
        raise HTTPException(status_code=404, detail="Incident not found")

    events = (
        db.query(OrderEvent)
        .filter(OrderEvent.order_id == inc.order_id)
        .order_by(OrderEvent.created_at.asc())
        .all()
    )
    event_dicts = [serialize_event(e) for e in events]

    health_rows = db.query(ServiceHealth).all()
    health_map = {
        h.service_name.lower(): {
            "status": h.status,
            "error_rate": h.error_rate,
            "response_time_ms": h.response_time_ms,
        }
        for h in health_rows
    }

    inc_data = {
        "failure_type": inc.failure_type,
        "service": inc.service.lower(),
        "http_status_code": inc.http_status_code,
        "error_message": inc.error_message,
        "evidence": inc.evidence,
    }

    result = diagnosis_engine.diagnose(inc_data, event_dicts, health_map)
    explanation = result.explanation
    is_llm_generated = False

    # Optional Gemini enrichment if GEMINI_API_KEY is configured
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if gemini_key and gemini_key != "your_gemini_api_key_here":
        try:
            import google.generativeai as genai
            genai.configure(api_key=gemini_key)
            model = genai.GenerativeModel("gemini-1.5-flash")
            prompt = (
                f"You are an SRE assistant for OrderFlow Sentinel. Briefly explain this incident in 2-3 clear sentences "
                f"for an operations engineer:\n"
                f"Service: {inc.service}\nFailure Type: {inc.failure_type}\n"
                f"HTTP Status: {inc.http_status_code}\n"
                f"Rule-based Root Cause: {result.root_cause}\nRecommended Action: {result.recommended_action}"
            )
            resp = model.generate_content(prompt)
            if resp and resp.text:
                explanation = resp.text.strip()
                is_llm_generated = True
        except Exception:
            logger.exception("Optional Gemini diagnosis enrichment failed; using rule-based explanation.")

    # Persist diagnosis onto incident
    inc.failure_category = result.failure_category
    inc.root_cause = result.root_cause
    inc.evidence = result.evidence
    inc.severity = result.severity
    inc.risk_level = result.risk_level
    inc.recommended_action = result.recommended_action
    inc.recovery_policy = result.recovery_policy
    inc.ai_confidence = result.confidence
    if inc.status == "open":
        inc.status = "diagnosing"
    inc.updated_at = now()

    audit = AuditRecord(
        id=new_id(),
        incident_id=inc.id,
        order_id=inc.order_id,
        action="diagnosis_completed",
        actor="system",
        description=f"Diagnosed {inc.incident_number}: {result.root_cause} (confidence {result.confidence:.0%}).",
        created_at=now(),
    )
    db.add(audit)
    db.commit()
    db.refresh(inc)

    return {
        "failure_category": result.failure_category,
        "root_cause": result.root_cause,
        "evidence": result.evidence,
        "severity": result.severity,
        "risk_level": result.risk_level,
        "recommended_action": result.recommended_action,
        "recovery_policy": result.recovery_policy,
        "confidence": result.confidence,
        "explanation": explanation,
        "is_llm_generated": is_llm_generated,
    }


@router.put("/{incident_id}/status")
def update_incident_status(
    incident_id: str, payload: IncidentStatusUpdate, db: Session = Depends(get_db)
):
    inc = db.query(Incident).filter(Incident.id == incident_id).first()
    if not inc:
        raise HTTPException(status_code=404, detail="Incident not found")
    if payload.status == "resolved":
        raise HTTPException(
            status_code=409,
            detail="Incidents can only be resolved after recovery outcome verification.",
        )
    if payload.status != "escalated":
        raise HTTPException(
            status_code=422,
            detail="Use diagnosis and recovery workflows for other incident state transitions.",
        )
    inc.status = payload.status
    inc.updated_at = now()
    db.add(AuditRecord(
        id=new_id(),
        incident_id=inc.id,
        order_id=inc.order_id,
        action="incident_escalated",
        actor="human",
        description="Incident escalated for manual operations review.",
        created_at=now(),
    ))
    db.commit()
    db.refresh(inc)
    return serialize_incident(inc, include_order=True)
