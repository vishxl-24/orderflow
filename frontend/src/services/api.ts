import axios from 'axios';
import type {
  Order,
  OrderEvent,
  Incident,
  RecoveryAction,
  Approval,
  AuditRecord,
  CustomerNotification,
  ServiceHealth,
  RecoveryPolicy,
  Feedback,
  DashboardMetrics,
  OrderHealthData,
  FailureDistribution,
  RecoveryAnalytics,
  DiagnosisResult,
  RecoveryEvaluation,
  DemoState,
  InjectFailureRequest,
  CreateOrderRequest,
  Scenario,
  SlaScanResult,
  BusinessOutcome,
  InvestigationTask,
  BroadbandScenarioRun,
  BroadbandScenarioRunRequest,
  TelecomScenario,
  TelecomScenarioRun,
  TelecomRuntimeState,
  SRELiveLogIngestRequest,
  SRELiveLogIngestResponse,
} from '../types';

const api = axios.create({
  baseURL: '/api',
  headers: { 'Content-Type': 'application/json' },
  timeout: 30000,
});

// ─── Dashboard ───────────────────────────────────────────────────────────────
export const dashboardApi = {
  getMetrics: () => api.get<DashboardMetrics>('/dashboard/metrics').then(r => r.data),
  getServiceHealth: () => api.get<ServiceHealth[]>('/dashboard/service-health').then(r => r.data),
  getFailureDistribution: () => api.get<FailureDistribution[]>('/dashboard/failure-distribution').then(r => r.data),
  getRecoveryAnalytics: () => api.get<RecoveryAnalytics>('/dashboard/recovery-analytics').then(r => r.data),
  getRecentIncidents: () => api.get<Incident[]>('/dashboard/recent-incidents').then(r => r.data),
  getOrderHealth: () => api.get<OrderHealthData>('/dashboard/order-health').then(r => r.data),
};

// ─── Orders ──────────────────────────────────────────────────────────────────
export const ordersApi = {
  list: (params?: { status?: string; stage?: string; search?: string }) =>
    api.get<Order[]>('/orders', { params }).then(r => r.data),
  create: (data: CreateOrderRequest) =>
    api.post<Order>('/orders', data).then(r => r.data),
  get: (id: string) =>
    api.get<Order>(`/orders/${id}`).then(r => r.data),
  updateStatus: (id: string, status: string) =>
    api.put<Order>(`/orders/${id}/status`, { status }).then(r => r.data),
  getTimeline: (id: string) =>
    api.get<OrderEvent[]>(`/orders/${id}/timeline`).then(r => r.data),
  getNotifications: (id: string) =>
    api.get<CustomerNotification[]>(`/orders/${id}/notifications`).then(r => r.data),
  process: (id: string) =>
    api.post<Order>(`/orders/${id}/process`).then(r => r.data),
  trackByNumber: (orderNumber: string) =>
    api.get<{ order: Order; events: OrderEvent[]; notifications: CustomerNotification[] }>(
      `/orders/track/${orderNumber}`
    ).then(r => r.data),
};

// ─── Incidents ───────────────────────────────────────────────────────────────
export const incidentsApi = {
  list: (params?: {
    status?: string;
    severity?: string;
    service?: string;
    failure_type?: string;
    risk_level?: string;
  }) => api.get<Incident[]>('/incidents', { params }).then(r => r.data),
  get: (id: string) =>
    api.get<Incident>(`/incidents/${id}`).then(r => r.data),
  getTimeline: (id: string) =>
    api.get<OrderEvent[]>(`/incidents/${id}/timeline`).then(r => r.data),
  diagnose: (id: string) =>
    api.post<DiagnosisResult>(`/incidents/${id}/diagnose`).then(r => r.data),
  updateStatus: (id: string, status: string) =>
    api.put<Incident>(`/incidents/${id}/status`, { status }).then(r => r.data),
};

