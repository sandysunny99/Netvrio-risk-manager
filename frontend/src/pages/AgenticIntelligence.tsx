import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ShieldCheck } from 'lucide-react';
import { getAgentCatalog, getAgentFeedback, getAgentRun, listAgentRuns } from '../services/api';
import type { AgentRun, AgentSpec, FeedbackReport, RunSummary } from '../types/cases';
import AgentFlow from '../components/AgentFlow';
import { AGENT_STATUS_STYLE, ago, humanize, Label, StrengthDot } from '../components/caseUi';
import { cx, Notice, PageHeader, Panel, PanelHeader, Spinner } from '../components/ui';

function AgentDetail({ spec, run }: { spec: AgentSpec; run: AgentRun | null }) {
  const t = run?.trace.find((x) => x.agent === spec.name);
  const style = t ? AGENT_STATUS_STYLE[t.status] : null;
  const findings = t?.output?.findings ?? [];
  return (
    <div className="animate-fade-up space-y-4 p-4">
      <div>
        <div className="flex items-center gap-2">
          <h3 className="text-base font-semibold text-ink">{spec.title}</h3>
          {style ? <span className={cx('text-xs font-medium', style.text)}>{style.label}</span> : <span className="text-xs text-ink-subtle">Not run</span>}
        </div>
        <p className="mt-1 text-sm text-ink-muted">{spec.responsibility}</p>
      </div>
      <div className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
        <div><Label>Mode</Label><p className="text-ink">{humanize(spec.mode)}</p></div>
        <div><Label>Step budget</Label><p className="font-mono text-ink">{t ? `${t.tool_calls.length} / ` : ''}{spec.max_steps}</p></div>
        <div><Label>Timeout</Label><p className="font-mono text-ink">{spec.timeout_ms} ms</p></div>
        <div><Label>Duration</Label><p className="font-mono text-ink">{t?.duration_ms !== undefined ? `${t.duration_ms} ms` : '–'}{t && t.attempts > 1 ? ` · ${t.attempts} attempts` : ''}</p></div>
      </div>
      <div>
        <Label>Permitted tools (read-only)</Label>
        <div className="mt-1 flex flex-wrap gap-1.5">
          {spec.tools.map((tool) => <span key={tool} className="rounded-sm border border-line px-1.5 font-mono text-xs text-ink-muted">{tool}</span>)}
        </div>
      </div>
      {t && (
        <>
          <div>
            <Label>Tool calls</Label>
            {t.tool_calls.length === 0 ? <p className="text-sm text-ink-subtle">None.</p> : (
              <ul className="mt-1 divide-y divide-line/60 rounded border border-line">
                {t.tool_calls.map((c, i) => (
                  <li key={i} className="flex gap-3 px-3 py-1.5 font-mono text-xs">
                    <span className="text-ink">{c.tool}</span>
                    <span className="min-w-0 flex-1 truncate text-ink-subtle">{JSON.stringify(c.args)}</span>
                    <span className="text-ink-muted">{c.result}</span>
                    <span className="text-ink-subtle">{c.ms} ms</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
          {t.error && <Notice tone="error" title="Error">{t.error}</Notice>}
          <div>
            <Label>Output</Label>
            <p className="mt-1 text-sm text-ink">{t.summary || '–'}</p>
            {findings.length > 0 && (
              <ul className="mt-2 space-y-1.5">
                {findings.map((f, i) => (
                  <li key={i} className="flex gap-2 text-sm">
                    <StrengthDot strength={f.strength} />
                    <span className="text-ink-muted">{f.claim} <span className="font-mono text-xs text-ink-subtle">[{f.evidence_ids.join(', ')}]</span></span>
                  </li>
                ))}
              </ul>
            )}
            {spec.name === 'evidence_verifier' && Array.isArray(t.output?.problems) && (t.output?.problems as unknown[]).length > 0 && (
              <ul className="mt-2 space-y-1 text-sm text-review">
                {(t.output?.problems as { agent: string; claim: string; reason: string }[]).map((p, i) => (
                  <li key={i}>Rejected from {humanize(p.agent)}: “{p.claim}” ({p.reason})</li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </div>
  );
}

export default function AgenticIntelligence() {
  const [params, setParams] = useSearchParams();
  const [specs, setSpecs] = useState<AgentSpec[]>([]);
  const [plane, setPlane] = useState<Record<string, string | number>>({});
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [run, setRun] = useState<AgentRun | null>(null);
  const [feedback, setFeedback] = useState<FeedbackReport | null>(null);
  const [agent, setAgent] = useState<string>('transaction_risk');
  const [error, setError] = useState<string | null>(null);
  const runId = params.get('run');

  useEffect(() => {
    getAgentCatalog().then((c) => { setSpecs(c.agents); setPlane(c.control_plane); }).catch(() => setError('Could not load the agent catalogue.'));
    getAgentFeedback().then(setFeedback).catch(() => setFeedback(null));
    const load = () => listAgentRuns(25).then((r) => setRuns(r.items)).catch(() => undefined);
    load();
    const id = window.setInterval(load, 5000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    if (!runId && runs.length) setParams({ run: runs[0].run_id }, { replace: true });
  }, [runId, runs, setParams]);

  useEffect(() => {
    if (!runId) { setRun(null); return; }
    getAgentRun(runId).then(setRun).catch(() => setRun(null));
  }, [runId]);

  const spec = specs.find((s) => s.name === agent);
  const feedbackSpec = specs.find((s) => s.name === 'feedback');

  return (
    <div className="space-y-4">
      <PageHeader
        title="Agentic intelligence"
        description="The runtime agents behind every investigation: what each is allowed to do, what it actually did, and the evidence it cited. Node states come from recorded execution traces, never from animation."
      />
      {error && <Notice tone="error">{error}</Notice>}

      <Panel className="flex flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3 text-sm">
        <span className="flex items-center gap-1.5 text-ink"><ShieldCheck className="h-4 w-4 text-allow" aria-hidden /> Control plane</span>
        {Object.entries(plane).map(([k, v]) => (
          <span key={k} className="text-ink-muted"><span className="text-ink-subtle">{humanize(k)}:</span> {String(v)}</span>
        ))}
      </Panel>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_300px]">
        <Panel>
          <PanelHeader
            title="Execution graph"
            subtitle={run ? <>Run <span className="font-mono">{run.run_id}</span> for case <Link className="font-mono text-accent hover:underline" to={`/investigations?case=${run.case_id}`}>{run.case_id}</Link> · {humanize(run.status)} · {ago(run.started_at)}</> : 'No run selected. Showing the agent catalogue.'}
          />
          <div className="p-4">
            {specs.length ? <AgentFlow specs={specs} trace={run?.trace} selected={agent} onSelect={setAgent} /> : <div className="flex justify-center p-8"><Spinner /></div>}
            <div className="mt-3 flex flex-wrap gap-4 text-xs text-ink-subtle">
              {Object.entries(AGENT_STATUS_STYLE).map(([k, v]) => <span key={k} className={v.text}>● {v.label}</span>)}
              <span>Dashed edge: upstream not finished</span>
              <span className="text-accent">Moving light: both agents completed in this run</span>
              <span>Replay re-plays the recorded order; it does not re-run agents</span>
            </div>
          </div>
          <div className="border-t border-line">{spec ? <AgentDetail spec={spec} run={run} /> : null}</div>
          {run?.report && (
            <div className="grid gap-4 border-t border-line p-4 md:grid-cols-3">
              <div>
                <Label>Final disposition</Label>
                <p className="mt-1 text-sm text-ink">{humanize(run.report.disposition)} ({humanize(run.report.confidence)} confidence)</p>
              </div>
              <div>
                <Label>Decision provenance</Label>
                <p className="mt-1 text-sm text-ink-muted">Policy decision <span className="text-ink">{run.report.recommendation.policy_decision}</span>. {run.report.recommendation.policy_authority}</p>
              </div>
              <div>
                <Label>Human approval</Label>
                <p className="mt-1 text-sm text-ink-muted">{(run.report.recommendation.actions ?? []).filter((a) => a.requires_approval).map((a) => humanize(a.action)).join(', ') || 'None required'}</p>
              </div>
            </div>
          )}
        </Panel>

        <div className="space-y-4">
          <Panel>
            <PanelHeader title="Recent runs" subtitle="Click to inspect" />
            {runs.length === 0 ? (
              <p className="px-4 py-4 text-sm text-ink-subtle">No investigations yet. Open a case and run the agents.</p>
            ) : (
              <ul className="max-h-[420px] overflow-y-auto">
                {runs.map((r) => (
                  <li key={r.run_id}>
                    <button type="button" onClick={() => setParams({ run: r.run_id })}
                      className={cx('block w-full border-b border-line/60 px-4 py-2 text-left text-sm', r.run_id === runId ? 'bg-accent-soft' : 'hover:bg-raised')}>
                      <div className="flex items-center justify-between">
                        <span className="font-mono text-xs text-ink">{r.run_id}</span>
                        <span className="text-xs text-ink-subtle">{ago(r.started_at)}</span>
                      </div>
                      <div className="mt-1 flex items-center gap-1">
                        {r.agents.map((a) => (
                          <span key={a.agent} title={`${humanize(a.agent)}: ${a.status}`} className={cx('h-1.5 flex-1 rounded-full', a.status === 'completed' ? 'bg-allow' : a.status === 'failed' ? 'bg-block' : a.status === 'abstained' ? 'bg-review' : 'bg-line-strong')} />
                        ))}
                      </div>
                      <p className="mt-1 text-xs text-ink-muted">{humanize(r.disposition)}</p>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel>
            <PanelHeader title={feedbackSpec?.title ?? 'Feedback and learning'} subtitle={feedbackSpec?.responsibility} />
            <div className="space-y-2 p-4 text-sm">
              <p className="text-ink-muted"><span className="font-mono text-ink">{feedback?.resolved_cases ?? 0}</span> resolved case(s) with outcome labels.</p>
              {feedback && feedback.proposals.length > 0 ? (
                <ul className="space-y-2">
                  {feedback.proposals.map((p) => (
                    <li key={p.reason_code} className="rounded border border-review/40 bg-review/10 px-3 py-2">
                      <p className="font-mono text-xs text-ink">{p.reason_code}</p>
                      <p className="text-ink-muted">{p.why}</p>
                      <p className="text-xs text-ink-subtle">Needs {p.requires}</p>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-ink-subtle">No proposals. A rule is flagged only after at least five labelled cases, mostly legitimate.</p>
              )}
              <p className="rounded border border-line bg-raised px-2 py-1 text-xs text-ink-muted">{feedback?.note ?? 'Proposals only'}</p>
            </div>
          </Panel>
        </div>
      </div>
    </div>
  );
}
