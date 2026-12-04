from __future__ import annotations
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


# ---------------------------------------------------------------------------
# Shared / base
# ---------------------------------------------------------------------------

class MetaBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Order schemas
# ---------------------------------------------------------------------------

class OrderBase(MetaBase):
    customer_name: str
    customer_email: str
    product: str
    quantity: int = Field(default=1, ge=1, le=99)
    delivery_address: str
    total_amount: float = Field(default=0.0, ge=0)


class OrderCreate(OrderBase):
    is_demo: bool = False
    metadata: Dict[str, Any] = Field(default_factory=dict)


class OrderStatusUpdate(MetaBase):
    status: str
    current_stage: Optional[str] = None


class OrderEventOut(MetaBase):
    id: str
    order_id: str
    event_type: str
    stage: str
    service: str
    description: str
    status: str
    http_status: Optional[int] = None
    response_time_ms: Optional[int] = None
    created_at: datetime
    metadata: Dict[str, Any] = {}


class OrderOut(MetaBase):
    id: str
    order_number: str
    customer_name: str
    customer_email: str
    product: str
    quantity: int
    delivery_address: str
    status: str
    current_stage: str
    total_amount: float
    created_at: datetime
    updated_at: datetime
    sla_deadline: Optional[datetime] = None
    is_demo: bool
    metadata: Dict[str, Any] = {}
    events: List[OrderEventOut] = []


class OrderListOut(MetaBase):
    id: str
    order_number: str
    customer_name: str
    customer_email: str
    product: str
    quantity: int
    status: str
    current_stage: str
    total_amount: float
    created_at: datetime
    updated_at: datetime
    sla_deadline: Optional[datetime] = None
    is_demo: bool


# ---------------------------------------------------------------------------
# Incident schemas
# ---------------------------------------------------------------------------

class IncidentCreate(MetaBase):
    order_id: str
    service: str
    failure_type: str
    failure_category: str = "technical"
    severity: str = "medium"
    risk_level: str = "medium"
    error_message: str = ""
    http_status_code: Optional[int] = None
    evidence: Dict[str, Any] = {}
    is_demo: bool = False


class IncidentOut(MetaBase):
    id: str
    incident_number: str
    order_id: str
    service: str
    failure_type: str
    failure_category: str
    severity: str
    risk_level: str
    status: str
    root_cause: str
    evidence: Dict[str, Any] = {}
    ai_confidence: Optional[float] = None
    recommended_action: str
    recovery_policy: str
    created_at: datetime
    updated_at: datetime
    resolved_at: Optional[datetime] = None
    http_status_code: Optional[int] = None
    error_message: str
    is_demo: bool


class IncidentStatusUpdate(MetaBase):
    status: str


# ---------------------------------------------------------------------------
# Recovery schemas
# ---------------------------------------------------------------------------

class RecoveryActionOut(MetaBase):
    id: str
    incident_id: str
    order_id: str
    action_type: str
    description: str
    risk_level: str
    status: str
    automatic: bool
    policy_name: str
    retry_count: int
    max_retries: int
    result: Optional[str] = None
    error: Optional[str] = None
    created_at: datetime
    executed_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    metadata: Dict[str, Any] = {}


class RecoveryEvaluateResult(MetaBase):
    decision: str  # auto_recover | conditional | requires_approval | investigation_required
    reason: str
    action_type: str
    risk_level: str
    policy_name: str
    recovery_action_id: Optional[str] = None


class RecoveryExecuteResult(MetaBase):
    success: bool
    message: str
    recovery_action_id: str
    new_status: str


class RecoveryVerifyResult(MetaBase):
    verified: bool
    message: str
    incident_status: str
    order_status: str
    status: Literal["VERIFIED", "FAILED", "PENDING", "ESCALATED", "UNKNOWN"] = "UNKNOWN"
    evidence: Dict[str, Any] = Field(default_factory=dict)
    verified_at: Optional[datetime] = None


# ---------------------------------------------------------------------------
# Approval schemas
# ---------------------------------------------------------------------------

class ApprovalOut(MetaBase):
    id: str
    incident_id: str
    recovery_action_id: str
    order_id: str
    proposed_action: str
    reason: str
    risk_level: str
    evidence: Dict[str, Any] = {}
    status: str
    reviewer: Optional[str] = None
    reviewer_notes: Optional[str] = None
    created_at: datetime
    reviewed_at: Optional[datetime] = None


class ApprovalReview(MetaBase):
    reviewer: str = "ops_team"
    notes: str = ""


class InvestigationAssignment(MetaBase):
    assigned_to: str = Field(min_length=1, max_length=120)


class InvestigationCompletion(MetaBase):
    findings: str = Field(min_length=1, max_length=4000)
    reopen_for_evaluation: bool = True


# ---------------------------------------------------------------------------
# Audit schemas
# ---------------------------------------------------------------------------

class AuditRecordOut(MetaBase):
    id: str
    incident_id: Optional[str] = None
    order_id: Optional[str] = None
    action: str
    actor: str
    description: str
    metadata: Dict[str, Any] = {}
    created_at: datetime


