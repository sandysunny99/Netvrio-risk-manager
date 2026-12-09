import { useCountUp } from './motion';

/** Isometric 3D columns, one per pipeline outcome, sized by recorded counts. SVG only. */

const COS = Math.cos(Math.PI / 6);
const SIN = Math.sin(Math.PI / 6);
const iso = (x: number, y: number, z: number) => [(x - y) * COS, (x + y) * SIN - z] as const;
const poly = (pts: (readonly [number, number])[]) => pts.map((p) => p.join(',')).join(' ');

interface Bar { key: string; label: string; count: number; color: string }

const STEP = 58;
const S = 40;
/** Row coordinates: u runs left to right on screen, v runs into the floor. */
const row = (u: number, v: number, z: number) => iso(u + v, -u + v, z);

function Prism({ i, h, color, label, count }: { i: number; h: number; color: string; label: string; count: number }) {
  const shown = useCountUp(h);
  const shownCount = useCountUp(count);
  const z = Math.max(2, shown);
  const gx = i * STEP;
  const gy = -i * STEP;
  const top = [iso(gx, gy, z), iso(gx + S, gy, z), iso(gx + S, gy + S, z), iso(gx, gy + S, z)];
  const left = [iso(gx, gy + S, 0), iso(gx + S, gy + S, 0), iso(gx + S, gy + S, z), iso(gx, gy + S, z)];
  const right = [iso(gx + S, gy, 0), iso(gx + S, gy + S, 0), iso(gx + S, gy + S, z), iso(gx + S, gy, z)];
  const [tx, ty] = iso(gx, gy, z);
  const [bx, by] = iso(gx + S, gy + S, 0);
  return (
    <g aria-label={`${label}: ${count}`} role="listitem">
      <polygon points={poly(left)} fill={color} />
      <polygon points={poly(left)} fill="#000" fillOpacity={0.3} />
      <polygon points={poly(right)} fill={color} />
      <polygon points={poly(right)} fill="#000" fillOpacity={0.55} />
      <polygon points={poly(top)} fill={color} />
      <polygon points={poly(top)} fill="#fff" fillOpacity={0.14} />
      <text x={tx} y={ty - 8} textAnchor="middle" className="fill-ink font-mono text-[13px] tabular-nums">{Math.round(shownCount).toLocaleString()}</text>
      <text x={bx} y={by + 16} textAnchor="middle" className="fill-ink-subtle text-[11px]">{label}</text>
    </g>
  );
}

export default function DecisionCore({ allow, review, block, rejected }: { allow: number; review: number; block: number; rejected: number }) {
  const bars: Bar[] = [
    { key: 'allow', label: 'Allowed', count: allow, color: '#5fc993' },
    { key: 'review', label: 'Review', count: review, color: '#e5ad48' },
    { key: 'block', label: 'Blocked', count: block, color: '#f2715f' },
    { key: 'rejected', label: 'Rejected', count: rejected, color: '#8a92a5' },
  ];
  const max = Math.max(1, ...bars.map((b) => b.count));
  const u0 = -26;
  const u1 = 3 * STEP + S + 26;
  const floor = [row(u0, -18, 0), row(u1, -18, 0), row(u1, S + 18, 0), row(u0, S + 18, 0)];
  const [cx, cy] = row((u0 + u1) / 2, S / 2, 0);
  return (
    <svg viewBox="-70 -160 420 240" className="h-[230px] w-full" role="list" aria-label="Decision mix as 3D columns">
      <polygon points={poly(floor)} className="fill-raised" stroke="#343c4d" strokeWidth={1} />
      {Array.from({ length: 9 }, (_, k) => {
        const u = u0 + ((u1 - u0) * k) / 8;
        const a = row(u, -18, 0);
        const b = row(u, S + 18, 0);
        return <line key={k} x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} stroke="#232936" strokeWidth={0.8} />;
      })}
      <ellipse cx={cx} cy={cy} rx={215} ry={58} fill="none" stroke="#a996ff" strokeOpacity={0.35} strokeWidth={1} strokeDasharray="2 8" className="edge-flow" />
      {bars.map((b, i) => (
        <Prism key={b.key} i={i} h={(b.count / max) * 120} color={b.color} label={b.label} count={b.count} />
      ))}
    </svg>
  );
}
