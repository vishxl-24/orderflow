"""Serialization helpers converting SQLAlchemy ORM models to API dicts."""
from __future__ import annotations
import json
from typing import Any, Dict


def _parse_json(val: Any) -> Dict[str, Any]:
    if isinstance(val, dict):
        return val
    try:
        return json.loads(val or "{}")
    except Exception:
        return {}


def serialize_order(o) -> Dict[str, Any]:
    return {
        "id": o.id,
        "order_number": o.order_number,
        "customer_name": o.customer_name,
        "customer_email": o.customer_email,
        "product": o.product,
        "quantity": o.quantity,
        "delivery_address": o.delivery_address,
        "status": o.status,
        "current_stage": o.current_stage,
        "total_amount": o.total_amount,
        "created_at": o.created_at.isoformat() if o.created_at else None,
        "updated_at": o.updated_at.isoformat() if o.updated_at else None,
        "sla_deadline": o.sla_deadline.isoformat() if o.sla_deadline else None,
        "is_demo": o.is_demo,
        "metadata": _parse_json(o.metadata_),
    }


def serialize_event(e) -> Dict[str, Any]:
    return {
        "id": e.id,
        "order_id": e.order_id,
        "event_type": e.event_type,
        "stage": e.stage,
        "service": e.service,
        "description": e.description,
        "status": e.status,
        "http_status": e.http_status,
        "response_time_ms": e.response_time_ms,
        "created_at": e.created_at.isoformat() if e.created_at else None,
        "metadata": _parse_json(e.metadata_),
    }


def serialize_incident(inc, include_order: bool = False) -> Dict[str, Any]:
    actions = sorted(
        getattr(inc, "recovery_actions", []) or [],
        key=lambda item: item.created_at or "",
        reverse=True,
    )
    approvals = sorted(
        getattr(inc, "approvals", []) or [],
        key=lambda item: item.created_at or "",
        reverse=True,
    )
    investigations = sorted(
        getattr(inc, "investigation_tasks", []) or [],
        key=lambda item: item.created_at or "",
        reverse=True,
    )
    latest_action = actions[0] if actions else None
    latest_approval = approvals[0] if approvals else None
    active_investigation = next(
        (task for task in investigations if task.status in ("open", "in_progress")),
        None,
    )
    verification = (
        _parse_json(latest_action.metadata_).get("verification", {})
        if latest_action else {}
    )
    if inc.status == "resolved":
        next_action = "none — independently verified"
    elif latest_approval and latest_approval.status == "pending":
        next_action = "review approval"
    elif active_investigation:
        next_action = "complete investigation"
    elif inc.status in ("investigation_required", "recovery_failed", "escalated"):
        next_action = "open investigation"
    elif inc.status == "recovering":
        next_action = "record evidence and verify"
    else:
        next_action = "diagnose and evaluate policy"
    recovery_mode = (
        "human approval"
        if latest_approval and latest_approval.status == "pending"
        else "investigation"
        if active_investigation or inc.status in ("investigation_required", "recovery_failed", "escalated")
        else "automatic"
        if latest_action and latest_action.automatic
        else "not evaluated"
    )
    data = {
        "id": inc.id,
        "incident_number": inc.incident_number,
        "order_id": inc.order_id,
        "service": inc.service,
        "failure_type": inc.failure_type,
        "failure_category": inc.failure_category,
        "severity": inc.severity,
        "risk_level": inc.risk_level,
        "status": inc.status,
        "root_cause": inc.root_cause,
        "evidence": _parse_json(inc.evidence_),
        "ai_confidence": inc.ai_confidence,
        "recommended_action": inc.recommended_action,
        "recovery_policy": inc.recovery_policy,
        "created_at": inc.created_at.isoformat() if inc.created_at else None,
        "updated_at": inc.updated_at.isoformat() if inc.updated_at else None,
        "resolved_at": inc.resolved_at.isoformat() if inc.resolved_at else None,
        "http_status_code": inc.http_status_code,
        "error_message": inc.error_message,
        "is_demo": inc.is_demo,
        "recovery_mode": recovery_mode,
        "assigned_reviewer": latest_approval.reviewer if latest_approval else None,
        "escalation_reason": (
            active_investigation.reason
            if active_investigation
            else latest_action.error if latest_action and latest_action.error
            else ""
        ),
        "next_action": next_action,
        "recovery_result": verification.get("status", latest_action.status if latest_action else None),
    }
    if include_order and getattr(inc, "order", None) is not None:
        data["order"] = serialize_order(inc.order)
    return data


