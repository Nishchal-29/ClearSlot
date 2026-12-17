import { AlertCircle, CheckCircle2, CircleHelp, Clock3 } from 'lucide-react';
import type { EvidenceStatus, FreshnessStatus } from '../types/api';

export function EvidenceBadge({ status }: { status: EvidenceStatus }) {
  const config = {
    good_coverage: { label: 'Good local coverage', className: 'status-good', icon: CheckCircle2 },
    limited_coverage: { label: 'Limited coverage', className: 'status-limited', icon: Clock3 },
    insufficient_data: { label: 'Insufficient information', className: 'status-poor', icon: AlertCircle },
  }[status];
  const Icon = config.icon;
  return <span className={`status-badge ${config.className}`}><Icon size={14} />{config.label}</span>;
}

export function FreshnessBadge({ status }: { status: FreshnessStatus }) {
  const config = {
    recent: { label: 'Recent', className: 'freshness-recent' },
    aging: { label: 'Getting old', className: 'freshness-aging' },
    stale: { label: 'Stale', className: 'freshness-stale' },
  }[status];
  return <span className={`freshness-badge ${config.className}`}><span />{config.label}</span>;
}

export function SourceBadge({ source }: { source: 'live' | 'sample' }) {
  return source === 'live'
    ? <span className="source-badge source-live"><span />Live information</span>
    : <span className="source-badge source-sample"><CircleHelp size={13} />Sample preview</span>;
}

export function formatAge(minutes: number | null): string {
  if (minutes === null || !Number.isFinite(minutes)) return 'Not reported';
  if (minutes < 1) return 'Just now';
  if (minutes < 60) return `${Math.round(minutes)} min ago`;
  const hours = Math.floor(minutes / 60);
  const remainder = Math.round(minutes % 60);
  return remainder ? `${hours}h ${remainder}m ago` : `${hours}h ago`;
}

export function formatObservedAge(lastReportedAt: string | null, fallbackMinutes: number | null): string {
  if (lastReportedAt) {
    const timestamp = new Date(lastReportedAt).getTime();
    if (!Number.isNaN(timestamp)) return formatAge(Math.max(0, (Date.now() - timestamp) / 60000));
  }
  return formatAge(fallbackMinutes);
}

export function formatDateTime(value: string | null): string {
  if (!value) return 'Not available';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return 'Not available';
  return date.toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Kolkata' });
}
