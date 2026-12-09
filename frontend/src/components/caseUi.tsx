import { ReactNode } from 'react';
import type { AgentFinding, AgentStatus, Severity } from '../types/cases';
import { cx, Tag } from './ui';

const SEVERITY_TONE: Record<Severity, 'block' | 'review' | 'neutral' | 'allow'> = {
  critical: 'block',
  high: 'block',
  medium: 'review',
  low: 'neutral',
};

export function SeverityTag({ severity }: { severity: Severity }) {
  return (
    <Tag tone={SEVERITY_TONE[severity]} outline={severity === 'high'}>
      {severity.charAt(0).toUpperCase() + severity.slice(1)}
    </Tag>
  );
}

export function StatusTag({ status }: { status: string }) {
  const label = status.replace('_', ' ');
  return <Tag tone={status === 'resolved' ? 'allow' : status === 'under_review' ? 'zombie' : 'neutral'}>{label.charAt(0).toUpperCase() + label.slice(1)}</Tag>;
}

const STRENGTH_CLASS: Record<AgentFinding['strength'], string> = {
  strong: 'bg-block',
  moderate: 'bg-review',
  weak: 'bg-ink-subtle',
  context: 'bg-accent',
};

export function StrengthDot({ strength }: { strength: AgentFinding['strength'] }) {
  return <span aria-label={`${strength} evidence`} title={`${strength} evidence`} className={cx('mt-1.5 inline-block h-2 w-2 shrink-0 rounded-full', STRENGTH_CLASS[strength])} />;
}

export const AGENT_STATUS_STYLE: Record<AgentStatus, { ring: string; text: string; label: string }> = {
  running: { ring: 'stroke-accent', text: 'text-accent', label: 'Running' },
  completed: { ring: 'stroke-allow', text: 'text-allow', label: 'Completed' },
  abstained: { ring: 'stroke-review', text: 'text-review', label: 'Abstained' },
  failed: { ring: 'stroke-block', text: 'text-block', label: 'Failed' },
  cancelled: { ring: 'stroke-ink-subtle', text: 'text-ink-subtle', label: 'Cancelled' },
};

export function Label({ children }: { children: ReactNode }) {
  return <p className="text-[11px] font-medium uppercase tracking-wide text-ink-subtle">{children}</p>;
}

export function money(amount: number | null | undefined, currency?: string | null): string {
  if (amount === null || amount === undefined) return 'Amount unknown';
  const symbol = currency === 'INR' || !currency ? '₹' : `${currency} `;
  return `${symbol}${amount.toLocaleString('en-IN', { maximumFractionDigits: 2 })}`;
}

export function ago(epochSeconds: number | null | undefined): string {
  if (!epochSeconds) return '–';
  const s = Math.max(0, Math.round(Date.now() / 1000 - epochSeconds));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

export function humanize(value: string | null | undefined): string {
  if (!value) return '–';
  const t = value.replace(/_/g, ' ').toLowerCase();
  return t.charAt(0).toUpperCase() + t.slice(1);
}
