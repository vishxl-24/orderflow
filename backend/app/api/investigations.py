"""Persisted operations investigation queue."""
import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Approval, AuditRecord, Incident, InvestigationTask
from app.schemas import InvestigationAssignment, InvestigationCompletion
from app.recovery.orchestrator import ensure_investigation_task
from app.utils.helpers import new_id, now
from app.api.serializers import serialize_investigation

router = APIRouter(prefix="/investigations", tags=["Investigations"])


def _backfill_unrouted_incidents(db: Session):
    """Make legacy escalations and failed recoveries visible in the durable queue."""
    candidates = (
        db.query(Incident)
        .filter(Incident.status.in_(("escalated", "recovery_failed")))
        .all()
    )
    changed = False
    for incident in candidates:
        pending_approval = (
            db.query(Approval)
            .filter(
                Approval.incident_id == incident.id,
                Approval.status == "pending",
            )
            .first()
        )
        active_task = (
            db.query(InvestigationTask)
            .filter(
                InvestigationTask.incident_id == incident.id,
                InvestigationTask.status.in_(("open", "in_progress")),
            )
            .first()
        )
        if pending_approval:
            continue
        if active_task:
            expected_status = (
                "investigating"
                if active_task.status == "in_progress"
                else "investigation_required"
            )
            if incident.status != expected_status:
                incident.status = expected_status
                incident.updated_at = now()
                changed = True
            continue
        reason = (
            incident.error_message
            or incident.root_cause
            or "Legacy escalation requires an explicit operations investigation."
        )
        ensure_investigation_task(
            db,
            incident,
            reason,
            evidence={"incident_evidence": incident.evidence},
            missing_information="Review the incident and record findings before re-evaluation.",
            recommended_investigation="Review linked order events, service health, and prior recovery attempts.",
        )
        changed = True
    if changed:
        db.commit()


@router.get("")
@router.get("/")
def list_investigations(status: str = "all", db: Session = Depends(get_db)):
    _backfill_unrouted_incidents(db)
    query = db.query(InvestigationTask)
    if status != "all":
        query = query.filter(InvestigationTask.status == status)
    tasks = query.order_by(InvestigationTask.created_at.desc()).all()
    return [serialize_investigation(task, include_relations=True) for task in tasks]


@router.get("/{task_id}")
def get_investigation(task_id: str, db: Session = Depends(get_db)):
    task = db.query(InvestigationTask).filter(InvestigationTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Investigation task not found")
    return serialize_investigation(task, include_relations=True)


@router.post("/from-incident/{incident_id}")
def create_investigation_for_incident(incident_id: str, db: Session = Depends(get_db)):
    incident = db.query(Incident).filter(Incident.id == incident_id).first()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    if incident.status == "resolved":
        raise HTTPException(status_code=409, detail="A verified resolved incident does not need investigation.")
    task = ensure_investigation_task(
        db,
        incident,
        incident.error_message or incident.root_cause or "Operations investigation requested.",
        evidence={"incident_evidence": incident.evidence},
        missing_information="Record findings before re-evaluating the recovery policy.",
        recommended_investigation="Review order event history and the current service health.",
    )
    db.commit()
    db.refresh(task)
    return serialize_investigation(task, include_relations=True)


@router.post("/{task_id}/start")
def start_investigation(task_id: str, payload: InvestigationAssignment, db: Session = Depends(get_db)):
    task = db.query(InvestigationTask).filter(InvestigationTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Investigation task not found")
    if task.status not in ("open", "in_progress"):
        raise HTTPException(status_code=409, detail=f"Investigation is already {task.status}.")
    assigned_to = payload.assigned_to.strip()
    if not assigned_to:
        raise HTTPException(status_code=422, detail="A non-empty investigator name is required.")
    task.status = "in_progress"
    task.assigned_to = assigned_to
    task.updated_at = now()
    task.incident.status = "investigating"
    task.incident.updated_at = now()
    db.add(AuditRecord(
        id=new_id(),
        incident_id=task.incident_id,
        order_id=task.order_id,
        action="investigation_started",
        actor=assigned_to,
        description=f"Investigation assigned to {assigned_to}.",
        created_at=now(),
        metadata_=f'{{"task_id":"{task.id}"}}',
    ))
    db.commit()
    db.refresh(task)
    return serialize_investigation(task, include_relations=True)


@router.post("/{task_id}/complete")
def complete_investigation(task_id: str, payload: InvestigationCompletion, db: Session = Depends(get_db)):
    task = db.query(InvestigationTask).filter(InvestigationTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Investigation task not found")
    if task.status not in ("open", "in_progress"):
        raise HTTPException(status_code=409, detail=f"Investigation is already {task.status}.")
    if task.incident.status == "resolved":
        raise HTTPException(status_code=409, detail="A verified resolved incident cannot be reopened.")
    findings = payload.findings.strip()
    if not findings:
        raise HTTPException(status_code=422, detail="Investigation findings cannot be empty.")

    task.status = "completed"
    task.findings = findings
    task.completed_at = now()
    task.updated_at = task.completed_at
    if payload.reopen_for_evaluation:
        task.incident.status = "open"
        task.incident.updated_at = task.completed_at
    db.add(AuditRecord(
        id=new_id(),
        incident_id=task.incident_id,
        order_id=task.order_id,
        action="investigation_completed",
        actor=task.assigned_to or "operations",
        description=(
            "Investigation completed and incident reopened for policy evaluation."
            if payload.reopen_for_evaluation
            else "Investigation completed; incident remains unresolved pending a separate decision."
        ),
        created_at=task.completed_at,
        metadata_=json.dumps({"task_id": task.id, "findings": task.findings}),
    ))
    db.commit()
    db.refresh(task)
    return serialize_investigation(task, include_relations=True)


@router.post("/{task_id}/assign")
def assign_investigation(task_id: str, payload: InvestigationAssignment, db: Session = Depends(get_db)):
    task = db.query(InvestigationTask).filter(InvestigationTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Investigation task not found")
    if task.status not in ("open", "in_progress"):
        raise HTTPException(status_code=409, detail=f"Investigation is already {task.status}.")
    assigned_to = payload.assigned_to.strip()
    if not assigned_to:
        raise HTTPException(status_code=422, detail="A non-empty investigator name is required.")
    task.assigned_to = assigned_to
    task.updated_at = now()
    db.add(AuditRecord(
        id=new_id(),
        incident_id=task.incident_id,
        order_id=task.order_id,
        action="investigation_assigned",
        actor="operations",
        description=f"Investigation assigned to {assigned_to}.",
        created_at=task.updated_at,
        metadata_=json.dumps({"task_id": task.id}),
    ))
    db.commit()
    db.refresh(task)
    return serialize_investigation(task, include_relations=True)
