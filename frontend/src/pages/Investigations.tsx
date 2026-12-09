import { FormEvent, useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Bot, CheckCircle2, AlertCircle, GitBranch, Network, RefreshCw, UserCheck } from 'lucide-react';
import {
  addCaseNote,
  assignCase,
  getAgentCatalog,
  getCase,
  investigateCase,
  listCases,
  recordApproval,
  resolveCase,
} from '../services/api';
import type { AgentSpec, CaseCounts, CaseDetail, CaseStatus, CaseSummary, Outcome, Severity } from '../types/cases';
import AgentFlow from '../components/AgentFlow';
import PlateButton from '../components/PlateButton';
import { ago, humanize, Label, money, SeverityTag, StatusTag, StrengthDot } from '../components/caseUi';
import { cx, DecisionTag, Notice, PageHeader, Panel, PanelHeader, Spinner, Tag } from '../components/ui';

const STATUS_FILTERS: { id: CaseStatus | 'active'; label: string }[] = [
  { id: 'active', label: 'Active' },
  { id: 'open', label: 'Open' },
  { id: 'under_review', label: 'Under review' },
  { id: 'resolved', label: 'Resolved' },
];

const OUTCOMES: { id: Outcome; label: string }[] = [
  { id: 'confirmed_fraud', label: 'Confirmed fraud' },
  { id: 'legitimate', label: 'Legitimate' },
  { id: 'disputed', label: 'Disputed' },
  { id: 'unknown', label: 'Unknown' },
];

const DISPOSITION_TONE: Record<string, 'block' | 'review' | 'allow' | 'neutral'> = {
  likely_fraud: 'block',
  suspicious: 'review',
  likely_legitimate: 'allow',
  insufficient_evidence: 'neutral',
};

function errorText(e: unknown): string {
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === 'string' ? detail : 'Request failed. Check that the API is running.';
}

