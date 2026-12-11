import axios from 'axios';
import { useEffect, useMemo, useState } from 'react';
import {
  Activity,
  CheckCircle2,
  Copy,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Terminal,
  Zap,
} from 'lucide-react';
import { telecomApi } from '../services/api';
import type {
  SRELiveLogIngestResponse,
  SREOutputJson,
  TelecomRuntimeState,
  TelecomScenario,
  TelecomScenarioId,
  TelecomScenarioRun,
} from '../types';
import { formatDate } from '../utils';

const CATEGORY_GROUPS: Array<{
  key: string;
  label: string;
}> = [
  { key: 'telecom_carrier', label: '1. Telecom & Carrier' },
  { key: 'rate_limiting', label: '2. Rate Limit & Spikes' },
  { key: 'payload_auth_integration', label: '3. Payload, Auth & Portal' },
];

export default function FailureLab() {
  const [scenarios, setScenarios] = useState<TelecomScenario[]>([]);
  const [runtimeState, setRuntimeState] = useState<TelecomRuntimeState | null>(null);
  const [selectedId, setSelectedId] = useState<TelecomScenarioId>('carrier-rejection');
  const [runsByScenario, setRunsByScenario] = useState<Partial<Record<TelecomScenarioId, TelecomScenarioRun>>>({});
  const [loading, setLoading] = useState(true);
  const [runningId, setRunningId] = useState<TelecomScenarioId | null>(null);
  const [runningAll, setRunningAll] = useState(false);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);
  const [activeTab, setActiveTab] = useState<'trace' | 'runtime' | 'ingest'>('trace');
  const [sseConnected, setSseConnected] = useState(false);
  const [autoStreamRunning, setAutoStreamRunning] = useState(false);
  const [liveCompletedIds, setLiveCompletedIds] = useState<Record<string, boolean>>({});
  const [liveSreByScenario, setLiveSreByScenario] = useState<Record<string, {
    sre_output: SREOutputJson;
    execution_details: Record<string, unknown>;
    api_evidence?: {
      fault_api: Record<string, unknown>;
      resolved_api: Record<string, unknown>;
      how_it_differs: string;
      how_resolution_was_done: string[];
    };
  }>>({});
  const [liveFeed, setLiveFeed] = useState<Array<{
    id: string;
    type: string;
    category: string;
    tool: string;
    detail: string;
    at: string;
  }>>([]);

  // Interactive scenario parameters
  const [retryAfterSeconds, setRetryAfterSeconds] = useState(2);
  const [failureRate60s, setFailureRate60s] = useState(0.14);
  const [errorRate10s, setErrorRate10s] = useState(0.65);
  const [rawPhone, setRawPhone] = useState('(415) 555-0199');
  const [npaNxx, setNpaNxx] = useState('415-555');
  const [maskedDest, setMaskedDest] = useState('+1415555****');

  // Pre-flight tester state
  const [preflightResult, setPreflightResult] = useState<Record<string, unknown> | null>(null);

  // Custom SRE log ingestion state
  const [logHttpStatus, setLogHttpStatus] = useState<number>(429);
  const [logProviderCode, setLogProviderCode] = useState<string>('429');
  const [logEndpoint, setLogEndpoint] = useState<string>('/api/v2/users/SUB-ACCT-001/messages');
  const [logRetryAfter, setLogRetryAfter] = useState<string>('3');
  const [logIngestResult, setLogIngestResult] = useState<SRELiveLogIngestResponse | null>(null);

  useEffect(() => {
    let cancelled = false;
    telecomApi.getScenarios()
      .then(data => {
        if (cancelled) return;
        setScenarios(data.scenarios);
        setRuntimeState(data.runtime_state);
        if (data.scenarios.length > 0) {
          setSelectedId(prev => data.scenarios.some(s => s.id === prev) ? prev : data.scenarios[0].id);
        }
        setError('');
      })
      .catch(err => {
        if (cancelled) return;
        setError(axios.isAxiosError(err) ? err.message : 'Failed to load Telecom SRE scenarios.');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const source = new EventSource('/api/telecom/stream');
    source.onopen = () => setSseConnected(true);
    source.onerror = () => setSseConnected(false);
    source.onmessage = event => {
      try {
        const data = JSON.parse(event.data) as {
          type: string;
          runtime_state?: TelecomRuntimeState;
          sre_output?: SREOutputJson;
          execution_details?: Record<string, unknown>;
          api_evidence?: {
            fault_api: Record<string, unknown>;
            resolved_api: Record<string, unknown>;
            how_it_differs: string;
            how_resolution_was_done: string[];
          };
          order_number?: string;
          endpoint?: string;
          http_status?: number;
        };
        if (data.runtime_state) {
          setRuntimeState(data.runtime_state);
        }
        if (data.sre_output && (data.type === 'ingest_log' || data.type === 'scenario_resolved')) {
          const toolToScenario: Record<string, TelecomScenarioId> = {
            'tool:add_to_suppression_list': 'carrier-rejection',
            'tool:purge_number_cache_and_reprovision': 'number-provisioning-conflict',
            'tool:failover_secondary_carrier': data.http_status === 503 ? 'threadpool-starvation' : 'carrier-downstream-failover',
            'tool:throttle_worker_queue': 'throughput-throttling',
            'tool:validate_payload_schema': 'schema-header-mismatch',
            'tool:rotate_oauth_token': 'token-expiration-auth',
            'tool:scale_webhook_workers': 'webhook-delivery-timeout',
            'tool:enforce_idempotency_key': 'duplicate-billing-idempotency',
          };
          const matchedId = (data as { scenario_id?: TelecomScenarioId }).scenario_id
            || toolToScenario[data.sre_output.automated_action_triggered];
          if (matchedId) {
            setLiveCompletedIds(prev => ({ ...prev, [matchedId]: true }));
            setLiveSreByScenario(prev => ({
              ...prev,
              [matchedId]: {
                sre_output: data.sre_output!,
                execution_details: data.execution_details || {},
                api_evidence: data.api_evidence,
              },
            }));
          }
          setLiveFeed(prev => [
            {
              id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
              type: data.type,
              category: data.sre_output!.incident_category,
              tool: data.sre_output!.automated_action_triggered,
              detail: data.order_number
                ? `${data.order_number} · ${data.sre_output!.recommended_backoff_ms}ms backoff`
                : `HTTP ${data.http_status ?? '—'} · ${data.endpoint ?? '/api/telecom/ingest-log'}`,
              at: new Date().toLocaleTimeString(),
            },
            ...prev.slice(0, 4),
          ]);
        }
      } catch {
        // ignore keepalive or malformed frames
      }
    };
    return () => {
      source.close();
      setSseConnected(false);
    };
  }, []);

  const selectedScenario = useMemo(
    () => scenarios.find(s => s.id === selectedId) || scenarios[0] || null,
    [scenarios, selectedId],
  );
  const currentRun = runsByScenario[selectedId] || null;
  const currentLiveSre = liveSreByScenario[selectedId] || null;

  async function triggerScenario(scenarioId: TelecomScenarioId) {
    setSelectedId(scenarioId);
    setRunningId(scenarioId);
    setError('');
    try {
      const res = await telecomApi.runScenario({
        scenario_id: scenarioId,
        retry_after_seconds: retryAfterSeconds,
        failure_rate_60s: failureRate60s,
        error_rate_10s: errorRate10s,
        raw_phone: rawPhone,
        npa_nxx: npaNxx,
        destination_number_masked: maskedDest,
      });
      setRunsByScenario(prev => ({ ...prev, [scenarioId]: res }));
      setRuntimeState(res.runtime_state);
      setActiveTab('trace');
    } catch (err) {
      setError(axios.isAxiosError(err) ? (err.response?.data?.detail || err.message) : 'Scenario execution failed.');
    } finally {
      setRunningId(null);
    }
  }

  async function runAllScenarios() {
    setRunningAll(true);
    setError('');
    try {
      for (const sc of scenarios) {
        const res = await telecomApi.runScenario({
          scenario_id: sc.id,
          retry_after_seconds: retryAfterSeconds,
          failure_rate_60s: failureRate60s,
          error_rate_10s: errorRate10s,
          raw_phone: rawPhone,
          npa_nxx: npaNxx,
          destination_number_masked: maskedDest,
        });
        setRunsByScenario(prev => ({ ...prev, [sc.id]: res }));
        setRuntimeState(res.runtime_state);
      }
    } catch (err) {
      setError(axios.isAxiosError(err) ? err.message : 'Batch SRE run failed.');
    } finally {
      setRunningAll(false);
    }
  }

  async function handleResetRuntime() {
    try {
      const fresh = await telecomApi.resetRuntime();
      setRuntimeState(fresh);
      setRunsByScenario({});
      setPreflightResult(null);
      setLogIngestResult(null);
    } catch {
      setError('Unable to reset runtime state.');
    }
  }

  async function handlePreflightTest() {
    try {
      const res = await telecomApi.preflightCheck({
        destination: rawPhone,
        campaign_id: 'CMP-10DLC-ACTIVE',
        headers: { 'Content-Type': 'text/plain' },
        text: 'Telecom SRE pre-flight verification probe',
      });
      setPreflightResult(res);
      setRuntimeState(res.runtime_state);
    } catch {
      setError('Pre-flight check failed.');
    }
  }

  async function handleCustomLogIngest() {
    try {
      const res = await telecomApi.ingestLog({
        http_status: logHttpStatus,
        provider_error_code: logProviderCode,
        endpoint: logEndpoint,
        method: 'POST',
        sub_account_id: 'SUB-ACCT-001',
        destination_number_masked: maskedDest,
        headers: {
          'Retry-After': logRetryAfter,
          'X-Request-Id': 'req-live-sre-01',
        },
        failure_rate_60s: failureRate60s,
        error_rate_10s: errorRate10s,
        npa_nxx: npaNxx,
        payload: { to: rawPhone },
      });
      setLogIngestResult(res);
      setRuntimeState(res.runtime_state);
    } catch {
      setError('Custom log ingest failed.');
    }
  }

  async function toggleAutoStream() {
    try {
      const endpoint = autoStreamRunning ? '/api/telecom/auto-stream/stop' : '/api/telecom/auto-stream/start';
      const res = await fetch(endpoint, { method: 'POST' });
      const data = (await res.json()) as { running: boolean };
      setAutoStreamRunning(data.running);
    } catch {
      setError('Unable to toggle real-time auto-stream.');
    }
  }

  function copyJson(obj: unknown) {
    void navigator.clipboard.writeText(JSON.stringify(obj, null, 2));
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  }

  return (
    <div className="min-h-screen bg-[#070b14] text-slate-100">
      {/* Top Bar */}
      <header className="border-b border-slate-800/90 bg-[#0a0f1c]/90 px-6 py-4 backdrop-blur">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <div className="flex items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-blue-500/40 bg-blue-500/10 px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-blue-400">
                <span className="h-1.5 w-1.5 rounded-full bg-blue-400 animate-pulse" />
                Automated Telecom & API SRE Agent
              </span>
              <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-[0.14em] ${
                sseConnected
                  ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                  : 'border-slate-700 bg-slate-900 text-slate-400'
              }`}>
                <span className={`h-1.5 w-1.5 rounded-full ${sseConnected ? 'bg-emerald-400 animate-pulse' : 'bg-slate-500'}`} />
                {sseConnected ? 'SSE Live' : 'SSE Connecting'}
              </span>
              {runtimeState && (
                <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-0.5 text-[11px] text-slate-300">
                  Active Route: <strong className="text-emerald-400">{runtimeState.active_carrier}</strong> · CB: <strong className={runtimeState.circuit_breaker.state === 'OPEN' ? 'text-amber-400' : 'text-emerald-400'}>{runtimeState.circuit_breaker.state}</strong>
                </span>
              )}
            </div>
            <h1 className="mt-1.5 text-xl font-bold tracking-tight text-white">
              Bandwidth & Telecom API Failure Resolution Console
            </h1>
            <p className="mt-0.5 text-xs text-slate-400">
              Ingest production API error logs, classify root causes across 3 error domains, trigger automated remediation tools, and emit strict SRE status JSON.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void toggleAutoStream()}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
                autoStreamRunning
                  ? 'bg-emerald-600 text-white shadow-[0_0_20px_rgba(16,185,129,0.35)] hover:bg-emerald-500'
                  : 'border border-emerald-500/40 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20'
              }`}
            >
              <Activity className="h-3.5 w-3.5" />
              {autoStreamRunning ? 'Auto-Stream: ON (Live)' : 'Start Real-Time Auto-Stream'}
            </button>
            <button
              type="button"
              onClick={() => void runAllScenarios()}
              disabled={runningAll || loading || scenarios.length === 0}
              className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3.5 py-2 text-xs font-semibold text-white shadow-[0_0_20px_rgba(37,99,235,0.35)] transition hover:bg-blue-500 disabled:opacity-50"
            >
              <Zap className="h-3.5 w-3.5" />
              {runningAll ? 'Running All 9...' : 'Verify All 9 Use Cases'}
            </button>
            <button
              type="button"
              onClick={() => void handleResetRuntime()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs font-medium text-slate-300 hover:border-slate-600 hover:bg-slate-800"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Reset Runtime
            </button>
          </div>
        </div>
      </header>

      {error && (
        <div role="alert" className="mx-6 mt-4 rounded-xl border border-rose-500/40 bg-rose-950/50 px-4 py-3 text-xs text-rose-200">
          {error}
        </div>
      )}

      {liveFeed.length > 0 && (
        <div className="mx-6 mt-4 rounded-xl border border-emerald-500/30 bg-[#0b1322] px-4 py-2.5">
          <div className="flex items-center justify-between text-[11px]">
            <span className="font-semibold uppercase tracking-wider text-emerald-400">
              Real-Time SSE Stream
            </span>
            <span className="text-slate-500">Latest {liveFeed.length} live event(s)</span>
          </div>
          <div className="mt-1.5 flex flex-wrap gap-2">
            {liveFeed.map(item => (
              <span
                key={item.id}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900/90 px-2.5 py-1 text-[11px] text-slate-200"
              >
                <span className="font-semibold text-blue-300">{item.category}</span>
                <span className="text-slate-500">→</span>
                <span className="font-mono text-emerald-300">{item.tool}</span>
                <span className="text-slate-500">({item.detail} · {item.at})</span>
              </span>
            ))}
          </div>
        </div>
      )}

      {/* Main Split Console: Photo-inspired Left Use-Case Rail + Right Workspace */}
      <div className="grid gap-6 p-6 lg:grid-cols-[290px_minmax(0,1fr)]">
        {/* LEFT RAIL — Modeled after the uploaded screenshot */}
        <aside className="rounded-2xl border border-slate-800/90 bg-[#0b101d] p-4 shadow-xl self-start">
          <div className="mb-4 flex items-center justify-between px-1">
            <span className="text-[11px] font-semibold uppercase tracking-[0.18em] text-slate-400">
              9 CORE USE CASES
            </span>
            <span className="text-[10px] font-medium text-slate-500">
              {Object.keys({ ...runsByScenario, ...liveCompletedIds }).length}/9 Verified
            </span>
          </div>

          {loading ? (
            <div className="space-y-2">
              {Array.from({ length: 9 }).map((_, idx) => (
                <div key={idx} className="h-11 animate-pulse rounded-xl bg-slate-800/50" />
              ))}
            </div>
          ) : (
            <div className="space-y-4">
              {CATEGORY_GROUPS.map(group => {
                const items = scenarios.filter(s => s.category_key === group.key);
                return (
                  <div key={group.key}>
                    <p className="mb-1.5 px-2 text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-500">
                      {group.label}
                    </p>
                    <div className="space-y-1.5">
                      {items.map(item => {
                        const isSelected = selectedId === item.id;
                        const hasRun = Boolean(runsByScenario[item.id] || liveCompletedIds[item.id]);
                        const pillLabel = isSelected ? 'Live' : hasRun ? 'Done' : 'Next';
                        return (
                          <button
                            key={item.id}
                            type="button"
                            onClick={() => setSelectedId(item.id)}
                            className={`flex w-full items-center justify-between gap-2 rounded-xl border px-3 py-2.5 text-left transition-all ${
                              isSelected
                                ? 'border-blue-500/80 bg-blue-950/45 text-white shadow-[0_0_24px_rgba(37,99,235,0.22)]'
                                : 'border-transparent bg-transparent text-slate-300 hover:border-slate-800 hover:bg-slate-900/60'
                            }`}
                          >
                            <span className="truncate text-[13px] font-medium">
                              <span className={isSelected ? 'text-blue-300 font-semibold' : 'text-slate-400'}>
                                {item.code}
                              </span>
                              <span className="mx-1.5 text-slate-600">·</span>
                              {item.short_label}
                            </span>
                            <span
                              className={`flex-shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                                isSelected
                                  ? 'bg-blue-600 text-white shadow-[0_0_12px_rgba(37,99,235,0.6)]'
                                  : hasRun
                                    ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
                                    : 'bg-[#131a2b] text-slate-400 border border-slate-800'
                              }`}
                            >
                              {pillLabel}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </aside>

        {/* RIGHT WORKSPACE */}
        <div className="space-y-5 min-w-0">
          {selectedScenario && (
            <>
              {/* Use Case Specification & Trigger Card */}
              <section className="rounded-2xl border border-slate-800/90 bg-[#0d1322] p-5 shadow-xl">
                <div className="flex flex-col gap-4 border-b border-slate-800/80 pb-4 xl:flex-row xl:items-start xl:justify-between">
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded-md border border-blue-500/30 bg-blue-500/10 px-2 py-0.5 font-mono text-[11px] font-semibold text-blue-300">
                        USE CASE {selectedScenario.code}
                      </span>
                      <span className="rounded-md border border-slate-700 bg-slate-900 px-2 py-0.5 text-[11px] font-medium text-slate-300">
                        {selectedScenario.category}
                      </span>
                      <span className="rounded-md border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 font-mono text-[11px] font-semibold text-amber-300">
                        {selectedScenario.error_code}
                      </span>
                    </div>
                    <h2 className="text-lg font-bold text-white">{selectedScenario.name}</h2>
                    <p className="max-w-3xl text-xs leading-relaxed text-slate-300">
                      {selectedScenario.description}
                    </p>
                  </div>

                  <div className="flex flex-shrink-0 flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => void triggerScenario(selectedScenario.id)}
                      disabled={runningId !== null}
                      className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-4 py-2.5 text-xs font-bold tracking-wide text-white shadow-[0_0_24px_rgba(37,99,235,0.4)] transition hover:bg-blue-500 disabled:opacity-50"
                    >
                      <Play className="h-3.5 w-3.5 fill-current" />
                      {runningId === selectedScenario.id ? 'Executing SRE Tool...' : 'Trigger Error & Auto-Resolve'}
                    </button>
                  </div>
                </div>

                {/* Resolution Blueprint + Contextual Simulator Controls */}
                <div className="mt-4 grid gap-4 md:grid-cols-2">
                  <div className="rounded-xl border border-slate-800 bg-[#090e1a] p-3.5 space-y-2">
                    <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-blue-400">
                      Automated Resolution Architecture
                    </p>
                    <p className="text-sm font-semibold text-white">{selectedScenario.resolution_name}</p>
                    <p className="text-xs text-slate-400">{selectedScenario.expected_diagnosis}</p>
                    <div className="flex flex-wrap items-center gap-2 pt-1 text-[11px]">
                      <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-emerald-300">
                        {selectedScenario.sre_tool}
                      </span>
                      <span className="rounded bg-slate-800 px-2 py-0.5 text-slate-300">
                        Policy: {selectedScenario.recovery_policy}
                      </span>
                    </div>
                  </div>

                  <div className="rounded-xl border border-slate-800 bg-[#090e1a] p-3.5 space-y-2.5">
                    <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-400">
                      Live Failure Parameters
                    </p>
                    <div className="grid grid-cols-2 gap-2 text-xs">
                      {selectedScenario.id === 'carrier-rejection' && (
                        <label className="col-span-2 block">
                          <span className="text-[11px] text-slate-400">Destination Number (masked)</span>
                          <input
                            value={maskedDest}
                            onChange={e => setMaskedDest(e.target.value)}
                            className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
                          />
                        </label>
                      )}
                      {selectedScenario.id === 'number-provisioning-conflict' && (
                        <label className="col-span-2 block">
                          <span className="text-[11px] text-slate-400">Target Area Code / NPA-NXX</span>
                          <select
                            value={npaNxx}
                            onChange={e => setNpaNxx(e.target.value)}
                            className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
                          >
                            <option value="415-555">415-555 (San Francisco)</option>
                            <option value="212-555">212-555 (New York)</option>
                            <option value="312-555">312-555 (Chicago)</option>
                          </select>
                        </label>
                      )}
                      {selectedScenario.id === 'throughput-throttling' && (
                        <label className="col-span-2 block">
                          <span className="text-[11px] text-slate-400">Retry-After Header (seconds) + 250ms Jitter</span>
                          <input
                            type="number"
                            min={0}
                            max={60}
                            value={retryAfterSeconds}
                            onChange={e => setRetryAfterSeconds(Number(e.target.value))}
                            className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
                          />
                        </label>
                      )}
                      {(selectedScenario.id === 'carrier-downstream-failover' || selectedScenario.id === 'threadpool-starvation') && (
                        <>
                          <label className="block">
                            <span className="text-[11px] text-slate-400">60s Failure Rate</span>
                            <input
                              type="number"
                              step="0.01"
                              min={0}
                              max={1}
                              value={failureRate60s}
                              onChange={e => setFailureRate60s(Number(e.target.value))}
                              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
                            />
                          </label>
                          <label className="block">
                            <span className="text-[11px] text-slate-400">10s CB Error Rate</span>
                            <input
                              type="number"
                              step="0.05"
                              min={0}
                              max={1}
                              value={errorRate10s}
                              onChange={e => setErrorRate10s(Number(e.target.value))}
                              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
                            />
                          </label>
                        </>
                      )}
                      {selectedScenario.id === 'schema-header-mismatch' && (
                        <label className="col-span-2 block">
                          <span className="text-[11px] text-slate-400">Unnormalized Phone Input</span>
                          <input
                            value={rawPhone}
                            onChange={e => setRawPhone(e.target.value)}
                            className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
                          />
                        </label>
                      )}
                      {!['carrier-rejection', 'number-provisioning-conflict', 'throughput-throttling', 'carrier-downstream-failover', 'threadpool-starvation', 'schema-header-mismatch'].includes(selectedScenario.id) && (
                        <div className="col-span-2 text-xs text-slate-400">
                          <p>Service: <span className="font-mono text-slate-200">{selectedScenario.service}</span></p>
                          <p className="mt-1">Verification: {selectedScenario.verification_condition}</p>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              </section>

              {/* Sub-navigation Tabs */}
              <div className="flex flex-wrap items-center gap-2 border-b border-slate-800 pb-2">
                <button
                  type="button"
                  onClick={() => setActiveTab('trace')}
                  className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                    activeTab === 'trace'
                      ? 'bg-blue-600 text-white'
                      : 'bg-slate-900 text-slate-400 hover:text-slate-200'
                  }`}
                >
                  SRE JSON Output & Execution Trace
                </button>
                <button
                  type="button"
                  onClick={() => setActiveTab('runtime')}
                  className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                    activeTab === 'runtime'
                      ? 'bg-blue-600 text-white'
                      : 'bg-slate-900 text-slate-400 hover:text-slate-200'
                  }`}
                >
                  Live Infrastructure & Pre-Flight Tester
                </button>
                <button
                  type="button"
                  onClick={() => setActiveTab('ingest')}
                  className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                    activeTab === 'ingest'
                      ? 'bg-blue-600 text-white'
                      : 'bg-slate-900 text-slate-400 hover:text-slate-200'
                  }`}
                >
                  Custom API Error Log Ingest
                </button>
              </div>

              {activeTab === 'trace' && (
                <>
                  {!currentRun && !currentLiveSre ? (
                    <div className="rounded-2xl border border-dashed border-slate-800 bg-[#0b101d] p-10 text-center">
                      <ShieldAlert className="mx-auto h-8 w-8 text-blue-400/80" />
                      <p className="mt-3 text-sm font-medium text-slate-200">
                        Ready to simulate <span className="text-blue-400">{selectedScenario.name}</span>
                      </p>
                      <p className="mt-1 text-xs text-slate-400">
                        Click <strong>Trigger Error & Auto-Resolve</strong> above to run diagnosis, policy evaluation, automated SRE remediation, and strict JSON output.
                      </p>
                    </div>
                  ) : !currentRun && currentLiveSre ? (
                    <div className="space-y-5">
                      <section className="rounded-2xl border border-blue-500/40 bg-[#0a1120] p-5 shadow-[0_0_30px_rgba(37,99,235,0.1)]">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <Terminal className="h-4 w-4 text-blue-400" />
                            <h3 className="text-sm font-bold text-white">Strict SRE Agent JSON Output (Live SSE)</h3>
                            <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[10px] font-semibold text-emerald-300 border border-emerald-500/30">
                              VERIFIED
                            </span>
                          </div>
                          <button
                            type="button"
                            onClick={() => copyJson(currentLiveSre.sre_output)}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-medium text-slate-300 hover:bg-slate-800"
                          >
                            <Copy className="h-3 w-3" />
                            {copied ? 'Copied!' : 'Copy JSON'}
                          </button>
                        </div>
                        <pre className="mt-3 overflow-x-auto rounded-xl border border-slate-800 bg-[#060911] p-4 font-mono text-xs leading-relaxed text-blue-200">
                          {JSON.stringify(currentLiveSre.sre_output, null, 2)}
                        </pre>
                        <div className="mt-3 rounded-xl border border-slate-800 bg-slate-900/60 px-3.5 py-2.5 text-xs text-slate-300">
                          <strong className="text-white">Customer-Facing UI Status:</strong>{' '}
                          {currentLiveSre.sre_output.customer_facing_message}
                        </div>
                      </section>
                      <section className="rounded-2xl border border-slate-800 bg-[#0d1322] p-5">
                        <h3 className="text-sm font-semibold text-white">Automated Tool Execution Telemetry</h3>
                        <pre className="mt-3 overflow-x-auto rounded-xl border border-slate-800 bg-[#060911] p-4 font-mono text-xs text-emerald-300">
                          {JSON.stringify(currentLiveSre.execution_details, null, 2)}
                        </pre>
                      </section>
                      {currentLiveSre.api_evidence && (
                        <section className="rounded-2xl border border-slate-800 bg-[#0d1322] p-5 space-y-4">
                          <div>
                            <h3 className="text-sm font-semibold text-white">Fault API vs. Resolved API Evidence</h3>
                            <p className="mt-1 text-xs text-blue-300">{currentLiveSre.api_evidence.how_it_differs}</p>
                          </div>
                          <div className="grid gap-4 lg:grid-cols-2">
                            <div className="rounded-xl border border-rose-500/30 bg-rose-950/20 p-3.5">
                              <p className="text-[10px] font-bold uppercase tracking-wider text-rose-400">Fault API (Before)</p>
                              <pre className="mt-2 overflow-x-auto font-mono text-[11px] text-rose-200">
                                {JSON.stringify(currentLiveSre.api_evidence.fault_api, null, 2)}
                              </pre>
                            </div>
                            <div className="rounded-xl border border-emerald-500/30 bg-emerald-950/20 p-3.5">
                              <p className="text-[10px] font-bold uppercase tracking-wider text-emerald-400">Resolved API (After)</p>
                              <pre className="mt-2 overflow-x-auto font-mono text-[11px] text-emerald-200">
                                {JSON.stringify(currentLiveSre.api_evidence.resolved_api, null, 2)}
                              </pre>
                            </div>
                          </div>
                          <div>
                            <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">How Resolution Was Done</p>
                            <ol className="mt-1.5 list-inside list-decimal space-y-1 text-xs text-slate-300">
                              {currentLiveSre.api_evidence.how_resolution_was_done.map((step, i) => (
                                <li key={i}>{step}</li>
                              ))}
                            </ol>
                          </div>
                        </section>
                      )}
                    </div>
                  ) : currentRun ? (
                    <div className="space-y-5">
                      {/* Strict SRE JSON Output Card */}
                      <section className="rounded-2xl border border-blue-500/40 bg-[#0a1120] p-5 shadow-[0_0_30px_rgba(37,99,235,0.1)]">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <Terminal className="h-4 w-4 text-blue-400" />
                            <h3 className="text-sm font-bold text-white">Strict SRE Agent JSON Output</h3>
                            <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[10px] font-semibold text-emerald-300 border border-emerald-500/30">
                              {currentRun.verification.status}
                            </span>
                          </div>
                          <button
                            type="button"
                            onClick={() => copyJson(currentRun.sre_output)}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-medium text-slate-300 hover:bg-slate-800"
                          >
                            <Copy className="h-3 w-3" />
                            {copied ? 'Copied!' : 'Copy JSON'}
                          </button>
                        </div>

                        <pre className="mt-3 overflow-x-auto rounded-xl border border-slate-800 bg-[#060911] p-4 font-mono text-xs leading-relaxed text-blue-200">
                          {JSON.stringify(currentRun.sre_output, null, 2)}
                        </pre>

                        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800 bg-slate-900/60 px-3.5 py-2.5 text-xs">
                          <span className="text-slate-300">
                            <strong className="text-white">Customer-Facing UI Status:</strong>{' '}
                            {currentRun.sre_output.customer_facing_message}
                          </span>
                          <span className="font-mono text-[11px] text-slate-400">
                            {currentRun.order.order_number} · {currentRun.incident.incident_number}
                          </span>
                        </div>
                      </section>

                      {/* Before/After & Evidence Split */}
                      <div className="grid gap-5 xl:grid-cols-2">
                        <section className="rounded-2xl border border-slate-800 bg-[#0d1322] p-5">
                          <h3 className="text-sm font-semibold text-white">Diagnostic & Remediation Evidence</h3>
                          <div className="mt-3 grid grid-cols-2 gap-3">
                            <div className="rounded-xl border border-slate-800 bg-[#090e1a] p-3">
                              <p className="text-[10px] font-bold uppercase text-slate-500">Before Remediation</p>
                              <p className="mt-1 text-xs text-slate-300">
                                Stage: {currentRun.before_order_state.current_stage} · Carrier: {currentRun.before_order_state.active_carrier}
                              </p>
                            </div>
                            <div className="rounded-xl border border-emerald-500/30 bg-emerald-950/20 p-3">
                              <p className="text-[10px] font-bold uppercase text-emerald-400">After Verification</p>
                              <p className="mt-1 text-xs text-emerald-200">
                                Stage: {currentRun.after_order_state.current_stage} · Carrier: {currentRun.after_order_state.active_carrier}
                              </p>
                            </div>
                          </div>

                          <div className="mt-4 space-y-3">
                            <div>
                              <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                                Diagnostic Telemetry
                              </p>
                              <dl className="mt-1.5 divide-y divide-slate-800/80 rounded-xl border border-slate-800 bg-[#090e1a] px-3">
                                {currentRun.diagnostic_evidence.map((ev, i) => (
                                  <div key={i} className="flex items-center justify-between gap-3 py-2 text-xs">
                                    <dt className="text-slate-400">{ev.label}</dt>
                                    <dd className="font-mono text-slate-200 text-right">{String(ev.value)}</dd>
                                  </div>
                                ))}
                              </dl>
                            </div>

                            <div>
                              <p className="text-[11px] font-semibold uppercase tracking-wide text-blue-400">
                                Automated Tool Execution
                              </p>
                              <dl className="mt-1.5 divide-y divide-slate-800/80 rounded-xl border border-slate-800 bg-[#090e1a] px-3">
                                {currentRun.recovery_evidence.map((ev, i) => (
                                  <div key={i} className="flex items-center justify-between gap-3 py-2 text-xs">
                                    <dt className="text-slate-400">{ev.label}</dt>
                                    <dd className="font-mono text-emerald-300 text-right break-all">{String(ev.value)}</dd>
                                  </div>
                                ))}
                              </dl>
                            </div>
                          </div>
                        </section>

                        <section className="rounded-2xl border border-slate-800 bg-[#0d1322] p-5">
                          <div className="flex items-center justify-between">
                            <h3 className="text-sm font-semibold text-white">Persisted Event & Audit Timeline</h3>
                            <span className="text-xs text-slate-400">
                              {currentRun.timeline.length} events · {currentRun.audit.length} audits
                            </span>
                          </div>
                          <div className="mt-3 max-h-[28rem] space-y-2.5 overflow-y-auto pr-1">
                            {currentRun.timeline.map(ev => (
                              <div key={ev.id} className="rounded-xl border border-slate-800 bg-[#090e1a] p-3">
                                <div className="flex items-center justify-between gap-2">
                                  <span className="text-xs font-semibold text-slate-200">
                                    {ev.event_type.replaceAll('_', ' ')}
                                  </span>
                                  <span
                                    className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                                      ev.status === 'success'
                                        ? 'bg-emerald-500/15 text-emerald-300'
                                        : 'bg-rose-500/15 text-rose-300'
                                    }`}
                                  >
                                    {ev.status}
                                  </span>
                                </div>
                                <p className="mt-1 text-xs text-slate-400">{ev.description}</p>
                                <p className="mt-1 text-[10px] text-slate-500">
                                  {formatDate(ev.created_at)} · {ev.service}
                                  {ev.http_status ? ` · HTTP ${ev.http_status}` : ''}
                                </p>
                              </div>
                            ))}
                          </div>
                        </section>
                      </div>
                    </div>
                  ) : null}
                </>
              )}

              {activeTab === 'runtime' && runtimeState && (
                <div className="space-y-5">
                  <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
                    <RuntimeCard
                      title="Suppression List (47xx)"
                      value={`${runtimeState.suppression_list_count} blocked`}
                      detail={runtimeState.suppressed_numbers.join(', ') || 'No suppressed destinations yet'}
                    />
                    <RuntimeCard
                      title="NPA-NXX Number Cache (409)"
                      value={`${Object.keys(runtimeState.provisioned_numbers).length} provisioned`}
                      detail={`Pools: ${Object.entries(runtimeState.number_cache_pools).map(([k, v]) => `${k} (${v})`).join(' · ')}`}
                    />
                    <RuntimeCard
                      title="Multi-Carrier Router (502/56xx)"
                      value={runtimeState.active_carrier}
                      detail={`Backups: ${runtimeState.backup_carriers.join(', ')} · Failovers: ${runtimeState.failover_count}`}
                    />
                    <RuntimeCard
                      title="Token Bucket Queue (429)"
                      value={`${runtimeState.contracted_mps} MPS`}
                      detail={`Tokens: ${runtimeState.bucket_tokens} · Last backoff: ${runtimeState.last_backoff_ms}ms`}
                    />
                    <RuntimeCard
                      title="Circuit Breaker & Balance Cache (503)"
                      value={runtimeState.circuit_breaker.state}
                      detail={`SUB-ACCT-001 Balance: $${((runtimeState.credit_balances_cents['SUB-ACCT-001'] || 0) / 100).toFixed(2)} · Fast-fails: ${runtimeState.circuit_breaker.fast_failed_count}`}
                    />
                    <RuntimeCard
                      title="Async Webhook & Idempotency (504/409)"
                      value={`${runtimeState.webhook_workers} workers · ${runtimeState.webhook_ack_latency_ms}ms ACK`}
                      detail={`Queued: ${runtimeState.webhook_queue_depth} · Receipts: ${runtimeState.idempotency_receipts_count}`}
                    />
                  </div>

                  {/* Pre-Flight & Middleware Normalization Tester */}
                  <section className="rounded-2xl border border-slate-800 bg-[#0d1322] p-5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h3 className="text-sm font-semibold text-white">
                          Pre-Flight Validation & Middleware E.164 Normalization Probe
                        </h3>
                        <p className="mt-0.5 text-xs text-slate-400">
                          Tests strict header injection, E.164 coercion, landline/opt-out lookup, and suppression list blocking before hitting the provider API.
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={() => void handlePreflightTest()}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3 py-2 text-xs font-semibold text-white hover:bg-blue-500"
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        Run Pre-Flight Probe
                      </button>
                    </div>
                    <div className="mt-3 flex flex-wrap gap-3">
                      <input
                        value={rawPhone}
                        onChange={e => setRawPhone(e.target.value)}
                        placeholder="Phone number e.g. (415) 555-0199 or +14155550101"
                        className="min-w-64 flex-1 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white"
                      />
                    </div>
                    {preflightResult && (
                      <pre className="mt-3 overflow-x-auto rounded-xl border border-slate-800 bg-[#060911] p-4 font-mono text-xs text-emerald-300">
                        {JSON.stringify(preflightResult, null, 2)}
                      </pre>
                    )}
                  </section>
                </div>
              )}

              {activeTab === 'ingest' && (
                <section className="rounded-2xl border border-slate-800 bg-[#0d1322] p-5 space-y-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <h3 className="text-sm font-semibold text-white">Production API Error Log Classifier</h3>
                      <p className="mt-0.5 text-xs text-slate-400">
                        Submit any Bandwidth/Telecom HTTP status & provider error code to execute the SRE classification rules live.
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => void handleCustomLogIngest()}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-blue-500"
                    >
                      <Activity className="h-3.5 w-3.5" />
                      Classify & Trigger Tool
                    </button>
                  </div>

                  <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4 text-xs">
                    <label className="block">
                      <span className="text-slate-400">HTTP Status</span>
                      <select
                        value={logHttpStatus}
                        onChange={e => setLogHttpStatus(Number(e.target.value))}
                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 text-white"
                      >
                        {[400, 415, 401, 403, 422, 409, 429, 502, 503, 504].map(code => (
                          <option key={code} value={code}>HTTP {code}</option>
                        ))}
                      </select>
                    </label>
                    <label className="block">
                      <span className="text-slate-400">Provider Error Code</span>
                      <input
                        value={logProviderCode}
                        onChange={e => setLogProviderCode(e.target.value)}
                        placeholder="e.g. 4720, 5601, 9901, 429"
                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 text-white"
                      />
                    </label>
                    <label className="block">
                      <span className="text-slate-400">Endpoint</span>
                      <input
                        value={logEndpoint}
                        onChange={e => setLogEndpoint(e.target.value)}
                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 text-white"
                      />
                    </label>
                    <label className="block">
                      <span className="text-slate-400">Retry-After (s)</span>
                      <input
                        value={logRetryAfter}
                        onChange={e => setLogRetryAfter(e.target.value)}
                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 text-white"
                      />
                    </label>
                  </div>

                  {logIngestResult && (
                    <div className="grid gap-4 lg:grid-cols-2">
                      <div>
                        <p className="mb-1.5 text-[11px] font-semibold uppercase text-blue-400">Strict SRE JSON</p>
                        <pre className="overflow-x-auto rounded-xl border border-slate-800 bg-[#060911] p-4 font-mono text-xs text-blue-200">
                          {JSON.stringify(logIngestResult.sre_output, null, 2)}
                        </pre>
                      </div>
                      <div>
                        <p className="mb-1.5 text-[11px] font-semibold uppercase text-emerald-400">Triggered Tool Telemetry</p>
                        <pre className="overflow-x-auto rounded-xl border border-slate-800 bg-[#060911] p-4 font-mono text-xs text-emerald-300">
                          {JSON.stringify(logIngestResult.execution_details, null, 2)}
                        </pre>
                      </div>
                    </div>
                  )}
                </section>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function RuntimeCard({ title, value, detail }: { title: string; value: string; detail: string }) {
  return (
    <div className="rounded-xl border border-slate-800 bg-[#0d1322] p-4">
      <div className="flex items-center justify-between">
        <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">{title}</p>
        <RefreshCw className="h-3.5 w-3.5 text-slate-600" />
      </div>
      <p className="mt-2 text-base font-bold text-white">{value}</p>
      <p className="mt-1 truncate text-xs text-slate-400" title={detail}>{detail}</p>
    </div>
  );
}
