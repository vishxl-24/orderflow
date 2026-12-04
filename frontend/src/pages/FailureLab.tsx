import axios from 'axios';
import { useEffect, useMemo, useState } from 'react';
import EvidenceRows from '../components/EvidenceRows';
import { simulationApi } from '../services/api';
import type { BroadbandScenarioId, BroadbandScenarioRun, BroadbandTimelineEvent } from '../types';
import { formatDate } from '../utils';

const stages = [
  { key: 'created', label: 'ORDER CREATED' },
  { key: 'payment', label: 'PAYMENT' },
  { key: 'inventory', label: 'INVENTORY' },
  { key: 'warehouse', label: 'WAREHOUSE' },
  { key: 'logistics', label: 'DISPATCH' },
  { key: 'provisioning', label: 'PROVISIONING' },
  { key: 'completed', label: 'SERVICE ACTIVE' },
];

const scenarios: Array<{
  id: BroadbandScenarioId;
  title: string;
  department: string;
  failureType: string;
  errorCode: string;
  description: string;
  stage: string;
  impact: string;
  diagnosis: string;
  recovery: string;
  verification: string;
}> = [
  {
    id: 'payment-timeout',
    title: 'Broadband Payment Gateway Timeout',
    department: 'Payments',
    failureType: 'Payment gateway timeout',
    errorCode: 'HTTP 504',
    description: 'The gateway times out after the broadband payment request is submitted.',
    stage: 'Payment',
    impact: 'Payment may have been captured even though the response was lost.',
    diagnosis: 'Reconcile the transaction reference against the simulated payment ledger.',
    recovery: 'Check the ledger first. Never issue a second charge based only on HTTP 504.',
    verification: 'Ledger confirms payment and the order advances without a new charge.',
  },
  {
    id: 'router-out-of-stock',
    title: 'Router Out of Stock at Assigned Warehouse',
    department: 'Supply Chain',
    failureType: 'Inventory reservation rejected',
    errorCode: 'HTTP 409',
    description: 'The assigned warehouse rejects the router reservation because stock is unavailable.',
    stage: 'Inventory',
    impact: 'Router fulfilment is blocked and broadband activation may be delayed.',
    diagnosis: 'Assigned warehouse inventory is unavailable; check the alternate warehouse response.',
    recovery: 'Reroute only when the alternate warehouse confirms stock and accepts reservation.',
    verification: 'Persisted reservation evidence covers the order quantity.',
  },
  {
    id: 'duplicate-order',
    title: 'Duplicate Broadband Order Submission',
    department: 'Order Management',
    failureType: 'Duplicate transaction identifier',
    errorCode: 'HTTP 409',
    description: 'A repeated transaction identifier is submitted for the same broadband order.',
    stage: 'Order Created',
    impact: 'Duplicate fulfilment or charging could occur without idempotency protection.',
    diagnosis: 'Compare the transaction identifier with persisted orders before processing.',
    recovery: 'Block duplicate creation and retain the original order unchanged.',
    verification: 'Duplicate submission is blocked and the original order remains unchanged.',
  },
  {
    id: 'provisioning-failure',
    title: 'Broadband Activation / Provisioning Failure',
    department: 'Network Operations',
    failureType: 'Provisioning service unavailable',
    errorCode: 'HTTP 503',
    description: 'The provisioning service fails to activate the broadband line.',
    stage: 'Provisioning',
    impact: 'The customer has not received an active broadband service.',
    diagnosis: 'Inspect the provisioning response and activation state.',
    recovery: 'Perform one bounded activation retry; do not claim service is active without evidence.',
    verification: 'The provisioning observation explicitly reports the service as active.',
  },
  {
    id: 'missing-dispatch-event',
    title: 'Missing Router Dispatch Event',
    department: 'Warehouse & Logistics',
    failureType: 'Dispatch acknowledgement missing',
    errorCode: 'HTTP 404',
    description: 'The expected dispatch acknowledgement is absent from warehouse event history.',
    stage: 'Dispatch',
    impact: 'The order may be waiting even if the router has already left the warehouse.',
    diagnosis: 'Check persisted event history before considering a safe republish.',
    recovery: 'Republish idempotently only when history has no acknowledgement.',
    verification: 'A persisted dispatch observation confirms the event was processed.',
  },
  {
    id: 'address-serviceability',
    title: 'Broadband Address and Serviceability Failure',
    department: 'Serviceability',
    failureType: 'Address serviceability rejection',
    errorCode: 'HTTP 422',
    description: 'The submitted address cannot be validated for broadband service.',
    stage: 'Address Validation',
    impact: 'The order cannot proceed until the customer provides a valid service address.',
    diagnosis: 'Serviceability rejected the submitted address; customer input is required.',
    recovery: 'Record a correction request and keep the original address unchanged.',
    verification: 'Correction is pending customer input; the address is not modified automatically.',
  },
];

