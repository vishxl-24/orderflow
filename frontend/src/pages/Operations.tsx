import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import axios from 'axios';
import {
  approvalsApi,
  auditApi,
  incidentsApi,
  investigationsApi,
  ordersApi,
  policiesApi,
  recoveryApi,
  simulationApi,
} from '../services/api';
import EvidenceRows from '../components/EvidenceRows';
import type {
  Approval,
  AuditRecord,
  BusinessOutcome,
  CreateOrderRequest,
  DiagnosisResult,
  EvidenceItem,
  Incident,
  InvestigationTask,
  Order,
  OrderEvent,
  RecoveryAction,
  RecoveryEvaluation,
  RecoveryPolicy,
  Scenario,
  SlaScanResult,
} from '../types';
import { formatCurrency, formatDate, getFailureTypeLabel } from '../utils';

type View =
  | 'simulator'
  | 'failure-lab'
  | 'orders'
  | 'incidents'
  | 'diagnosis'
  | 'resolution'
  | 'approvals'
  | 'investigations'
  | 'audit'
  | 'policies';

const viewTitles: Record<View, { title: string; subtitle: string }> = {
  simulator: { title: 'Order Simulator', subtitle: 'Create orders and advance them through connected services.' },
  'failure-lab': { title: 'Failure Lab', subtitle: 'Inject a realistic failure and follow its incident through recovery.' },
  orders: { title: 'Orders', subtitle: 'Inspect order status and its event timeline.' },
  incidents: { title: 'Incident Management', subtitle: 'Review evidence, severity, and incident lifecycle.' },
  diagnosis: { title: 'Rule-based Diagnosis', subtitle: 'Deterministic diagnosis with optional AI explanation.' },
  resolution: { title: 'Resolution Center', subtitle: 'Evaluate policy, execute permitted recovery, and verify outcomes.' },
  approvals: { title: 'Approval Queue', subtitle: 'Review and record business-sensitive recovery decisions.' },
  investigations: { title: 'Investigation Queue', subtitle: 'Capture evidence and findings for cases that are not safe to automate.' },
  audit: { title: 'Audit & Learning', subtitle: 'Trace diagnosis, decisions, recovery attempts, and outcomes.' },
  policies: { title: 'Recovery Policies', subtitle: 'Inspect and tune bounded, risk-aware recovery rules.' },
};

const initialOrder: CreateOrderRequest = {
  customer_name: 'Demo Customer',
  customer_email: 'demo@example.com',
  product: 'Broadband Premium',
  quantity: 1,
  delivery_address: '10 Demo Street, London, SW1A 1AA',
};

function messageFromError(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    return typeof detail === 'string' ? detail : detail?.message || error.message;
  }
  return error instanceof Error ? error.message : 'An unexpected error occurred.';
}

function Button({
  children,
  onClick,
  disabled = false,
  secondary = false,
}: {
  children: React.ReactNode;
  onClick: () => void;
  disabled?: boolean;
  secondary?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={`rounded-lg px-3 py-2 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50 ${
        secondary
          ? 'border border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
          : 'bg-purple-700 text-white hover:bg-purple-800'
      }`}
    >
      {children}
    </button>
  );
}

function Panel({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="mb-4 text-sm font-semibold text-slate-800">{title}</h2>
      {children}
    </section>
  );
}

function Badge({ children }: { children: React.ReactNode }) {
  return <span className="inline-flex rounded-full bg-slate-100 px-2 py-1 text-xs font-medium text-slate-700">{children}</span>;
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="py-6 text-center text-sm text-slate-500">{children}</p>;
}

function recordValue(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function toEvidenceItems(value: unknown, source: string): EvidenceItem[] {
  const record = recordValue(value);
  if (!record) return [];
  return Object.entries(record)
    .filter(([key, item]) =>
      !/customer|address|email|payload|raw|debug|order_id|incident_id|event_id/i.test(key)
      && (typeof item === 'string' || typeof item === 'number' || typeof item === 'boolean')
      && item !== '',
    )
    .map(([key, item]) => ({
      label: key.replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase()),
      value: item as string | number | boolean,
      source,
      classification: 'observed',
    }));
}

function snapshotEvidence(value: unknown): EvidenceItem[] {
  const snapshot = recordValue(value);
  if (!snapshot) return [];
  const items = toEvidenceItems({
    status: snapshot.status,
    current_stage: snapshot.current_stage,
    quantity: snapshot.quantity,
    updated_at: snapshot.updated_at,
  }, 'Order snapshot');
  const allowedStageFields: Record<string, string[]> = {
    payment: ['status', 'event_type', 'observed_at'],
    inventory: ['status', 'event_type', 'observed_at'],
    warehouse: ['status', 'event_type', 'observed_at'],
  };
  for (const [stage, keys] of Object.entries(allowedStageFields)) {
    const stageEvidence = recordValue(snapshot[stage]);
    if (!stageEvidence) continue;
    for (const key of keys) {
      const fieldValue = stageEvidence[key];
      if (fieldValue === null || fieldValue === undefined || fieldValue === '') continue;
      items.push({
        label: `${stage} ${key.replaceAll('_', ' ')}`,
        value: String(fieldValue),
        source: 'Persisted stage snapshot',
        classification: 'observed',
        ...(key === 'observed_at' ? { timestamp: String(fieldValue) } : {}),
      });
    }
    const details = recordValue(stageEvidence.details);
    if (!details) continue;
    const detailKeys = stage === 'payment'
      ? ['payment_state', 'payment_status', 'ledger_result', 'new_charge_attempts_recorded']
      : stage === 'inventory'
        ? ['router_sku', 'requested_quantity', 'warehouse_id', 'available_quantity', 'reservation_result', 'reserved_quantity']
        : ['dispatch_reference', 'dispatch_confirmation', 'event_replayed'];
    for (const key of detailKeys) {
      const fieldValue = details[key];
      if (
        (typeof fieldValue !== 'string' && typeof fieldValue !== 'number' && typeof fieldValue !== 'boolean')
        || fieldValue === ''
      ) continue;
      items.push({
        label: `${stage} ${key.replaceAll('_', ' ')}`,
        value: fieldValue,
        source: 'Persisted stage snapshot',
        classification: 'observed',
      });
    }
  }
  return items;
}