def serialize_recovery_action(ra) -> Dict[str, Any]:
    return {
        "id": ra.id,
        "incident_id": ra.incident_id,
        "order_id": ra.order_id,
        "action_type": ra.action_type,
        "description": ra.description,
        "risk_level": ra.risk_level,
        "status": ra.status,
        "automatic": ra.automatic,
        "policy_name": ra.policy_name,
        "retry_count": ra.retry_count,
        "max_retries": ra.max_retries,
        "result": ra.result,
        "error": ra.error,
        "created_at": ra.created_at.isoformat() if ra.created_at else None,
        "executed_at": ra.executed_at.isoformat() if ra.executed_at else None,
        "completed_at": ra.completed_at.isoformat() if ra.completed_at else None,
        "metadata": _parse_json(ra.metadata_),
    }


def serialize_approval(ap, include_relations: bool = False) -> Dict[str, Any]:
    data = {
        "id": ap.id,
        "incident_id": ap.incident_id,
        "recovery_action_id": ap.recovery_action_id,
        "order_id": ap.order_id,
        "proposed_action": ap.proposed_action,
        "reason": ap.reason,
        "risk_level": ap.risk_level,
        "evidence": _parse_json(ap.evidence_),
        "status": ap.status,
        "reviewer": ap.reviewer,
        "reviewer_notes": ap.reviewer_notes,
        "created_at": ap.created_at.isoformat() if ap.created_at else None,
        "reviewed_at": ap.reviewed_at.isoformat() if ap.reviewed_at else None,
    }
    if include_relations and getattr(ap, "incident", None) is not None:
        data["incident"] = serialize_incident(ap.incident)
        if getattr(ap.incident, "order", None) is not None:
            data["order"] = serialize_order(ap.incident.order)
        if getattr(ap, "recovery_action", None) is not None:
            data["recovery_action"] = serialize_recovery_action(ap.recovery_action)
        active_task = next(
            (
                task for task in sorted(
                    getattr(ap.incident, "investigation_tasks", []) or [],
                    key=lambda item: item.created_at or "",
                    reverse=True,
                )
                if task.status in ("open", "in_progress")
            ),
            None,
        )
        if active_task:
            data["investigation_task"] = {
                "id": active_task.id,
                "status": active_task.status,
                "assigned_to": active_task.assigned_to,
                "reason": active_task.reason,
            }
    return data


def serialize_investigation(task, include_relations: bool = False) -> Dict[str, Any]:
    data = {
        "id": task.id,
        "incident_id": task.incident_id,
        "order_id": task.order_id,
        "reason": task.reason,
        "evidence": _parse_json(task.evidence_),
        "missing_information": task.missing_information,
        "recommended_investigation": task.recommended_investigation,
        "assigned_to": task.assigned_to,
        "status": task.status,
        "findings": task.findings,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "updated_at": task.updated_at.isoformat() if task.updated_at else None,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
    }
    if include_relations and getattr(task, "incident", None) is not None:
        data["incident"] = serialize_incident(task.incident, include_order=True)
        if task.incident.order is not None:
            data["order"] = serialize_order(task.incident.order)
    return data


def serialize_audit(a) -> Dict[str, Any]:
    return {
        "id": a.id,
        "incident_id": a.incident_id,
        "order_id": a.order_id,
        "action": a.action,
        "actor": a.actor,
        "description": a.description,
        "metadata": _parse_json(a.metadata_),
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


def serialize_notification(n) -> Dict[str, Any]:
    return {
        "id": n.id,
        "order_id": n.order_id,
        "incident_id": n.incident_id,
        "message": n.message,
        "type": n.type,
        "created_at": n.created_at.isoformat() if n.created_at else None,
        "is_read": n.is_read,
    }


def serialize_service_health(s) -> Dict[str, Any]:
    return {
        "id": s.id,
        "service_name": s.service_name,
        "status": s.status,
        "response_time_ms": s.response_time_ms,
        "error_rate": s.error_rate,
        "last_checked": s.last_checked.isoformat() if s.last_checked else None,
        "metadata": _parse_json(s.metadata_),
    }


def serialize_policy(p) -> Dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "failure_type": p.failure_type,
        "risk_level": p.risk_level,
        "auto_recover": p.auto_recover,
        "max_retries": p.max_retries,
        "retry_delay_seconds": p.retry_delay_seconds,
        "backoff_multiplier": p.backoff_multiplier,
        "confidence_threshold": p.confidence_threshold,
        "require_approval": p.require_approval,
        "sla_threshold_minutes": p.sla_threshold_minutes,
        "enabled": p.enabled,
        "description": p.description,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }


def serialize_feedback(f) -> Dict[str, Any]:
    return {
        "id": f.id,
        "incident_id": f.incident_id,
        "diagnosis_correct": f.diagnosis_correct,
        "recovery_successful": f.recovery_successful,
        "notes": f.notes,
        "created_at": f.created_at.isoformat() if f.created_at else None,
    }
