"""Orders API endpoints."""
import json
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Order, OrderEvent, Incident, CustomerNotification, AuditRecord
from app.schemas import OrderCreate, OrderStatusUpdate
from app.utils.helpers import (
    new_id,
    now,
    sla_deadline,
    next_stage,
    order_number_from_id,
    incident_number_from_id,
)
from app.api.serializers import (
    serialize_order,
    serialize_event,
    serialize_notification,
)

router = APIRouter(prefix="/orders", tags=["Orders"])

PRODUCT_PRICES = {
    "Broadband Starter": 29.99,
    "Broadband Premium": 49.99,
    "Wi-Fi Router": 79.99,
    "Smart Home Bundle": 149.99,
    "Fibre Booster": 19.99,
}

STAGE_SERVICE_MAP = {
    "created": "OMS",
    "payment": "Payment",
    "inventory": "Inventory",
    "warehouse": "Warehouse",
    "logistics": "Logistics",
    "provisioning": "Provisioning",
    "completed": "OMS",
}


@router.get("")
@router.get("/")
def list_orders(
    status: Optional[str] = None,
    stage: Optional[str] = None,
    search: Optional[str] = None,
    db: Session = Depends(get_db),
):
    q = db.query(Order)
    if status and status != "all":
        if status == "processing":
            q = q.filter(Order.status.notin_(["completed", "failed", "on_hold", "created"]))
        else:
            q = q.filter(Order.status == status)
    if stage and stage != "all":
        q = q.filter(Order.current_stage == stage)
    if search:
        term = f"%{search}%"
        q = q.filter(
            (Order.order_number.ilike(term))
            | (Order.customer_name.ilike(term))
            | (Order.customer_email.ilike(term))
        )
    orders = q.order_by(Order.created_at.desc()).all()
    return [serialize_order(o) for o in orders]


@router.post("")
@router.post("/")
def create_order(payload: OrderCreate, db: Session = Depends(get_db)):
    transaction_id = (
        payload.metadata.get("transaction_id")
        or payload.metadata.get("idempotency_key")
    )
    transaction_id = str(transaction_id).strip() if transaction_id is not None else ""
    if transaction_id:
        for existing_order in db.query(Order).all():
            if existing_order.metadata_dict.get("transaction_id") != transaction_id and (
                existing_order.metadata_dict.get("idempotency_key") != transaction_id
            ):
                continue

            existing_incident = (
                db.query(Incident)
                .filter(
                    Incident.order_id == existing_order.id,
                    Incident.failure_type == "duplicate_order",
                )
                .first()
            )
            if existing_incident:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "message": (
                            f"Duplicate transaction identifier. Existing order "
                            f"{existing_order.order_number}; incident {existing_incident.incident_number}."
                        ),
                        "incident_id": existing_incident.id,
                        "incident_number": existing_incident.incident_number,
                        "existing_order_id": existing_order.id,
                    },
                )

            incident_count = db.query(Incident).count() + 1
            incident_number = incident_number_from_id(incident_count)
            while db.query(Incident).filter(Incident.incident_number == incident_number).first():
                incident_count += 1
                incident_number = incident_number_from_id(incident_count)

            incident = Incident(
                id=new_id(),
                incident_number=incident_number,
                order_id=existing_order.id,
                service="OMS",
                failure_type="duplicate_order",
                failure_category="business",
                severity="high",
                risk_level="high",
                status="open",
                root_cause=(
                    f"Transaction identifier {transaction_id} was already used by "
                    f"order {existing_order.order_number}."
                ),
                evidence_=json.dumps({
                    "transaction_id": transaction_id,
                    "existing_order_number": existing_order.order_number,
                    "duplicate_creation_blocked": True,
                }),
                ai_confidence=0.99,
                recommended_action="duplicate_order_check",
                recovery_policy="duplicate_resolution",
                created_at=now(),
                updated_at=now(),
                http_status_code=409,
                error_message="Duplicate transaction identifier blocked before order creation.",
                is_demo=payload.is_demo,
            )
            db.add(OrderEvent(
                id=new_id(),
                order_id=existing_order.id,
                event_type="duplicate_order_blocked",
                stage=existing_order.current_stage,
                service="OMS",
                description=(
                    f"Duplicate transaction {transaction_id} was blocked; "
                    f"existing order {existing_order.order_number} was not reprocessed."
                ),
                status="failure",
                http_status=409,
                created_at=now(),
                metadata_=json.dumps({"transaction_id": transaction_id}),
            ))
            db.add(incident)
            db.add(AuditRecord(
                id=new_id(),
                incident_id=incident.id,
                order_id=existing_order.id,
                action="duplicate_order_blocked",
                actor="system",
                description=(
                    f"Duplicate transaction {transaction_id} blocked for "
                    f"{existing_order.order_number}; incident {incident_number} created."
                ),
                created_at=now(),
                metadata_=json.dumps({"transaction_id": transaction_id}),
            ))
            if existing_order.status != "completed":
                existing_order.status = "on_hold"
                existing_order.updated_at = now()
            db.commit()
            raise HTTPException(
                status_code=409,
                detail={
                    "message": (
                        f"Duplicate transaction identifier blocked. Existing order "
                        f"{existing_order.order_number}; incident {incident_number} created. "
                        "No duplicate order was created."
                    ),
                    "incident_id": incident.id,
                    "incident_number": incident_number,
                    "existing_order_id": existing_order.id,
                },
            )

    count = db.query(Order).count() + 1
    order_number = order_number_from_id(count)
    # Ensure uniqueness
    while db.query(Order).filter(Order.order_number == order_number).first():
        count += 1
        order_number = order_number_from_id(count)

    unit_price = PRODUCT_PRICES.get(payload.product, 49.99)
    total = payload.total_amount if payload.total_amount > 0 else round(unit_price * payload.quantity, 2)

    order = Order(
        id=new_id(),
        order_number=order_number,
        customer_name=payload.customer_name,
        customer_email=payload.customer_email,
        product=payload.product,
        quantity=payload.quantity,
        delivery_address=payload.delivery_address,
        status="created",
        current_stage="created",
        total_amount=total,
        created_at=now(),
        updated_at=now(),
        sla_deadline=sla_deadline(24),
        is_demo=payload.is_demo,
        metadata_=json.dumps(payload.metadata or {}),
    )
    db.add(order)

    ev = OrderEvent(
        id=new_id(),
        order_id=order.id,
        event_type="order_created",
        stage="created",
        service="OMS",
        description=f"Order {order_number} created for {payload.customer_name} ({payload.product} x{payload.quantity}).",
        status="success",
        http_status=201,
        response_time_ms=85,
        created_at=now(),
    )
    db.add(ev)

    notif = CustomerNotification(
        id=new_id(),
        order_id=order.id,
        message=f"Thank you! Your order {order_number} has been received and is queued for processing.",
        type="info",
        created_at=now(),
    )
    db.add(notif)

    audit = AuditRecord(
        id=new_id(),
        order_id=order.id,
        action="order_created",
        actor="system",
        description=f"Order {order_number} created.",
        created_at=now(),
    )
    db.add(audit)
    db.commit()
    db.refresh(order)
    return serialize_order(order)