export default function OperationsPage({ view }: { view: View }) {
  const navigate = useNavigate();
  const { incidentId } = useParams();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [orders, setOrders] = useState<Order[]>([]);
  const [incidents, setIncidents] = useState<Incident[]>([]);
  const [previousActions, setPreviousActions] = useState<RecoveryAction[]>([]);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [investigations, setInvestigations] = useState<InvestigationTask[]>([]);
  const [investigationForms, setInvestigationForms] = useState<Record<string, { owner: string; findings: string; reopen: boolean }>>({});
  const [auditRecords, setAuditRecords] = useState<AuditRecord[]>([]);
  const [policies, setPolicies] = useState<RecoveryPolicy[]>([]);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [slaScanResults, setSlaScanResults] = useState<SlaScanResult[]>([]);
  const [timeline, setTimeline] = useState<OrderEvent[]>([]);
  const [selectedOrderId, setSelectedOrderId] = useState('');
  const [selectedIncidentId, setSelectedIncidentId] = useState(incidentId || '');
  const [diagnosis, setDiagnosis] = useState<DiagnosisResult | null>(null);
  const [evaluation, setEvaluation] = useState<RecoveryEvaluation | null>(null);
  const [lastAction, setLastAction] = useState<RecoveryAction | null>(null);
  const [orderForm, setOrderForm] = useState<CreateOrderRequest>(initialOrder);
  const [transactionId, setTransactionId] = useState('');
  const [failureScenario, setFailureScenario] = useState('');
  const [retryAfterSeconds, setRetryAfterSeconds] = useState(10);
  const [businessOutcome, setBusinessOutcome] = useState<BusinessOutcome>('payment_unknown');
  const [reviewNotes, setReviewNotes] = useState('');
  const [approvalReviewers, setApprovalReviewers] = useState<Record<string, string>>({});

  const selectedIncident = useMemo(
    () => incidents.find((incident) => incident.id === selectedIncidentId),
    [incidents, selectedIncidentId],
  );
  const selectedOrder = useMemo(
    () => orders.find((order) => order.id === selectedOrderId),
    [orders, selectedOrderId],
  );
  const selectedScenario = useMemo(
    () => scenarios.find((scenario) => scenario.id === failureScenario),
    [failureScenario, scenarios],
  );
  const selectedOrderIncidents = useMemo(
    () => incidents.filter((incident) => incident.order_id === selectedOrderId),
    [incidents, selectedOrderId],
  );
  const unresolvedDuplicate = selectedOrderIncidents.some(
    (incident) => incident.failure_type === 'duplicate_order' && incident.status !== 'resolved',
  );
  const injectionRestricted = selectedOrder?.status === 'on_hold' || unresolvedDuplicate;
  const businessOutcomeOptions = useMemo((): Array<{ value: BusinessOutcome; label: string }> => {
    if (selectedIncident?.failure_type === 'timeout') {
      return [
        { value: 'payment_unknown', label: 'Payment status unknown (safe hold)' },
        { value: 'payment_confirmed', label: 'Ledger confirms payment' },
        { value: 'payment_not_found', label: 'Ledger reports no matching payment' },
      ];
    }
    if (selectedIncident?.failure_type === 'api_error' && selectedIncident.service.toLowerCase() === 'inventory') {
      return [
        { value: 'inventory_reserved', label: 'Inventory reservation confirmed' },
        { value: 'inventory_unavailable', label: 'Inventory remains unavailable' },
      ];
    }
    if (selectedIncident?.failure_type === 'missing_event') {
      return [
        { value: 'warehouse_event_processed', label: 'Warehouse history confirms event processed' },
        { value: 'warehouse_event_missing', label: 'Warehouse event still missing' },
      ];
    }
    if (selectedIncident?.failure_type === 'rate_limit') {
      return [
        { value: 'rate_limit_retry_succeeded', label: 'Retry succeeded after delay' },
        { value: 'rate_limit_retry_failed', label: 'Retry still failed' },
      ];
    }
    return [];
  }, [selectedIncident]);
  const activeBusinessOutcome = businessOutcomeOptions.some((option) => option.value === businessOutcome)
    ? businessOutcome
    : businessOutcomeOptions[0]?.value;

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      if (['simulator', 'failure-lab', 'orders'].includes(view)) {
        const [orderRows, scenarioRows, incidentRows] = await Promise.all([
          ordersApi.list(),
          view === 'failure-lab' ? simulationApi.getScenarios() : Promise.resolve([]),
          view === 'failure-lab' ? incidentsApi.list() : Promise.resolve([]),
        ]);
        setOrders(orderRows);
        if (view === 'failure-lab') {
          setScenarios(scenarioRows);
          setIncidents(incidentRows);
        }
        const activeOrderId = selectedOrderId || orderRows[0]?.id || '';
        setSelectedOrderId(activeOrderId);
        if (view === 'failure-lab' && activeOrderId) {
          setTimeline(await ordersApi.getTimeline(activeOrderId));
        }
      } else if (['incidents', 'diagnosis', 'resolution'].includes(view)) {
        const rows = await incidentsApi.list();
        setIncidents(rows);
        const activeId = incidentId || selectedIncidentId || rows[0]?.id || '';
        setSelectedIncidentId(activeId);
        if (activeId && view !== 'incidents') {
          const [current, events, actions] = await Promise.all([
            incidentsApi.get(activeId),
            incidentsApi.getTimeline(activeId),
            view === 'resolution' ? recoveryApi.getActions(activeId) : Promise.resolve([]),
          ]);
          setIncidents((currentRows) => [
            current,
            ...currentRows.filter((item) => item.id !== current.id),
          ]);
          setTimeline(events);
          if (view === 'resolution') setPreviousActions(actions);
          if (view === 'diagnosis') {
            setDiagnosis({
              failure_category: current.failure_category,
              root_cause: current.root_cause,
              evidence: current.evidence,
              severity: current.severity,
              risk_level: current.risk_level,
              recommended_action: current.recommended_action,
              recovery_policy: current.recovery_policy,
              confidence: current.ai_confidence,
              cause_status: current.ai_confidence === null ? 'unknown' : 'probable',
              affected_dependency: current.service,
              explanation: current.root_cause,
              is_llm_generated: false,
            });
          }
        }
      } else if (view === 'approvals') {
        setApprovals(await approvalsApi.list());
      } else if (view === 'investigations') {
        setInvestigations(await investigationsApi.list());
      } else if (view === 'audit') {
        setAuditRecords(await auditApi.list());
      } else if (view === 'policies') {
        setPolicies(await policiesApi.list());
      }
    } catch (loadError) {
      setError(messageFromError(loadError));
    } finally {
      setLoading(false);
    }
  }, [incidentId, selectedIncidentId, selectedOrderId, view]);

  useEffect(() => {
    void load();
  }, [load]);

  const run = async (operation: () => Promise<unknown>, successMessage?: string) => {
    setError('');
    setNotice('');
    try {
      await operation();
      if (successMessage) setNotice(successMessage);
      await load();
    } catch (operationError) {
      setError(messageFromError(operationError));
    }
  };

  const createOrder = async () => {
    setError('');
    try {
      const order = await ordersApi.create({
        ...orderForm,
        metadata: transactionId ? { transaction_id: transactionId.trim() } : {},
      });
      setOrders((items) => [order, ...items]);
      setSelectedOrderId(order.id);
      setNotice(`Order ${order.order_number} created.`);
    } catch (createError) {
      if (axios.isAxiosError(createError) && createError.response?.status === 409) {
        const detail = createError.response.data?.detail;
        if (detail?.incident_id) {
          await load();
          navigate(`/diagnosis/${detail.incident_id}`);
          return;
        }
      }
      setError(messageFromError(createError));
    }
  };

  const createDemoOrder = async () => {
    setError('');
    try {
      const order = await simulationApi.createDemoOrder();
      setOrders((items) => [order, ...items]);
      setSelectedOrderId(order.id);
      setNotice(`Demo order ${order.order_number} created.`);
    } catch (createError) {
      setError(messageFromError(createError));
    }
  };

  const selectOrder = async (id: string) => {
    setSelectedOrderId(id);
    if (!id) {
      setTimeline([]);
      return;
    }
    try {
      setTimeline(await ordersApi.getTimeline(id));
    } catch (timelineError) {
      setError(messageFromError(timelineError));
    }
  };

  const injectSelectedFailure = async () => {
    const scenario = scenarios.find((item) => item.id === failureScenario);
    if (!selectedOrderId || !scenario) {
      setError('Select an order and a failure scenario first.');
      return;
    }
    if (injectionRestricted) {
      setError('This order is on hold or has an unresolved duplicate incident. Select an eligible order instead.');
      return;
    }
    setError('');
    try {
      const result = await simulationApi.injectFailure({
        order_id: selectedOrderId,
        failure_type: scenario.failure_type,
        service: scenario.service,
        severity: scenario.severity,
        http_status: scenario.http_status,
        description: scenario.description,
        retry_after_seconds: retryAfterSeconds,
      });
      const progress = result.automation?.status
        ? ` Automatic workflow status: ${result.automation.status}.`
        : '';
      setNotice(`Failure recorded for ${result.order.order_number}; incident ${result.incident.incident_number} (${result.incident.id}) was created and processed.${progress}`);
      navigate(`/diagnosis/${result.incident.id}`);
    } catch (injectError) {
      setError(messageFromError(injectError));
    }
  };

  const detectStalledOrders = async () => {
    setError('');
    try {
      const result = await simulationApi.detectSla();
      setSlaScanResults(result.scan_results || []);
      setNotice(`${result.detected} overdue or stalled order(s) detected.`);
      await load();
    } catch (detectionError) {
      setError(messageFromError(detectionError));
    }
  };

  const advanceOrderToScenarioStage = async () => {
    if (!selectedOrder || !selectedScenario?.blocked_stage || selectedScenario.blocked_stage === 'current') return;
    const stages = ['created', 'payment', 'inventory', 'warehouse', 'logistics', 'provisioning', 'completed'];
    const targetIndex = stages.indexOf(selectedScenario.blocked_stage);
    if (targetIndex < 0) return;
    setError('');
    try {
      let current = selectedOrder;
      while (stages.indexOf(current.current_stage) < targetIndex) {
        current = await ordersApi.process(current.id);
      }
      setOrders((rows) => rows.map((row) => row.id === current.id ? current : row));
      setTimeline(await ordersApi.getTimeline(current.id));
      setNotice(`Order ${current.order_number} advanced through the normal workflow to ${current.current_stage}.`);
    } catch (advanceError) {
      setError(messageFromError(advanceError));
      await load();
    }
  };

  const runDiagnosis = async () => {
    if (!selectedIncidentId) return;
    setError('');
    try {
      setDiagnosis(await incidentsApi.diagnose(selectedIncidentId));
      await load();
    } catch (diagnosisError) {
      setError(messageFromError(diagnosisError));
    }
  };

  const evaluateRecovery = async () => {
    if (!selectedIncidentId) return;
    setError('');
    try {
      setEvaluation(await recoveryApi.evaluate(selectedIncidentId));
      setLastAction(null);
      await load();
    } catch (evaluateError) {
      setError(messageFromError(evaluateError));
    }
  };

  const executeRecovery = async () => {
    if (!selectedIncidentId) return;
    setError('');
    try {
      setLastAction(await recoveryApi.execute(selectedIncidentId));
      setNotice('Recovery attempt recorded. Verify the business outcome before considering it resolved.');
      await load();
    } catch (executeError) {
      setError(messageFromError(executeError));
    }
  };

  const verifyRecovery = async () => {
    if (!selectedIncidentId) return;
    setError('');
    try {
      const result = await recoveryApi.verify(selectedIncidentId);
      setNotice(result.message);
      await load();
    } catch (verifyError) {
      setError(messageFromError(verifyError));
    }
  };

  const recordBusinessOutcome = async () => {
    if (!selectedIncident || !activeBusinessOutcome) return;
    setError('');
    try {
      const retryAfter = selectedIncident.evidence.retry_after_seconds;
      const event = await simulationApi.recordBusinessOutcome(selectedIncident.id, {
        outcome: activeBusinessOutcome,
        ...(activeBusinessOutcome.startsWith('rate_limit_')
          ? { delay_seconds: typeof retryAfter === 'number' ? retryAfter : retryAfterSeconds }
          : {}),
      });
      setNotice(`Synthetic observation recorded as ${event.event_type} (${event.id}). Automatic workflow status: ${event.automation?.status || 'recorded'}.`);
      await load();
    } catch (outcomeError) {
      setError(messageFromError(outcomeError));
    }
  };

  const openInvestigation = async (id: string) => {
    setError('');
    try {
      await investigationsApi.createFromIncident(id);
      setNotice('Investigation task opened.');
      navigate('/investigations');
    } catch (openError) {
      setError(messageFromError(openError));
    }
  };

  const evaluateInvestigation = async (id: string) => {
    setError('');
    try {
      setSelectedIncidentId(id);
      setEvaluation(await recoveryApi.evaluate(id));
      navigate(`/resolution/${id}`);
    } catch (evaluateError) {
      setError(messageFromError(evaluateError));
    }
  };

  const title = viewTitles[view];
  const resolutionClosed = Boolean(
    selectedIncident && selectedIncident.status === 'resolved',
  );
  const investigationPending = Boolean(
    selectedIncident && ['investigation_required', 'investigating', 'recovery_failed', 'escalated'].includes(selectedIncident.status),
  );
  const recoveryMetadata = previousActions[0]?.metadata
    || (lastAction?.incident_id === selectedIncidentId ? lastAction.metadata : undefined);
  const verificationMetadata = recordValue(recoveryMetadata?.verification);
  const diagnosisEvidence = toEvidenceItems(diagnosis?.evidence, 'Diagnosis engine');
  const beforeRecoveryEvidence = snapshotEvidence(recoveryMetadata?.before_order_state);
  const afterRecoveryEvidence = snapshotEvidence(recoveryMetadata?.after_order_state);
  const verificationEvidence = toEvidenceItems(
    verificationMetadata?.actual_evidence,
    'Independent verification',
  );
  const businessOutcomeNeedsAction = businessOutcomeOptions.length > 0
    && Boolean(activeBusinessOutcome && !activeBusinessOutcome.startsWith('payment_'));
  const recoveryActionSucceeded = Boolean(
    (evaluation?.recovery_action || previousActions[0])?.status === 'succeeded',
  );

  return (
    <div className="space-y-5 p-6">
      <header>
        <h1 className="text-xl font-bold text-slate-800">{title.title}</h1>
        <p className="mt-1 text-sm text-slate-500">{title.subtitle}</p>
      </header>
      {error && <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</div>}
      {notice && <div role="status" className="rounded-lg border border-teal-200 bg-teal-50 px-4 py-3 text-sm text-teal-800">{notice}</div>}
      {loading && <p className="text-sm text-slate-500">Loading workspace data…</p>}

      {(view === 'simulator' || view === 'orders') && (
        <div className="grid gap-5 lg:grid-cols-[minmax(0,1.3fr)_minmax(320px,0.7fr)]">
          {view === 'simulator' && (
            <Panel title="Create simulated order">
              <form className="grid gap-3 sm:grid-cols-2" onSubmit={(event) => { event.preventDefault(); void createOrder(); }}>
                <input aria-label="Customer name" className="rounded-lg border border-slate-200 px-3 py-2 text-sm" placeholder="Customer name" value={orderForm.customer_name} onChange={(event) => setOrderForm({ ...orderForm, customer_name: event.target.value })} required />
                <input aria-label="Customer email" type="email" className="rounded-lg border border-slate-200 px-3 py-2 text-sm" placeholder="Customer email" value={orderForm.customer_email} onChange={(event) => setOrderForm({ ...orderForm, customer_email: event.target.value })} required />
                <select aria-label="Product" className="rounded-lg border border-slate-200 px-3 py-2 text-sm" value={orderForm.product} onChange={(event) => setOrderForm({ ...orderForm, product: event.target.value })}>
                  {['Broadband Starter', 'Broadband Premium', 'Wi-Fi Router', 'Smart Home Bundle', 'Fibre Booster'].map((product) => <option key={product}>{product}</option>)}
                </select>
                <input aria-label="Quantity" type="number" min="1" max="99" className="rounded-lg border border-slate-200 px-3 py-2 text-sm" value={orderForm.quantity} onChange={(event) => setOrderForm({ ...orderForm, quantity: Number(event.target.value) })} />
                <input aria-label="Delivery address" className="rounded-lg border border-slate-200 px-3 py-2 text-sm sm:col-span-2" placeholder="Delivery address" value={orderForm.delivery_address} onChange={(event) => setOrderForm({ ...orderForm, delivery_address: event.target.value })} required />
                <input aria-label="Transaction identifier" className="rounded-lg border border-slate-200 px-3 py-2 text-sm sm:col-span-2" placeholder="Optional transaction identifier (used to detect duplicates)" value={transactionId} onChange={(event) => setTransactionId(event.target.value)} />
                <div className="sm:col-span-2"><Button onClick={() => void createOrder()}>Create order</Button></div>
              </form>
            </Panel>
          )}

          <Panel title={view === 'simulator' ? 'Orders in the simulator' : 'Order register'}>
            {orders.length === 0 ? <Empty>No orders yet. Create one to start the demo flow.</Empty> : (
              <div className="space-y-2">
                {orders.map((order) => (
                  <div key={order.id} className={`rounded-lg border p-3 ${selectedOrderId === order.id ? 'border-purple-300 bg-purple-50' : 'border-slate-100'}`}>
                    <button className="flex w-full items-start justify-between gap-3 text-left" onClick={() => void selectOrder(order.id)}>
                      <span>
                        <strong className="block text-sm text-slate-800">{order.order_number} · {order.product}</strong>
                        <span className="text-xs text-slate-500">{order.customer_name} · {formatCurrency(order.total_amount)}</span>
                      </span>
                      <Badge>{order.status} / {order.current_stage}</Badge>
                    </button>
                    {view === 'simulator' && (
                      <Button secondary onClick={() => void run(() => simulationApi.processOrder(order.id), 'Order advanced one service stage.')}>Advance stage</Button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </Panel>
          {view === 'simulator' && (
            <Panel title="Selected order event history">
              {timeline.length === 0 ? <Empty>Select an order to inspect its service events.</Empty> : <EventList events={timeline} />}
            </Panel>
          )}
        </div>
      )}

      {view === 'failure-lab' && (
        <div className="grid gap-5 lg:grid-cols-2">
          <Panel title="1. Select the affected order">
            <div className="mb-3 flex gap-2">
              <select aria-label="Order" className="min-w-0 flex-1 rounded-lg border border-slate-200 px-3 py-2 text-sm" value={selectedOrderId} onChange={(event) => void selectOrder(event.target.value)}>
                <option value="">Choose an order</option>
                {orders.map((order) => <option key={order.id} value={order.id}>{order.order_number} · {order.status}</option>)}
              </select>
              <Button secondary onClick={() => void createDemoOrder()}>Create demo order</Button>
            </div>
            <p className="text-xs text-slate-500">Orders on hold or with an unresolved duplicate incident cannot be processed through the normal workflow.</p>
            {selectedOrder && (
              <div className="mt-4 space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-3">
                <div>
                  <p className="text-xs font-semibold uppercase text-slate-500">Selected order</p>
                  <p className="break-all font-mono text-xs text-slate-700">Order ID: {selectedOrder.id}</p>
                  <p className="text-sm font-medium text-slate-800">{selectedOrder.order_number} · {selectedOrder.product}</p>
                  <div className="mt-2 flex flex-wrap gap-2"><Badge>Status: {selectedOrder.status}</Badge><Badge>Stage: {selectedOrder.current_stage}</Badge></div>
                </div>
                <div className="grid gap-2 text-xs sm:grid-cols-2">
                  {(['payment', 'inventory', 'warehouse', 'logistics'] as const).map((stage) => (
                    <p key={stage} className="rounded bg-white p-2 text-slate-600">
                      <strong className="capitalize">{stage}:</strong> {getOrderStageEvidence(timeline, stage)}
                    </p>
                  ))}
                </div>
                <div>
                  <p className="text-xs font-semibold text-slate-600">Existing incidents</p>
                  {selectedOrderIncidents.length ? (
                    <ul className="mt-1 space-y-1">
                      {selectedOrderIncidents.map((incident) => (
                        <li key={incident.id} className="flex items-center justify-between gap-2 text-xs">
                          <span>{incident.incident_number} · {getFailureTypeLabel(incident.failure_type)} · {incident.status}</span>
                          <Button secondary onClick={() => navigate(`/diagnosis/${incident.id}`)}>Open</Button>
                        </li>
                      ))}
                    </ul>
                  ) : <p className="mt-1 text-xs text-slate-500">No incidents recorded for this order.</p>}
                </div>
                {injectionRestricted && <p role="alert" className="text-xs text-amber-800">Injection is disabled: this order is on hold or blocked by an unresolved duplicate incident.</p>}
              </div>
            )}
          </Panel>
          <Panel title="2. Choose a failure scenario">
            <select aria-label="Failure scenario" className="mb-3 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm" value={failureScenario} onChange={(event) => setFailureScenario(event.target.value)}>
              <option value="">Choose a scenario</option>
              {scenarios.map((scenario) => <option key={scenario.id} value={scenario.id}>{scenario.name}</option>)}
            </select>
            {selectedScenario && (
              <div className="mb-3 space-y-2 rounded-lg border border-purple-100 bg-purple-50 p-3 text-sm text-slate-700">
                <p>{selectedScenario.description}</p>
                <dl className="grid gap-2 text-xs sm:grid-cols-2">
                  <PreviewField label="Affected service" value={selectedScenario.service} />
                  <PreviewField
                    label="Failure / error"
                    value={`${selectedScenario.failure_type}${selectedScenario.error_code ? ` · ${/^\d+$/.test(selectedScenario.error_code) ? `HTTP ${selectedScenario.error_code}` : selectedScenario.error_code}` : selectedScenario.http_status ? ` · HTTP ${selectedScenario.http_status}` : ''}`}
                  />
                  <PreviewField label="Blocked stage" value={selectedScenario.blocked_stage === 'current' ? 'Current stage (detected by scan)' : selectedScenario.blocked_stage || 'Scenario-defined'} />
                  <PreviewField label="Recovery policy" value={selectedScenario.recovery_policy || selectedScenario.recommended_action || 'Manual review'} />
                  <PreviewField label="Expected behaviour" value={selectedScenario.expected_behavior || selectedScenario.description} />
                  <PreviewField label="Business impact" value={selectedScenario.business_impact || 'Order processing may be interrupted.'} />
                  <PreviewField label="Expected diagnosis" value={selectedScenario.expected_diagnosis || getFailureTypeLabel(selectedScenario.failure_type)} />
                  <PreviewField label="Business verification" value={selectedScenario.verification_condition || 'Review persisted order and incident evidence.'} />
                </dl>
                {selectedScenario.blocked_stage && selectedScenario.blocked_stage !== 'current' && selectedOrder && selectedOrder.current_stage !== selectedScenario.blocked_stage && (
                  <Button
                    secondary
                    disabled={injectionRestricted || ['failed', 'completed'].includes(selectedOrder.status)}
                    onClick={() => void advanceOrderToScenarioStage()}
                  >
                    Advance order to {selectedScenario.blocked_stage} using normal processing
                  </Button>
                )}
              </div>
            )}
            {scenarios.find((scenario) => scenario.id === failureScenario)?.failure_type === 'rate_limit' && (
              <label className="mb-3 block text-sm text-slate-600">
                Simulated Retry-After (seconds)
                <input aria-label="Retry after seconds" type="number" min="0" max="300" className="ml-3 w-24 rounded-lg border border-slate-200 px-2 py-1" value={retryAfterSeconds} onChange={(event) => setRetryAfterSeconds(Number(event.target.value))} />
              </label>
            )}
            <Button disabled={!selectedOrderId || !selectedScenario || injectionRestricted} onClick={() => void injectSelectedFailure()}>Inject failure and start recovery</Button>
          </Panel>
          <Panel title="Scenario coverage">
            <ul className="grid gap-2 text-sm text-slate-600 sm:grid-cols-2">
              {['Payment timeout (504) · reconcile before retry', 'Inventory unavailable (503) · bounded retry', 'Missing warehouse event · inspect history', 'Invalid address · customer correction only', 'Order delay / SLA breach · escalate', 'Duplicate order · prevent processing', 'Rate limit (429) · respect Retry-After'].map((item) => <li key={item} className="rounded-lg bg-slate-50 p-3">{item}</li>)}
            </ul>
            <div className="mt-4"><Button secondary onClick={() => void detectStalledOrders()}>Scan for overdue or stalled orders</Button></div>
          </Panel>
          {slaScanResults.length > 0 && (
            <Panel title="Overdue / stalled order scan results">
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="text-slate-500"><tr><th className="p-2">Order</th><th>Stage / status</th><th>Delay</th><th>Expected event</th><th>Likely blocker</th><th>Incident</th><th /></tr></thead>
                  <tbody className="divide-y divide-slate-100">
                    {slaScanResults.map((item) => (
                      <tr key={`${item.order_id}:${item.incident_id}`}>
                        <td className="p-2"><span className="block font-medium">{item.order_number}</span><span className="font-mono text-slate-500">{item.order_id}</span></td>
                        <td>{item.current_stage} · {item.order_status}</td>
                        <td>{(item.delay_seconds / 60).toFixed(1)} min</td>
                        <td>{item.expected_next_event || 'No next stage'}</td>
                        <td>{item.likely_blocking_service}</td>
                        <td>{item.incident_number} · {item.incident_status}</td>
                        <td><Button secondary onClick={() => navigate(`/diagnosis/${item.incident_id}`)}>Open incident</Button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="mt-2 text-xs text-slate-500">The scan records findings and does not change order status. Escalation or recovery must use the incident policy workflow.</p>
            </Panel>
          )}
        </div>
      )}

      {view === 'incidents' && (
        <Panel title={`Incidents (${incidents.length})`}>
          {incidents.length === 0 ? <Empty>No incidents recorded.</Empty> : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="text-xs uppercase text-slate-500"><tr><th className="py-2">Incident</th><th>Failure</th><th>Order</th><th>Severity / Risk</th><th>Status</th><th /></tr></thead>
                <tbody className="divide-y divide-slate-100">
                  {incidents.map((incident) => (
                    <tr key={incident.id}>
                      <td className="py-3 font-mono text-xs">{incident.incident_number}</td>
                      <td>{getFailureTypeLabel(incident.failure_type)}<span className="block text-xs text-slate-500">{incident.service}</span></td>
                      <td>{incident.order?.order_number || incident.order_id.slice(0, 8)}</td>
                      <td><Badge>{incident.severity} / {incident.risk_level}</Badge></td>
                      <td><Badge>{incident.status}</Badge><span className="mt-1 block text-xs text-slate-500">{incident.recovery_mode || 'not evaluated'} · next: {incident.next_action || 'diagnose'}</span></td>
                      <td className="space-x-2"><Button secondary onClick={() => navigate(`/diagnosis/${incident.id}`)}>Review</Button>{['investigation_required', 'investigating', 'recovery_failed', 'escalated'].includes(incident.status) && <Button secondary onClick={() => navigate('/investigations')}>Investigate</Button>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>
      )}

      {view === 'diagnosis' && (
        <div className="grid gap-5 lg:grid-cols-[minmax(240px,0.7fr)_minmax(0,1.3fr)]">
          <Panel title="Select incident">
            <IncidentSelect incidents={incidents} value={selectedIncidentId} onChange={(id) => navigate(`/diagnosis/${id}`)} />
            {selectedIncident && <IncidentSummary incident={selectedIncident} />}
            <div className="mt-4 flex flex-wrap gap-2">
              <Button disabled={!selectedIncidentId} onClick={() => void runDiagnosis()}>Re-run deterministic diagnosis</Button>
              <Button secondary disabled={!selectedIncidentId} onClick={() => navigate(`/resolution/${selectedIncidentId}`)}>View automatic recovery</Button>
            </div>
          </Panel>
          <div className="space-y-5">
            <Panel title="Diagnosis result">
              {diagnosis ? (
                <div className="space-y-3">
                  <p className="text-sm font-medium text-slate-800">{diagnosis.root_cause}</p>
                  <p className="text-sm text-slate-600">{diagnosis.explanation}</p>
                  <div className="flex flex-wrap gap-2"><Badge>{diagnosis.failure_category}</Badge><Badge>{diagnosis.severity} severity</Badge><Badge>{diagnosis.risk_level} diagnosis risk</Badge><Badge>{diagnosis.confidence === null ? 'Confidence unavailable' : `${Math.round(diagnosis.confidence * 100)}% confidence`}</Badge><Badge>{diagnosis.cause_status || 'probable cause'}</Badge></div>
                  <p className="text-sm"><strong>Affected dependency:</strong> {diagnosis.affected_dependency || selectedIncident?.service || 'Unknown'}</p>
                  <p className="text-sm"><strong>Recommended action:</strong> {diagnosis.recommended_action.replaceAll('_', ' ')}</p>
                  {diagnosis.action_safety && <p className="rounded-lg bg-slate-50 p-3 text-xs text-slate-600"><strong>{diagnosis.action_safety.risk_level} action risk:</strong> {diagnosis.action_safety.rationale}</p>}
                  <p className="text-xs text-slate-500">{diagnosis.is_llm_generated ? 'Optional LLM explanation' : 'Rule-based result; no external model is required.'}</p>
                  <div className="rounded-lg bg-slate-50 px-3">
                    <EvidenceRows items={diagnosisEvidence} />
                  </div>
                </div>
              ) : <Empty>Run diagnosis to inspect probable cause, evidence, and a safe recommendation.</Empty>}
            </Panel>
            <Panel title="Order event evidence">{timeline.length === 0 ? <Empty>No linked events found.</Empty> : <EventList events={timeline} />}</Panel>
          </div>
        </div>
      )}

      {view === 'resolution' && (
        <div className="grid gap-5 lg:grid-cols-[minmax(240px,0.7fr)_minmax(0,1.3fr)]">
          <Panel title="Incident">
            <IncidentSelect incidents={incidents} value={selectedIncidentId} onChange={(id) => {
              setLastAction(null);
              setBusinessOutcome('payment_unknown');
              navigate(`/resolution/${id}`);
            }} />
            {selectedIncident && <IncidentSummary incident={selectedIncident} />}
            <div className="mt-4">
              <Button disabled={!selectedIncidentId || resolutionClosed || investigationPending} onClick={() => void evaluateRecovery()}>
                {resolutionClosed ? 'Verified and resolved' : investigationPending ? 'Investigation required' : 'Evaluate recovery policy'}
              </Button>
            </div>
            {investigationPending && selectedIncident && (
              <div role="status" className="mt-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
                <strong>This incident needs investigation before recovery can be re-evaluated.</strong>
                <p className="mt-1">{selectedIncident.escalation_reason || selectedIncident.next_action || 'Record evidence and findings in the Investigation Queue.'}</p>
                <div className="mt-2 flex gap-2">
                  <Button onClick={() => void openInvestigation(selectedIncident.id)}>Open investigation task</Button>
                  <Button secondary onClick={() => navigate('/investigations')}>Investigation queue</Button>
                </div>
              </div>
            )}
            {resolutionClosed && selectedIncident && (
              <div role="status" className="mt-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
                <strong>This incident is marked resolved.</strong>
                {' '}Check the recorded verification evidence below; the status flag alone is not business proof.
              </div>
            )}
            {previousActions.length > 0 && (
              <div className="mt-3 space-y-2">
                <p className="text-xs font-semibold text-slate-600">Previously recorded recovery/escalation actions</p>
                {previousActions.map((action) => (
                  <div key={action.id} className="rounded-lg bg-slate-50 p-3 text-xs text-slate-600">
                    <strong className="text-slate-700">{action.action_type.replaceAll('_', ' ')} · {action.status}</strong>
                    {action.result && <p className="mt-1">{action.result}</p>}
                    <p className="mt-1">Attempts: {action.retry_count}/{action.max_retries}</p>
                  </div>
                ))}
              </div>
            )}
          </Panel>
          <div className="space-y-5">
            {businessOutcomeOptions.length > 0 && (
              <Panel title="Record explicit simulated business evidence">
                <p className="mb-3 text-xs text-slate-500">
                  This is an operator-entered synthetic observation, not a live provider response. Executor/API success is not accepted as business proof.
                </p>
                <div className="flex flex-wrap gap-2">
                  <select
                    aria-label="Business outcome observation"
                    className="min-w-0 flex-1 rounded-lg border border-slate-200 px-3 py-2 text-sm"
                    value={activeBusinessOutcome}
                    onChange={(event) => setBusinessOutcome(event.target.value as BusinessOutcome)}
                    disabled={resolutionClosed}
                  >
                    {businessOutcomeOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
                  </select>
                  <Button
                    disabled={resolutionClosed || (businessOutcomeNeedsAction && !recoveryActionSucceeded)}
                    onClick={() => void recordBusinessOutcome()}
                  >
                    Record observation
                  </Button>
                </div>
                {businessOutcomeNeedsAction && !recoveryActionSucceeded && (
                  <p className="mt-2 text-xs text-amber-700">Execute the policy-approved recovery first; then record the observed service outcome.</p>
                )}
              </Panel>
            )}
            <Panel title="Policy decision">
              {evaluation ? (
                <div className="space-y-3">
                  <div className="flex flex-wrap gap-2"><Badge>{evaluation.decision.replaceAll('_', ' ')}</Badge><Badge>{evaluation.diagnosis_risk_level || selectedIncident?.risk_level} diagnosis risk</Badge><Badge>{evaluation.risk_level} action risk</Badge><Badge>{evaluation.policy.name}</Badge></div>
                  <p className="text-sm text-slate-700">{evaluation.reason}</p>
                  {evaluation.action_safety && <p className="rounded-lg bg-slate-50 p-3 text-xs text-slate-600"><strong>Safety:</strong> {evaluation.action_safety.rationale}</p>}
                  <ul className="list-inside list-disc text-xs text-slate-500">{evaluation.conditions_checked.map((item) => <li key={item}>{item}</li>)}</ul>
                  {evaluation.approval && <p className="rounded-lg bg-amber-50 p-3 text-sm text-amber-800">Human approval is required before this action can run.</p>}
                  {evaluation.decision === 'investigation_required' && <p className="rounded-lg bg-amber-50 p-3 text-sm text-amber-800">No recovery action was authorized. Review this incident in the Investigation Queue.</p>}
                  {evaluation.execution && <p className="rounded-lg bg-teal-50 p-3 text-sm text-teal-800">Execution: {evaluation.execution.message}</p>}
                  {evaluation.verification && <p className="rounded-lg bg-slate-50 p-3 text-sm text-slate-700">Business verification: <strong>{evaluation.verification.status}</strong> · {evaluation.verification.message}</p>}
                  <div className="flex flex-wrap gap-2">
                    <Button disabled={!['auto_recover', 'conditional'].includes(evaluation.decision) || Boolean(evaluation.execution?.success) || recoveryActionSucceeded} onClick={() => void executeRecovery()}>
                      {evaluation.execution?.success || recoveryActionSucceeded ? 'Action executed' : 'Execute permitted action'}
                    </Button>
                    <Button secondary disabled={!lastAction && !evaluation.recovery_action} onClick={() => void verifyRecovery()}>Verify business outcome</Button>
                  </div>
                  {lastAction && <p className="text-sm text-slate-600">Attempt {lastAction.retry_count}/{lastAction.max_retries}: {lastAction.result || lastAction.status}</p>}
                  {evaluation.recovery_action && <p className="text-xs text-slate-500">Action status: {evaluation.recovery_action.status}</p>}
                </div>
              ) : <Empty>Evaluate an incident to see its policy decision and available safe actions.</Empty>}
            </Panel>
            {recoveryMetadata && (
              <Panel title="Recovery evidence · before vs after">
                <p className="mb-3 text-xs text-slate-500">
                  Expected condition: {String(recoveryMetadata.expected_business_condition || 'Not recorded')}
                </p>
                <div className="grid gap-3 md:grid-cols-2">
                  <div>
                    <h3 className="mb-1 text-xs font-semibold text-slate-700">Before recovery</h3>
                    <div className="rounded-lg bg-slate-50 px-3">
                      <EvidenceRows items={beforeRecoveryEvidence} />
                    </div>
                  </div>
                  <div>
                    <h3 className="mb-1 text-xs font-semibold text-slate-700">After recovery / verification</h3>
                    <div className="rounded-lg bg-slate-50 px-3">
                      <EvidenceRows items={afterRecoveryEvidence} />
                    </div>
                  </div>
                </div>
                {recoveryMetadata.verification && (
                  <p className="mt-2 text-sm font-semibold text-slate-700">
                    Verification: {String(verificationMetadata?.status || 'PENDING')}
                  </p>
                )}
                {verificationEvidence.length > 0 && (
                  <div className="mt-3 border-t border-slate-100 pt-2">
                    <h3 className="mb-1 text-xs font-semibold text-slate-700">Independent verification evidence</h3>
                    <EvidenceRows items={verificationEvidence} />
                  </div>
                )}
              </Panel>
            )}
            <Panel title="Business event history">{timeline.length === 0 ? <Empty>No linked events found.</Empty> : <EventList events={timeline} />}</Panel>
          </div>
        </div>
      )}

      {view === 'approvals' && (
        <Panel title={`Approval requests (${approvals.filter((item) => item.status === 'pending').length} pending)`}>
          {approvals.length === 0 ? <Empty>No approval requests.</Empty> : (
            <div className="space-y-3">
              {approvals.map((approval) => (
                <div key={approval.id} className="rounded-lg border border-slate-200 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <strong className="text-sm text-slate-800">{approval.incident?.incident_number || approval.incident_id.slice(0, 8)} · {approval.proposed_action}</strong>
                    <Badge>{approval.status} / {approval.risk_level}</Badge>
                  </div>
                  <p className="mt-2 text-sm text-slate-600">{approval.reason}</p>
                  {approval.incident && <p className="mt-1 text-xs text-slate-500">{approval.incident.service} · {getFailureTypeLabel(approval.incident.failure_type)} · {approval.order?.order_number}</p>}
                  {approval.incident?.root_cause && <p className="mt-2 text-sm text-slate-700">{approval.incident.root_cause}</p>}
                  <div className="mt-2 rounded bg-slate-50 px-2">
                    <EvidenceRows items={toEvidenceItems(approval.evidence, 'Approval evidence')} />
                  </div>
                  {approval.status === 'pending' && (
                    <div className="mt-3 flex flex-wrap gap-2">
                      <input aria-label="Assigned reviewer" className="w-48 rounded-lg border border-slate-200 px-3 py-2 text-sm" placeholder="Assign reviewer" value={approvalReviewers[approval.id] ?? approval.reviewer ?? 'ops_lead'} onChange={(event) => setApprovalReviewers((reviewers) => ({ ...reviewers, [approval.id]: event.target.value }))} />
                      <Button secondary onClick={() => void run(() => approvalsApi.assign(approval.id, approvalReviewers[approval.id] ?? approval.reviewer ?? 'ops_lead'), 'Approval assigned.')}>Assign</Button>
                      <input aria-label="Review notes" className="min-w-64 flex-1 rounded-lg border border-slate-200 px-3 py-2 text-sm" placeholder="Decision notes" value={reviewNotes} onChange={(event) => setReviewNotes(event.target.value)} />
                      <Button onClick={() => void run(() => approvalsApi.approve(approval.id, reviewNotes, approvalReviewers[approval.id] ?? approval.reviewer ?? 'ops_lead'), 'Approval recorded.')}>Approve</Button>
                      <Button secondary onClick={() => void run(() => approvalsApi.reject(approval.id, reviewNotes, approvalReviewers[approval.id] ?? approval.reviewer ?? 'ops_lead'), 'Rejection recorded.')}>Reject</Button>
                      <Button secondary onClick={() => void run(() => approvalsApi.escalate(approval.id), 'Investigation task created.')}>Request investigation</Button>
                    </div>
                  )}
                  {approval.reviewer && <p className="mt-2 text-xs text-slate-500">{approval.status === 'pending' ? 'Assigned to' : 'Reviewed by'} {approval.reviewer}{approval.reviewer_notes ? ` · ${approval.reviewer_notes}` : ''}{approval.reviewed_at ? ` · ${formatDate(approval.reviewed_at)}` : ''}</p>}
                  {approval.recovery_action?.metadata?.verification && <p className="mt-2 text-xs text-slate-600">Verification: {String((approval.recovery_action.metadata.verification as Record<string, unknown>).status || 'PENDING')}</p>}
                </div>
              ))}
            </div>
          )}
        </Panel>
      )}

      {view === 'investigations' && (
        <Panel title={`Investigation tasks (${investigations.filter((task) => task.status !== 'completed').length} open)`}>
          {investigations.length === 0 ? <Empty>No investigations are waiting. Uncertain or unsafe recoveries will appear here.</Empty> : (
            <div className="space-y-4">
              {investigations.map((task) => {
                const form = investigationForms[task.id] || {
                  owner: task.assigned_to || 'operations',
                  findings: task.findings || '',
                  reopen: true,
                };
                const updateForm = (patch: Partial<typeof form>) => setInvestigationForms((forms) => ({
                  ...forms,
                  [task.id]: { ...form, ...patch },
                }));
                return (
                  <article key={task.id} className="rounded-lg border border-slate-200 p-4">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <strong className="text-sm text-slate-800">{task.incident?.incident_number || task.incident_id} · Order {task.order?.order_number || task.order_id}</strong>
                        <p className="mt-1 text-xs text-slate-500">{task.incident?.service} · {task.incident ? getFailureTypeLabel(task.incident.failure_type) : ''} · Created {formatDate(task.created_at)}</p>
                      </div>
                      <Badge>{task.status} · {task.assigned_to}</Badge>
                    </div>
                    <p className="mt-3 text-sm text-slate-700">{task.reason}</p>
                    <p className="mt-1 text-sm text-amber-800"><strong>Missing information:</strong> {task.missing_information || 'Review the persisted evidence.'}</p>
                    <p className="mt-1 text-sm text-slate-600"><strong>Recommended investigation:</strong> {task.recommended_investigation}</p>
                    <details className="mt-3">
                      <summary className="cursor-pointer text-xs font-medium text-purple-700">Evidence and incident context</summary>
                      <div className="mt-2 rounded bg-slate-50 px-3">
                        <EvidenceRows items={toEvidenceItems(task.evidence, 'Investigation evidence')} />
                      </div>
                    </details>
                    {task.status !== 'completed' ? (
                      <div className="mt-3 space-y-2">
                        <div className="flex flex-wrap gap-2">
                          <input aria-label={`Investigator for ${task.id}`} className="w-56 rounded-lg border border-slate-200 px-3 py-2 text-sm" value={form.owner} onChange={(event) => updateForm({ owner: event.target.value })} />
                          <Button secondary onClick={() => void run(() => investigationsApi.assign(task.id, form.owner), 'Investigation assignment updated.')}>Assign</Button>
                          <Button secondary onClick={() => void run(() => investigationsApi.start(task.id, form.owner), 'Investigation started.')}>Start investigation</Button>
                          <Button secondary onClick={() => navigate(`/resolution/${task.incident_id}`)}>Open resolution</Button>
                        </div>
                        <textarea aria-label={`Findings for ${task.id}`} className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm" rows={3} placeholder="Record investigation findings before re-evaluation" value={form.findings} onChange={(event) => updateForm({ findings: event.target.value })} />
                        <label className="flex items-center gap-2 text-xs text-slate-600"><input type="checkbox" checked={form.reopen} onChange={(event) => updateForm({ reopen: event.target.checked })} />Reopen incident for policy re-evaluation after completion</label>
                        <Button disabled={!form.findings.trim()} onClick={() => void run(() => investigationsApi.complete(task.id, form.findings, form.reopen), 'Investigation findings recorded.')}>Complete investigation</Button>
                      </div>
                    ) : (
                      <div className="mt-3 rounded-lg bg-teal-50 p-3 text-sm text-teal-800">
                        <strong>Findings:</strong> {task.findings}
                        {task.incident?.status === 'open' && <div className="mt-2"><Button onClick={() => void evaluateInvestigation(task.incident_id)}>Re-evaluate recovery policy</Button></div>}
                      </div>
                    )}
                    <div className="mt-3"><Button secondary onClick={() => navigate(`/diagnosis/${task.incident_id}`)}>Open diagnosis</Button></div>
                  </article>
                );
              })}
            </div>
          )}
        </Panel>
      )}

      {view === 'audit' && (
        <Panel title={`Audit events (${auditRecords.length})`}>
          {auditRecords.length === 0 ? <Empty>No audit events recorded.</Empty> : (
            <ol className="divide-y divide-slate-100">
              {auditRecords.map((record) => (
                <li key={record.id} className="py-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <strong className="text-sm text-slate-800">{record.action.replaceAll('_', ' ')}</strong>
                    <span className="text-xs text-slate-500">{formatDate(record.created_at)} · {record.actor}</span>
                  </div>
                  <p className="mt-1 text-sm text-slate-600">{record.description}</p>
                  <p className="mt-1 text-xs text-slate-400">{record.incident_id ? `Incident ${record.incident_id}` : ''}{record.order_id ? ` · Order ${record.order_id}` : ''}</p>
                </li>
              ))}
            </ol>
          )}
        </Panel>
      )}

      {view === 'policies' && (
        <Panel title="Configured recovery policies">
          <div className="mb-4 flex justify-end"><Button secondary onClick={() => void run(policiesApi.reset, 'Factory policy defaults restored.')}>Reset defaults</Button></div>
          <div className="space-y-3">
            {policies.map((policy) => (
              <div key={policy.id} className="grid gap-3 rounded-lg border border-slate-200 p-4 lg:grid-cols-[1fr_auto_auto] lg:items-center">
                <div>
                  <strong className="text-sm text-slate-800">{policy.name}</strong>
                  <p className="mt-1 text-sm text-slate-600">{policy.description}</p>
                  <p className="mt-1 text-xs text-slate-500">{policy.failure_type} · {policy.risk_level} risk · max {policy.max_retries} attempts · approval {policy.require_approval ? 'required' : 'not required'}</p>
                </div>
                <label className="flex items-center gap-2 text-sm text-slate-600"><input type="checkbox" checked={policy.enabled} onChange={(event) => void run(() => policiesApi.update(policy.id, { enabled: event.target.checked }), 'Policy updated.')} />Enabled</label>
                <label className="flex items-center gap-2 text-sm text-slate-600"><input type="checkbox" checked={policy.auto_recover} onChange={(event) => void run(() => policiesApi.update(policy.id, { auto_recover: event.target.checked }), 'Policy updated.')} />Auto recover</label>
              </div>
            ))}
            {policies.length === 0 && <Empty>No policies configured.</Empty>}
          </div>
        </Panel>
      )}
    </div>
  );
}

function IncidentSelect({
  incidents,
  value,
  onChange,
}: {
  incidents: Incident[];
  value: string;
  onChange: (id: string) => void;
}) {
  return (
    <select aria-label="Incident" className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm" value={value} onChange={(event) => onChange(event.target.value)}>
      <option value="">Choose an incident</option>
      {incidents.map((incident) => <option key={incident.id} value={incident.id}>{incident.incident_number} · {incident.status} · {getFailureTypeLabel(incident.failure_type)}</option>)}
    </select>
  );
}

function IncidentSummary({ incident }: { incident: Incident }) {
  return (
    <div className="mt-4 space-y-2 rounded-lg bg-slate-50 p-3 text-sm">
      <p className="font-medium text-slate-800">{incident.root_cause || incident.error_message}</p>
      <div className="flex flex-wrap gap-2"><Badge>{incident.severity}</Badge><Badge>{incident.risk_level} risk</Badge><Badge>{incident.status}</Badge></div>
      <p className="text-xs text-slate-500">{incident.service} · HTTP {incident.http_status_code || '—'} · Order {incident.order?.order_number || incident.order_id}</p>
    </div>
  );
}

function getOrderStageEvidence(events: OrderEvent[], stage: string): string {
  const stageEvents = events
    .filter((event) => event.stage === stage || event.service.toLowerCase() === stage)
    .sort((left, right) => right.created_at.localeCompare(left.created_at));
  const latest = stageEvents[0];
  if (!latest) return 'No persisted event recorded';
  if (latest.status === 'failure') {
    return `Failure recorded${latest.http_status ? ` (HTTP ${latest.http_status})` : ''}: ${latest.event_type.replaceAll('_', ' ')}`;
  }
  if (latest.event_type.startsWith('stage_')) {
    return `Stage event recorded: ${latest.event_type.replaceAll('_', ' ')}`;
  }
  return `${latest.status}: ${latest.event_type.replaceAll('_', ' ')}`;
}

function PreviewField({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded bg-white/80 p-2">
      <dt className="font-semibold text-slate-500">{label}</dt>
      <dd className="mt-0.5 text-slate-700">{value}</dd>
    </div>
  );
}

function EventList({ events }: { events: OrderEvent[] }) {
  return (
    <ol className="space-y-2">
      {events.map((event) => (
        <li key={event.id} className="flex gap-3 rounded-lg bg-slate-50 p-3">
          <span className={`mt-1 h-2 w-2 flex-shrink-0 rounded-full ${event.status === 'success' ? 'bg-teal-500' : event.status === 'failure' ? 'bg-red-500' : 'bg-amber-400'}`} />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap justify-between gap-2">
              <strong className="text-xs text-slate-700">{event.service} · {event.event_type.replaceAll('_', ' ')}</strong>
              <span className="text-xs text-slate-400">{formatDate(event.created_at)}</span>
            </div>
            <p className="mt-1 text-xs text-slate-600">{event.description}</p>
            {event.http_status && <span className="mt-1 inline-block text-xs text-slate-400">HTTP {event.http_status}</span>}
          </div>
        </li>
      ))}
    </ol>
  );
}
