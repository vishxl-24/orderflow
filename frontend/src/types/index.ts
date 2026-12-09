// Core types for OrderFlow Sentinel

export type OrderStatus =
  | 'created'
  | 'payment'
  | 'inventory'
  | 'warehouse'
  | 'logistics'
  | 'provisioning'
  | 'completed'
  | 'failed'
  | 'on_hold';

export type Severity = 'low' | 'medium' | 'high' | 'critical';
export type RiskLevel = 'low' | 'medium' | 'high';
export type ServiceStatus = 'online' | 'degraded' | 'offline';

export type FailureType =
  | 'carrier_rejection'
  | 'number_provisioning_conflict'
  | 'carrier_downstream_failure'
  | 'rate_limit'
  | 'threadpool_starvation'
  | 'schema_mismatch'
  | 'auth_token_expired'
  | 'webhook_timeout'
  | 'duplicate_billing'
  | 'order_delay'
  | 'sla_breach'
  | 'unknown';

export type IncidentStatus =
  | 'open'
  | 'diagnosing'
  | 'recovering'
  | 'pending_approval'
  | 'investigation_required'
  | 'investigating'
  | 'recovery_failed'
  | 'awaiting_customer'
  | 'resolved'
  | 'escalated';

export type RecoveryStatus =
  | 'pending'
  | 'executing'
  | 'succeeded'
  | 'failed'
  | 'rejected'
  | 'escalated';

export type ApprovalStatus = 'pending' | 'approved' | 'rejected' | 'escalated';

export interface Order {
  id: string;
  order_number: string;
  customer_name: string;
  customer_email: string;
  product: string;
  quantity: number;
  delivery_address: string;
  status: OrderStatus;
  current_stage: string;
  total_amount: number;
  created_at: string;
  updated_at: string;
  sla_deadline: string;
  is_demo: boolean;
  metadata: Record<string, unknown>;
}

export interface OrderEvent {
  id: string;
  order_id: string;
  event_type: string;
  stage: string;
  service: string;
  description: string;
  status: 'success' | 'failure' | 'pending' | 'info';
  http_status?: number;
  response_time_ms?: number;
  created_at: string;
  metadata: Record<string, unknown>;
}

export interface Incident {
  id: string;
  incident_number: string;
  order_id: string;
  service: string;
  failure_type: FailureType;
  failure_category: string;
  severity: Severity;
  risk_level: RiskLevel;
  status: IncidentStatus;
  root_cause: string;
  evidence: Record<string, unknown>;
  ai_confidence: number | null;
  recommended_action: string;
  recovery_policy: string;
  created_at: string;
  updated_at: string;
  resolved_at?: string;
  http_status_code?: number;
  error_message: string;
  is_demo: boolean;
  recovery_mode?: string;
  assigned_reviewer?: string | null;
  escalation_reason?: string;
  next_action?: string;
  recovery_result?: string | null;
  order?: Order;
}

export interface RecoveryAction {
  id: string;
  incident_id: string;
  order_id: string;
  action_type: string;
  description: string;
  risk_level: RiskLevel;
  status: RecoveryStatus;
  automatic: boolean;
  policy_name: string;
  retry_count: number;
  max_retries: number;
  result?: string;
  error?: string;
  created_at: string;
  executed_at?: string;
  completed_at?: string;
  metadata: Record<string, unknown>;
}

export interface Approval {
  id: string;
  incident_id: string;
  recovery_action_id: string;
  order_id: string;
  proposed_action: string;
  reason: string;
  risk_level: RiskLevel;
  evidence: Record<string, unknown>;
  status: ApprovalStatus;
  reviewer?: string;
  reviewer_notes?: string;
  created_at: string;
  reviewed_at?: string;
  incident?: Incident;
  order?: Order;
  recovery_action?: RecoveryAction;
  investigation_task?: Pick<InvestigationTask, 'id' | 'status' | 'assigned_to' | 'reason'>;
}

