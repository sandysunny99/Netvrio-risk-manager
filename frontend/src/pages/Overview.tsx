import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';
import { useLive } from '../hooks/LiveContext';
import { getAuditStats, getIntelStatus, listAgentRuns, listCases } from '../services/api';
import type { AuditStats, IntelStatus } from '../types/api';
import type { CaseCounts, CaseSummary, RunSummary } from '../types/cases';
import { computeMetrics } from '../utils/liveMetrics';
import { DecisionTimeline, RiskHistogram, TimelineLegend } from '../components/LiveCharts';
import { ago, humanize, money, SeverityTag } from '../components/caseUi';
import { cx, DecisionTag, PageHeader, Panel, PanelHeader, Tag } from '../components/ui';

function Stat({ label, value, tone, hint }: { label: string; value: string | number; tone?: string; hint?: string }) {
  return (
    <div className="min-w-[130px] flex-1 px-4 py-3">
      <p className="text-xs text-ink-subtle">{label}</p>
      <p className={cx('font-mono text-2xl tabular-nums', tone ?? 'text-ink')}>{value}</p>
      {hint && <p className="text-xs text-ink-subtle">{hint}</p>}
    </div>
  );
}

export default function Overview() {
  const { events, state } = useLive();
  const [now, setNow] = useState(() => Date.now());
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [counts, setCounts] = useState<CaseCounts | null>(null);
  const [audit, setAudit] = useState<AuditStats | null>(null);
  const [intel, setIntel] = useState<IntelStatus | null>(null);
  const [runs, setRuns] = useState<RunSummary[]>([]);

  useEffect(() => {
    const load = () => {
      listCases({ limit: 100 }).then((r) => { setCases(r.items); setCounts(r.counts); }).catch(() => undefined);
      getAuditStats().then(setAudit).catch(() => undefined);
      getIntelStatus().then(setIntel).catch(() => undefined);
      listAgentRuns(10).then((r) => setRuns(r.items)).catch(() => undefined);
      setNow(Date.now());
    };
    load();
    const id = window.setInterval(load, 5000);
    return () => window.clearInterval(id);
  }, []);

  const m = useMemo(() => computeMetrics(events, now), [events, now]);
  const active = cases.filter((c) => c.status !== 'resolved');
  const urgent = [...active].sort((a, b) => ['critical', 'high', 'medium', 'low'].indexOf(a.severity) - ['critical', 'high', 'medium', 'low'].indexOf(b.severity) || b.created_at - a.created_at).slice(0, 6);
  const uninvestigated = active.filter((c) => c.status === 'open').length;
  const sources = intel?.sources ?? [];
  const healthy = sources.filter((s) => s.enabled && !s.last_error && !s.stale && s.indicators > 0).length;
  const enabled = sources.filter((s) => s.enabled).length;

  return (
    <div className="space-y-4">
      <PageHeader
        title="Intelligence overview"
        description="What needs a human now, and whether the system can be trusted right now. Every number is computed from recorded events, cases and runs."
      />

      {/* The one decision first */}
      <Panel className="flex flex-wrap items-center gap-4 border-accent/40 bg-accent-soft px-5 py-4">
        <div className="flex-1">
          <p className="text-xs uppercase tracking-wide text-accent">Next decision</p>
          {urgent[0] ? (
            <p className="mt-1 text-base text-ink">
              {humanize(urgent[0].severity)} case: <span className="font-mono">{money(urgent[0].amount, urgent[0].currency)}</span>, {urgent[0].headline}
              <span className="text-ink-subtle"> · {ago(urgent[0].created_at)}</span>
            </p>
          ) : (
            <p className="mt-1 text-base text-ink">No open cases. Nothing is waiting on you.</p>
          )}
        </div>
        {urgent[0] && (
          <Link to={`/investigations?case=${urgent[0].case_id}`} className="flex items-center gap-1.5 rounded border border-accent/60 px-3 py-1.5 text-sm text-ink hover:bg-accent-soft">
            Open case <ArrowRight className="h-4 w-4" aria-hidden />
          </Link>
        )}
      </Panel>

      <Panel className="flex flex-wrap divide-x divide-line">
        <Stat label="Throughput" value={`${m.tps.toFixed(1)}/s`} hint={state === 'live' ? 'stream live' : humanize(state)} tone={state === 'live' ? 'text-ink' : 'text-review'} />
        <Stat label="Review backlog" value={active.length} tone={active.length ? 'text-review' : 'text-ink'} hint={`${uninvestigated} not investigated`} />
        <Stat label="Critical / high" value={(counts?.by_severity.critical ?? 0) + (counts?.by_severity.high ?? 0)} tone="text-block" />
        <Stat label="Confirmed fraud" value={counts?.by_outcome.confirmed_fraud ?? 0} hint={`${counts?.by_outcome.legitimate ?? 0} legitimate`} />
        <Stat label="Approval rate" value={m.approvalRate === null ? '–' : `${m.approvalRate.toFixed(1)}%`} hint="last 3 min" />
        <Stat label="Pipeline p95" value={m.p95 === null ? '–' : `${m.p95.toFixed(0)} ms`} />
      </Panel>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
        <Panel>
          <PanelHeader title="Recent critical cases" subtitle="Highest severity first" action={<Link to="/investigations" className="text-xs text-accent hover:underline">All cases</Link>} />
          {urgent.length === 0 ? <p className="px-4 py-6 text-sm text-ink-subtle">No active cases.</p> : (
            <ul>
              {urgent.map((c) => (
                <li key={c.case_id}>
                  <Link to={`/investigations?case=${c.case_id}`} className="flex items-center gap-3 border-b border-line/60 px-4 py-2.5 text-sm hover:bg-raised">
                    <SeverityTag severity={c.severity} />
                    <span className="w-28 font-mono tabular-nums text-ink">{money(c.amount, c.currency)}</span>
                    <span className="min-w-0 flex-1 truncate text-ink-muted">{c.headline}</span>
                    <DecisionTag decision={c.decision} />
                    <span className="w-16 text-right font-mono text-xs text-ink-subtle">{ago(c.created_at)}</span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <div className="space-y-4">
          <Panel>
            <PanelHeader title="Agent activity" subtitle="Recorded investigation runs" action={<Link to="/agentic" className="text-xs text-accent hover:underline">Open</Link>} />
            {runs.length === 0 ? <p className="px-4 py-4 text-sm text-ink-subtle">No runs yet.</p> : (
              <ul>
                {runs.slice(0, 5).map((r) => (
                  <li key={r.run_id}>
                    <Link to={`/agentic?run=${r.run_id}`} className="flex items-center gap-3 border-b border-line/60 px-4 py-2 text-sm hover:bg-raised">
                      <span className="flex w-24 gap-0.5">
                        {r.agents.map((a) => <span key={a.agent} className={cx('h-2 flex-1 rounded-sm', a.status === 'completed' ? 'bg-allow' : a.status === 'failed' ? 'bg-block' : a.status === 'abstained' ? 'bg-review' : 'bg-line-strong')} />)}
                      </span>
                      <span className="flex-1 text-ink-muted">{humanize(r.disposition)}</span>
                      <span className="font-mono text-xs text-ink-subtle">{ago(r.started_at)}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
          <Panel>
            <PanelHeader title="System status" />
            <ul className="divide-y divide-line/60 text-sm">
              <li className="flex items-center justify-between px-4 py-2"><span className="text-ink-muted">Event stream</span><Tag tone={state === 'live' ? 'allow' : 'review'}>{humanize(state)}</Tag></li>
              <li className="flex items-center justify-between px-4 py-2"><span className="text-ink-muted">Audit chain</span><Tag tone={audit?.chain_verified ? 'allow' : 'block'}>{audit ? (audit.chain_verified ? 'Verified' : 'Broken') : '–'}</Tag></li>
              <li className="flex items-center justify-between px-4 py-2"><span className="text-ink-muted">Intel sources</span><Tag tone={enabled && healthy === enabled ? 'allow' : 'review'}>{healthy} of {enabled} healthy</Tag></li>
              <li className="flex items-center justify-between px-4 py-2"><span className="text-ink-muted">Data</span><Tag>{audit?.mixed_modes ? 'Mixed modes' : humanize(Object.keys(audit?.by_mode ?? {}).find((k) => (audit?.by_mode as Record<string, number>)[k] > 0) ?? 'none')}</Tag></li>
            </ul>
          </Panel>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
        <Panel>
          <PanelHeader title="Are decisions shifting?" subtitle="Decisions per 5 s over the last 3 minutes" action={<TimelineLegend />} />
          <div className="p-3"><DecisionTimeline data={m.timeline} /></div>
        </Panel>
        <Panel>
          <PanelHeader title="Where does risk sit?" subtitle="Observed risk score distribution" />
          <div className="p-3"><RiskHistogram data={m.riskHistogram} /></div>
        </Panel>
      </div>
    </div>
  );
}