@router.get("/track/{order_number}")
def track_order(order_number: str, db: Session = Depends(get_db)):
    order = db.query(Order).filter(Order.order_number == order_number.upper()).first()
    if not order:
        raise HTTPException(status_code=404, detail=f"Order {order_number} not found.")
    events = (
        db.query(OrderEvent)
        .filter(OrderEvent.order_id == order.id)
        .order_by(OrderEvent.created_at.asc())
        .all()
    )
    notifications = (
        db.query(CustomerNotification)
        .filter(CustomerNotification.order_id == order.id)
        .order_by(CustomerNotification.created_at.desc())
        .all()
    )
    return {
        "order": serialize_order(order),
        "events": [serialize_event(e) for e in events],
        "notifications": [serialize_notification(n) for n in notifications],
    }


@router.get("/{order_id}")
def get_order(order_id: str, db: Session = Depends(get_db)):
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return serialize_order(order)


@router.put("/{order_id}/status")
def update_order_status(order_id: str, payload: OrderStatusUpdate, db: Session = Depends(get_db)):
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if payload.status != "on_hold" or payload.current_stage:
        raise HTTPException(
            status_code=409,
            detail="Only placing an order on hold is allowed here; stage changes require the verified processing workflow.",
        )
    if order.status == "on_hold":
        return serialize_order(order)
    order.status = payload.status
    order.updated_at = now()
    db.add(AuditRecord(
        id=new_id(),
        order_id=order.id,
        action="order_placed_on_hold",
        actor="human",
        description=f"Order {order.order_number} placed on hold for manual review.",
        created_at=now(),
    ))
    db.commit()
    db.refresh(order)
    return serialize_order(order)


@router.get("/{order_id}/timeline")
def get_order_timeline(order_id: str, db: Session = Depends(get_db)):
    events = (
        db.query(OrderEvent)
        .filter(OrderEvent.order_id == order_id)
        .order_by(OrderEvent.created_at.asc())
        .all()
    )
    return [serialize_event(e) for e in events]


@router.get("/{order_id}/notifications")
def get_order_notifications(order_id: str, db: Session = Depends(get_db)):
    notifs = (
        db.query(CustomerNotification)
        .filter(CustomerNotification.order_id == order_id)
        .order_by(CustomerNotification.created_at.desc())
        .all()
    )
    return [serialize_notification(n) for n in notifs]


@router.post("/{order_id}/process")
def process_order(order_id: str, db: Session = Depends(get_db)):
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    unresolved_incident = (
        db.query(Incident)
        .filter(
            Incident.order_id == order.id,
            Incident.status != "resolved",
        )
        .first()
    )
    if unresolved_incident:
        raise HTTPException(
            status_code=409,
            detail=f"Order cannot advance while incident {unresolved_incident.incident_number} is unresolved.",
        )
    if order.status in ("completed", "failed"):
        return serialize_order(order)
    if order.status == "on_hold":
        raise HTTPException(status_code=409, detail="Order is on hold and requires manual review.")

    nxt = next_stage(order.current_stage)
    if not nxt:
        order.status = "completed"
        order.current_stage = "completed"
    else:
        order.current_stage = nxt
        order.status = nxt

    order.updated_at = now()
    service = STAGE_SERVICE_MAP.get(order.current_stage, "OMS")
    ev = OrderEvent(
        id=new_id(),
        order_id=order.id,
        event_type=f"stage_{order.current_stage}",
        stage=order.current_stage,
        service=service,
        description=f"Order {order.order_number} progressed to {order.current_stage} ({service}).",
        status="success",
        http_status=200,
        response_time_ms=115,
        created_at=now(),
    )
    db.add(ev)
    db.add(AuditRecord(
        id=new_id(),
        order_id=order.id,
        action="order_stage_advanced",
        actor="system",
        description=f"Order {order.order_number} advanced to {order.current_stage}.",
        created_at=now(),
    ))

    if order.current_stage == "completed":
        notif = CustomerNotification(
            id=new_id(),
            order_id=order.id,
            message=f"Your order {order.order_number} has been completed!",
            type="success",
            created_at=now(),
        )
        db.add(notif)

    db.commit()
    db.refresh(order)
    return serialize_order(order)
