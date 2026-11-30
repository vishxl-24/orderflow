import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import axios from 'axios';
import {
  approvalsApi,
  auditApi,
  incidentsApi,
  ordersApi,
  policiesApi,
  recoveryApi,
  simulationApi,
} from '../services/api';
import type {
  Approval,
  AuditRecord,
  CreateOrderRequest,
  DiagnosisResult,
  Incident,
  Order,
  OrderEvent,
  RecoveryAction,
  RecoveryEvaluation,
  RecoveryPolicy,
  Scenario,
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

export default function OperationsPage({ view }: { view: View }) {
  const navigate = useNavigate();
  const { incidentId } = useParams();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [orders, setOrders] = useState<Order[]>([]);
  const [incidents, setIncidents] = useState<Incident[]>([]);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [auditRecords, setAuditRecords] = useState<AuditRecord[]>([]);
  const [policies, setPolicies] = useState<RecoveryPolicy[]>([]);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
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
  const [reviewNotes, setReviewNotes] = useState('');

  const selectedIncident = useMemo(
    () => incidents.find((incident) => incident.id === selectedIncidentId),
    [incidents, selectedIncidentId],
  );

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      if (['simulator', 'failure-lab', 'orders'].includes(view)) {
        const [orderRows, scenarioRows] = await Promise.all([
          ordersApi.list(),
          view === 'failure-lab' ? simulationApi.getScenarios() : Promise.resolve([]),
        ]);
        setOrders(orderRows);
        if (view === 'failure-lab') setScenarios(scenarioRows);
        setSelectedOrderId((current) => current || orderRows[0]?.id || '');
      } else if (['incidents', 'diagnosis', 'resolution'].includes(view)) {
        const rows = await incidentsApi.list();
        setIncidents(rows);
        const activeId = incidentId || selectedIncidentId || rows[0]?.id || '';
        setSelectedIncidentId(activeId);
        if (activeId && view !== 'incidents') {
          const [current, events] = await Promise.all([
            incidentsApi.get(activeId),
            incidentsApi.getTimeline(activeId),
          ]);
          setIncidents((currentRows) => [
            current,
            ...currentRows.filter((item) => item.id !== current.id),
          ]);
          setTimeline(events);
        }
      } else if (view === 'approvals') {
        setApprovals(await approvalsApi.list());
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
  }, [incidentId, selectedIncidentId, view]);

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
      setNotice(`Incident ${result.incident.incident_number} is ready for diagnosis.`);
      navigate(`/diagnosis/${result.incident.id}`);
    } catch (injectError) {
      setError(messageFromError(injectError));
    }
  };

  const detectStalledOrders = async () => {
    setError('');
    try {
      const result = await simulationApi.detectSla();
      setNotice(`${result.detected} overdue or stalled order(s) detected.`);
      await load();
      if (result.incidents[0]) navigate(`/diagnosis/${result.incidents[0].id}`);
    } catch (detectionError) {
      setError(messageFromError(detectionError));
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

  const title = viewTitles[view];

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
              <select aria-label="Order" className="min-w-0 flex-1 rounded-lg border border-slate-200 px-3 py-2 text-sm" value={selectedOrderId} onChange={(event) => setSelectedOrderId(event.target.value)}>
                <option value="">Choose an order</option>
                {orders.map((order) => <option key={order.id} value={order.id}>{order.order_number} · {order.status}</option>)}
              </select>
              <Button secondary onClick={() => void createDemoOrder()}>Create demo order</Button>
            </div>
            <p className="text-xs text-slate-500">Orders on hold or with an unresolved duplicate incident cannot be processed through the normal workflow.</p>
          </Panel>
          <Panel title="2. Choose a failure scenario">
            <select aria-label="Failure scenario" className="mb-3 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm" value={failureScenario} onChange={(event) => setFailureScenario(event.target.value)}>
              <option value="">Choose a scenario</option>
              {scenarios.map((scenario) => <option key={scenario.id} value={scenario.id}>{scenario.name}</option>)}
            </select>
            {scenarios.find((scenario) => scenario.id === failureScenario) && (
              <p className="mb-3 text-sm text-slate-600">{scenarios.find((scenario) => scenario.id === failureScenario)?.description}</p>
            )}
            {scenarios.find((scenario) => scenario.id === failureScenario)?.failure_type === 'rate_limit' && (
              <label className="mb-3 block text-sm text-slate-600">
                Simulated Retry-After (seconds)
                <input aria-label="Retry after seconds" type="number" min="0" max="300" className="ml-3 w-24 rounded-lg border border-slate-200 px-2 py-1" value={retryAfterSeconds} onChange={(event) => setRetryAfterSeconds(Number(event.target.value))} />
              </label>
            )}
            <Button onClick={() => void injectSelectedFailure()}>Inject failure and diagnose</Button>
          </Panel>
          <Panel title="Scenario coverage">
            <ul className="grid gap-2 text-sm text-slate-600 sm:grid-cols-2">
              {['Payment timeout (504) · reconcile before retry', 'Inventory unavailable (503) · bounded retry', 'Missing warehouse event · inspect history', 'Invalid address · customer correction only', 'Order delay / SLA breach · escalate', 'Duplicate order · prevent processing', 'Rate limit (429) · respect Retry-After'].map((item) => <li key={item} className="rounded-lg bg-slate-50 p-3">{item}</li>)}
            </ul>
            <div className="mt-4"><Button secondary onClick={() => void detectStalledOrders()}>Scan for overdue or stalled orders</Button></div>
          </Panel>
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
                      <td><Badge>{incident.status}</Badge></td>
                      <td><Button secondary onClick={() => navigate(`/diagnosis/${incident.id}`)}>Review</Button></td>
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
            <div className="mt-4"><Button disabled={!selectedIncidentId} onClick={() => void runDiagnosis()}>Run deterministic diagnosis</Button></div>
          </Panel>
          <div className="space-y-5">
            <Panel title="Diagnosis result">
              {diagnosis ? (
                <div className="space-y-3">
                  <p className="text-sm font-medium text-slate-800">{diagnosis.root_cause}</p>
                  <p className="text-sm text-slate-600">{diagnosis.explanation}</p>
                  <div className="flex flex-wrap gap-2"><Badge>{diagnosis.failure_category}</Badge><Badge>{diagnosis.severity} severity</Badge><Badge>{diagnosis.risk_level} risk</Badge><Badge>{Math.round(diagnosis.confidence * 100)}% confidence</Badge></div>
                  <p className="text-sm"><strong>Recommended action:</strong> {diagnosis.recommended_action.replaceAll('_', ' ')}</p>
                  <p className="text-xs text-slate-500">{diagnosis.is_llm_generated ? 'Optional LLM explanation' : 'Rule-based result; no external model is required.'}</p>
                  <pre className="overflow-auto rounded-lg bg-slate-50 p-3 text-xs text-slate-700">{JSON.stringify(diagnosis.evidence, null, 2)}</pre>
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
            <IncidentSelect incidents={incidents} value={selectedIncidentId} onChange={(id) => navigate(`/resolution/${id}`)} />
            {selectedIncident && <IncidentSummary incident={selectedIncident} />}
            <div className="mt-4"><Button disabled={!selectedIncidentId} onClick={() => void evaluateRecovery()}>Evaluate recovery policy</Button></div>
          </Panel>
          <div className="space-y-5">
            <Panel title="Policy decision">
              {evaluation ? (
                <div className="space-y-3">
                  <div className="flex flex-wrap gap-2"><Badge>{evaluation.decision.replaceAll('_', ' ')}</Badge><Badge>{evaluation.risk_level} risk</Badge><Badge>{evaluation.policy.name}</Badge></div>
                  <p className="text-sm text-slate-700">{evaluation.reason}</p>
                  <ul className="list-inside list-disc text-xs text-slate-500">{evaluation.conditions_checked.map((item) => <li key={item}>{item}</li>)}</ul>
                  {evaluation.approval && <p className="rounded-lg bg-amber-50 p-3 text-sm text-amber-800">Human approval is required before this action can run.</p>}
                  <div className="flex flex-wrap gap-2">
                    <Button disabled={!['auto_recover', 'conditional'].includes(evaluation.decision)} onClick={() => void executeRecovery()}>Execute permitted action</Button>
                    <Button secondary disabled={!lastAction && !evaluation.recovery_action} onClick={() => void verifyRecovery()}>Verify business outcome</Button>
                  </div>
                  {lastAction && <p className="text-sm text-slate-600">Attempt {lastAction.retry_count}/{lastAction.max_retries}: {lastAction.result || lastAction.status}</p>}
                  {evaluation.recovery_action && <p className="text-xs text-slate-500">Action status: {evaluation.recovery_action.status}</p>}
                </div>
              ) : <Empty>Evaluate an incident to see its policy decision and available safe actions.</Empty>}
            </Panel>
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
                  {approval.status === 'pending' && (
                    <div className="mt-3 flex flex-wrap gap-2">
                      <input aria-label="Review notes" className="min-w-64 flex-1 rounded-lg border border-slate-200 px-3 py-2 text-sm" placeholder="Decision notes" value={reviewNotes} onChange={(event) => setReviewNotes(event.target.value)} />
                      <Button onClick={() => void run(() => approvalsApi.approve(approval.id, reviewNotes), 'Approval recorded.')}>Approve</Button>
                      <Button secondary onClick={() => void run(() => approvalsApi.reject(approval.id, reviewNotes), 'Rejection recorded.')}>Reject</Button>
                    </div>
                  )}
                  {approval.reviewer && <p className="mt-2 text-xs text-slate-500">Reviewed by {approval.reviewer}{approval.reviewer_notes ? ` · ${approval.reviewer_notes}` : ''}</p>}
                </div>
              ))}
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
