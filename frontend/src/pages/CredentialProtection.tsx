import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { getCredentialWorkspace } from '../services/api';
import type { CredentialWorkspace } from '../types/cases';
import { ago, humanize, money, StatusTag } from '../components/caseUi';
import { cx, Notice, PageHeader, Panel, PanelHeader, Spinner, Tag } from '../components/ui';

const SIGNAL_TONE: Record<string, 'block' | 'review' | 'zombie'> = {
  REVOKED_TOKEN_REUSE: 'block',
  COMPROMISED_SOURCE: 'block',
  HIGH_VELOCITY_REUSE: 'block',
};

export default function CredentialProtection() {
  const [data, setData] = useState<CredentialWorkspace | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const load = () => getCredentialWorkspace().then((d) => { setData(d); setError(null); }).catch(() => setError('Could not load credential cases.'));
    load();
    const id = window.setInterval(load, 5000);
    return () => window.clearInterval(id);
  }, []);

  const items = data?.items ?? [];
  const open = items.filter((i) => i.status !== 'resolved');

  return (
    <div className="space-y-4">
      <PageHeader
        title="Credential protection"
        description="Zombie Card Saver as a workspace: expired, replaced, revoked or compromised credentials that were presented again, what the agents recommended, and what an analyst decided."
      />
      {error && <Notice tone="error">{error}</Notice>}
      <Notice tone="info" title="Enforcement state">{data?.enforcement ?? 'Loading…'}</Notice>

      <Panel className="flex flex-wrap divide-x divide-line">
        {[
          ['Open credential cases', open.length, 'text-zombie'],
          ['Tokens on local deny list', data?.learned.revoked_tokens ?? 0, 'text-block'],
          ['Watched IPs', data?.learned.watched_ips ?? 0, 'text-review'],
          ...Object.entries(data?.by_signal ?? {}).map(([k, v]) => [humanize(k), v, 'text-ink'] as const),
        ].map(([label, value, tone]) => (
          <div key={label as string} className="min-w-[130px] px-4 py-2">
            <p className="text-xs text-ink-subtle">{label}</p>
            <p className={cx('font-mono text-lg tabular-nums', tone as string)}>{value}</p>
          </div>
        ))}
      </Panel>

      <Panel>
        <PanelHeader title="Credentials presented after they should be dead" subtitle="Token references are keyed digests; Netvrio never stores the token itself." />
        {!data ? (
          <div className="flex justify-center p-6"><Spinner /></div>
        ) : items.length === 0 ? (
          <p className="px-4 py-6 text-sm text-ink-subtle">No credential cases yet. They appear when an expired, replaced or revoked card is used and the policy engine sends it to review or blocks it.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[900px] text-left text-sm">
              <thead className="text-xs text-ink-subtle">
                <tr className="border-b border-line">
                  <th className="px-4 py-2 font-medium">Credential</th>
                  <th className="px-2 py-2 font-medium">State</th>
                  <th className="px-2 py-2 font-medium">Signals</th>
                  <th className="px-2 py-2 text-right font-medium">Reuse 24 h</th>
                  <th className="px-2 py-2 font-medium">Recommendation</th>
                  <th className="px-2 py-2 font-medium">Remediation history</th>
                  <th className="px-2 py-2 font-medium">Case</th>
                </tr>
              </thead>
              <tbody>
                {items.map((i) => (
                  <tr key={i.case_id} className="border-b border-line/60 align-top">
                    <td className="px-4 py-2.5">
                      <p className="font-mono text-xs text-ink">{i.token_ref ?? 'unknown'}</p>
                      <p className="text-xs text-ink-subtle">{money(i.amount, i.currency)} · {ago(i.created_at)}</p>
                    </td>
                    <td className="px-2 py-2.5"><Tag tone="zombie">{humanize(i.lifecycle)}</Tag></td>
                    <td className="px-2 py-2.5">
                      <div className="flex flex-wrap gap-1">{i.signals.map((s) => <Tag key={s} tone={SIGNAL_TONE[s] ?? 'review'}>{humanize(s)}</Tag>)}</div>
                    </td>
                    <td className="px-2 py-2.5 text-right font-mono tabular-nums text-ink">{i.reuse_count ?? '–'}</td>
                    <td className="px-2 py-2.5 text-ink-muted">{humanize(i.recommendation)}</td>
                    <td className="px-2 py-2.5 text-xs">
                      {i.remediation.length === 0 ? <span className="text-ink-subtle">No decision yet</span> : i.remediation.map((r, k) => (
                        <p key={k} className={r.kind === 'approved' ? 'text-allow' : 'text-ink-muted'}>{humanize(r.kind)} {humanize(r.action)} · {r.actor} · {ago(r.ts)}</p>
                      ))}
                    </td>
                    <td className="px-2 py-2.5">
                      <Link to={`/investigations?case=${i.case_id}`} className="font-mono text-xs text-accent hover:underline">{i.case_id.slice(-8)}</Link>
                      <div className="mt-1"><StatusTag status={i.status} /></div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </div>
  );
}