export interface AuditRecord {
  id: string;
  incident_id?: string;
  order_id?: string;
  action: string;
  actor: string;
  description: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface CustomerNotification {
  id: string;
  order_id: string;
  incident_id?: string;
  message: string;
  type: 'info' | 'warning' | 'success' | 'error';
  created_at: string;
  is_read: boolean;
}

export interface ServiceHealth {
  id: string;
  service_name: string;
  status: ServiceStatus;
  response_time_ms: number;
  error_rate: number;
  last_checked: string;
  metadata: Record<string, unknown>;
}

export interface RecoveryPolicy {
  id: string;
  name: string;
  failure_type: string;
  risk_level: RiskLevel;
  auto_recover: boolean;
  max_retries: number;
  retry_delay_seconds: number;
  backoff_multiplier: number;
  confidence_threshold: number;
  require_approval: boolean;
  sla_threshold_minutes: number;
  enabled: boolean;
  description: string;
  created_at: string;
  updated_at: string;
}

export interface Feedback {
  id: string;
  incident_id: string;
  diagnosis_correct?: boolean;
  recovery_successful?: boolean;
  notes: string;
  created_at: string;
}

// Dashboard types
export interface DashboardMetrics {
  total_orders: number;
  total_affected_orders: number;
  orders_processing: number;
  active_incidents: number;
  auto_recovered: number;
  pending_approval: number;
  recovery_success_rate: number;
  total_incidents?: number;
  verified_recoveries: number;
  unverified_or_failed_recoveries: number;
  automatic_recovery_rate?: number | null;
  autonomous_recovery_percentage?: number | null;
  human_intervention_rate?: number | null;
  investigation_tasks?: number;
  pending_approvals?: number;
  automatic_recovery_attempts?: number;
  eligible_automatic_attempts?: number;
  human_intervention_incidents?: number;
  human_intervention_cases?: number;
  average_recovery_duration_seconds: number | null;
  average_detection_time_seconds?: number | null;
  recovery_failures?: number;
  pending_verification?: number;
  customer_notifications?: number;
  sla_breaches: number;
  duplicate_charges_prevented: number;
}

export interface OrderHealthData {
  healthy: number;
  at_risk: number;
  failed: number;
  intervention_required: number;
}

export interface FailureDistribution {
  name: string;
  value: number;
  color: string;
}

export interface RecoveryAnalytics {
  auto_recovered: number;
  human_assisted: number;
  escalated: number;
  success_rate: number;
  trend: Array<{ date: string; auto: number; human: number; escalated: number }>;
}

export interface DiagnosisResult {
  failure_category: string;
  root_cause: string;
  evidence: Record<string, unknown>;
  severity: Severity;
  risk_level: RiskLevel;
  recommended_action: string;
  recovery_policy: string;
  confidence: number | null;
  rule_id?: string | null;
  cause_status?: 'confirmed' | 'probable' | 'unknown';
  affected_dependency?: string;
  action_safety?: {
    risk_level: RiskLevel;
    automatable: boolean;
    rationale: string;
  };
  explanation: string;
  is_llm_generated: boolean;
}

export interface RecoveryEvaluation {
  incident_id: string;
  risk_level: RiskLevel;
  decision: 'auto_recover' | 'conditional' | 'requires_approval' | 'investigation_required';
  reason: string;
  diagnosis_risk_level?: RiskLevel;
  automation_eligible?: boolean;
  eligibility_evidence?: Record<string, unknown>;
  action_safety?: {
    risk_level: RiskLevel;
    automatable: boolean;
    rationale: string;
  };
  diagnosis?: {
    rule_id?: string | null;
    cause_status?: string;
    affected_dependency?: string;
    confidence?: number | null;
    evidence?: Record<string, unknown>;
  };
  policy: RecoveryPolicy;
  conditions_met: boolean;
  conditions_checked: string[];
  recovery_action?: RecoveryAction;
  approval?: Approval;
  execution?: { success: boolean; message: string; metadata: Record<string, unknown> } | null;
  verification?: {
    status: 'VERIFIED' | 'FAILED' | 'PENDING' | 'ESCALATED' | 'UNKNOWN';
    message: string;
    evidence: Record<string, unknown>;
    incident_status: IncidentStatus;
    order_status: string;
    verified_at?: string;
  } | null;
}

export interface InvestigationTask {
  id: string;
  incident_id: string;
  order_id: string;
  reason: string;
  evidence: Record<string, unknown>;
  missing_information: string;
  recommended_investigation: string;
  assigned_to: string;
  status: 'open' | 'in_progress' | 'completed';
  findings: string;
  created_at: string;
  updated_at: string;
  completed_at?: string;
  incident?: Incident;
  order?: Order;
}

export interface DemoStep {
  step: number;
  title: string;
  description: string;
  status: 'pending' | 'running' | 'completed' | 'failed';
  data?: Record<string, unknown>;
  timestamp?: string;
}

export interface DemoState {
  status: 'idle' | 'running' | 'completed' | 'failed';
  current_step: number;
  steps: DemoStep[];
  order_id?: string;
  incident_id?: string;
  started_at?: string;
  completed_at?: string;
  final_result?: 'VERIFIED' | 'FAILED' | 'PENDING' | 'ESCALATED' | 'UNKNOWN';
  result?: Record<string, unknown>;
  error?: string;
}

export type BusinessOutcome =
  | 'payment_confirmed'
  | 'payment_unknown'
  | 'payment_not_found'
  | 'inventory_reserved'
  | 'inventory_unavailable'
  | 'warehouse_event_processed'
  | 'warehouse_event_missing'
  | 'rate_limit_retry_succeeded'
  | 'rate_limit_retry_failed';

export interface InjectFailureRequest {
  order_id: string;
  failure_type: FailureType;
  service: string;
  severity: Severity;
  http_status?: number;
  description?: string;
  retry_after_seconds?: number;
}

export interface Scenario {
  id: string;
  name: string;
  description: string;
  failure_type: FailureType;
  service: string;
  severity: Severity;
  http_status?: number;
  error_code?: string;
  blocked_stage?: string;
  expected_behavior?: string;
  business_impact?: string;
  expected_diagnosis?: string;
  recommended_action?: string;
  recovery_policy?: string;
  verification_condition?: string;
}

export type TelecomScenarioId =
  | 'carrier-rejection'
  | 'number-provisioning-conflict'
  | 'carrier-downstream-failover'
  | 'throughput-throttling'
  | 'threadpool-starvation'
  | 'schema-header-mismatch'
  | 'token-expiration-auth'
  | 'webhook-delivery-timeout'
  | 'duplicate-billing-idempotency';

export interface TelecomScenario {
  id: TelecomScenarioId;
  code: string;
  short_label: string;
  category: string;
  category_key: string;
  name: string;
  description: string;
  failure_type: FailureType;
  service: string;
  severity: Severity;
  http_status: number;
  provider_error_code: string;
  risk_level: RiskLevel;
  recovery_policy: string;
  recommended_action: string;
  sre_tool: string;
  blocked_stage: string;
  error_code: string;
  resolution_name: string;
  expected_behavior: string;
  business_impact: string;
  expected_diagnosis: string;
  verification_condition: string;
}

export interface SREOutputJson {
  incident_category: string;
  is_retryable: boolean;
  recommended_backoff_ms: number;
  automated_action_triggered: string;
  customer_facing_message: string;
}

export interface TelecomRuntimeState {
  suppression_list_count: number;
  suppressed_numbers: string[];
  number_cache_pools: Record<string, number>;
  provisioned_numbers: Record<string, string>;
  active_carrier: string;
  backup_carriers: string[];
  failover_count: number;
  contracted_mps: number;
  bucket_tokens: number;
  last_backoff_ms: number;
  rate_limit_queue_depth: number;
  credit_balances_cents: Record<string, number>;
  circuit_breaker: {
    state: string;
    error_rate_10s: number;
    fast_failed_count: number;
  };
  normalized_requests_count: number;
  oauth_tokens: Record<string, { status: string; refresh_count: number; scopes: string[] }>;
  webhook_workers: number;
  webhook_queue_depth: number;
  webhook_ack_latency_ms: number;
  idempotency_receipts_count: number;
}

export interface TelecomScenarioRun {
  scenario_id: TelecomScenarioId;
  scenario: TelecomScenario;
  sre_output: SREOutputJson;
  order: Order;
  incident: Incident;
  diagnosis: DiagnosisResult;
  recovery_action: RecoveryAction | null;
  verification: {
    status: 'VERIFIED' | 'FAILED' | 'PENDING' | 'ESCALATED' | 'UNKNOWN';
    message: string;
    evidence: Record<string, unknown>;
    verified_at?: string | null;
  };
  before_order_state: { status: string; current_stage: string; active_carrier: string };
  after_order_state: { status: string; current_stage: string; active_carrier: string };
  diagnostic_evidence: EvidenceItem[];
  recovery_evidence: EvidenceItem[];
  timeline: OrderEvent[];
  audit: AuditRecord[];
  runtime_state: TelecomRuntimeState;
}

export interface SRELiveLogIngestRequest {
  http_status?: number;
  provider_error_code?: string;
  endpoint: string;
  method: string;
  sub_account_id: string;
  destination_number_masked: string;
  headers: Record<string, string>;
  failure_rate_60s?: number;
  error_rate_10s?: number;
  is_auth_error?: boolean;
  npa_nxx?: string;
  idempotency_key?: string;
  payload?: Record<string, unknown>;
}

export interface SRELiveLogIngestResponse {
  sre_output: SREOutputJson;
  execution_details: Record<string, unknown>;
  runtime_state: TelecomRuntimeState;
}

export type BroadbandScenarioId = TelecomScenarioId;

export interface BroadbandScenarioRunRequest {
  scenario_id: BroadbandScenarioId;
  payment_ledger_result?: 'captured' | 'not_found' | 'unknown';
  alternate_warehouse_result?: 'available' | 'unavailable' | 'unknown';
  provisioning_result?: 'active' | 'inactive' | 'unknown';
  dispatch_result?: 'processed' | 'not_processed' | 'unknown';
}

export interface EvidenceItem {
  label: string;
  value: string | number | boolean;
  source: string;
  classification: 'observed' | 'inferred' | 'masked' | 'not_recorded' | 'verified' | string;
  timestamp?: string;
}

export interface BroadbandOrderSummary {
  id: string;
  order_number: string;
  status: string;
  current_stage: string;
  payment_status: string;
  inventory_status: string;
  is_demo: boolean;
}

export interface BroadbandIncidentSummary {
  id: string;
  incident_number: string;
  order_id: string;
  service: string;
  failure_type: FailureType;
  failure_category: string;
  severity: Severity;
  risk_level: RiskLevel;
  status: IncidentStatus;
  root_cause: string;
  ai_confidence: number | null;
  recommended_action: string;
  recovery_policy: string;
  created_at: string | null;
  http_status_code: number | null;
  error_message: string;
}

export interface BroadbandRecoveryActionSummary {
  id: string;
  incident_id: string;
  order_id: string;
  action_type: string;
  description: string;
  risk_level: RiskLevel;
  status: RecoveryStatus;
  automatic: boolean;
  policy_name: string;
  retry_count: number;
  max_retries: number;
  result: string | null;
  error: string | null;
  created_at: string | null;
  executed_at: string | null;
  completed_at: string | null;
}

export interface BroadbandOrderSnapshot {
  status: string;
  current_stage: string;
  business_state: string;
  observed_at: string | null;
}

export interface BroadbandTimelineEvent {
  id: string;
  event_type: string;
  stage: string;
  service: string;
  description: string;
  status: OrderEvent['status'];
  http_status: number | null;
  response_time_ms: number | null;
  created_at: string | null;
  evidence: EvidenceItem[];
}

export interface BroadbandAuditEntry {
  id: string;
  incident_id: string | null;
  order_id: string | null;
  action: string;
  actor: string;
  description: string;
  created_at: string | null;
}

export interface BroadbandScenarioRun {
  scenario_id: BroadbandScenarioId;
  scenario_title: string;
  order: BroadbandOrderSummary;
  incident: BroadbandIncidentSummary;
  diagnosis: Omit<DiagnosisResult, 'evidence'>;
  diagnostic_evidence: EvidenceItem[];
  recovery_evidence: EvidenceItem[];
  recovery_action: BroadbandRecoveryActionSummary | null;
  verification: {
    status: 'VERIFIED' | 'FAILED' | 'PENDING' | 'ESCALATED' | 'UNKNOWN';
    message: string;
    expected_business_condition?: string | null;
    verified_at?: string | null;
  };
  before_order_state: BroadbandOrderSnapshot;
  after_order_state: BroadbandOrderSnapshot;
  timeline: BroadbandTimelineEvent[];
  audit: BroadbandAuditEntry[];
}

export interface SlaScanResult {
  order_id: string;
  order_number: string;
  order_status: string;
  current_stage: string;
  failure_type: 'sla_breach' | 'order_delay';
  delay_seconds: number;
  expected_next_event?: string | null;
  likely_blocking_service: string;
  recommended_action: string;
  incident_id: string;
  incident_number: string;
  incident_status: IncidentStatus;
  created: boolean;
}

export interface CreateOrderRequest {
  customer_name: string;
  customer_email: string;
  product: string;
  quantity: number;
  delivery_address: string;
  metadata?: Record<string, unknown>;
}
