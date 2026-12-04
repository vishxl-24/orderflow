"""Dashboard API endpoints."""
from datetime import timedelta
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Order,
    Incident,
    RecoveryAction,
    Approval,
    InvestigationTask,
    ServiceHealth,
    OrderEvent,
    CustomerNotification,
)
from app.api.serializers import serialize_incident, serialize_service_health
from app.utils.helpers import now, parse_utc_datetime

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get("/metrics")
def get_metrics(db: Session = Depends(get_db)):
    total_orders = db.query(Order).count()
    orders_processing = (
        db.query(Order)
        .filter(Order.status.notin_(["completed", "failed", "on_hold", "created"]))
        .count()
    )
    active_incidents = (
        db.query(Incident)
        .filter(Incident.status.notin_(["resolved"]))
        .count()
    )
    pending_approval = (
        db.query(Approval)
        .filter(Approval.status == "pending")
        .count()
    )
    pending_investigations = (
        db.query(InvestigationTask)
        .filter(InvestigationTask.status.in_(("open", "in_progress")))
        .count()
    )
    actions = db.query(RecoveryAction).all()
    incidents = db.query(Incident).all()
    incident_status_by_id = {incident.id: incident.status for incident in incidents}
    verified = [
        action for action in actions
        if action.metadata_dict.get("verification", {}).get("status") == "VERIFIED"
    ]
    unverified = [
        action for action in actions
        if action.metadata_dict.get("verification", {}).get("status") != "VERIFIED"
    ]
    recovery_durations = []
    detection_durations = []
    duplicate_charges_prevented = 0
    recovery_failures = 0
    pending_verification = 0
    for action in verified:
        verification = action.metadata_dict.get("verification", {})
        evidence = verification.get("actual_evidence", {})
        if (
            action.action_type == "verify_payment_status"
            and evidence.get("payment_status") == "confirmed"
            and evidence.get("new_charge_attempts_recorded") == 0
        ):
            duplicate_charges_prevented += 1
        if action.executed_at and verification.get("timestamp"):
            verified_at = parse_utc_datetime(verification["timestamp"])
            if verified_at is None:
                continue
            duration = (verified_at - action.executed_at).total_seconds()
            if duration >= 0:
                recovery_durations.append(duration)
    for action in actions:
        verification_status = action.metadata_dict.get("verification", {}).get("status")
        if action.status == "failed" or verification_status == "FAILED":
            recovery_failures += 1
        if verification_status in ("PENDING", "UNKNOWN") or (
            verification_status is None
            and action.status == "succeeded"
            and incident_status_by_id.get(action.incident_id) != "resolved"
        ):
            pending_verification += 1
    for incident in incidents:
        expected_types = {
            f"injected_{incident.failure_type}",
            incident.failure_type,
            "duplicate_order_blocked" if incident.failure_type == "duplicate_order" else "",
        }
        failure_events = (
            db.query(OrderEvent)
            .filter(
                OrderEvent.order_id == incident.order_id,
                OrderEvent.status == "failure",
                OrderEvent.event_type.in_(expected_types),
            )
            .all()
        )
        observed_failure = max(
            (
                event for event in failure_events
                if event.created_at and incident.created_at and event.created_at <= incident.created_at
            ),
            key=lambda event: event.created_at,
            default=None,
        )
        if observed_failure and incident.created_at:
            duration = (incident.created_at - observed_failure.created_at).total_seconds()
            if duration >= 0:
                detection_durations.append(duration)
    total_actions = len(actions)
    success_rate = round(len(verified) / total_actions, 3) if total_actions else 0.0
    automatic_attempts = [
        action for action in actions
        if action.metadata_dict.get("automation_eligible", action.automatic)
    ]
    eligible_automatic_incidents = {action.incident_id for action in automatic_attempts}
    verified_automatic_incidents = {
        action.incident_id for action in verified if action.automatic
    } & eligible_automatic_incidents
    automatic_recovery_rate = (
        round(len(verified_automatic_incidents) / len(eligible_automatic_incidents) * 100, 1)
        if eligible_automatic_incidents else None
    )
    human_intervention_incidents = {
        approval.incident_id
        for approval in db.query(Approval).filter(Approval.status == "pending").all()
    }
    human_intervention_incidents.update(
        task.incident_id
        for task in db.query(InvestigationTask)
        .filter(InvestigationTask.status.in_(("open", "in_progress")))
        .all()
    )
    human_intervention_incidents.update(
        incident.id
        for incident in incidents
        if incident.status in ("pending_approval", "investigating", "investigation_required", "recovery_failed", "escalated")
    )
    human_intervention_rate = (
        round(len(human_intervention_incidents) / len(incidents) * 100, 1)
        if incidents else None
    )
    sla_breaches = len({
        incident.order_id for incident in incidents
        if incident.failure_type == "sla_breach"
    })

    return {
        "total_orders": total_orders,
        "total_affected_orders": len({incident.order_id for incident in incidents}),
        "orders_processing": orders_processing,
        "active_incidents": active_incidents,
        "total_incidents": len(incidents),
        "auto_recovered": len(verified_automatic_incidents),
        "pending_approval": pending_approval,
        "pending_approvals": pending_approval,
        "investigation_tasks": pending_investigations,
        "recovery_success_rate": success_rate,
        "automatic_recovery_rate": automatic_recovery_rate,
        "autonomous_recovery_percentage": automatic_recovery_rate,
        "human_intervention_rate": human_intervention_rate,
        "automatic_recovery_attempts": len(automatic_attempts),
        "eligible_automatic_attempts": len(automatic_attempts),
        "eligible_automatic_incidents": len(eligible_automatic_incidents),
        "human_intervention_incidents": len(human_intervention_incidents),
        "human_intervention_cases": len(human_intervention_incidents),
        "verified_recoveries": len(verified),
        "unverified_or_failed_recoveries": len(unverified),
        "recovery_failures": recovery_failures,
        "pending_verification": pending_verification,
        "average_detection_time_seconds": (
            round(sum(detection_durations) / len(detection_durations), 2)
            if detection_durations else None
        ),
        "average_recovery_duration_seconds": (
            round(sum(recovery_durations) / len(recovery_durations), 2)
            if recovery_durations else None
        ),
        "sla_breaches": sla_breaches,
        "duplicate_charges_prevented": duplicate_charges_prevented,
        "customer_notifications": db.query(CustomerNotification).count(),
    }


