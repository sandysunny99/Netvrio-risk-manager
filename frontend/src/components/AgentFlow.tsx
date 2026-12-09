import { CSSProperties, useState } from 'react';
import { RotateCcw } from 'lucide-react';
import type { AgentSpec, AgentStatus, TraceEntry } from '../types/cases';
import { AGENT_STATUS_STYLE } from './caseUi';
import { cx } from './ui';

const W = 188;
const H = 54;
const COL_GAP = 70;
const ROW_GAP = 16;
const DEPTH = 6; // extruded side of each node slab, in px

interface Props {
  specs: AgentSpec[];
  trace?: TraceEntry[];
  selected?: string | null;
  onSelect?: (agent: string) => void;
  compact?: boolean;
}

/** Column = longest dependency chain, so the graph reads left to right in execution order. */
function layout(specs: AgentSpec[]) {
  const depth: Record<string, number> = {};
  const byName = Object.fromEntries(specs.map((s) => [s.name, s]));
  const d = (name: string): number => {
    if (depth[name] !== undefined) return depth[name];
    const deps = byName[name]?.depends_on ?? [];
    depth[name] = deps.length ? 1 + Math.max(...deps.map(d)) : 0;
    return depth[name];
  };
  specs.forEach((s) => d(s.name));
  const cols: string[][] = [];
  specs.forEach((s) => (cols[depth[s.name]] ??= []).push(s.name));
  const tallest = Math.max(...cols.map((c) => c.length));
  const height = tallest * H + (tallest - 1) * ROW_GAP;
  const pos: Record<string, { x: number; y: number }> = {};
  cols.forEach((names, ci) => {
    const colH = names.length * H + (names.length - 1) * ROW_GAP;
    names.forEach((n, ri) => {
      pos[n] = { x: ci * (W + COL_GAP), y: (height - colH) / 2 + ri * (H + ROW_GAP) };
    });
  });
  return { pos, width: cols.length * W + (cols.length - 1) * COL_GAP, height };
}

const vars = (v: Record<string, string | number>) => v as CSSProperties;

/**
 * The agent pipeline on a tilted 3D stage. Motion is tied to the recorded trace only:
 * - nodes appear in the order the trace recorded them (a replay, not a live claim);
 * - data flows along an edge only when both of its agents finished;
 * - a halo pulses only on an agent whose recorded status is "running".
 */
