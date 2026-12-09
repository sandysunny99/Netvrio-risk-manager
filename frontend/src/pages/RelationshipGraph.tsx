import { PointerEvent, useEffect, useMemo, useRef, useState } from 'react';
import { useReducedMotion } from '../components/motion';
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

/** Each entity type sits on its own depth layer, so the 3D view separates cases from what links them. */
const LAYER_Z: Record<string, number> = { case: 90, customer: 20, token: -20, device: -60, ip: -100 };
const TILT = -0.42; // radians about the X axis: the graph is seen from slightly above
const FOCAL = 900;

/** Rotate about Y (sway), tilt about X, then perspective-project. Returns screen x, y, scale and depth. */
function project(x: number, y: number, z: number, yaw: number, c: number) {
  const x1 = x * Math.cos(yaw) + z * Math.sin(yaw);
  const z1 = -x * Math.sin(yaw) + z * Math.cos(yaw);
  const y2 = y * Math.cos(TILT) - z1 * Math.sin(TILT);
  const z2 = y * Math.sin(TILT) + z1 * Math.cos(TILT);
  const s = FOCAL / (FOCAL - z2);
  return { x: c + x1 * s, y: c + y2 * s, s, z: z2 };
}

/** Sway angle and settle progress, driven by requestAnimationFrame. Still under reduced motion. */
function useOrbit(paused: boolean, reset: unknown) {
  const reduce = useReducedMotion();
  const [state, setState] = useState({ yaw: 0.35, settle: reduce ? 1 : 0 });
  const drag = useRef(0);
  const t0 = useRef(0);
  const pausedRef = useRef(paused);
  pausedRef.current = paused;
  useEffect(() => {
    if (reduce || typeof requestAnimationFrame !== 'function') { setState({ yaw: 0.35 + drag.current, settle: 1 }); return; }
    t0.current = performance.now();
    let raf = 0;
    let phase = 0;
    let last = t0.current;
    const tick = (t: number) => {
      const dt = t - last;
      last = t;
      if (!pausedRef.current) phase += dt / 1000;
      const settle = Math.min(1, (t - t0.current) / 1100);
      setState({ yaw: 0.35 * Math.cos(phase * 0.35) + drag.current, settle: 1 - Math.pow(1 - settle, 3) });
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [reduce, reset]);
  return { ...state, drag, reduce };
}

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
  const [hover, setHover] = useState<string | null>(null);
  const [dragging, setDragging] = useState<number | null>(null);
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
  const lit = hover ?? focus;
  const neighbours = useMemo(() => {
    if (!lit) return null;
    const s = new Set([lit]);
    visible.edges.forEach((e) => { if (e.source === lit) s.add(e.target); if (e.target === lit) s.add(e.source); });
    return s;
  }, [lit, visible]);
  const orbit = useOrbit(hover !== null || dragging !== null, visible);
  const screen = useMemo(() => {
    const c = size / 2;
    const out: Record<string, { x: number; y: number; s: number; z: number }> = {};
    Object.entries(pos).forEach(([id, p]) => {
      const n = visible.nodes.find((v) => v.id === id);
      const k = orbit.settle;
      out[id] = project((p.x - c) * k, (p.y - c) * k, (LAYER_Z[n?.type ?? 'case'] ?? 0) * k, orbit.yaw, c);
    });
    return out;
  }, [pos, visible, orbit.yaw, orbit.settle]);
  const painted = useMemo(() => [...visible.nodes].sort((a, b) => (screen[a.id]?.z ?? 0) - (screen[b.id]?.z ?? 0)), [visible, screen]);
  const onDown = (e: PointerEvent<SVGSVGElement>) => { if (!orbit.reduce) setDragging(e.clientX); };
  const onMove = (e: PointerEvent<SVGSVGElement>) => {
    if (dragging === null) return;
    orbit.drag.current += (e.clientX - dragging) / 260;
    setDragging(e.clientX);
  };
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
            <div className="relative">
            <svg viewBox={`0 0 ${size} ${size}`} className={cx('mx-auto block max-h-[640px] w-full touch-none', dragging !== null ? 'cursor-grabbing' : 'cursor-grab')} role="img" aria-label="Relationship graph in 3D; see the table for an accessible version"
              onPointerDown={onDown} onPointerMove={onMove} onPointerUp={() => setDragging(null)} onPointerLeave={() => setDragging(null)}>
              <defs>
                <radialGradient id="node-shade" cx="35%" cy="30%" r="75%">
                  <stop offset="0" stopColor="#fff" stopOpacity="0.55" />
                  <stop offset="0.45" stopColor="#fff" stopOpacity="0" />
                  <stop offset="1" stopColor="#000" stopOpacity="0.45" />
                </radialGradient>
              </defs>
              {/* Depth rings: one per layer, so the eye can read which plane a node sits on. */}
              {Object.entries(LAYER_Z).filter(([t]) => !hidden.has(t)).map(([t, z]) => {
                const pts = Array.from({ length: 49 }, (_, i) => {
                  const a = (i / 48) * Math.PI * 2;
                  const r = (t === 'case' ? 0.4 : 0.2) * size * orbit.settle;
                  const p = project(r * Math.cos(a), r * Math.sin(a), z * orbit.settle, orbit.yaw, size / 2);
                  return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
                }).join(' ');
                return <polyline key={t} points={pts} fill="none" stroke={TYPE_STYLE[t].fill} strokeOpacity={0.12} strokeDasharray="3 6" />;
              })}
              {visible.edges.map((e, i) => {
                const a = screen[e.source];
                const b = screen[e.target];
                if (!a || !b) return null;
                const dim = neighbours && !(neighbours.has(e.source) && neighbours.has(e.target));
                const depthFade = 0.35 + 0.65 * Math.min(1, Math.max(0, ((a.z + b.z) / 2 + 160) / 320));
                return <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={TYPE_STYLE[e.relation]?.fill ?? '#343c4d'} strokeOpacity={(dim ? 0.1 : 0.6) * depthFade}
                  strokeWidth={1.5 * ((a.s + b.s) / 2)} strokeDasharray={e.basis === 'inferred' ? '4 4' : undefined} />;
              })}
              {painted.map((n) => {
                const p = screen[n.id];
                if (!p) return null;
                const st = TYPE_STYLE[n.type] ?? TYPE_STYLE.case;
                const dim = neighbours && !neighbours.has(n.id);
                const r = (n.type === 'case' ? 9 : 6 + Math.min(8, degree(n.id) * 1.5)) * p.s;
                const fog = 0.45 + 0.55 * Math.min(1, Math.max(0, (p.z + 160) / 320));
                return (
                  <g key={n.id} transform={`translate(${p.x} ${p.y})`} opacity={(dim ? 0.2 : 1) * fog} className="cursor-pointer"
                    onClick={() => setFocus(focus === n.id ? null : n.id)} onPointerEnter={() => setHover(n.id)} onPointerLeave={() => setHover(null)}>
                    <title>{`${st.label} ${n.id}${n.decision ? ` · ${n.decision}` : ''} · ${degree(n.id)} link(s)`}</title>
                    <ellipse cy={r + 3} rx={r * 0.9} ry={r * 0.28} fill="#000" fillOpacity={0.35} />
                    {matchQ(n) && <circle r={r + 6} fill="none" stroke="#e9ebf1" strokeWidth={1.5} />}
                    {lit === n.id && <circle r={r + 4} fill="none" stroke={st.fill} strokeWidth={1.5} className="halo" />}
                    <circle r={r} fill={st.fill} stroke={focus === n.id ? '#e9ebf1' : '#0a0c11'} strokeWidth={1.5} />
                    <circle r={r} fill="url(#node-shade)" />
                    {(n.type === 'case' || degree(n.id) > 1 || lit === n.id) && (
                      <text y={-r - 5} textAnchor="middle" className="pointer-events-none fill-ink-muted font-mono text-[9px]">{n.type === 'case' ? n.id.slice(-8) : n.label.length > 16 ? `${n.label.slice(0, 14)}…` : n.label}</text>
                    )}
                  </g>
                );
              })}
            </svg>
            <p className="pointer-events-none absolute bottom-2 left-3 text-[11px] text-ink-subtle">
              {orbit.reduce ? 'Reduced motion: static view.' : 'Drag to turn. Hover a node to pause and trace its links.'} Depth layers: cases in front, then customers, tokens, devices, IP blocks.
            </p>
            </div>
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
