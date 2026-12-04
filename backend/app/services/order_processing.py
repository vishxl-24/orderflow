"""Shared, persisted order-stage transitions used by the API and recovery workflow."""
import json

from sqlalchemy.orm import Session

from app.models import (
    AuditRecord,
    CustomerNotification,
    Incident,
    Order,
    OrderEvent,
)
from app.utils.helpers import new_id, next_stage, now


STAGE_SERVICE_MAP = {
    "created": "OMS",
    "payment": "Payment",
    "inventory": "Inventory",
    "warehouse": "Warehouse",
    "logistics": "Logistics",
    "provisioning": "Provisioning",
    "completed": "OMS",
}


class OrderTransitionError(ValueError):
    """Raised when an order cannot safely advance to its next stage."""


def advance_order_stage(
    order: Order,
    db: Session,
    allowed_incident_id: str = None,
    recovery_action_id: str = None,
):
    unresolved = (
        db.query(Incident)
        .filter(Incident.order_id == order.id, Incident.status != "resolved")
        .all()
    )
    blocking = next(
        (incident for incident in unresolved if incident.id != allowed_incident_id),
        None,
    )
    if blocking:
        raise OrderTransitionError(
            f"Order cannot advance while incident {blocking.incident_number} is unresolved."
        )
    if order.status in ("completed", "failed"):
        return None
    if order.status == "on_hold":
        raise OrderTransitionError("Order is on hold and requires manual review.")

    target_stage = next_stage(order.current_stage)
    if not target_stage:
        target_stage = "completed"
    order.current_stage = target_stage
    order.status = target_stage
    order.updated_at = now()

    transition_metadata = {}
    if allowed_incident_id:
        transition_metadata["recovery_incident_id"] = allowed_incident_id
    if recovery_action_id:
        transition_metadata["recovery_action_id"] = recovery_action_id

    event = OrderEvent(
        id=new_id(),
        order_id=order.id,
        event_type=f"stage_{target_stage}",
        stage=target_stage,
        service=STAGE_SERVICE_MAP.get(target_stage, "OMS"),
        description=f"Order {order.order_number} progressed to {target_stage} ({STAGE_SERVICE_MAP.get(target_stage, 'OMS')}).",
        status="success",
        http_status=200,
        response_time_ms=115,
        created_at=order.updated_at,
        metadata_=json.dumps(transition_metadata),
    )
    db.add(event)
    db.add(AuditRecord(
        id=new_id(),
        order_id=order.id,
        incident_id=allowed_incident_id,
        action="order_stage_advanced",
        actor="system",
        description=f"Order {order.order_number} advanced to {target_stage}.",
        created_at=order.updated_at,
        metadata_=json.dumps(transition_metadata),
    ))

    if target_stage == "completed":
        db.add(CustomerNotification(
            id=new_id(),
            order_id=order.id,
            incident_id=allowed_incident_id,
            message=f"Your order {order.order_number} has been completed!",
            type="success",
            created_at=order.updated_at,
        ))

    db.flush()
    return event
