export type CaseStatus = 'open' | 'under_review' | 'resolved';
export type Severity = 'critical' | 'high' | 'medium' | 'low';
export type Outcome = 'confirmed_fraud' | 'legitimate' | 'disputed' | 'unknown';

export interface CaseSummary {
  case_id: string;
  event_id: string;
  audit_id: string | null;
  decision: string;
  severity: Severity;
  status: CaseStatus;
  outcome: Outcome | null;
  assignee: string | null;
  data_mode: string | null;
  created_at: number;
  updated_at: number;
  amount: number | null;
  currency: string | null;
  risk_score: number | null;
  reason_codes: string[];
  headline: string | null;
}

export interface CaseCounts {
  total: number;
  by_status: Partial<Record<CaseStatus, number>>;
  by_severity: Partial<Record<Severity, number>>;
  by_outcome: Partial<Record<Outcome, number>>;
}

export interface TimelineEntry {
  ts: number;
  actor: string;
  kind: string;
  detail: Record<string, unknown>;
}

export interface EvidenceRecord {
  id: string;
  kind: string;
  source: string;
  summary: string;
  data: Record<string, unknown>;
  observed_at: number | null;
}

export interface AgentFinding {
  claim: string;
  strength: 'strong' | 'moderate' | 'weak' | 'context';
  evidence_ids: string[];
  agent: string;
}

export interface ToolCall {
  tool: string;
  args: Record<string, unknown>;
  ms: number;
  result: string;
}

export type AgentStatus = 'running' | 'completed' | 'abstained' | 'failed' | 'cancelled';

export interface TraceEntry {
  agent: string;
  title: string;
  status: AgentStatus;
  started_at: number;
  finished_at?: number;
  duration_ms?: number;
  attempts: number;
  depends_on: string[];
  tool_calls: ToolCall[];
  summary?: string;
  error?: string;
  output?: Record<string, unknown> & { findings?: AgentFinding[] };
}

export interface GraphNode {
  id: string;
  type: string;
  label: string;
  decision?: string;
}

export interface GraphEdge {
  source: string;
  target: string;
  relation: string;
  basis: 'observed' | 'inferred';
}

export interface RecommendedAction {
  action: string;
  why: string;
  requires_approval: boolean;
}

export interface InvestigationReport {
  disposition: string | null;
  confidence: string | null;
  abstained: boolean | null;
  contradictions: string[];
  gaps: string[];
  alternatives: string[];
  findings: AgentFinding[];
  verification: { status?: string; checked?: number; rejected?: number; problems?: { agent: string; claim: string; reason: string }[] };
  recommendation: { actions?: RecommendedAction[]; policy_decision?: string; policy_authority?: string; rollback?: string };
  graph: { nodes: GraphNode[]; edges: GraphEdge[] } | null;
  evidence: EvidenceRecord[];
}

export interface AgentRun {
  run_id: string;
  case_id: string;
  status: string;
  started_at: number;
  finished_at: number | null;
  trace: TraceEntry[];
  report: InvestigationReport | null;
}

export interface CaseSnapshot {
  amount?: number | null;
  currency?: string | null;
  risk_score?: number;
  risk_level?: string;
  reason_codes?: string[];
  risk_factors?: { name: string; description: string; score_impact: number }[];
  missing_inputs?: string[];
  observed?: { velocity_1h?: number | null; recent_reuse_count?: number | null };
  zombie?: { signals: string[]; severity: string | null; recommendation: string | null; lifecycle: string | null } | null;
  threat_matches?: { source: string; category: string; confidence: number; stale: boolean }[];
  entities?: Record<string, string | null>;
}

export interface CaseDetail extends CaseSummary {
  snapshot: CaseSnapshot;
  timeline: TimelineEntry[];
  related: (CaseSummary & { shared: string[] })[];
  latest_run: AgentRun | null;
  runs: { run_id: string; status: string; started_at: number }[];
}

export interface AgentSpec {
  name: string;
  title: string;
  responsibility: string;
  tools: string[];
  depends_on: string[];
  max_steps: number;
  timeout_ms: number;
  output: string;
  mode: string;
}

export interface RunSummary {
  run_id: string;
  case_id: string;
  status: string;
  started_at: number;
  finished_at: number | null;
  disposition: string | null;
  agents: { agent: string; status: AgentStatus; duration_ms?: number }[];
}

export interface FeedbackReport {
  resolved_cases: number;
  by_reason_code: Record<string, { total: number; legitimate: number; confirmed_fraud: number }>;
  proposals: { reason_code: string; proposal: string; why: string; requires: string }[];
  note: string;
}

export interface CredentialCase extends Omit<CaseSummary, never> {
  token_ref: string | null;
  lifecycle: string | null;
  signals: string[];
  zombie_severity: string | null;
  recommendation: string | null;
  reuse_count: number | null;
  remediation: { ts: number; actor: string; kind: string; action: string | null }[];
}

export interface CredentialWorkspace {
  items: CredentialCase[];
  by_signal: Record<string, number>;
  learned: { revoked_tokens: number; watched_ips: number };
  enforcement: string;
}
