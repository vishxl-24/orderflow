"""Utility helpers for the OrderFlow Sentinel backend."""
from __future__ import annotations
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional


def new_id() -> str:
    return str(uuid.uuid4())


def now() -> datetime:
    """Return the current UTC time as a timezone-aware datetime."""
    return datetime.now(timezone.utc)


def sla_deadline(hours: int = 24) -> datetime:
    return now() + timedelta(hours=hours)


def parse_utc_datetime(value: Optional[str]) -> Optional[datetime]:
    """Parse ISO timestamps, treating legacy timezone-less values as UTC."""
    if not isinstance(value, str) or not value:
        return None
    try:
        normalized = f"{value[:-1]}+00:00" if value.endswith(("Z", "z")) else value
        parsed = datetime.fromisoformat(normalized)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def serialize_metadata(val: Optional[Dict[str, Any]]) -> str:
    return json.dumps(val) if val else "{}"


def deserialize_metadata(val: Optional[str]) -> Dict[str, Any]:
    try:
        return json.loads(val or "{}")
    except Exception:
        return {}


STAGE_ORDER = [
    "created",
    "payment",
    "inventory",
    "warehouse",
    "logistics",
    "provisioning",
    "completed",
]


def next_stage(current: str) -> Optional[str]:
    if current not in STAGE_ORDER:
        return None
    idx = STAGE_ORDER.index(current)
    if idx + 1 < len(STAGE_ORDER):
        return STAGE_ORDER[idx + 1]
    return None


def order_number_from_id(seq: int) -> str:
    return f"ORD-{seq:04d}"


def incident_number_from_id(seq: int) -> str:
    return f"INC-{seq:04d}"


def model_to_dict(model_instance) -> Dict[str, Any]:
    """Convert SQLAlchemy model to plain dict, handling JSON columns."""
    result = {}
    for col in model_instance.__table__.columns:
        val = getattr(model_instance, col.name)
        if isinstance(val, datetime):
            result[col.name] = val
        else:
            result[col.name] = val
    return result
