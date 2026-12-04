import { NavLink, useLocation } from 'react-router-dom';
import { cn } from '../../utils';
import {
  LayoutDashboard, ShoppingCart, FlaskConical, Package,
  AlertTriangle, Brain, Wrench, CheckSquare, BookOpen,
  Settings, Shield, ChevronRight,
  ClipboardList,
} from 'lucide-react';

const navItems = [
  { path: '/', label: 'Dashboard', icon: LayoutDashboard },
  { path: '/simulator', label: 'Order Simulator', icon: ShoppingCart },
  { path: '/failure-lab', label: 'Failure Lab', icon: FlaskConical },
  { path: '/orders', label: 'Orders', icon: Package },
  { path: '/incidents', label: 'Incidents', icon: AlertTriangle },
  { path: '/diagnosis', label: 'AI Diagnosis', icon: Brain },
  { path: '/resolution', label: 'Resolution Center', icon: Wrench },
  { path: '/approvals', label: 'Approvals', icon: CheckSquare },
  { path: '/investigations', label: 'Investigations', icon: ClipboardList },
  { path: '/audit', label: 'Audit & Learning', icon: BookOpen },
  { path: '/policies', label: 'Policies', icon: Settings },
];

interface SidebarProps {
  pendingApprovals?: number;
  activeIncidents?: number;
  openInvestigations?: number;
}

export function Sidebar({ pendingApprovals = 0, activeIncidents = 0, openInvestigations = 0 }: SidebarProps) {
  const location = useLocation();

  return (
    <aside className="fixed left-0 top-0 h-screen w-56 bg-white border-r border-slate-200 flex flex-col z-30">
      {/* Logo */}
      <div className="px-4 py-4 border-b border-slate-100">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-purple-600 flex items-center justify-center flex-shrink-0">
            <Shield className="w-4 h-4 text-white" />
          </div>
          <div>
            <p className="text-xs font-bold text-purple-700 leading-none tracking-wide">ORDERFLOW</p>
            <p className="text-xs font-bold text-slate-800 leading-none tracking-wide">SENTINEL</p>
          </div>
        </div>
        <div className="mt-2 flex items-center gap-1.5">
          <div className="w-1.5 h-1.5 rounded-full bg-teal-500 animate-pulse" />
          <span className="text-xs text-slate-400">System Active</span>
        </div>
      </div>

      {/* Navigation */}
      <nav className="flex-1 px-2.5 py-3 overflow-y-auto">
        <div className="space-y-0.5">
          {navItems.map(item => {
            const Icon = item.icon;
            const isActive = location.pathname === item.path ||
              (item.path !== '/' && location.pathname.startsWith(item.path));
            const badge = item.path === '/approvals' ? pendingApprovals :
              item.path === '/incidents' ? activeIncidents :
              item.path === '/investigations' ? openInvestigations : 0;

            return (
              <NavLink
                key={item.path}
                to={item.path}
                className={cn(
                  'flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition-all group',
                  isActive
                    ? 'bg-purple-50 text-purple-700 font-medium'
                    : 'text-slate-500 hover:text-slate-800 hover:bg-slate-50'
                )}
              >
                <Icon className={cn(
                  'w-4 h-4 flex-shrink-0',
                  isActive ? 'text-purple-600' : 'text-slate-400 group-hover:text-slate-600'
                )} />
                <span className="flex-1 truncate">{item.label}</span>
                {badge > 0 && (
                  <span className={cn(
                    'text-xs px-1.5 py-0.5 rounded-full font-semibold',
                    isActive ? 'bg-purple-100 text-purple-700' : 'bg-slate-100 text-slate-500'
                  )}>
                    {badge}
                  </span>
                )}
                {isActive && <ChevronRight className="w-3 h-3 text-purple-400 flex-shrink-0" />}
              </NavLink>
            );
          })}
        </div>
      </nav>

      {/* Footer */}
      <div className="px-4 py-3 border-t border-slate-100">
        <div className="text-xs text-slate-400">
          <p className="font-medium text-slate-500">OrderFlow Sentinel</p>
          <p>Demo v1.0 · Rule-based AI</p>
        </div>
      </div>
    </aside>
  );
}

// ─── Main Layout ────────────────────────────────────────────────────────────
interface LayoutProps {
  children: React.ReactNode;
  pendingApprovals?: number;
  activeIncidents?: number;
  openInvestigations?: number;
}

export function Layout({ children, pendingApprovals, activeIncidents, openInvestigations }: LayoutProps) {
  return (
    <div className="min-h-screen bg-slate-50">
      <Sidebar pendingApprovals={pendingApprovals} activeIncidents={activeIncidents} openInvestigations={openInvestigations} />
      <main className="ml-56 min-h-screen">
        {children}
      </main>
    </div>
  );
}

// ─── Page Header ────────────────────────────────────────────────────────────
interface PageHeaderProps {
  title: string;
  subtitle?: string;
  action?: React.ReactNode;
  icon?: React.ReactNode;
}
export function PageHeader({ title, subtitle, action, icon }: PageHeaderProps) {
  return (
    <div className="bg-white border-b border-slate-200 px-6 py-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          {icon && (
            <div className="w-8 h-8 rounded-lg bg-purple-50 border border-purple-100 flex items-center justify-center text-purple-600">
              {icon}
            </div>
          )}
          <div>
            <h1 className="text-base font-semibold text-slate-800">{title}</h1>
            {subtitle && <p className="text-xs text-slate-500">{subtitle}</p>}
          </div>
        </div>
        {action}
      </div>
    </div>
  );
}
