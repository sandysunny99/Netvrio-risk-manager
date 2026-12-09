import { useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { getAgentRun, getCase, listAgentRuns } from '../services/api';
import type { GraphEdge, GraphNode, RunSummary } from '../types/cases';
import { ago, humanize } from '../components/caseUi';
import { cx, DecisionTag, Notice, PageHeader, Panel, PanelHeader, Spinner } from '../components/ui';

const TYPE_STYLE: Record<string, { fill: string; label: string }> = {
  case: { fill: '#a996ff', label: 'Case' },
  customer: { fill: '#5fc993', label: 'Customer' },
  token: { fill: '#e5ad48', label: 'Payment token' },
  device: { fill: '#6fb7e8', label: 'Device' },
  ip: { fill: '#f2715f', label: 'IP block' },
};

interface Graph { nodes: GraphNode[]; edges: GraphEdge[] }

/** Merge graphs from several runs so clusters across cases become visible. */
function merge(graphs: Graph[]): Graph {
  const nodes = new Map<string, GraphNode>();
  const edges = new Map<string, GraphEdge>();
  graphs.forEach((g) => {
    g.nodes.forEach((n) => nodes.set(n.id, { ...nodes.get(n.id), ...n }));
    g.edges.forEach((e) => edges.set(`${e.source}|${e.target}|${e.relation}`, e));
  });
  return { nodes: [...nodes.values()], edges: [...edges.values()] };
}

/** Entities on an inner ring, cases on an outer ring: shared entities sit between the cases they join. */
function place(g: Graph, size: number) {
  const c = size / 2;
  const cases = g.nodes.filter((n) => n.type === 'case');
  const ents = g.nodes.filter((n) => n.type !== 'case');
  const pos: Record<string, { x: number; y: number }> = {};
  const ring = (list: GraphNode[], r: number, offset: number) =>
    list.forEach((n, i) => {
      const a = offset + (2 * Math.PI * i) / Math.max(1, list.length);
      pos[n.id] = list.length === 1 && r < size * 0.3 ? { x: c, y: c } : { x: c + r * Math.cos(a), y: c + r * Math.sin(a) };
    });
  ring(ents, ents.length > 1 ? size * 0.2 : 0, 0);
  ring(cases, size * 0.4, Math.PI / 7);
  return pos;
}

export default function RelationshipGraph() {
  const [params, setParams] = useSearchParams();
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [graph, setGraph] = useState<Graph | null>(null);
  const [loading, setLoading] = useState(true);
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const [focus, setFocus] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const caseId = params.get('case');

  useEffect(() => {
    listAgentRuns(50).then((r) => setRuns(r.items)).catch(() => setRuns([]));
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    (async () => {
      try {
        let runIds: string[];
        if (caseId) {
          const c = await getCase(caseId);
          runIds = c.latest_run ? [c.latest_run.run_id] : [];
        } else {
          runIds = runs.slice(0, 15).map((r) => r.run_id);
        }
        const full = await Promise.all(runIds.map((id) => getAgentRun(id)));
        const graphs = full.map((r) => r.report?.graph).filter((g): g is Graph => !!g);
        if (!cancelled) setGraph(graphs.length ? merge(graphs) : { nodes: [], edges: [] });
      } catch {
        if (!cancelled) setGraph({ nodes: [], edges: [] });
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [caseId, runs]);

  const visible = useMemo<Graph>(() => {
    if (!graph) return { nodes: [], edges: [] };
    const nodes = graph.nodes.filter((n) => !hidden.has(n.type));
    const ids = new Set(nodes.map((n) => n.id));
    return { nodes, edges: graph.edges.filter((e) => ids.has(e.source) && ids.has(e.target)) };
  }, [graph, hidden]);

  const size = 640;
  const pos = useMemo(() => place(visible, size), [visible]);
  const neighbours = useMemo(() => {
    if (!focus) return null;
    const s = new Set([focus]);
    visible.edges.forEach((e) => { if (e.source === focus) s.add(e.target); if (e.target === focus) s.add(e.source); });
    return s;
  }, [focus, visible]);
  const matchQ = (n: GraphNode) => query && (n.id.toLowerCase().includes(query.toLowerCase()) || n.label.toLowerCase().includes(query.toLowerCase()));
  const degree = (id: string) => visible.edges.filter((e) => e.source === id || e.target === id).length;

  return (
    <div className="space-y-4">
      <PageHeader
        title="Fraud relationship graph"
        description="Cases linked through pseudonymized customers, payment tokens, devices and IP blocks, built from investigation runs. Every edge here was directly observed in a payment; an association is a lead, not proof."
      />
      <Panel className="flex flex-wrap items-center gap-3 px-4 py-2 text-sm">
        <span className="text-ink-subtle">Scope:</span>
        <button type="button" onClick={() => setParams({})} className={cx('rounded px-2 py-1', !caseId ? 'bg-raised text-ink' : 'text-ink-muted hover:text-ink')}>Last 15 investigations</button>
        {caseId && <span className="rounded bg-raised px-2 py-1 font-mono text-xs text-ink">{caseId}</span>}
        <span className="mx-2 h-4 w-px bg-line" />
        {Object.entries(TYPE_STYLE).map(([type, s]) => (
          <label key={type} className="flex cursor-pointer items-center gap-1.5 text-ink-muted">
            <input type="checkbox" checked={!hidden.has(type)} onChange={() => setHidden((h) => { const n = new Set(h); if (n.has(type)) n.delete(type); else n.add(type); return n; })} />
            <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: s.fill }} /> {s.label}
          </label>
        ))}
        <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search id" aria-label="Search graph"
          className="ml-auto w-40 rounded border border-line bg-canvas px-2 py-1 text-sm text-ink placeholder:text-ink-subtle focus:border-accent focus:outline-none" />
      </Panel>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
        <Panel>
          <PanelHeader title="Graph" subtitle={`${visible.nodes.length} nodes · ${visible.edges.length} observed links. Click a node to highlight its neighbours.`} />
          {loading ? (
            <div className="flex h-80 items-center justify-center"><Spinner /></div>
          ) : visible.nodes.length === 0 ? (
            <p className="p-6 text-sm text-ink-subtle">No graph yet. Run investigations on a few cases; links appear when cases share an entity.</p>
          ) : (
            <svg viewBox={`0 0 ${size} ${size}`} className="mx-auto block max-h-[640px] w-full" role="img" aria-label="Relationship graph; see the table for an accessible version">
              {visible.edges.map((e, i) => {
                const a = pos[e.source];
                const b = pos[e.target];
                if (!a || !b) return null;
                const dim = neighbours && !(neighbours.has(e.source) && neighbours.has(e.target));
                return <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={TYPE_STYLE[e.relation]?.fill ?? '#343c4d'} strokeOpacity={dim ? 0.12 : 0.55}
                  strokeWidth={1.5} strokeDasharray={e.basis === 'inferred' ? '4 4' : undefined} />;
              })}
              {visible.nodes.map((n) => {
                const p = pos[n.id];
                if (!p) return null;
                const s = TYPE_STYLE[n.type] ?? TYPE_STYLE.case;
                const dim = neighbours && !neighbours.has(n.id);
                const r = n.type === 'case' ? 9 : 6 + Math.min(8, degree(n.id) * 1.5);
                return (
                  <g key={n.id} transform={`translate(${p.x} ${p.y})`} opacity={dim ? 0.25 : 1} className="cursor-pointer"
                    onClick={() => setFocus(focus === n.id ? null : n.id)}>
                    <title>{`${s.label} ${n.id}${n.decision ? ` · ${n.decision}` : ''} · ${degree(n.id)} link(s)`}</title>
                    {matchQ(n) && <circle r={r + 6} fill="none" stroke="#e9ebf1" strokeWidth={1.5} />}
                    <circle r={r} fill={s.fill} fillOpacity={n.type === 'case' ? 0.9 : 0.75} stroke={focus === n.id ? '#e9ebf1' : '#0a0c11'} strokeWidth={2} />
                    {(n.type === 'case' || degree(n.id) > 1) && (
                      <text y={-r - 5} textAnchor="middle" className="fill-ink-muted font-mono text-[9px]">{n.type === 'case' ? n.id.slice(-8) : n.label.length > 16 ? `${n.label.slice(0, 14)}…` : n.label}</text>
                    )}
                  </g>
                );
              })}
            </svg>
          )}
        </Panel>

        <Panel>
          <PanelHeader title="Links (table view)" subtitle="Accessible list of every edge in the graph" />
          <div className="max-h-[640px] overflow-y-auto">
            <table className="w-full text-left text-sm">
              <thead className="sticky top-0 bg-surface text-xs text-ink-subtle">
                <tr><th className="px-4 py-2 font-medium">Case</th><th className="px-2 py-2 font-medium">Via</th><th className="px-2 py-2 font-medium">Entity</th><th className="px-2 py-2 font-medium">Basis</th></tr>
              </thead>
              <tbody>
                {visible.edges.map((e, i) => {
                  const node = visible.nodes.find((n) => n.id === e.source);
                  return (
                    <tr key={i} className={cx('border-t border-line/60', focus && (focus === e.source || focus === e.target) && 'bg-accent-soft')}>
                      <td className="px-4 py-1.5"><Link to={`/investigations?case=${e.source}`} className="font-mono text-xs text-accent hover:underline">{e.source.slice(-8)}</Link>{node?.decision && <span className="ml-1.5"><DecisionTag decision={node.decision} /></span>}</td>
                      <td className="px-2 py-1.5 text-ink-muted">{humanize(e.relation)}</td>
                      <td className="px-2 py-1.5 font-mono text-xs text-ink-subtle">{e.target}</td>
                      <td className="px-2 py-1.5 text-xs text-ink-subtle">{humanize(e.basis)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {runs.length > 0 && <p className="border-t border-line px-4 py-2 text-xs text-ink-subtle">Latest investigation {ago(runs[0].started_at)}.</p>}
        </Panel>
      </div>
      <Notice tone="info">Identifiers are keyed digests (customer_…, token_…, device_…) or masked IP blocks. Netvrio never shows raw card, customer or device ids.</Notice>
    </div>
  );
}
