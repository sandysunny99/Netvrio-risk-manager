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
import { CountUp, Tilt } from '../components/motion';
import DecisionCore from '../components/DecisionCore';

function Stat({ label, value, format, tone, hint, i }: { label: string; value: number | null; format?: (n: number) => string; tone?: string; hint?: string; i: number }) {
  return (
    <div className="stagger" style={{ ['--i' as string]: i }}>
    <Tilt className="depth h-full rounded-md border border-line bg-surface">
      <div className="lift px-4 py-3">
        <p className="text-xs text-ink-subtle">{label}</p>
        <p className={cx('font-mono text-2xl tabular-nums', tone ?? 'text-ink')}>{value === null ? '–' : <CountUp value={value} format={format} />}</p>
        {hint && <p className="text-xs text-ink-subtle">{hint}</p>}
      </div>
    </Tilt>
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

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
        {/* The one decision first */}
        <Tilt max={4} className="depth flex flex-col justify-between gap-4 rounded-md border border-accent/40 bg-accent-soft px-5 py-5">
          <div className="lift">
            <p className="flex items-center gap-2 text-xs uppercase tracking-wide text-accent">
              {urgent[0] && <span className="pulse-dot inline-block h-1.5 w-1.5 rounded-full bg-accent text-accent" aria-hidden />}
              Next decision
            </p>
            {urgent[0] ? (
              <p className="mt-2 text-lg leading-snug text-ink">
                {humanize(urgent[0].severity)} case: <span className="font-mono">{money(urgent[0].amount, urgent[0].currency)}</span>, {urgent[0].headline}
                <span className="text-ink-subtle"> · {ago(urgent[0].created_at)}</span>
              </p>
            ) : (
              <p className="mt-2 text-lg text-ink">No open cases. Nothing is waiting on you.</p>
            )}
          </div>
          <div className="lift flex flex-wrap gap-2">
            {(['critical', 'high', 'medium', 'low'] as const).map((sev) => (
              <span key={sev} className="flex items-baseline gap-1.5 rounded border border-line bg-canvas/50 px-2.5 py-1.5">
                <span className={cx('font-mono text-lg tabular-nums', sev === 'critical' || sev === 'high' ? 'text-block' : sev === 'medium' ? 'text-review' : 'text-ink')}>
                  <CountUp value={counts?.by_severity[sev] ?? 0} />
                </span>
                <span className="text-xs text-ink-subtle">{humanize(sev)} open</span>
              </span>
            ))}
          </div>
          {urgent[0] && (
            <Link to={`/investigations?case=${urgent[0].case_id}`} className="lift flex w-fit items-center gap-1.5 rounded border border-accent/60 bg-canvas/40 px-3 py-1.5 text-sm text-ink hover:bg-accent-soft">
              Open case <ArrowRight className="h-4 w-4" aria-hidden />
            </Link>
          )}
        </Tilt>
        <Panel>
          <PanelHeader title="Decision mix" subtitle={`Pipeline outcomes for the ${m.total.toLocaleString()} events in the live buffer`} />
          <DecisionCore allow={m.allow} review={m.review} block={m.block} rejected={m.rejected} />
        </Panel>
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Stat i={0} label="Throughput" value={m.tps} format={(n) => `${n.toFixed(1)}/s`} hint={state === 'live' ? 'stream live' : humanize(state)} tone={state === 'live' ? 'text-ink' : 'text-review'} />
        <Stat i={1} label="Review backlog" value={active.length} tone={active.length ? 'text-review' : 'text-ink'} hint={`${uninvestigated} not investigated`} />
        <Stat i={2} label="Critical / high" value={(counts?.by_severity.critical ?? 0) + (counts?.by_severity.high ?? 0)} tone="text-block" />
        <Stat i={3} label="Confirmed fraud" value={counts?.by_outcome.confirmed_fraud ?? 0} hint={`${counts?.by_outcome.legitimate ?? 0} legitimate`} />
        <Stat i={4} label="Approval rate" value={m.approvalRate} format={(n) => `${n.toFixed(1)}%`} hint="last 3 min" />
        <Stat i={5} label="Pipeline p95" value={m.p95} format={(n) => `${n.toFixed(0)} ms`} />
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
        <Panel>
          <PanelHeader title="Recent critical cases" subtitle="Highest severity first" action={<Link to="/investigations" className="text-xs text-accent hover:underline">All cases</Link>} />
          {urgent.length === 0 ? <p className="px-4 py-6 text-sm text-ink-subtle">No active cases.</p> : (
            <ul>
              {urgent.map((c, i) => (
                <li key={c.case_id} className="stagger" style={{ ['--i' as string]: i }}>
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
                {runs.slice(0, 5).map((r, i) => (
                  <li key={r.run_id} className="stagger" style={{ ['--i' as string]: i }}>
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