class FeedbackCreate(MetaBase):
    incident_id: str
    diagnosis_correct: Optional[bool] = None
    recovery_successful: Optional[bool] = None
    notes: str = ""


class FeedbackOut(MetaBase):
    id: str
    incident_id: str
    diagnosis_correct: Optional[bool] = None
    recovery_successful: Optional[bool] = None
    notes: str
    created_at: datetime


# ---------------------------------------------------------------------------
# Service health schemas
# ---------------------------------------------------------------------------

class ServiceHealthOut(MetaBase):
    id: str
    service_name: str
    status: str
    response_time_ms: int
    error_rate: float
    last_checked: datetime
    metadata: Dict[str, Any] = {}


class ServiceStatusUpdate(MetaBase):
    status: Literal["online", "degraded", "offline"]
    response_time_ms: Optional[int] = Field(default=None, ge=0)
    error_rate: Optional[float] = Field(default=None, ge=0, le=1)


# ---------------------------------------------------------------------------
# Recovery policy schemas
# ---------------------------------------------------------------------------

class RecoveryPolicyOut(MetaBase):
    id: str
    name: str
    failure_type: str
    risk_level: str
    auto_recover: bool
    max_retries: int
    retry_delay_seconds: int
    backoff_multiplier: float
    confidence_threshold: float
    require_approval: bool
    sla_threshold_minutes: int
    enabled: bool
    description: str
    created_at: datetime
    updated_at: datetime


class RecoveryPolicyUpdate(MetaBase):
    auto_recover: Optional[bool] = None
    max_retries: Optional[int] = Field(default=None, ge=0, le=5)
    retry_delay_seconds: Optional[int] = Field(default=None, ge=0, le=300)
    backoff_multiplier: Optional[float] = Field(default=None, ge=1, le=5)
    confidence_threshold: Optional[float] = Field(default=None, ge=0, le=1)
    require_approval: Optional[bool] = None
    sla_threshold_minutes: Optional[int] = Field(default=None, ge=0, le=1440)
    enabled: Optional[bool] = None
    description: Optional[str] = None


# ---------------------------------------------------------------------------
# Notification schemas
# ---------------------------------------------------------------------------

class NotificationOut(MetaBase):
    id: str
    order_id: str
    incident_id: Optional[str] = None
    message: str
    type: str
    created_at: datetime
    is_read: bool


# ---------------------------------------------------------------------------
# Dashboard schemas
# ---------------------------------------------------------------------------

class DashboardMetrics(MetaBase):
    total_orders: int
    active_incidents: int
    resolved_today: int
    sla_breach_risk: int
    auto_recovery_rate: float
    avg_resolution_minutes: float
    pending_approvals: int
    total_revenue: float


class FailureDistribution(MetaBase):
    failure_type: str
    count: int
    percentage: float


class RecoveryAnalytics(MetaBase):
    date: str
    auto_recovered: int
    manual_recovered: int
    escalated: int


class OrderHealthOut(MetaBase):
    status: str
    count: int


# ---------------------------------------------------------------------------
# Simulation schemas
# ---------------------------------------------------------------------------

class InjectFailureRequest(MetaBase):
    order_id: str
    failure_type: str
    service: str
    severity: str = "medium"
    http_status: Optional[int] = None
    description: str = ""
    retry_after_seconds: int = Field(default=10, ge=0, le=300)
    scenario_evidence: Dict[str, Any] = Field(default_factory=dict)


class BroadbandScenarioRunRequest(MetaBase):
    scenario_id: Literal[
        "payment-timeout",
        "router-out-of-stock",
        "duplicate-order",
        "provisioning-failure",
        "missing-dispatch-event",
        "address-serviceability",
    ]
    payment_ledger_result: Literal["captured", "not_found", "unknown"] = "captured"
    alternate_warehouse_result: Literal["available", "unavailable", "unknown"] = "available"
    provisioning_result: Literal["active", "inactive", "unknown"] = "active"
    dispatch_result: Literal["processed", "not_processed", "unknown"] = "processed"


class BusinessOutcomeObservation(MetaBase):
    outcome: Literal[
        "payment_confirmed",
        "payment_unknown",
        "payment_not_found",
        "inventory_reserved",
        "inventory_unavailable",
        "warehouse_event_processed",
        "warehouse_event_missing",
        "rate_limit_retry_succeeded",
        "rate_limit_retry_failed",
    ]
    delay_seconds: Optional[int] = Field(default=None, ge=0, le=300)


class DemoRunRequest(MetaBase):
    payment_outcome: Literal[
        "payment_confirmed",
        "payment_unknown",
        "payment_not_found",
    ] = "payment_unknown"


class DemoOrderCreate(MetaBase):
    customer_name: str = "Demo Customer"
    customer_email: str = "demo@example.com"
    product: str = "Broadband Starter"
    delivery_address: str = "10 Demo Street, London, SW1A 1AA"


class ScenarioOut(MetaBase):
    id: str
    name: str
    description: str
    failure_type: str
    service: str
    severity: str
    http_status: Optional[int] = None


# ---------------------------------------------------------------------------
# Generic response
# ---------------------------------------------------------------------------

class MessageResponse(MetaBase):
    message: str
    success: bool = True
    data: Optional[Dict[str, Any]] = None
