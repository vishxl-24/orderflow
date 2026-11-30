"""Services health API endpoints."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import ServiceHealth
from app.schemas import ServiceStatusUpdate
from app.utils.helpers import now
from app.api.serializers import serialize_service_health

router = APIRouter(prefix="/services", tags=["Services"])


@router.get("/health")
def get_services_health(db: Session = Depends(get_db)):
    services = db.query(ServiceHealth).all()
    return [serialize_service_health(s) for s in services]


@router.put("/{service_name}/status")
def update_service_status(
    service_name: str, payload: ServiceStatusUpdate, db: Session = Depends(get_db)
):
    svc = db.query(ServiceHealth).filter(ServiceHealth.service_name.ilike(service_name)).first()
    if not svc:
        raise HTTPException(status_code=404, detail="Service not found")
    svc.status = payload.status
    if payload.response_time_ms is not None:
        svc.response_time_ms = payload.response_time_ms
    if payload.error_rate is not None:
        svc.error_rate = payload.error_rate
    svc.last_checked = now()
    db.commit()
    db.refresh(svc)
    return serialize_service_health(svc)