function CaseRow({ c, active, onClick }: { c: CaseSummary; active: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cx(
        'block w-full border-b border-line/70 px-4 py-3 text-left transition-colors',
        active ? 'border-l-2 border-l-accent bg-accent-soft' : 'border-l-2 border-l-transparent hover:bg-raised',
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="font-mono text-sm tabular-nums text-ink">{money(c.amount, c.currency)}</span>
        <SeverityTag severity={c.severity} />
      </div>
      <p className="mt-1 truncate text-sm text-ink-muted">{c.headline || c.reason_codes.join(', ') || 'Policy decision'}</p>
      <div className="mt-1.5 flex items-center gap-2 text-xs text-ink-subtle">
        <DecisionTag decision={c.decision} />
        <StatusTag status={c.status} />
        <span className="ml-auto font-mono">{ago(c.created_at)}</span>
      </div>
    </button>
  );
}

function Fact({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="min-w-[110px]">
      <Label>{label}</Label>
      <div className="mt-0.5 text-sm text-ink">{value}</div>
    </div>
  );
}

function CaseWorkspace({ caseId, specs, onChanged }: { caseId: string; specs: AgentSpec[]; onChanged: () => void }) {
  const [c, setC] = useState<CaseDetail | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState('');
  const [outcome, setOutcome] = useState<Outcome>('confirmed_fraud');
  const [selectedAgent, setSelectedAgent] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setC(await getCase(caseId));
      setError(null);
    } catch (e) {
      setError(errorText(e));
    }
  }, [caseId]);

  useEffect(() => {
    setC(null);
    setSelectedAgent(null);
    setFlash(null);
    void load();
  }, [load]);

  const act = async (label: string, fn: () => Promise<unknown>, message?: string) => {
    setBusy(label);
    setError(null);
    try {
      await fn();
      await load();
      onChanged();
      if (message) setFlash(message);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(null);
    }
  };

  if (!c) {
    return (
      <div className="flex h-64 items-center justify-center text-sm text-ink-subtle">
        {error ? <Notice tone="error">{error}</Notice> : <Spinner />}
      </div>
    );
  }

  const run = c.latest_run;
  const report = run?.report;
  const evidence = Object.fromEntries((report?.evidence ?? []).map((e) => [e.id, e]));
  const resolved = c.status === 'resolved';
  const agentTrace = run?.trace.find((t) => t.agent === selectedAgent);
  const snap = c.snapshot;

  return (
    <div className="animate-fade-up space-y-4">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="font-mono text-2xl tabular-nums text-ink">{money(c.amount, c.currency)}</h2>
            <SeverityTag severity={c.severity} />
            <DecisionTag decision={c.decision} />
            <StatusTag status={c.status} />
            {c.outcome && <Tag tone={c.outcome === 'confirmed_fraud' ? 'block' : c.outcome === 'legitimate' ? 'allow' : 'neutral'}>{humanize(c.outcome)}</Tag>}
          </div>
          <p className="mt-1 text-sm text-ink-muted">{c.headline}</p>
          <p className="mt-1 font-mono text-xs text-ink-subtle">
            {c.case_id} · event {c.event_id} · {c.data_mode ? humanize(c.data_mode) : 'unlabelled'}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <PlateButton disabled={!!busy || resolved} onClick={() => void act('investigate', () => investigateCase(c.case_id))}>
            {busy === 'investigate' ? <Spinner /> : <Bot className="h-4 w-4" aria-hidden />}
            {run ? 'Re-run investigation' : 'Run investigation'}
          </PlateButton>
          <PlateButton variant="quiet" disabled={!!busy || resolved} onClick={() => void act('assign', () => assignCase(c.case_id))}>
            <UserCheck className="h-4 w-4" aria-hidden /> {c.assignee ? `Assigned: ${c.assignee}` : 'Assign to me'}
          </PlateButton>
        </div>
      </div>

      {error && <Notice tone="error">{error}</Notice>}
      {flash && <Notice tone="info">{flash}</Notice>}

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
        <div className="space-y-4">
          {/* Agent findings */}
          <Panel>
            <PanelHeader
              title="Agent investigation"
              subtitle={run ? `Run ${run.run_id} · ${humanize(run.status)} · ${ago(run.started_at)}` : 'Not investigated yet. Agents read only this tenant’s evidence and never call a gateway.'}
              action={run && <Link to={`/agentic?run=${run.run_id}`} className="flex items-center gap-1 text-xs text-accent hover:underline"><GitBranch className="h-3.5 w-3.5" aria-hidden /> Open trace</Link>}
            />
            {!run ? (
              <p className="px-4 py-6 text-sm text-ink-subtle">Run the investigation to see each agent’s findings, the evidence they cite, and a recommendation.</p>
            ) : (
              <div className="space-y-4 p-4">
                <AgentFlow specs={specs} trace={run.trace} selected={selectedAgent} onSelect={setSelectedAgent} compact />
                {agentTrace && (
                  <div className="rounded border border-line bg-raised px-3 py-2 text-sm">
                    <p className="font-semibold text-ink">{agentTrace.title}</p>
                    <p className="text-ink-muted">{agentTrace.summary || agentTrace.error || 'No output.'}</p>
                  </div>
                )}
                {report && (
                  <>
                    <div className="flex flex-wrap items-center gap-3">
                      <Tag tone={DISPOSITION_TONE[report.disposition ?? ''] ?? 'neutral'}>{humanize(report.disposition)}</Tag>
                      <span className="text-sm text-ink-muted">{humanize(report.confidence)} confidence</span>
                      <span className="flex items-center gap-1 text-xs text-ink-subtle">
                        {report.verification.rejected ? <AlertCircle className="h-3.5 w-3.5 text-review" aria-hidden /> : <CheckCircle2 className="h-3.5 w-3.5 text-allow" aria-hidden />}
                        {(report.verification.checked ?? 0) - (report.verification.rejected ?? 0)} of {report.verification.checked ?? 0} findings verified against evidence
                      </span>
                    </div>
                    {report.abstained && (
                      <Notice tone="warn" title="Agents abstained">Evidence is insufficient to call this either way. That is reported, not guessed.</Notice>
                    )}
                    <ul className="space-y-2">
                      {report.findings.map((f, i) => (
                        <li key={i} className="flex gap-2.5 text-sm">
                          <StrengthDot strength={f.strength} />
                          <div className="min-w-0">
                            <p className="text-ink">{f.claim}</p>
                            <p className="mt-0.5 flex flex-wrap gap-1.5 text-xs text-ink-subtle">
                              <span>{humanize(f.agent)}</span>
                              {f.evidence_ids.map((id) => (
                                <span key={id} title={evidence[id]?.summary} className="rounded-sm border border-line px-1 font-mono">{id}</span>
                              ))}
                            </p>
                          </div>
                        </li>
                      ))}
                    </ul>
                    {(report.gaps.length > 0 || report.contradictions.length > 0 || report.alternatives.length > 0) && (
                      <div className="grid gap-3 md:grid-cols-3">
                        {[['Evidence gaps', report.gaps], ['Contradictions', report.contradictions], ['Alternative explanations', report.alternatives]].map(([title, items]) => (
                          <div key={title as string}>
                            <Label>{title as string}</Label>
                            <ul className="mt-1 space-y-1 text-sm text-ink-muted">
                              {(items as string[]).length ? (items as string[]).map((t) => <li key={t}>{t}</li>) : <li className="text-ink-subtle">None</li>}
                            </ul>
                          </div>
                        ))}
                      </div>
                    )}
                  </>
                )}
              </div>
            )}
          </Panel>

          {/* Recommendation + approval */}
          {report?.recommendation?.actions && (
            <Panel>
              <PanelHeader title="Recommendation" subtitle={report.recommendation.policy_authority} />
              <ul>
                {report.recommendation.actions.map((a) => (
                  <li key={a.action} className="flex flex-wrap items-center gap-3 border-b border-line/70 px-4 py-3 last:border-0">
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-semibold text-ink">{humanize(a.action)}</p>
                      <p className="text-sm text-ink-muted">{a.why}</p>
                    </div>
                    {a.requires_approval && !resolved && (
                      <div className="flex gap-2">
                        <PlateButton size="sm" variant="allow" disabled={!!busy}
                          onClick={() => void act(`ap-${a.action}`, () => recordApproval(c.case_id, a.action, true), 'Approval recorded on the timeline. Nothing was sent to a gateway.')}>
                          Approve
                        </PlateButton>
                        <PlateButton size="sm" variant="quiet" disabled={!!busy}
                          onClick={() => void act(`rj-${a.action}`, () => recordApproval(c.case_id, a.action, false), 'Rejection recorded on the timeline.')}>
                          Reject
                        </PlateButton>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
              <p className="border-t border-line px-4 py-2 text-xs text-ink-subtle">{report.recommendation.rollback}</p>
            </Panel>
          )}

          {/* Evidence */}
          <Panel>
            <PanelHeader title="Evidence" subtitle="Everything the agents may cite. Identifiers are pseudonymized." />
            <div className="grid gap-x-6 gap-y-3 p-4 sm:grid-cols-3">
              <Fact label="Risk score" value={<span className="font-mono">{snap.risk_score ?? '–'} ({humanize(snap.risk_level)})</span>} />
              <Fact label="Velocity (1 h)" value={<span className="font-mono">{snap.observed?.velocity_1h ?? '–'}</span>} />
              <Fact label="Credential" value={snap.zombie ? `${humanize(snap.zombie.lifecycle)} · ${snap.zombie.signals.map(humanize).join(', ')}` : 'No lifecycle signal'} />
            </div>
            {report && (
              <ul className="border-t border-line">
                {report.evidence.map((e) => (
                  <li key={e.id} className="flex gap-3 border-b border-line/60 px-4 py-2 text-sm last:border-0">
                    <span className="w-24 shrink-0 font-mono text-xs text-ink-subtle">{e.id}</span>
                    <span className="w-28 shrink-0 text-xs text-ink-subtle">{humanize(e.kind)}</span>
                    <span className="min-w-0 flex-1 text-ink-muted">{e.summary}</span>
                    <span className="hidden shrink-0 text-xs text-ink-subtle md:inline">{e.source}</span>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </div>

        {/* Right rail */}
        <div className="space-y-4">
          {!resolved && (
            <Panel>
              <PanelHeader title="Resolve" subtitle="The outcome label is separate from the decision and feeds the learning agent." />
              <div className="space-y-3 p-4">
                <div className="grid grid-cols-2 gap-1.5">
                  {OUTCOMES.map((o) => (
                    <button key={o.id} type="button" onClick={() => setOutcome(o.id)}
                      className={cx('rounded border px-2 py-1.5 text-xs', outcome === o.id ? 'border-accent bg-accent-soft text-ink' : 'border-line text-ink-muted hover:border-line-strong')}>
                      {o.label}
                    </button>
                  ))}
                </div>
                <PlateButton className="w-full" disabled={!!busy} onClick={() => void act('resolve', () => resolveCase(c.case_id, outcome))}>
                  Resolve as {OUTCOMES.find((o) => o.id === outcome)?.label.toLowerCase()}
                </PlateButton>
              </div>
            </Panel>
          )}

          <Panel>
            <PanelHeader title="Related cases" subtitle="Share a pseudonymized customer, token, device or IP block." />
            {c.related.length === 0 ? (
              <p className="px-4 py-4 text-sm text-ink-subtle">No related cases.</p>
            ) : (
              <ul>
                {c.related.map((r) => (
                  <li key={r.case_id} className="flex items-center gap-2 border-b border-line/60 px-4 py-2 text-sm last:border-0">
                    <Link to={`/investigations?case=${r.case_id}`} className="font-mono text-xs text-accent hover:underline">{r.case_id}</Link>
                    <span className="text-xs text-ink-subtle">{r.shared.join(', ')}</span>
                    <span className="ml-auto"><DecisionTag decision={r.decision} /></span>
                  </li>
                ))}
              </ul>
            )}
            {run?.report?.graph && (
              <Link to={`/network?case=${c.case_id}`} className="flex items-center gap-1.5 border-t border-line px-4 py-2 text-xs text-accent hover:underline">
                <Network className="h-3.5 w-3.5" aria-hidden /> Open relationship graph
              </Link>
            )}
          </Panel>

          <Panel>
            <PanelHeader title="Timeline" />
            <ol className="relative space-y-3 p-4">
              {c.timeline.map((t, i) => (
                <li key={i} className="relative pl-4 text-sm">
                  <span className="absolute left-0 top-1.5 h-2 w-2 rounded-full bg-line-strong" aria-hidden />
                  <p className="text-ink">{humanize(t.kind)}{typeof t.detail?.action === 'string' ? `: ${humanize(t.detail.action as string)}` : ''}{typeof t.detail?.disposition === 'string' ? `: ${humanize(t.detail.disposition as string)}` : ''}{typeof t.detail?.outcome === 'string' ? `: ${humanize(t.detail.outcome as string)}` : ''}</p>
                  {typeof t.detail?.text === 'string' && <p className="text-ink-muted">{t.detail.text as string}</p>}
                  <p className="font-mono text-xs text-ink-subtle">{t.actor} · {ago(t.ts)}</p>
                </li>
              ))}
            </ol>
            <form
              className="flex gap-2 border-t border-line p-3"
              onSubmit={(e: FormEvent) => {
                e.preventDefault();
                if (note.trim()) void act('note', () => addCaseNote(c.case_id, note.trim())).then(() => setNote(''));
              }}
            >
              <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Add a note (PII is masked)" aria-label="Analyst note"
                className="min-w-0 flex-1 rounded border border-line bg-canvas px-2.5 py-1.5 text-sm text-ink placeholder:text-ink-subtle focus:border-accent focus:outline-none" />
              <PlateButton size="sm" variant="quiet" type="submit" disabled={!note.trim() || !!busy}>Add</PlateButton>
            </form>
          </Panel>
        </div>
      </div>
    </div>
  );
}

export default function Investigations() {
  const [params, setParams] = useSearchParams();
  const [filter, setFilter] = useState<CaseStatus | 'active'>('active');
  const [severity, setSeverity] = useState<Severity | ''>('');
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [counts, setCounts] = useState<CaseCounts | null>(null);
  const [specs, setSpecs] = useState<AgentSpec[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const selected = params.get('case');

  const refresh = useCallback(async () => {
    try {
      const res = await listCases({ status: filter === 'active' ? undefined : filter, severity: severity || undefined, limit: 100 });
      setCases(filter === 'active' ? res.items.filter((c) => c.status !== 'resolved') : res.items);
      setCounts(res.counts);
      setError(null);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  }, [filter, severity]);

  useEffect(() => {
    void refresh();
    const id = window.setInterval(() => void refresh(), 5000);
    return () => window.clearInterval(id);
  }, [refresh]);

  useEffect(() => {
    getAgentCatalog().then((c) => setSpecs(c.agents)).catch(() => setSpecs([]));
  }, []);

  useEffect(() => {
    if (!selected && cases.length) setParams({ case: cases[0].case_id }, { replace: true });
  }, [cases, selected, setParams]);

  const open = (counts?.by_status.open ?? 0) + (counts?.by_status.under_review ?? 0);
  const sev = useMemo(() => counts?.by_severity ?? {}, [counts]);

  return (
    <div className="space-y-4">
      <PageHeader
        title="Fraud investigation centre"
        description="Every REVIEW or BLOCK decision opens a case. Run the agents to gather and verify evidence, then approve, reject or resolve. The policy engine’s decision stands until you act."
        action={
          <button type="button" onClick={() => void refresh()} className="flex items-center gap-1.5 text-sm text-ink-muted hover:text-ink">
            <RefreshCw className="h-4 w-4" aria-hidden /> Refresh
          </button>
        }
      />

      <Panel className="flex flex-wrap divide-x divide-line">
        {[
          ['Active cases', open, 'text-ink'],
          ['Critical', sev.critical ?? 0, 'text-block'],
          ['High', sev.high ?? 0, 'text-block'],
          ['Medium', sev.medium ?? 0, 'text-review'],
          ['Confirmed fraud', counts?.by_outcome.confirmed_fraud ?? 0, 'text-block'],
          ['Legitimate', counts?.by_outcome.legitimate ?? 0, 'text-allow'],
        ].map(([label, value, tone]) => (
          <div key={label as string} className="min-w-[110px] px-4 py-2">
            <p className="text-xs text-ink-subtle">{label}</p>
            <p className={cx('font-mono text-lg tabular-nums', tone as string)}>{value}</p>
          </div>
        ))}
      </Panel>

      {error && <Notice tone="error">{error}</Notice>}

      <div className="grid gap-4 lg:grid-cols-[340px_minmax(0,1fr)]">
        <Panel className="flex max-h-[calc(100vh-220px)] flex-col">
          <div className="flex flex-wrap gap-1 border-b border-line px-3 py-2">
            {STATUS_FILTERS.map((f) => (
              <button key={f.id} type="button" onClick={() => setFilter(f.id)}
                className={cx('rounded px-2 py-1 text-xs', filter === f.id ? 'bg-raised text-ink' : 'text-ink-subtle hover:text-ink')}>
                {f.label}
              </button>
            ))}
            <select value={severity} onChange={(e) => setSeverity(e.target.value as Severity | '')} aria-label="Severity"
              className="ml-auto rounded border border-line bg-canvas px-1.5 text-xs text-ink-muted">
              <option value="">All severities</option>
              <option value="critical">Critical</option>
              <option value="high">High</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
            </select>
          </div>
          <div className="flex-1 overflow-y-auto">
            {loading ? (
              <div className="flex justify-center p-6"><Spinner /></div>
            ) : cases.length === 0 ? (
              <p className="p-4 text-sm text-ink-subtle">No cases here. Cases open automatically when a payment is sent to review or blocked; start synthetic traffic on Live operations to generate some.</p>
            ) : (
              cases.map((c, i) => <div key={c.case_id} className="stagger" style={{ ['--i' as string]: Math.min(i, 12) }}><CaseRow c={c} active={c.case_id === selected} onClick={() => setParams({ case: c.case_id })} /></div>)
            )}
          </div>
        </Panel>

        <div className="min-w-0">
          {selected ? (
            <CaseWorkspace caseId={selected} specs={specs} onChanged={() => void refresh()} />
          ) : (
            <Panel className="flex h-64 items-center justify-center text-sm text-ink-subtle">Select a case.</Panel>
          )}
        </div>
      </div>
    </div>
  );
}