// ─── Recovery ────────────────────────────────────────────────────────────────
export const recoveryApi = {
  evaluate: (incidentId: string) =>
    api.post<RecoveryEvaluation>(`/recovery/evaluate/${incidentId}`).then(r => r.data),
  execute: (incidentId: string) =>
    api.post<RecoveryAction>(`/recovery/execute/${incidentId}`).then(r => r.data),
  verify: (incidentId: string) =>
    api.post<{
      success: boolean;
      message: string;
      order_status: string;
      incident_status: string;
      status: 'VERIFIED' | 'FAILED' | 'PENDING' | 'ESCALATED' | 'UNKNOWN';
      evidence: Record<string, unknown>;
      verified_at?: string;
    }>(
      `/recovery/verify/${incidentId}`
    ).then(r => r.data),
  retry: (incidentId: string) =>
    api.post<RecoveryAction>(`/recovery/retry/${incidentId}`).then(r => r.data),
  escalate: (incidentId: string, reason?: string) =>
    api.post<Incident>(`/recovery/escalate/${incidentId}`, { reason }).then(r => r.data),
  getActions: (incidentId: string) =>
    api.get<RecoveryAction[]>(`/recovery/${incidentId}/actions`).then(r => r.data),
};

// ─── Approvals ───────────────────────────────────────────────────────────────
export const approvalsApi = {
  list: () => api.get<Approval[]>('/approvals').then(r => r.data),
  get: (id: string) => api.get<Approval>(`/approvals/${id}`).then(r => r.data),
  approve: (id: string, notes?: string, reviewer?: string) =>
    api.post<Approval>(`/approvals/${id}/approve`, { notes, reviewer }).then(r => r.data),
  reject: (id: string, notes?: string, reviewer?: string) =>
    api.post<Approval>(`/approvals/${id}/reject`, { notes, reviewer }).then(r => r.data),
  escalate: (id: string) =>
    api.post<Approval>(`/approvals/${id}/escalate`).then(r => r.data),
  assign: (id: string, reviewer: string) =>
    api.post<Approval>(`/approvals/${id}/assign`, { reviewer }).then(r => r.data),
};

// ─── Investigations ──────────────────────────────────────────────────────────
export const investigationsApi = {
  list: (status = 'all') =>
    api.get<InvestigationTask[]>('/investigations', { params: { status } }).then(r => r.data),
  createFromIncident: (incidentId: string) =>
    api.post<InvestigationTask>(`/investigations/from-incident/${incidentId}`).then(r => r.data),
  start: (id: string, assigned_to: string) =>
    api.post<InvestigationTask>(`/investigations/${id}/start`, { assigned_to }).then(r => r.data),
  complete: (id: string, findings: string, reopen_for_evaluation = true) =>
    api.post<InvestigationTask>(`/investigations/${id}/complete`, { findings, reopen_for_evaluation }).then(r => r.data),
  assign: (id: string, assigned_to: string) =>
    api.post<InvestigationTask>(`/investigations/${id}/assign`, { assigned_to }).then(r => r.data),
};

// ─── Simulation ───────────────────────────────────────────────────────────────
export const simulationApi = {
  injectFailure: (data: InjectFailureRequest) =>
    api.post<{
      incident: Incident;
      order: Order;
      automation?: { status: string };
    }>('/simulation/inject-failure', data).then(r => r.data),
  recordBusinessOutcome: (
    incidentId: string,
    data: { outcome: BusinessOutcome; delay_seconds?: number },
  ) => api.post<OrderEvent & { automation?: { status: string } }>(
    `/simulation/incidents/${incidentId}/business-outcome`,
    data,
  ).then(r => r.data),
  detectSla: () =>
    api.post<{ detected: number; incidents: Incident[]; scan_results: SlaScanResult[] }>('/simulation/detect-sla').then(r => r.data),
  resetIncident: (incidentId: string) =>
    api.post<Incident>(`/simulation/reset-incident/${incidentId}`).then(r => r.data),
  createDemoOrder: () =>
    api.post<Order>('/simulation/create-demo-order').then(r => r.data),
  getScenarios: () => api.get<Scenario[]>('/simulation/scenarios').then(r => r.data),
  runBroadbandScenario: (data: BroadbandScenarioRunRequest) =>
    api.post<BroadbandScenarioRun>('/simulation/broadband/run', data).then(r => r.data),
  runDemo: (scenario_id = 'carrier-downstream-failover') =>
    api.post<DemoState>('/simulation/run-demo', { scenario_id }).then(r => r.data),
  getDemoStatus: () =>
    api.get<DemoState>('/simulation/demo-status').then(r => r.data),
  resetDemo: () =>
    api.post<DemoState>('/simulation/reset-demo').then(r => r.data),
  processOrder: (orderId: string) =>
    api.post<Order>(`/simulation/process-order/${orderId}`).then(r => r.data),
};

