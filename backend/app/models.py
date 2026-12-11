import json
from datetime import timezone
from sqlalchemy import Column, String, Integer, Float, Boolean, DateTime, Text, ForeignKey
from sqlalchemy.orm import relationship
from sqlalchemy.types import TypeDecorator
from app.database import Base
from app.utils.helpers import now


class UTCDateTime(TypeDecorator):
    """Keep legacy naive-UTC storage while exposing aware UTC values to Python."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, _dialect):
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value, _dialect):
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


def _json_default(val):
    return json.dumps(val) if val is not None else "{}"


class JSONColumn(Text):
    """Custom type that serializes/deserializes JSON for SQLite Text column."""
    pass


class Order(Base):
    __tablename__ = "orders"

    id = Column(String, primary_key=True, index=True)
    order_number = Column(String, unique=True, index=True, nullable=False)
    customer_name = Column(String, nullable=False)
    customer_email = Column(String, nullable=False)
    product = Column(String, nullable=False)
    quantity = Column(Integer, default=1)
    delivery_address = Column(String, nullable=False)
    status = Column(String, default="created")
    current_stage = Column(String, default="created")
    total_amount = Column(Float, default=0.0)
    created_at = Column(UTCDateTime(), default=now)
    updated_at = Column(UTCDateTime(), default=now, onupdate=now)
    sla_deadline = Column(UTCDateTime(), nullable=True)
    is_demo = Column(Boolean, default=False)
    metadata_ = Column("metadata", Text, default="{}")

    events = relationship("OrderEvent", back_populates="order", cascade="all, delete-orphan")
    incidents = relationship("Incident", back_populates="order", cascade="all, delete-orphan")
    notifications = relationship("CustomerNotification", back_populates="order", cascade="all, delete-orphan")
    audit_records = relationship("AuditRecord", back_populates="order")

    @property
    def metadata_dict(self):
        try:
            return json.loads(self.metadata_ or "{}")
        except Exception:
            return {}

    @metadata_dict.setter
    def metadata_dict(self, val):
        self.metadata_ = json.dumps(val) if val else "{}"


class OrderEvent(Base):
    __tablename__ = "order_events"

    id = Column(String, primary_key=True, index=True)
    order_id = Column(String, ForeignKey("orders.id"), nullable=False)
    event_type = Column(String, nullable=False)
    stage = Column(String, nullable=False)
    service = Column(String, nullable=False)
    description = Column(Text, nullable=False)
    status = Column(String, default="pending")  # success/failure/pending
    http_status = Column(Integer, nullable=True)
    response_time_ms = Column(Integer, nullable=True)
    created_at = Column(UTCDateTime(), default=now)
    metadata_ = Column("metadata", Text, default="{}")

    order = relationship("Order", back_populates="events")

    @property
    def metadata_dict(self):
        try:
            return json.loads(self.metadata_ or "{}")
        except Exception:
            return {}

    @metadata_dict.setter
    def metadata_dict(self, val):
        self.metadata_ = json.dumps(val) if val else "{}"


class Incident(Base):
    __tablename__ = "incidents"

    id = Column(String, primary_key=True, index=True)
    incident_number = Column(String, unique=True, index=True, nullable=False)
    order_id = Column(String, ForeignKey("orders.id"), nullable=False)
    service = Column(String, nullable=False)
    failure_type = Column(String, nullable=False)
    failure_category = Column(String, default="technical")
    severity = Column(String, default="medium")
    risk_level = Column(String, default="medium")
    status = Column(String, default="open")
    root_cause = Column(Text, default="")
    evidence_ = Column("evidence", Text, default="{}")
    ai_confidence = Column(Float, default=0.0)
    recommended_action = Column(String, default="")
    recovery_policy = Column(String, default="")
    created_at = Column(UTCDateTime(), default=now)
    updated_at = Column(UTCDateTime(), default=now, onupdate=now)
    resolved_at = Column(UTCDateTime(), nullable=True)
    http_status_code = Column(Integer, nullable=True)
    error_message = Column(Text, default="")
    is_demo = Column(Boolean, default=False)

    order = relationship("Order", back_populates="incidents")
    recovery_actions = relationship("RecoveryAction", back_populates="incident", cascade="all, delete-orphan")
    approvals = relationship("Approval", back_populates="incident", cascade="all, delete-orphan")
    investigation_tasks = relationship("InvestigationTask", back_populates="incident", cascade="all, delete-orphan")
    audit_records = relationship("AuditRecord", back_populates="incident")
    notifications = relationship("CustomerNotification", back_populates="incident")
    feedback = relationship("Feedback", back_populates="incident", cascade="all, delete-orphan")

    @property
    def evidence(self):
        try:
            return json.loads(self.evidence_ or "{}")
        except Exception:
            return {}

    @evidence.setter
    def evidence(self, val):
        self.evidence_ = json.dumps(val) if val else "{}"


class RecoveryAction(Base):
    __tablename__ = "recovery_actions"

    id = Column(String, primary_key=True, index=True)
    incident_id = Column(String, ForeignKey("incidents.id"), nullable=False)
    order_id = Column(String, ForeignKey("orders.id"), nullable=False)
    action_type = Column(String, nullable=False)
    description = Column(Text, nullable=False)
    risk_level = Column(String, default="low")
    status = Column(String, default="pending")
    automatic = Column(Boolean, default=True)
    policy_name = Column(String, default="")
    retry_count = Column(Integer, default=0)
    max_retries = Column(Integer, default=3)
    result = Column(Text, nullable=True)
    error = Column(Text, nullable=True)
    created_at = Column(UTCDateTime(), default=now)
    executed_at = Column(UTCDateTime(), nullable=True)
    completed_at = Column(UTCDateTime(), nullable=True)
    metadata_ = Column("metadata", Text, default="{}")

    incident = relationship("Incident", back_populates="recovery_actions")
    approvals = relationship("Approval", back_populates="recovery_action")

    @property
    def metadata_dict(self):
        try:
            return json.loads(self.metadata_ or "{}")
        except Exception:
            return {}

    @metadata_dict.setter
    def metadata_dict(self, val):
        self.metadata_ = json.dumps(val) if val else "{}"


class Approval(Base):
    __tablename__ = "approvals"

    id = Column(String, primary_key=True, index=True)
    incident_id = Column(String, ForeignKey("incidents.id"), nullable=False)
    recovery_action_id = Column(String, ForeignKey("recovery_actions.id"), nullable=False)
    order_id = Column(String, ForeignKey("orders.id"), nullable=False)
    proposed_action = Column(Text, nullable=False)
    reason = Column(Text, nullable=False)
    risk_level = Column(String, default="high")
    evidence_ = Column("evidence", Text, default="{}")
    status = Column(String, default="pending")
    reviewer = Column(String, nullable=True)
    reviewer_notes = Column(Text, nullable=True)
    created_at = Column(UTCDateTime(), default=now)
    reviewed_at = Column(UTCDateTime(), nullable=True)

    incident = relationship("Incident", back_populates="approvals")
    recovery_action = relationship("RecoveryAction", back_populates="approvals")

    @property
    def evidence(self):
        try:
            return json.loads(self.evidence_ or "{}")
        except Exception:
            return {}

    @evidence.setter
    def evidence(self, val):
        self.evidence_ = json.dumps(val) if val else "{}"


class InvestigationTask(Base):
    __tablename__ = "investigation_tasks"

    id = Column(String, primary_key=True, index=True)
    incident_id = Column(String, ForeignKey("incidents.id"), nullable=False)
    order_id = Column(String, ForeignKey("orders.id"), nullable=False)
    reason = Column(Text, nullable=False)
    evidence_ = Column("evidence", Text, default="{}")
    missing_information = Column(Text, default="")
    recommended_investigation = Column(Text, default="")
    assigned_to = Column(String, default="operations")
    status = Column(String, default="open")
    findings = Column(Text, default="")
    created_at = Column(UTCDateTime(), default=now)
    updated_at = Column(UTCDateTime(), default=now, onupdate=now)
    completed_at = Column(UTCDateTime(), nullable=True)

    incident = relationship("Incident", back_populates="investigation_tasks")

    @property
    def evidence(self):
        try:
            return json.loads(self.evidence_ or "{}")
        except Exception:
            return {}

    @evidence.setter
    def evidence(self, val):
        self.evidence_ = json.dumps(val) if val else "{}"


class AuditRecord(Base):
    __tablename__ = "audit_records"

    id = Column(String, primary_key=True, index=True)
    incident_id = Column(String, ForeignKey("incidents.id"), nullable=True)
    order_id = Column(String, ForeignKey("orders.id"), nullable=True)
    action = Column(String, nullable=False)
    actor = Column(String, default="system")
    description = Column(Text, nullable=False)
    metadata_ = Column("metadata", Text, default="{}")
    created_at = Column(UTCDateTime(), default=now)

    incident = relationship("Incident", back_populates="audit_records")
    order = relationship("Order", back_populates="audit_records")

    @property
    def metadata_dict(self):
        try:
            return json.loads(self.metadata_ or "{}")
        except Exception:
            return {}

    @metadata_dict.setter
    def metadata_dict(self, val):
        self.metadata_ = json.dumps(val) if val else "{}"


class CustomerNotification(Base):
    __tablename__ = "customer_notifications"

    id = Column(String, primary_key=True, index=True)
    order_id = Column(String, ForeignKey("orders.id"), nullable=False)
    incident_id = Column(String, ForeignKey("incidents.id"), nullable=True)
    message = Column(Text, nullable=False)
    type = Column(String, default="info")
    created_at = Column(UTCDateTime(), default=now)
    is_read = Column(Boolean, default=False)

    order = relationship("Order", back_populates="notifications")
    incident = relationship("Incident", back_populates="notifications")


class ServiceHealth(Base):
    __tablename__ = "service_health"

    id = Column(String, primary_key=True, index=True)
    service_name = Column(String, unique=True, nullable=False, index=True)
    status = Column(String, default="online")
    response_time_ms = Column(Integer, default=100)
    error_rate = Column(Float, default=0.0)
    last_checked = Column(UTCDateTime(), default=now)
    metadata_ = Column("metadata", Text, default="{}")

    @property
    def metadata_dict(self):
        try:
            return json.loads(self.metadata_ or "{}")
        except Exception:
            return {}

    @metadata_dict.setter
    def metadata_dict(self, val):
        self.metadata_ = json.dumps(val) if val else "{}"


class RecoveryPolicy(Base):
    __tablename__ = "recovery_policies"

    id = Column(String, primary_key=True, index=True)
    name = Column(String, nullable=False, unique=True)
    failure_type = Column(String, nullable=False)
    risk_level = Column(String, default="low")
    auto_recover = Column(Boolean, default=True)
    max_retries = Column(Integer, default=3)
    retry_delay_seconds = Column(Integer, default=5)
    backoff_multiplier = Column(Float, default=2.0)
    confidence_threshold = Column(Float, default=0.80)
    require_approval = Column(Boolean, default=False)
    sla_threshold_minutes = Column(Integer, default=60)
    enabled = Column(Boolean, default=True)
    description = Column(Text, default="")
    created_at = Column(UTCDateTime(), default=now)
    updated_at = Column(UTCDateTime(), default=now, onupdate=now)


class Feedback(Base):
    __tablename__ = "feedback"

    id = Column(String, primary_key=True, index=True)
    incident_id = Column(String, ForeignKey("incidents.id"), nullable=False)
    diagnosis_correct = Column(Boolean, nullable=True)
    recovery_successful = Column(Boolean, nullable=True)
    notes = Column(Text, default="")
    created_at = Column(UTCDateTime(), default=now)

    incident = relationship("Incident", back_populates="feedback")


class TelecomSuppressionEntry(Base):
    __tablename__ = "telecom_suppression_entries"

    id = Column(String, primary_key=True, index=True)
    destination_number = Column(String, unique=True, nullable=False, index=True)
    reason = Column(String, default="47xx_carrier_rejection")
    sub_account_id = Column(String, default="SUB-ACCT-001")
    campaign_status = Column(String, default="VERIFIED")
    created_at = Column(UTCDateTime(), default=now)


class TelecomNumberPool(Base):
    __tablename__ = "telecom_number_pool"

    id = Column(String, primary_key=True, index=True)
    npa_nxx = Column(String, nullable=False, index=True)
    phone_number = Column(String, unique=True, nullable=False, index=True)
    status = Column(String, default="available")  # available | purged | provisioned
    assigned_sub_account = Column(String, nullable=True)
    updated_at = Column(UTCDateTime(), default=now, onupdate=now)


class TelecomIdempotencyReceipt(Base):
    __tablename__ = "telecom_idempotency_receipts"

    id = Column(String, primary_key=True, index=True)
    idempotency_key = Column(String, unique=True, nullable=False, index=True)
    receipt_id = Column(String, nullable=False)
    user_id = Column(String, default="SUB-ACCT-001")
    action = Column(String, default="purchase_did")
    amount_cents = Column(Integer, default=100)
    charges_applied = Column(Integer, default=1)
    created_at = Column(UTCDateTime(), default=now)
