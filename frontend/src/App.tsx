import React, { useState, useEffect } from 'react';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import { Layout } from './components/layout/Sidebar';
import { approvalsApi, incidentsApi, investigationsApi } from './services/api';

// Lazy-loaded pages
const Dashboard = React.lazy(() => import('./pages/Dashboard'));
const OperationsPage = React.lazy(() => import('./pages/Operations'));
const FailureLab = React.lazy(() => import('./pages/FailureLab'));

function AppLoader() {
  return (
    <div className="flex items-center justify-center h-64">
      <div className="flex flex-col items-center gap-3">
        <div className="w-8 h-8 border-2 border-purple-600 border-t-transparent rounded-full animate-spin" />
        <p className="text-xs text-slate-500">Loading…</p>
      </div>
    </div>
  );
}

export default function App() {
  const [pendingApprovals, setPendingApprovals] = useState(0);
  const [activeIncidents, setActiveIncidents] = useState(0);
  const [openInvestigations, setOpenInvestigations] = useState(0);

  useEffect(() => {
    const refresh = () => {
      approvalsApi.list().then(a => setPendingApprovals(a.filter(x => x.status === 'pending').length)).catch(() => {});
      incidentsApi.list().then(i => setActiveIncidents(i.filter(x => x.status !== 'resolved').length)).catch(() => {});
      investigationsApi.list('all').then(tasks => setOpenInvestigations(tasks.filter(task => task.status !== 'completed').length)).catch(() => {});
    };
    refresh();
    const id = setInterval(refresh, 15000);
    return () => clearInterval(id);
  }, []);

  return (
    <BrowserRouter>
      <Layout pendingApprovals={pendingApprovals} activeIncidents={activeIncidents} openInvestigations={openInvestigations}>
        <React.Suspense fallback={<AppLoader />}>
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/simulator" element={<OperationsPage view="simulator" />} />
            <Route path="/failure-lab" element={<FailureLab />} />
            <Route path="/orders" element={<OperationsPage view="orders" />} />
            <Route path="/incidents" element={<OperationsPage view="incidents" />} />
            <Route path="/diagnosis" element={<OperationsPage view="diagnosis" />} />
            <Route path="/diagnosis/:incidentId" element={<OperationsPage view="diagnosis" />} />
            <Route path="/resolution" element={<OperationsPage view="resolution" />} />
            <Route path="/resolution/:incidentId" element={<OperationsPage view="resolution" />} />
            <Route path="/approvals" element={<OperationsPage view="approvals" />} />
            <Route path="/investigations" element={<OperationsPage view="investigations" />} />
            <Route path="/audit" element={<OperationsPage view="audit" />} />
            <Route path="/policies" element={<OperationsPage view="policies" />} />
          </Routes>
        </React.Suspense>
      </Layout>
    </BrowserRouter>
  );
}
