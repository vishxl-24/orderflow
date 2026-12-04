import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';
import type { Severity, RiskLevel, IncidentStatus, OrderStatus, ServiceStatus } from '../types';

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function parseTimestamp(value: string | null | undefined): Date | null {
  if (!value) return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  const timestamp = trimmed.includes('T')
    ? trimmed
    : trimmed.includes(' ')
      ? trimmed.replace(' ', 'T')
      : `${trimmed}T00:00:00`;
  const hasTimezone = /(?:z|[+-]\d{2}:?\d{2})$/i.test(timestamp);
  const parsed = new Date(hasTimezone ? timestamp : `${timestamp}Z`);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

export function formatDate(date: string | null | undefined): string {
  const parsed = parseTimestamp(date);
  if (!parsed) return '—';
  return parsed.toLocaleString('en-GB', {
    day: '2-digit', month: 'short', year: 'numeric',
    hour: '2-digit', minute: '2-digit',
    hourCycle: 'h23',
  });
}

export function formatDateShort(date: string | null | undefined): string {
  const parsed = parseTimestamp(date);
  if (!parsed) return '—';
  return parsed.toLocaleString('en-GB', {
    day: '2-digit', month: 'short',
    hour: '2-digit', minute: '2-digit',
    hourCycle: 'h23',
  });
}

export function timeAgo(date: string | null | undefined): string {
  const parsed = parseTimestamp(date);
  if (!parsed) return '—';
  const currentTime = Date.now();
  const difference = Math.floor((currentTime - parsed.getTime()) / 1000);
  const elapsed = Math.abs(difference);
  const future = difference < 0;
  const suffix = (amount: number, unit: string) => future ? `in ${amount}${unit}` : `${amount}${unit} ago`;
  if (elapsed < 60) return suffix(elapsed, 's');
  const minutes = Math.floor(elapsed / 60);
  if (minutes < 60) return suffix(minutes, 'm');
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return suffix(hours, 'h');
  return suffix(Math.floor(hours / 24), 'd');
}

export function formatCurrency(amount: number): string {
  return new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'GBP' }).format(amount);
}

export function formatConfidence(confidence: number): string {
  return `${Math.round(confidence * 100)}%`;
}

export function getSeverityColor(severity: Severity): string {
  switch (severity) {
    case 'critical': return 'bg-red-100 text-red-800 border-red-200';
    case 'high': return 'bg-orange-100 text-orange-800 border-orange-200';
    case 'medium': return 'bg-amber-100 text-amber-800 border-amber-200';
    case 'low': return 'bg-green-100 text-green-800 border-green-200';
  }
}

export function getRiskColor(risk: RiskLevel): string {
  switch (risk) {
    case 'high': return 'bg-red-100 text-red-800 border-red-200';
    case 'medium': return 'bg-amber-100 text-amber-800 border-amber-200';
    case 'low': return 'bg-teal-100 text-teal-800 border-teal-200';
  }
}

export function getStatusColor(status: IncidentStatus): string {
  switch (status) {
    case 'open': return 'bg-red-100 text-red-800 border-red-200';
    case 'diagnosing': return 'bg-purple-100 text-purple-800 border-purple-200';
    case 'recovering': return 'bg-blue-100 text-blue-800 border-blue-200';
    case 'pending_approval': return 'bg-amber-100 text-amber-800 border-amber-200';
    case 'investigation_required': return 'bg-orange-100 text-orange-800 border-orange-200';
    case 'investigating': return 'bg-purple-100 text-purple-800 border-purple-200';
    case 'recovery_failed': return 'bg-red-100 text-red-800 border-red-200';
    case 'resolved': return 'bg-teal-100 text-teal-800 border-teal-200';
    case 'escalated': return 'bg-orange-100 text-orange-800 border-orange-200';
  }
}

export function getOrderStatusColor(status: OrderStatus): string {
  switch (status) {
    case 'completed': return 'bg-teal-100 text-teal-800 border-teal-200';
    case 'failed': return 'bg-red-100 text-red-800 border-red-200';
    case 'on_hold': return 'bg-amber-100 text-amber-800 border-amber-200';
    case 'created': return 'bg-slate-100 text-slate-700 border-slate-200';
    default: return 'bg-blue-100 text-blue-800 border-blue-200';
  }
}

export function getServiceStatusColor(status: ServiceStatus): string {
  switch (status) {
    case 'online': return 'bg-teal-100 text-teal-800';
    case 'degraded': return 'bg-amber-100 text-amber-800';
    case 'offline': return 'bg-red-100 text-red-800';
  }
}

export function getServiceStatusDot(status: ServiceStatus): string {
  switch (status) {
    case 'online': return 'bg-teal-500';
    case 'degraded': return 'bg-amber-500';
    case 'offline': return 'bg-red-500';
  }
}

export function getFailureTypeLabel(type: string): string {
  const labels: Record<string, string> = {
    api_error: 'API Error',
    timeout: 'Timeout',
    rate_limit: 'Rate Limit',
    order_delay: 'Order Delay',
    sla_breach: 'SLA Breach',
    missing_event: 'Missing Event',
    payment_uncertainty: 'Payment Uncertainty',
    inventory_rejection: 'Inventory Rejection',
    business_rejection: 'Business Rejection',
    duplicate_order: 'Duplicate Order',
    unknown: 'Unknown',
  };
  return labels[type] || type;
}

export function getStageLabel(stage: string): string {
  const labels: Record<string, string> = {
    created: 'Order Created',
    payment: 'Payment',
    inventory: 'Inventory',
    warehouse: 'Warehouse',
    logistics: 'Logistics',
    provisioning: 'Provisioning',
    completed: 'Completed',
    failed: 'Failed',
    on_hold: 'On Hold',
  };
  return labels[stage] || stage;
}

export const ORDER_STAGES = [
  'created',
  'payment',
  'inventory',
  'warehouse',
  'logistics',
  'provisioning',
  'completed',
];

export const SERVICES = ['OMS', 'Payment', 'Inventory', 'Warehouse', 'Logistics', 'Provisioning'];

export const PRODUCTS = [
  { name: 'Broadband Starter', price: 29.99, type: 'subscription' },
  { name: 'Broadband Premium', price: 49.99, type: 'subscription' },
  { name: 'Wi-Fi Router', price: 79.99, type: 'one-time' },
  { name: 'Smart Home Bundle', price: 149.99, type: 'one-time' },
  { name: 'Fibre Booster', price: 19.99, type: 'subscription' },
];

export const ADDRESSES = [
  '12 Baker Street, London, NW1 6XE',
  '45 Rose Lane, Manchester, M1 2AB',
  '78 Victoria Road, Birmingham, B1 3CD',
  '23 High Street, Edinburgh, EH1 1YZ',
  '9 Broad Walk, Bristol, BS1 4EF',
  '31 Station Road, Leeds, LS1 5GH',
  '56 Church Lane, Liverpool, L1 6IJ',
  '14 Park Avenue, Cardiff, CF10 3KL',
];
