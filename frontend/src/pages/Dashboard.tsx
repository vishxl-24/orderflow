import React, { useEffect, useState, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Package, ArrowRight, AlertTriangle, CheckCircle, Clock, TrendingUp,
  RefreshCw, Play, ExternalLink,
} from 'lucide-react';
import {
  PieChart, Pie, Cell, BarChart, Bar, AreaChart, Area,
  XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer,
} from 'recharts';
import {
  StatCard, Card, CardHeader, CardTitle, CardContent, Badge, Button,
  Spinner, Modal, Alert, useToast,
} from '../components/ui';
import { dashboardApi, simulationApi } from '../services/api';
import type {
  DashboardMetrics, OrderHealthData, FailureDistribution,
  RecoveryAnalytics, Incident, ServiceHealth, DemoState,
} from '../types';
import { getStatusColor, getSeverityColor, getFailureTypeLabel, timeAgo } from '../utils';

const PIE_COLORS = {
  healthy: '#0d9488',
  at_risk: '#d97706',
  failed: '#dc2626',
  intervention_required: '#7c3aed',
};

export default function Dashboard() {
  const navigate = useNavigate();
  const { show, ToastComponent } = useToast();

  const [metrics, setMetrics] = useState<DashboardMetrics | null>(null);
  const [orderHealth, setOrderHealth] = useState<OrderHealthData | null>(null);
  const [failureDist, setFailureDist] = useState<FailureDistribution[]>([]);
  const [serviceHealth, setServiceHealth] = useState<ServiceHealth[]>([]);
  const [recoveryAnalytics, setRecoveryAnalytics] = useState<RecoveryAnalytics | null>(null);
  const [recentIncidents, setRecentIncidents] = useState<Incident[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [demoOpen, setDemoOpen] = useState(false);
  const [demoState, setDemoState] = useState<DemoState | null>(null);
  const [demoRunning, setDemoRunning] = useState(false);

  const loadAll = useCallback(async () => {
    try {
      const [m, oh, fd, sh, ra, ri] = await Promise.all([
        dashboardApi.getMetrics(),
        dashboardApi.getOrderHealth(),
        dashboardApi.getFailureDistribution(),
        dashboardApi.getServiceHealth(),
        dashboardApi.getRecoveryAnalytics(),
        dashboardApi.getRecentIncidents(),
      ]);
      setMetrics(m);
      setOrderHealth(oh);
      setFailureDist(fd);
      setServiceHealth(sh);
      setRecoveryAnalytics(ra);
      setRecentIncidents(ri);
      setError(null);
    } catch {
      setError('Failed to load dashboard data. Retrying...');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
    const interval = setInterval(loadAll, 30000);
    return () => clearInterval(interval);
  }, [loadAll]);

  // Demo polling
  useEffect(() => {
    if (!demoRunning) return;
    const poll = setInterval(async () => {
      try {
        const state = await simulationApi.getDemoStatus();
        setDemoState(state);
        if (state.status === 'completed' || state.status === 'failed') {
          setDemoRunning(false);
        }
      } catch {}
    }, 2000);
    return () => clearInterval(poll);
  }, [demoRunning]);

  const handleRunDemo = async () => {
    setDemoOpen(true);
    setDemoRunning(true);
    try {
      const state = await simulationApi.runDemo();
      setDemoState(state);
    } catch {
      show('Failed to start demo', 'error');
      setDemoRunning(false);
    }
  };

  const healthPieData = orderHealth
    ? [
        { name: 'Healthy', value: orderHealth.healthy, color: PIE_COLORS.healthy },
        { name: 'At Risk', value: orderHealth.at_risk, color: PIE_COLORS.at_risk },
        { name: 'Failed', value: orderHealth.failed, color: PIE_COLORS.failed },
        { name: 'Intervention', value: orderHealth.intervention_required, color: PIE_COLORS.intervention_required },
      ]
    : [];

  const stepIcon = (status: DemoState['steps'][0]['status']) => {
    if (status === 'completed') return <span className="text-teal-500">✓</span>;
    if (status === 'running') return <Spinner className="w-3 h-3 text-purple-500" />;
    if (status === 'failed') return <span className="text-red-500">✗</span>;
    return <span className="text-slate-300">○</span>;
  };

  return (
    <div className="p-6 space-y-6">
      {ToastComponent}

      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-slate-800">Executive Dashboard</h1>
          <p className="text-sm text-slate-500 mt-0.5">Real-time order intelligence & recovery monitoring</p>
        </div>
        <div className="flex gap-3">
          <Button variant="outline" size="sm" icon={<RefreshCw className="w-3.5 h-3.5" />} onClick={loadAll}>
            Refresh
          </Button>
          <Button
            size="lg"
            onClick={handleRunDemo}
            loading={demoRunning}
            icon={<Play className="w-4 h-4" />}
            className="bg-gradient-to-r from-purple-600 to-purple-700 shadow-md"
          >
            🎯 Run Sentinel Demo
          </Button>
        </div>
      </div>

      {error && <Alert type="warning">{error}</Alert>}

      {/* KPI Row */}
      {loading ? (
        <div className="grid grid-cols-6 gap-4">
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="h-24 bg-slate-100 animate-pulse rounded-xl" />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4">
          <StatCard title="Total Orders" value={metrics?.total_orders ?? 0} icon={<Package className="w-4 h-4" />} color="purple" />
          <StatCard title="Processing" value={metrics?.orders_processing ?? 0} icon={<ArrowRight className="w-4 h-4" />} color="blue" />
          <StatCard title="Active Incidents" value={metrics?.active_incidents ?? 0} icon={<AlertTriangle className="w-4 h-4" />} color="red" />
          <StatCard title="Auto Recovered" value={metrics?.auto_recovered ?? 0} icon={<CheckCircle className="w-4 h-4" />} color="teal" />
          <StatCard title="Pending Approval" value={metrics?.pending_approval ?? 0} icon={<Clock className="w-4 h-4" />} color="amber" />
          <StatCard
            title="Recovery Rate"
            value={`${Math.round((metrics?.recovery_success_rate ?? 0) * 100)}%`}
            icon={<TrendingUp className="w-4 h-4" />}
            color="teal"
          />
        </div>
      )}

      {/* Row 2: 3 columns */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Order Health Pie */}
        <Card>
          <CardHeader><CardTitle>Order Health</CardTitle></CardHeader>
          <CardContent>
            {orderHealth ? (
              <>
                <ResponsiveContainer width="100%" height={200}>
                  <PieChart>
                    <Pie data={healthPieData} cx="50%" cy="50%" innerRadius={55} outerRadius={85} paddingAngle={3} dataKey="value">
                      {healthPieData.map((entry, i) => (
                        <Cell key={i} fill={entry.color} />
                      ))}
                    </Pie>
                    <Tooltip />
                  </PieChart>
                </ResponsiveContainer>
                <div className="grid grid-cols-2 gap-2 mt-2">
                  {healthPieData.map(d => (
                    <div key={d.name} className="flex items-center gap-1.5">
                      <span className="w-2.5 h-2.5 rounded-full flex-shrink-0" style={{ background: d.color }} />
                      <span className="text-xs text-slate-600">{d.name}: <strong>{d.value}</strong></span>
                    </div>
                  ))}
                </div>
              </>
            ) : (
              <div className="h-48 flex items-center justify-center"><Spinner className="w-6 h-6 text-purple-500" /></div>
            )}
          </CardContent>
        </Card>

        {/* Failure Distribution Bar */}
        <Card>
          <CardHeader><CardTitle>Failure Distribution</CardTitle></CardHeader>
          <CardContent>
            {failureDist.length > 0 ? (
              <ResponsiveContainer width="100%" height={240}>
                <BarChart data={failureDist} margin={{ top: 4, right: 8, left: -20, bottom: 40 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" />
                  <XAxis dataKey="name" tick={{ fontSize: 10 }} angle={-35} textAnchor="end" />
                  <YAxis tick={{ fontSize: 10 }} />
                  <Tooltip />
                  <Bar dataKey="value" radius={[4, 4, 0, 0]}>
                    {failureDist.map((entry, i) => (
                      <Cell key={i} fill={entry.color || '#7c3aed'} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-48 flex items-center justify-center"><Spinner className="w-6 h-6 text-purple-500" /></div>
            )}
          </CardContent>
        </Card>

        {/* System Health */}
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle>System Health</CardTitle>
              <Button variant="ghost" size="sm" icon={<RefreshCw className="w-3 h-3" />} onClick={loadAll}>
                Refresh
              </Button>
            </div>
          </CardHeader>
          <CardContent className="space-y-3">
            {serviceHealth.length > 0 ? serviceHealth.map(s => (
              <div key={s.id} className="flex items-center justify-between">
                <div className="flex items-center gap-2 min-w-0">
                  <span className={`w-2 h-2 rounded-full flex-shrink-0 ${
                    s.status === 'online' ? 'bg-teal-500 animate-pulse' :
                    s.status === 'degraded' ? 'bg-amber-500' : 'bg-red-500'
                  }`} />
                  <span className="text-xs font-medium text-slate-700 truncate">{s.service_name}</span>
                </div>
                <div className="flex items-center gap-2 text-xs text-slate-500 flex-shrink-0">
                  <span>{s.response_time_ms}ms</span>
                  <span className={`${s.error_rate > 0.1 ? 'text-red-500' : 'text-teal-600'}`}>
                    {(s.error_rate * 100).toFixed(1)}% err
                  </span>
                  <Badge className={
                    s.status === 'online' ? 'bg-teal-100 text-teal-700 border-teal-200' :
                    s.status === 'degraded' ? 'bg-amber-100 text-amber-700 border-amber-200' :
                    'bg-red-100 text-red-700 border-red-200'
                  }>
                    {s.status}
                  </Badge>
                </div>
              </div>
            )) : (
              <div className="space-y-3">{Array.from({ length: 5 }).map((_, i) => (
                <div key={i} className="h-6 bg-slate-100 animate-pulse rounded" />
              ))}</div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Row 3: 2-col + 1-col */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Recovery Analytics */}
        <Card className="lg:col-span-2">
          <CardHeader><CardTitle>Recovery Analytics Trend</CardTitle></CardHeader>
          <CardContent>
            {recoveryAnalytics?.trend?.length ? (
              <ResponsiveContainer width="100%" height={220}>
                <AreaChart data={recoveryAnalytics.trend} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
                  <defs>
                    <linearGradient id="gAuto" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#0d9488" stopOpacity={0.3} />
                      <stop offset="95%" stopColor="#0d9488" stopOpacity={0} />
                    </linearGradient>
                    <linearGradient id="gHuman" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#7c3aed" stopOpacity={0.3} />
                      <stop offset="95%" stopColor="#7c3aed" stopOpacity={0} />
                    </linearGradient>
                    <linearGradient id="gEsc" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#dc2626" stopOpacity={0.3} />
                      <stop offset="95%" stopColor="#dc2626" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" />
                  <XAxis dataKey="date" tick={{ fontSize: 10 }} />
                  <YAxis tick={{ fontSize: 10 }} />
                  <Tooltip />
                  <Legend />
                  <Area type="monotone" dataKey="auto" name="Auto Recovered" stroke="#0d9488" fill="url(#gAuto)" />
                  <Area type="monotone" dataKey="human" name="Human Assisted" stroke="#7c3aed" fill="url(#gHuman)" />
                  <Area type="monotone" dataKey="escalated" name="Escalated" stroke="#dc2626" fill="url(#gEsc)" />
                </AreaChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-48 flex items-center justify-center"><Spinner className="w-6 h-6 text-purple-500" /></div>
            )}
          </CardContent>
        </Card>

        {/* Recent Incidents */}
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle>Recent Incidents</CardTitle>
              <button onClick={() => navigate('/incidents')} className="text-xs text-purple-600 hover:underline flex items-center gap-1">
                View All <ExternalLink className="w-3 h-3" />
              </button>
            </div>
          </CardHeader>
          <CardContent className="p-0">
            {recentIncidents.length > 0 ? (
              <div className="divide-y divide-slate-100">
                {recentIncidents.slice(0, 6).map(incident => (
                  <div
                    key={incident.id}
                    className="px-5 py-3 hover:bg-slate-50 cursor-pointer transition-colors"
                    onClick={() => navigate('/incidents')}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-mono text-slate-600">{incident.incident_number}</span>
                      <div className="flex gap-1">
                        <Badge className={getSeverityColor(incident.severity)}>{incident.severity}</Badge>
                        <Badge className={getStatusColor(incident.status)}>{incident.status}</Badge>
                      </div>
                    </div>
                    <p className="text-xs text-slate-500 mt-0.5 truncate">{getFailureTypeLabel(incident.failure_type)}</p>
                    <p className="text-xs text-slate-400 mt-0.5">{timeAgo(incident.created_at)}</p>
                  </div>
                ))}
              </div>
            ) : (
              <div className="p-5 text-center text-xs text-slate-400">No recent incidents</div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Demo Modal */}
      <Modal open={demoOpen} onClose={() => { setDemoOpen(false); setDemoState(null); }} title="🎯 Sentinel Demo" size="lg">
        {!demoState ? (
          <div className="flex flex-col items-center py-8 gap-3">
            <Spinner className="w-8 h-8 text-purple-500" />
            <p className="text-sm text-slate-500">Starting demo scenario...</p>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="flex items-center gap-3">
              <div className={`px-3 py-1 rounded-full text-xs font-medium ${
                demoState.status === 'completed' ? 'bg-teal-100 text-teal-700' :
                demoState.status === 'running' ? 'bg-purple-100 text-purple-700' :
                demoState.status === 'failed' ? 'bg-red-100 text-red-700' :
                'bg-slate-100 text-slate-600'
              }`}>
                {demoState.status.toUpperCase()}
              </div>
              {demoRunning && <Spinner className="w-4 h-4 text-purple-500" />}
            </div>

            <div className="space-y-2">
              {(demoState.steps || []).map(step => (
                <div
                  key={step.step}
                  className={`flex gap-3 p-3 rounded-lg border transition-all ${
                    step.status === 'running' ? 'border-purple-200 bg-purple-50' :
                    step.status === 'completed' ? 'border-teal-100 bg-teal-50' :
                    step.status === 'failed' ? 'border-red-100 bg-red-50' :
                    'border-slate-100 bg-white'
                  }`}
                >
                  <div className="flex-shrink-0 w-5 flex items-start justify-center mt-0.5">
                    {stepIcon(step.status)}
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-semibold text-slate-700">Step {step.step}: {step.title}</span>
                    </div>
                    <p className="text-xs text-slate-500 mt-0.5">{step.description}</p>
                  </div>
                </div>
              ))}
            </div>

            {demoState.status === 'completed' && (
              <div className="mt-4 p-4 bg-teal-50 border border-teal-200 rounded-xl">
                <h4 className="text-sm font-semibold text-teal-800 mb-3">✅ Demo Complete — Summary</h4>
                <div className="space-y-1.5">
                  {[
                    'Failure detected',
                    'Root cause identified',
                    'Recovery action taken',
                    'Human intervention: No',
                    'Outcome verified',
                  ].map(item => (
                    <div key={item} className="flex items-center gap-2 text-xs text-teal-700">
                      <CheckCircle className="w-3.5 h-3.5 flex-shrink-0" />
                      <span>{item}</span>
                    </div>
                  ))}
                </div>
                <div className="mt-3 flex gap-2">
                  {demoState.incident_id && (
                    <Button size="sm" variant="success" onClick={() => { setDemoOpen(false); navigate('/incidents'); }}>
                      View Incident
                    </Button>
                  )}
                  <Button size="sm" variant="outline" onClick={() => { setDemoOpen(false); setDemoState(null); }}>
                    Close
                  </Button>
                </div>
              </div>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}