const resultStyles: Record<string, string> = {
  VERIFIED: 'border-emerald-200 bg-emerald-50 text-emerald-800',
  FAILED: 'border-rose-200 bg-rose-50 text-rose-800',
  UNKNOWN: 'border-amber-200 bg-amber-50 text-amber-800',
  PENDING: 'border-sky-200 bg-sky-50 text-sky-800',
  ESCALATED: 'border-orange-200 bg-orange-50 text-orange-800',
};

function pretty(value: unknown): string {
  if (value === undefined || value === null || value === '') return '—';
  if (typeof value === 'boolean' || typeof value === 'number') return String(value);
  return typeof value === 'string' ? value.replaceAll('_', ' ') : 'Not recorded';
}

function stateSummary(state: BroadbandScenarioRun['before_order_state'] | undefined): string {
  if (!state) return 'Not recorded';
  return [
    `Status: ${pretty(state.status)}`,
    `Stage: ${pretty(state.current_stage)}`,
    `Business state: ${pretty(state.business_state)}`,
    state.observed_at ? `Observed: ${formatDate(state.observed_at)}` : '',
  ].join(' · ');
}

function pipelineState(
  stage: string,
  orderStage: string,
  events: BroadbandTimelineEvent[],
): 'complete' | 'failed' | 'current' | 'waiting' {
  const stageIndex = stages.findIndex((item) => item.key === stage);
  const currentIndex = stages.findIndex((item) => item.key === orderStage);
  const stageEvents = events.filter((event) => event.stage === stage);
  if (stageIndex >= 0 && currentIndex >= 0 && stageIndex < currentIndex) return 'complete';
  if (stageEvents.some((event) => event.status === 'failure')) return 'failed';
  if (stageIndex === currentIndex) return 'current';
  if (stageEvents.some((event) => event.status === 'success')) return 'complete';
  return 'waiting';
}