// ─── Telecom SRE ──────────────────────────────────────────────────────────────
export const telecomApi = {
  getScenarios: () =>
    api.get<{ scenarios: TelecomScenario[]; runtime_state: TelecomRuntimeState }>('/telecom/scenarios').then(r => r.data),
  getState: () =>
    api.get<TelecomRuntimeState>('/telecom/state').then(r => r.data),
  resetRuntime: () =>
    api.post<TelecomRuntimeState>('/telecom/reset-runtime').then(r => r.data),
  preflightCheck: (data: { destination: string; campaign_id: string; headers?: Record<string, string>; text?: string }) =>
    api.post<{
      middleware_normalization: Record<string, unknown>;
      preflight_validation: Record<string, unknown>;
      runtime_state: TelecomRuntimeState;
    }>('/telecom/preflight-check', data).then(r => r.data),
  ingestLog: (data: SRELiveLogIngestRequest) =>
    api.post<SRELiveLogIngestResponse>('/telecom/ingest-log', data).then(r => r.data),
  runScenario: (data: {
    scenario_id: string;
    http_status?: number;
    provider_error_code?: string;
    retry_after_seconds?: number;
    failure_rate_60s?: number;
    error_rate_10s?: number;
    raw_phone?: string;
    npa_nxx?: string;
    destination_number_masked?: string;
    sub_account_id?: string;
    idempotency_key?: string;
  }) => api.post<TelecomScenarioRun>('/telecom/run-scenario', data).then(r => r.data),
};

// ─── Services ────────────────────────────────────────────────────────────────
export const servicesApi = {
  getHealth: () => api.get<ServiceHealth[]>('/services/health').then(r => r.data),
  updateStatus: (serviceName: string, status: string) =>
    api.put<ServiceHealth>(`/services/${serviceName}/status`, { status }).then(r => r.data),
};

// ─── Audit ───────────────────────────────────────────────────────────────────
export const auditApi = {
  list: (params?: { incident_id?: string; order_id?: string; actor?: string }) =>
    api.get<AuditRecord[]>('/audit', { params }).then(r => r.data),
  submitFeedback: (data: { incident_id: string; diagnosis_correct?: boolean; recovery_successful?: boolean; notes?: string }) =>
    api.post<Feedback>('/audit/feedback', data).then(r => r.data),
  getFeedback: () => api.get<Feedback[]>('/audit/feedback').then(r => r.data),
  getResolutionTrends: () =>
    api.get<{ date: string; resolved: number; escalated: number; auto: number }[]>(
      '/audit/resolution-trends'
    ).then(r => r.data),
};

// ─── Policies ────────────────────────────────────────────────────────────────
export const policiesApi = {
  list: () => api.get<RecoveryPolicy[]>('/policies').then(r => r.data),
  get: (id: string) => api.get<RecoveryPolicy>(`/policies/${id}`).then(r => r.data),
  update: (id: string, data: Partial<RecoveryPolicy>) =>
    api.put<RecoveryPolicy>(`/policies/${id}`, data).then(r => r.data),
  reset: () => api.post<RecoveryPolicy[]>('/policies/reset').then(r => r.data),
};

export default api;
