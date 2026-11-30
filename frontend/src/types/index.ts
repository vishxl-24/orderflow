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
  | 'api_error'
  | 'timeout'
  | 'rate_limit'
  | 'order_delay'
  | 'sla_breach'
  | 'missing_event'
  | 'payment_uncertainty'
  | 'inventory_rejection'
  | 'business_rejection'
  | 'duplicate_order'
  | 'unknown';

export type IncidentStatus =
  | 'open'
  | 'diagnosing'
  | 'recovering'
  | 'pending_approval'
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
  ai_confidence: number;
  recommended_action: string;
  recovery_policy: string;
  created_at: string;
  updated_at: string;
  resolved_at?: string;
  http_status_code?: number;
  error_message: string;
  is_demo: boolean;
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
}

export interface AuditRecord {
  id: string;
  incident_id?: string;
  order_id?: string;
  action: string;
  actor: 'system' | 'human';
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
  orders_processing: number;
  active_incidents: number;
  auto_recovered: number;
  pending_approval: number;
  recovery_success_rate: number;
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
  confidence: number;
  explanation: string;
  is_llm_generated: boolean;
}

export interface RecoveryEvaluation {
  incident_id: string;
  risk_level: RiskLevel;
  decision: 'auto_recover' | 'conditional' | 'requires_approval' | 'escalate';
  reason: string;
  policy: RecoveryPolicy;
  conditions_met: boolean;
  conditions_checked: string[];
  recovery_action?: RecoveryAction;
  approval?: Approval;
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
}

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
}

export interface CreateOrderRequest {
  customer_name: string;
  customer_email: string;
  product: string;
  quantity: number;
  delivery_address: string;
  metadata?: Record<string, unknown>;
}