@router.get("/service-health")
def get_service_health(db: Session = Depends(get_db)):
    services = db.query(ServiceHealth).all()
    return [serialize_service_health(s) for s in services]


@router.get("/order-health")
def get_order_health(db: Session = Depends(get_db)):
    orders = db.query(Order).all()
    healthy = 0
    at_risk = 0
    failed = 0
    intervention_required = 0

    for o in orders:
        if o.status == "failed":
            failed += 1
        elif o.status == "on_hold":
            intervention_required += 1
        elif o.sla_deadline and o.status != "completed" and o.sla_deadline < now() + timedelta(hours=2):
            at_risk += 1
        else:
            healthy += 1

    return {
        "healthy": healthy,
        "at_risk": at_risk,
        "failed": failed,
        "intervention_required": intervention_required,
    }


@router.get("/failure-distribution")
def get_failure_distribution(db: Session = Depends(get_db)):
    incidents = db.query(Incident).all()
    buckets = {
        "API Failures": {"count": 0, "color": "#dc2626"},
        "Order Delays": {"count": 0, "color": "#d97706"},
        "Business Rejections": {"count": 0, "color": "#7c3aed"},
        "Missing Events": {"count": 0, "color": "#2563eb"},
        "Payment Issues": {"count": 0, "color": "#0d9488"},
    }
    for inc in incidents:
        ft = inc.failure_type
        if ft in ("api_error", "rate_limit", "unknown"):
            buckets["API Failures"]["count"] += 1
        elif ft in ("order_delay", "sla_breach"):
            buckets["Order Delays"]["count"] += 1
        elif ft in ("business_rejection", "inventory_rejection", "duplicate_order"):
            buckets["Business Rejections"]["count"] += 1
        elif ft == "missing_event":
            buckets["Missing Events"]["count"] += 1
        elif ft in ("timeout", "payment_uncertainty"):
            buckets["Payment Issues"]["count"] += 1
        else:
            buckets["API Failures"]["count"] += 1

    return [
        {"name": name, "value": info["count"], "color": info["color"]}
        for name, info in buckets.items()
    ]


@router.get("/recovery-analytics")
def get_recovery_analytics(db: Session = Depends(get_db)):
    actions = db.query(RecoveryAction).all()
    escalated = db.query(Incident).filter(Incident.status == "escalated").count()
    total = len(actions)
    verified_actions = [
        action for action in actions
        if action.metadata_dict.get("verification", {}).get("status") == "VERIFIED"
    ]
    auto_recovered = sum(1 for action in verified_actions if action.automatic)
    human_assisted = sum(1 for action in verified_actions if not action.automatic)
    success_rate = round((len(verified_actions) / total * 100), 1) if total else 0.0

    # Generate 7-day trend
    today = now().date()
    trend = []
    for i in range(6, -1, -1):
        d = today - timedelta(days=i)
        day_str = d.strftime("%b %d")
        day_actions = []
        for action in actions:
            verification = action.metadata_dict.get("verification", {})
            timestamp = verification.get("timestamp")
            if not timestamp:
                continue
            verified_at = parse_utc_datetime(timestamp)
            if verified_at is None:
                continue
            if verified_at.date() == d:
                day_actions.append(action)
        trend.append({
            "date": day_str,
            "auto": sum(
                1 for action in day_actions
                if action.automatic and action.metadata_dict.get("verification", {}).get("status") == "VERIFIED"
            ),
            "human": sum(
                1 for action in day_actions
                if not action.automatic and action.metadata_dict.get("verification", {}).get("status") == "VERIFIED"
            ),
            "escalated": sum(
                1 for action in day_actions
                if action.metadata_dict.get("verification", {}).get("status") in ("FAILED", "ESCALATED", "UNKNOWN")
            ),
        })

    return {
        "auto_recovered": auto_recovered,
        "human_assisted": human_assisted,
        "escalated": escalated,
        "success_rate": success_rate,
        "trend": trend,
    }


@router.get("/recent-incidents")
def get_recent_incidents(db: Session = Depends(get_db)):
    incidents = (
        db.query(Incident)
        .order_by(Incident.created_at.desc())
        .limit(10)
        .all()
    )
    return [serialize_incident(inc, include_order=True) for inc in incidents]
