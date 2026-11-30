"""Recovery Policies API endpoints."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import RecoveryPolicy, AuditRecord
from app.schemas import RecoveryPolicyUpdate
from app.recovery.policies import DEFAULT_POLICIES
from app.utils.helpers import new_id, now
from app.api.serializers import serialize_policy

router = APIRouter(prefix="/policies", tags=["Policies"])


@router.get("")
@router.get("/")
def list_policies(db: Session = Depends(get_db)):
    policies = db.query(RecoveryPolicy).all()
    return [serialize_policy(p) for p in policies]


@router.get("/{policy_id}")
def get_policy(policy_id: str, db: Session = Depends(get_db)):
    p = db.query(RecoveryPolicy).filter(RecoveryPolicy.id == policy_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Policy not found")
    return serialize_policy(p)


@router.put("/{policy_id}")
def update_policy(
    policy_id: str, payload: RecoveryPolicyUpdate, db: Session = Depends(get_db)
):
    p = db.query(RecoveryPolicy).filter(RecoveryPolicy.id == policy_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Policy not found")

    update_data = payload.model_dump(exclude_unset=True)
    for k, v in update_data.items():
        setattr(p, k, v)
    p.updated_at = now()

    db.add(AuditRecord(
        id=new_id(),
        action="policy_updated",
        actor="human",
        description=f"Recovery policy '{p.name}' updated.",
        created_at=now(),
    ))
    db.commit()
    db.refresh(p)
    return serialize_policy(p)


@router.post("/reset")
def reset_policies(db: Session = Depends(get_db)):
    db.query(RecoveryPolicy).delete()
    for pdata in DEFAULT_POLICIES:
        p = RecoveryPolicy(
            id=new_id(),
            created_at=now(),
            updated_at=now(),
            **pdata,
        )
        db.add(p)
    db.add(AuditRecord(
        id=new_id(),
        action="policies_reset",
        actor="human",
        description="All recovery policies reset to factory defaults.",
        created_at=now(),
    ))
    db.commit()
    policies = db.query(RecoveryPolicy).all()
    return [serialize_policy(p) for p in policies]