export default function AgentFlow({ specs, trace, selected, onSelect, compact }: Props) {
  const runtime = specs.filter((s) => s.name !== 'feedback');
  const { pos, width, height } = layout(runtime);
  const byAgent = Object.fromEntries((trace ?? []).map((t) => [t.agent, t]));
  const order = Object.fromEntries((trace ?? []).map((t, i) => [t.agent, i]));
  const [replay, setReplay] = useState(0);
  const pad = 14;
  const finished = (name: string) => byAgent[name] && byAgent[name].status !== 'running';
  const runKey = `${(trace ?? []).map((t) => `${t.agent}:${t.status}`).join(',')}#${replay}`;

  return (
    <div className="relative">
      {trace && trace.length > 0 && (
        <button
          type="button"
          onClick={() => setReplay((r) => r + 1)}
          className="absolute right-0 top-0 z-10 flex items-center gap-1 rounded border border-line bg-surface/80 px-2 py-1 text-xs text-ink-muted hover:border-line-strong hover:text-ink"
          aria-label="Replay recorded run"
          title="Replays the recorded trace in the order it happened"
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden /> Replay
        </button>
      )}
      <div className="stage-3d overflow-x-auto pt-2">
        <div className="plane floor">
          <svg
            key={runKey}
            role="img"
            aria-label="Agent workflow: execution order from left to right"
            viewBox={`${-pad} ${-pad} ${width + pad * 2} ${height + pad * 2 + DEPTH}`}
            className={cx('min-w-[720px]', compact ? 'max-h-[260px]' : 'max-h-[460px]', 'w-full')}
          >
            <defs>
              <marker id="arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">
                <path d="M0 0 8 4 0 8z" className="fill-line-strong" />
              </marker>
              <linearGradient id="slab-top" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0" stopColor="#1f2430" />
                <stop offset="1" stopColor="#171b24" />
              </linearGradient>
              <linearGradient id="flow-grad" x1="0" y1="0" x2="1" y2="0">
                <stop offset="0" stopColor="#5fc993" stopOpacity="0.2" />
                <stop offset="1" stopColor="#a996ff" stopOpacity="1" />
              </linearGradient>
            </defs>
            {runtime.flatMap((s) =>
              s.depends_on.map((dep) => {
                const a = pos[dep];
                const b = pos[s.name];
                if (!a || !b) return null;
                const x1 = a.x + W;
                const y1 = a.y + H / 2;
                const x2 = b.x - 2;
                const y2 = b.y + H / 2;
                const mx = (x1 + x2) / 2;
                const d = `M${x1} ${y1} C${mx} ${y1} ${mx} ${y2} ${x2} ${y2}`;
                const done = finished(dep);
                const flowed = done && finished(s.name) && byAgent[s.name].status === 'completed';
                const i = order[s.name] ?? 0;
                return (
                  <g key={`${dep}-${s.name}`}>
                    <path
                      d={d}
                      fill="none"
                      strokeWidth={1.4}
                      markerEnd="url(#arrow)"
                      pathLength={done ? 1 : undefined}
                      className={done ? 'edge-draw stroke-line-strong' : 'stroke-line'}
                      style={done ? vars({ '--i': i }) : undefined}
                      strokeDasharray={done ? undefined : '4 4'}
                    />
                    {flowed && <path d={d} fill="none" stroke="url(#flow-grad)" strokeWidth={2.2} strokeLinecap="round" className="edge-flow" data-testid="edge-flow" />}
                  </g>
                );
              }),
            )}
            {runtime.map((s) => {
              const p = pos[s.name];
              const t = byAgent[s.name];
              const status: AgentStatus | 'idle' = t ? t.status : 'idle';
              const style = status === 'idle' ? null : AGENT_STATUS_STYLE[status];
              const isSel = selected === s.name;
              return (
                <g
                  key={s.name}
                  transform={`translate(${p.x} ${p.y})`}
                  role="button"
                  tabIndex={0}
                  aria-pressed={isSel}
                  aria-label={`${s.title}: ${style?.label ?? 'not run'}`}
                  onClick={() => onSelect?.(s.name)}
                  onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && onSelect?.(s.name)}
                  className="group cursor-pointer outline-none focus-visible:[&_.face]:stroke-accent"
                >
                  <g className={t ? 'node-in' : undefined} style={t ? vars({ '--i': order[s.name] }) : undefined}>
                    {/* Extruded side: the slab's thickness, so each agent reads as a block on the stage. */}
                    <rect x={3} y={DEPTH} width={W} height={H} rx={6} className="fill-canvas" />
                    <rect x={1.5} y={DEPTH / 2} width={W} height={H} rx={6} className={cx('fill-line', style && 'opacity-80')} />
                    {status === 'running' && <rect width={W} height={H} rx={6} fill="none" strokeWidth={2} className="halo stroke-accent" data-testid="running-halo" />}
                    <g className="transition-transform duration-200 group-hover:-translate-y-0.5">
                      <rect
                        width={W}
                        height={H}
                        rx={6}
                        fill={isSel ? undefined : 'url(#slab-top)'}
                        className={cx('face', isSel && 'fill-accent-soft', style ? style.ring : 'stroke-line-strong')}
                        strokeWidth={isSel ? 2 : 1.3}
                      />
                      <rect x={1} y={1} width={W - 2} height={1} fill="rgba(255,255,255,0.08)" />
                      <text x={12} y={21} className="fill-ink text-[12.5px] font-semibold">{s.title}</text>
                      <text x={12} y={39} className={cx('text-[11px]', style ? `fill-current ${style.text}` : 'fill-ink-subtle')}>
                        {style ? style.label : 'Not run'}
                        {t?.duration_ms !== undefined ? ` · ${t.duration_ms} ms` : ''}
                        {t && t.tool_calls.length ? ` · ${t.tool_calls.length} tool call${t.tool_calls.length > 1 ? 's' : ''}` : ''}
                      </text>
                      {status === 'completed' && <circle cx={W - 14} cy={14} r={4} className="fill-allow" />}
                      {status === 'failed' && <circle cx={W - 14} cy={14} r={4} className="fill-block" />}
                    </g>
                  </g>
                </g>
              );
            })}
          </svg>
        </div>
      </div>
    </div>
  );
}
