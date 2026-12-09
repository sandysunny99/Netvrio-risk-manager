import type { AgentSpec, AgentStatus, TraceEntry } from '../types/cases';
import { AGENT_STATUS_STYLE } from './caseUi';
import { cx } from './ui';

const W = 188;
const H = 54;
const COL_GAP = 70;
const ROW_GAP = 16;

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

export default function AgentFlow({ specs, trace, selected, onSelect, compact }: Props) {
  const runtime = specs.filter((s) => s.name !== 'feedback');
  const { pos, width, height } = layout(runtime);
  const byAgent = Object.fromEntries((trace ?? []).map((t) => [t.agent, t]));
  const pad = 8;

  return (
    <div className="overflow-x-auto">
      <svg
        role="img"
        aria-label="Agent workflow: execution order from left to right"
        viewBox={`${-pad} ${-pad} ${width + pad * 2} ${height + pad * 2}`}
        className={cx('min-w-[720px]', compact ? 'max-h-[260px]' : 'max-h-[460px]', 'w-full')}
      >
        <defs>
          <marker id="arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">
            <path d="M0 0 8 4 0 8z" className="fill-line-strong" />
          </marker>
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
            const done = byAgent[dep] && byAgent[dep].status !== 'running';
            return (
              <path
                key={`${dep}-${s.name}`}
                d={`M${x1} ${y1} C${mx} ${y1} ${mx} ${y2} ${x2} ${y2}`}
                fill="none"
                strokeWidth={1.4}
                markerEnd="url(#arrow)"
                className={done ? 'stroke-line-strong' : 'stroke-line'}
                strokeDasharray={done ? undefined : '4 4'}
              />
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
              className="cursor-pointer outline-none focus-visible:[&>rect]:stroke-accent"
            >
              <rect
                width={W}
                height={H}
                rx={6}
                className={cx(isSel ? 'fill-accent-soft' : 'fill-raised', style ? style.ring : 'stroke-line-strong')}
                strokeWidth={isSel ? 2 : 1.3}
              />
              <text x={12} y={21} className="fill-ink text-[12.5px] font-semibold">{s.title}</text>
              <text x={12} y={39} className={cx('text-[11px]', style ? `fill-current ${style.text}` : 'fill-ink-subtle')}>
                {style ? style.label : 'Not run'}
                {t?.duration_ms !== undefined ? ` · ${t.duration_ms} ms` : ''}
                {t && t.tool_calls.length ? ` · ${t.tool_calls.length} tool call${t.tool_calls.length > 1 ? 's' : ''}` : ''}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
