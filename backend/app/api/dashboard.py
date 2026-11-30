"""Dashboard API endpoints."""
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Order, Incident, RecoveryAction, Approval, ServiceHealth
from app.api.serializers import serialize_incident, serialize_service_health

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
    auto_recovered = (
        db.query(RecoveryAction)
        .filter(RecoveryAction.automatic == True, RecoveryAction.status == "succeeded")
        .count()
    )
    pending_approval = (
        db.query(Approval)
        .filter(Approval.status == "pending")
        .count()
    )
    total_actions = db.query(RecoveryAction).count()
    succeeded_actions = (
        db.query(RecoveryAction)
        .filter(RecoveryAction.status == "succeeded")
        .count()
    )
    success_rate = round(succeeded_actions / total_actions, 3) if total_actions > 0 else 0.0

    return {
        "total_orders": total_orders,
        "orders_processing": orders_processing,
        "active_incidents": active_incidents,
        "auto_recovered": auto_recovered,
        "pending_approval": pending_approval,
        "recovery_success_rate": success_rate,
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
        elif o.sla_deadline and o.status != "completed" and o.sla_deadline < datetime.utcnow() + timedelta(hours=2):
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
    auto_recovered = sum(1 for a in actions if a.automatic and a.status == "succeeded")
    human_assisted = sum(1 for a in actions if not a.automatic and a.status == "succeeded")
    escalated = db.query(Incident).filter(Incident.status == "escalated").count()
    total = len(actions)
    succeeded = sum(1 for a in actions if a.status == "succeeded")
    success_rate = round((succeeded / total * 100), 1) if total > 0 else 0.0

    # Generate 7-day trend
    today = datetime.utcnow().date()
    trend = []
    for i in range(6, -1, -1):
        d = today - timedelta(days=i)
        day_str = d.strftime("%b %d")
        day_actions = [a for a in actions if a.created_at and a.created_at.date() == d]
        trend.append({
            "date": day_str,
            "auto": sum(1 for a in day_actions if a.automatic and a.status == "succeeded"),
            "human": sum(1 for a in day_actions if not a.automatic and a.status == "succeeded"),
            "escalated": sum(1 for a in day_actions if a.status in ("failed", "escalated")),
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