export default function FailureLab() {
  const [selectedScenario, setSelectedScenario] = useState<BroadbandScenarioId>('payment-timeout');
  const [paymentLedgerResult, setPaymentLedgerResult] = useState<'captured' | 'not_found' | 'unknown'>('captured');
  const [run, setRun] = useState<BroadbandScenarioRun | null>(null);
  const [loadingScenario, setLoadingScenario] = useState<BroadbandScenarioId | null>(null);
  const [error, setError] = useState('');
  const [playbackIndex, setPlaybackIndex] = useState(0);
  const [autoRun, setAutoRun] = useState(false);

  const selected = useMemo(
    () => scenarios.find((scenario) => scenario.id === (run?.scenario_id || selectedScenario)) || scenarios[0],
    [run?.scenario_id, selectedScenario],
  );
  const visibleEvents = run?.timeline.slice(0, playbackIndex) || [];
  const beforeState = run?.before_order_state;
  const afterState = run?.after_order_state;

  useEffect(() => {
    if (!autoRun || !run) return undefined;
    if (playbackIndex >= run.timeline.length) {
      const timer = window.setTimeout(() => setAutoRun(false), 0);
      return () => window.clearTimeout(timer);
    }
    const timer = window.setTimeout(() => setPlaybackIndex((index) => index + 1), 420);
    return () => window.clearTimeout(timer);
  }, [autoRun, playbackIndex, run]);

  async function triggerScenario(scenarioId: BroadbandScenarioId) {
    setSelectedScenario(scenarioId);
    setLoadingScenario(scenarioId);
    setError('');
    setAutoRun(false);
    setRun(null);
    setPlaybackIndex(0);
    try {
      const result = await simulationApi.runBroadbandScenario({
        scenario_id: scenarioId,
        payment_ledger_result: paymentLedgerResult,
      });
      setRun(result);
      setPlaybackIndex(Math.min(result.timeline.length, 1));
      setAutoRun(true);
    } catch (requestError) {
      if (axios.isAxiosError(requestError)) {
        const detail = requestError.response?.data?.detail;
        setError(
          typeof detail === 'string'
            ? detail
            : detail?.message || requestError.message || 'The broadband simulation failed.',
        );
      } else {
        setError(requestError instanceof Error ? requestError.message : 'The broadband simulation failed.');
      }
    } finally {
      setLoadingScenario(null);
    }
  }

  async function autoRunDemo() {
    if (run) {
      setPlaybackIndex(0);
      setAutoRun(true);
      return;
    }
    await triggerScenario(selectedScenario);
  }

  function runNextStep() {
    if (!run) return;
    setAutoRun(false);
    setPlaybackIndex((index) => Math.min(index + 1, run.timeline.length));
  }

  function resetDemo() {
    setAutoRun(false);
    setPlaybackIndex(0);
    setRun(null);
    setError('');
  }

  return (
    <div className="space-y-6">
      <header className="flex flex-col gap-3 border-b border-slate-200 pb-5 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-purple-700">OrderFlow Sentinel · Synthetic demo</p>
          <h1 className="mt-2 text-2xl font-bold text-slate-900">Broadband Failure Lab</h1>
          <p className="mt-1 max-w-3xl text-sm text-slate-600">
            Trigger a persisted broadband failure, then follow diagnosis, policy-controlled recovery, and business verification.
          </p>
        </div>
        <div className="rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-900">
          Simulator data only · no carrier, payment, or warehouse is connected
        </div>
      </header>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {scenarios.map((scenario, index) => (
          <article
            key={scenario.id}
            className={`flex flex-col rounded-xl border bg-white p-5 shadow-sm transition ${
              selectedScenario === scenario.id ? 'border-purple-300 ring-1 ring-purple-100' : 'border-slate-200'
            }`}
          >
            <div className="flex items-start justify-between gap-3">
              <span className="rounded-md bg-purple-50 px-2 py-1 text-xs font-bold tracking-wide text-purple-800">
                FAILURE {String(index + 1).padStart(2, '0')}
              </span>
              <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-600">
                {scenario.department}
              </span>
            </div>
            <h2 className="mt-4 text-base font-semibold leading-6 text-slate-900">{scenario.title}</h2>
            <p className="mt-2 min-h-12 text-sm leading-5 text-slate-600">{scenario.description}</p>
            <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-3 text-xs">
              <span className="font-medium text-slate-500">FAILURE STAGE</span>
              <span className="font-semibold text-slate-800">{scenario.stage}</span>
            </div>
            <button
              type="button"
              onClick={() => {
                setSelectedScenario(scenario.id);
                setRun(null);
                setAutoRun(false);
                setPlaybackIndex(0);
              }}
              className="mt-4 self-start text-xs font-semibold text-purple-700 hover:text-purple-900"
            >
              PREVIEW SCENARIO
            </button>
            <button
              type="button"
              onClick={() => void triggerScenario(scenario.id)}
              disabled={loadingScenario !== null}
              className="mt-5 w-full rounded-lg bg-purple-700 px-4 py-3 text-xs font-bold tracking-wide text-white transition hover:bg-purple-800 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {loadingScenario === scenario.id ? 'RUNNING SIMULATION…' : 'TRIGGER FAILURE'}
            </button>
          </article>
        ))}
      </div>

      <section className="rounded-xl border border-purple-100 bg-purple-50/50 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wide text-purple-700">Selected scenario preview</p>
            <h2 className="mt-1 text-base font-semibold text-slate-900">{selected.title}</h2>
          </div>
          <span className="rounded-full bg-white px-3 py-1 text-xs font-medium text-slate-600">{selected.department} · {selected.stage}</span>
        </div>
        <div className="mt-4 grid gap-3 text-xs sm:grid-cols-2 xl:grid-cols-3">
          <p><span className="font-semibold text-slate-700">Failure / response:</span> {selected.failureType} · {selected.errorCode}</p>
          <p><span className="font-semibold text-slate-700">Expected failure behavior:</span> {selected.description}</p>
          <p><span className="font-semibold text-slate-700">Potential business impact:</span> {selected.impact}</p>
          <p><span className="font-semibold text-slate-700">Expected diagnosis:</span> {selected.diagnosis}</p>
          <p><span className="font-semibold text-slate-700">Proposed recovery policy:</span> {selected.recovery}</p>
          <p><span className="font-semibold text-slate-700">Expected verification:</span> {selected.verification}</p>
        </div>
      </section>

      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <h2 className="text-lg font-semibold text-slate-900">Live execution</h2>
            <p className="mt-1 text-sm text-slate-500">
              Backend records are persisted first; controls play through returned event history. Reset clears playback only; persisted records remain for audit.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-2 text-xs text-slate-600">
              Simulated ledger
              <select
                value={paymentLedgerResult}
                onChange={(event) => setPaymentLedgerResult(event.target.value as typeof paymentLedgerResult)}
                className="rounded-lg border border-slate-200 bg-white px-2 py-2 text-xs text-slate-700"
              >
                <option value="captured">CAPTURED</option>
                <option value="not_found">NOT FOUND</option>
                <option value="unknown">UNKNOWN</option>
              </select>
            </label>
            <button type="button" onClick={() => void autoRunDemo()} disabled={loadingScenario !== null} className="rounded-lg bg-purple-700 px-3 py-2 text-xs font-bold text-white hover:bg-purple-800 disabled:opacity-50">
              AUTO RUN
            </button>
            <button type="button" onClick={runNextStep} disabled={!run || playbackIndex >= (run?.timeline.length || 0)} className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50">
              RUN NEXT STEP
            </button>
            <button type="button" onClick={() => setAutoRun(false)} disabled={!autoRun} className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50">
              PAUSE
            </button>
            <button type="button" onClick={resetDemo} className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50">
              RESET DEMO
            </button>
          </div>
        </div>

        {error && (
          <div role="alert" className="mt-4 rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">
            {error}
          </div>
        )}

        {!run && !loadingScenario && !error && (
          <div className="mt-5 rounded-lg border border-dashed border-slate-300 bg-slate-50 px-4 py-8 text-center text-sm text-slate-500">
            Choose one of the six failure cards to create a persisted order and start the real simulation workflow.
          </div>
        )}
        {loadingScenario && (
          <div className="mt-5 flex items-center gap-3 rounded-lg bg-purple-50 p-4 text-sm text-purple-900">
            <span className="h-4 w-4 animate-spin rounded-full border-2 border-purple-700 border-t-transparent" />
            Creating the order, injecting the failure, diagnosing, applying policy, and verifying business evidence…
          </div>
        )}

        {run && (
          <div className="mt-5 space-y-5">
            <div className="grid gap-3 rounded-lg bg-slate-50 p-4 sm:grid-cols-2 xl:grid-cols-4">
              <div><p className="text-xs font-medium uppercase text-slate-500">Order</p><p className="mt-1 text-sm font-semibold text-slate-900">{run.order.order_number}</p><p className="break-all text-[11px] text-slate-500">{run.order.id}</p></div>
              <div><p className="text-xs font-medium uppercase text-slate-500">Incident</p><p className="mt-1 text-sm font-semibold text-slate-900">{run.incident.incident_number}</p><p className="break-all text-[11px] text-slate-500">{run.incident.id}</p></div>
              <div><p className="text-xs font-medium uppercase text-slate-500">Current state</p><p className="mt-1 text-sm font-semibold capitalize text-slate-900">{run.order.status.replaceAll('_', ' ')}</p><p className="text-xs capitalize text-slate-500">Stage: {run.order.current_stage.replaceAll('_', ' ')}</p></div>
              <div><p className="text-xs font-medium uppercase text-slate-500">Persisted records</p><p className="mt-1 text-sm font-semibold text-slate-900">{run.timeline.length} events · {run.audit.length} audit entries</p><p className="text-xs text-slate-500">Incident created {formatDate(run.incident.created_at)}</p></div>
            </div>

            <div>
              <div className="mb-3 flex items-center justify-between">
                <h3 className="text-sm font-semibold text-slate-800">Order lifecycle</h3>
                <span className="text-xs text-slate-500">Actual stage: {run.order.current_stage.replaceAll('_', ' ')}</span>
              </div>
              <ol className="grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-7">
                {stages.map((stage, index) => {
                  const state = pipelineState(stage.key, run.order.current_stage, run.timeline);
                  const colors = {
                    complete: 'border-emerald-200 bg-emerald-50 text-emerald-800',
                    failed: 'border-rose-300 bg-rose-50 text-rose-800',
                    current: 'border-purple-300 bg-purple-50 text-purple-800',
                    waiting: 'border-slate-200 bg-white text-slate-500',
                  };
                  return (
                    <li key={stage.key} className={`rounded-lg border p-3 ${colors[state]}`}>
                      <p className="text-[10px] font-bold tracking-wide">0{index + 1} · {state.toUpperCase()}</p>
                      <p className="mt-1 text-xs font-semibold">{stage.label}</p>
                    </li>
                  );
                })}
              </ol>
              {run.scenario_id === 'payment-timeout' && (
                <div className="mt-3 rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-900">
                  {run.verification.status === 'VERIFIED'
                    ? `Duplicate charge prevention confirmed: ${pretty(run.recovery_evidence.find((item) => item.label === 'Idempotency verification')?.value)}. Order continues at ${run.order.current_stage === 'inventory' ? 'READY_FOR_FULFILMENT' : run.order.current_stage.toUpperCase()} (persisted stage: ${run.order.current_stage}).`
                    : `No payment retry was authorized. Verification is ${run.verification.status}; order state is ${run.order.status}.`}
                </div>
              )}
            </div>

            <div className="grid gap-4 xl:grid-cols-2">
              <section className="rounded-lg border border-slate-200 p-4">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-slate-900">Execution timeline</h3>
                  <span className="text-xs text-slate-500">{visibleEvents.length} / {run.timeline.length} operations</span>
                </div>
                <div className="mt-4 max-h-[34rem] space-y-3 overflow-y-auto pr-1">
                  {visibleEvents.map((event) => (
                    <article key={event.id} className="rounded-lg border border-slate-200 p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="text-sm font-semibold text-slate-900">{event.event_type.replaceAll('_', ' ')}</p>
                        <span className={`rounded-full px-2 py-1 text-[10px] font-bold uppercase ${
                          event.status === 'success' ? 'bg-emerald-100 text-emerald-800' :
                          event.status === 'failure' ? 'bg-rose-100 text-rose-800' : 'bg-amber-100 text-amber-800'
                        }`}>{event.status}</span>
                      </div>
                      <p className="mt-1 text-xs text-slate-500">{formatDate(event.created_at)} · {event.service} · {event.stage}</p>
                      <p className="mt-2 text-sm text-slate-700">{event.description}</p>
                      <p className="mt-2 text-xs font-medium text-slate-600">
                        Actual response: {event.http_status ? `HTTP ${event.http_status}` : event.status.toUpperCase()}
                        {event.response_time_ms !== null ? ` · ${event.response_time_ms} ms` : ''}
                      </p>
                      {event.evidence.length > 0 && (
                        <details className="mt-2">
                          <summary className="cursor-pointer text-xs font-medium text-purple-700">Stage evidence</summary>
                          <div className="mt-2 rounded bg-slate-50 px-3">
                            <EvidenceRows items={event.evidence} />
                          </div>
                        </details>
                      )}
                    </article>
                  ))}
                  {visibleEvents.length === 0 && <p className="text-sm text-slate-500">No operation has been played yet.</p>}
                </div>
              </section>

              <div className="space-y-4">
                <section className="rounded-lg border border-indigo-200 bg-indigo-50/50 p-4">
                  <h3 className="text-sm font-semibold text-slate-900">Diagnosis · {run.diagnosis.is_llm_generated ? 'AI explanation' : 'Deterministic rule'}</h3>
                  <dl className="mt-3 space-y-2 text-sm">
                    <div><dt className="text-xs font-medium uppercase text-slate-500">Detected failure</dt><dd className="mt-1 text-slate-800">{run.incident.failure_type.replaceAll('_', ' ')} · HTTP {run.incident.http_status_code || '—'}</dd></div>
                    <div><dt className="text-xs font-medium uppercase text-slate-500">{run.diagnosis.cause_status === 'confirmed' ? 'Confirmed cause' : 'Probable cause'}</dt><dd className="mt-1 text-slate-800">{run.diagnosis.root_cause}</dd></div>
                    <div><dt className="text-xs font-medium uppercase text-slate-500">Diagnosis confidence</dt><dd className="mt-1 text-slate-700">{run.diagnosis.cause_status || 'Not classified'}{run.diagnosis.confidence !== null ? ` · ${Math.round(run.diagnosis.confidence * 100)}%` : ''}</dd></div>
                    <div><dt className="text-xs font-medium uppercase text-slate-500">Explanation</dt><dd className="mt-1 text-slate-700">{run.diagnosis.explanation || run.incident.root_cause}</dd></div>
                    <div><dt className="text-xs font-medium uppercase text-slate-500">Recovery strategy</dt><dd className="mt-1 text-slate-700">{run.diagnosis.recommended_action}</dd></div>
                  </dl>
                  <div className="mt-4 border-t border-indigo-100 pt-3">
                    <h4 className="mb-1 text-xs font-semibold uppercase text-slate-500">Diagnostic evidence · observed</h4>
                    <EvidenceRows items={run.diagnostic_evidence} />
                  </div>
                </section>

                <section className="rounded-lg border border-slate-200 p-4">
                  <h3 className="text-sm font-semibold text-slate-900">Automatic recovery & business verification</h3>
                  <dl className="mt-3 space-y-2 text-sm">
                    <div><dt className="text-xs font-medium uppercase text-slate-500">Policy</dt><dd className="mt-1 text-slate-700">{run.recovery_action?.policy_name || run.incident.recovery_policy || 'No recovery action was eligible'}</dd></div>
                    <div><dt className="text-xs font-medium uppercase text-slate-500">Action and result</dt><dd className="mt-1 text-slate-700">{run.recovery_action ? `${run.recovery_action.action_type.replaceAll('_', ' ')} · ${run.recovery_action.status}` : 'No action executed'}</dd><dd className="mt-1 text-xs text-slate-600">{run.recovery_action?.result || run.recovery_action?.error || 'No recovery result recorded.'}</dd></div>
                    <div><dt className="text-xs font-medium uppercase text-slate-500">Expected business condition</dt><dd className="mt-1 text-xs text-slate-700">{run.verification.expected_business_condition || 'Not recorded'}</dd></div>
                  </dl>
                  <div className="mt-3 grid gap-2 sm:grid-cols-2">
                    <div className="rounded-md bg-slate-50 p-3"><p className="text-[10px] font-bold uppercase text-slate-500">Before recovery</p><p className="mt-1 text-xs text-slate-700">{stateSummary(beforeState)}</p></div>
                    <div className="rounded-md bg-slate-50 p-3"><p className="text-[10px] font-bold uppercase text-slate-500">After recovery</p><p className="mt-1 text-xs text-slate-700">{stateSummary(afterState)}</p></div>
                  </div>
                  <div className={`mt-3 rounded-lg border p-3 ${resultStyles[run.verification.status] || resultStyles.UNKNOWN}`}>
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-sm font-bold">{run.verification.status}</p>
                      <p className="text-[10px]">{formatDate(run.verification.verified_at)}</p>
                    </div>
                    <p className="mt-1 text-sm">{run.verification.message}</p>
                    <div className="mt-2 border-t border-slate-200/70 pt-2">
                      <h4 className="mb-1 text-xs font-semibold">Recovery evidence · action and verification</h4>
                      <EvidenceRows items={run.recovery_evidence} />
                    </div>
                  </div>
                </section>
              </div>
            </div>

            <section className="rounded-lg border border-slate-200 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-slate-900">Scenario expectation</h3>
                <span className="text-xs text-slate-500">{selected.department} · {selected.stage}</span>
              </div>
              <div className="mt-3 grid gap-3 text-xs sm:grid-cols-2 xl:grid-cols-4">
                <p><span className="font-semibold text-slate-700">Business impact:</span> {selected.impact}</p>
                <p><span className="font-semibold text-slate-700">Expected diagnosis:</span> {selected.diagnosis}</p>
                <p><span className="font-semibold text-slate-700">Proposed recovery:</span> {selected.recovery}</p>
                <p><span className="font-semibold text-slate-700">Verification condition:</span> {selected.verification}</p>
              </div>
              <div className="mt-4 border-t border-slate-100 pt-3">
                <h4 className="text-xs font-semibold text-slate-700">Persisted audit history</h4>
                <ul className="mt-2 space-y-1">
                  {run.audit.map((record) => (
                    <li key={record.id} className="text-xs text-slate-600">
                      <span className="font-medium">{record.action.replaceAll('_', ' ')}</span> · {record.description} · {formatDate(record.created_at)}
                    </li>
                  ))}
                </ul>
              </div>
            </section>
          </div>
        )}
      </section>
    </div>
  );
}
