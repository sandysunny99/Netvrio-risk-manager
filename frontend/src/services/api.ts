import axios from 'axios';
import type { AgentRun, AgentSpec, CaseCounts, CaseDetail, CaseStatus, CaseSummary, FeedbackReport, Outcome, RunSummary, Severity } from '../types/cases';
import { getAccessToken, getAuthConfig, signOutLocally } from './auth';
import {
  AuditList,
  AuditRecord,
  AuditRecordResponse,
  AuditStats,
  ComponentsStatus,
  ExposureSummary,
  GatewayStatus,
  GeneratorStatus,
  IntelMatchLog,
  IntelStatus,
  LiveSnapshot,
  ProviderHealth,
  RazorpayStatus,
  SystemHealth,
  TransactionResponse,
} from '../types/api';

// Dev server talks to the local API; a production build is served by the API itself (same origin).
export const API_BASE_URL: string =
  import.meta.env.VITE_API_BASE_URL ?? (import.meta.env.DEV ? 'http://localhost:8000' : '');

/** Demo tenant, used only when the API runs in test mode (auth mode `test_header`). */
export const DEMO_TENANT = 'tenant_123';

/** Fired when the API rejects the session, so the app can show the sign-in screen again. */
export const AUTH_REQUIRED_EVENT = 'netvrio:auth-required';

const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: 15000,
});

/** Identity on every request: bearer token after OIDC sign-in, the demo header in test mode. */
export function authHeaders(): Record<string, string> {
  if (getAuthConfig().mode === 'test_header') return { 'x-tenant-id': DEMO_TENANT };
  const token = getAccessToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

api.interceptors.request.use((request) => {
  for (const [name, value] of Object.entries(authHeaders())) {
    if (!request.headers.has(name)) request.headers.set(name, value);
  }
  return request;
});

api.interceptors.response.use(undefined, (error) => {
  if (error?.response?.status === 401 && getAuthConfig().mode === 'oidc') {
    signOutLocally();
    window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT));
  }
  return Promise.reject(error);
});

export interface WebhookDemoData {
  amount: number;
  currency: string;
  ip_address?: string;
  user_input?: string;
  note?: string;
  card_lifecycle?: 'ACTIVE' | 'EXPIRED' | 'REPLACED';
  recent_reuse_count?: number;
  trusted_compromise_assertion?: boolean;
  velocity_1h?: number;
}

export interface WebhookDemoPayload {
  event_id: string;
  merchant_id: string;
  timestamp: number;
  event_type: string;
  data: WebhookDemoData;
  token?: string;
}

export interface DemoRunOptions {
  /** Replace the server signature with a forged one. */
  badHmac?: boolean;
  /** Send the request under a different tenant header than the signed merchant_id. */
  badTenant?: boolean;
  /** Deliver the identical signed request twice (webhook retry / replay). Returns the 2nd result. */
  deliverTwice?: boolean;
}

interface DemoSignResponse {
  signature: string;
  payload: unknown;
  signed_body?: string;
}

/**
 * Signs a payload with the backend demo signer, then posts it to the protected webhook.
 * The exact signed bytes are sent verbatim — re-serializing in JS would alter floats and break HMAC.
 */
export const processWebhookDemo = async (
  payload: WebhookDemoPayload,
  options: DemoRunOptions = {},
): Promise<TransactionResponse> => {
  const signRes = await api.post<DemoSignResponse>('/webhooks/demo/sign', payload);
  const body = signRes.data.signed_body ?? JSON.stringify(signRes.data.payload);
  const signature = options.badHmac ? 'forged_signature_0000' : signRes.data.signature;

  const send = () =>
    api.post<TransactionResponse>('/webhooks/payment', body, {
      headers: {
        'content-type': 'application/json',
        'x-signature': signature,
        ...(options.badTenant ? { 'x-tenant-id': 'tenant_attacker_999' } : {}),
      },
      transformRequest: [(data) => data],
    });

  if (options.deliverTwice) {
    await send();
  }
  const res = await send();
  return res.data;
};

export const getHealth = async (): Promise<SystemHealth> => (await api.get('/health')).data;

export const getProviderHealth = async (): Promise<ProviderHealth> => (await api.get('/health/providers')).data;

export const verifyProviders = async (): Promise<ProviderHealth> => (await api.post('/health/providers/verify', {}, { timeout: 120000 })).data;

export const getAudit = async (auditId: string): Promise<AuditRecord> =>
  (await api.get(`/audit/${encodeURIComponent(auditId)}`)).data;

export const getAuditRecord = async (auditId: string): Promise<AuditRecordResponse> => getAudit(auditId);

export const listAuditRecords = async (limit = 25): Promise<AuditList> =>
  (await api.get('/audit', { params: { limit } })).data;

export const getAuditStats = async (): Promise<AuditStats> => (await api.get('/audit/summary')).data;

// ── Real-time ────────────────────────────────────────────────────────────────────────────

/**
 * EventSource cannot send headers. In test mode the demo tenant travels as a query parameter;
 * after sign-in the console trades its bearer token for a 60-second stream ticket.
 */
export const liveStreamUrl = (tenant = DEMO_TENANT): string =>
  `${API_BASE_URL}/live/events?tenant=${encodeURIComponent(tenant)}`;

export async function openLiveStreamUrl(): Promise<string> {
  if (getAuthConfig().mode === 'test_header') return liveStreamUrl();
  const { ticket } = (await api.post<{ ticket: string; expires_in: number }>('/live/stream-ticket')).data;
  return `${API_BASE_URL}/live/events?ticket=${encodeURIComponent(ticket)}`;
}

export const getLiveSnapshot = async (limit = 300): Promise<LiveSnapshot> =>
  (await api.get('/live/snapshot', { params: { limit } })).data;

export interface GeneratorUpdate {
  running?: boolean;
  rate_per_sec?: number;
  attack_ratio?: number;
  risky_ratio?: number;
}

export const updateGenerator = async (update: GeneratorUpdate): Promise<GeneratorStatus> =>
  (await api.post('/live/generator', update)).data;

export const getYoupiStatus = async (): Promise<GatewayStatus> => (await api.get('/integrations/youpi/status')).data;

export const getExposureSummary = async (): Promise<ExposureSummary> => (await api.get('/intel/exposures')).data;

export const getRazorpayStatus = async (): Promise<RazorpayStatus> =>
  (await api.get('/integrations/razorpay/status')).data;

// ── Analyst actions, ledger, threat intel ──────────────────────────────────────────────

export const resolveReview = async (
  auditId: string,
  action: 'APPROVE' | 'DECLINE',
): Promise<{ audit_id: string; resolution: string; record_hash: string }> =>
  (await api.post(`/audit/${encodeURIComponent(auditId)}/resolution`, { action })).data;

export const verifyLedgerFull = async (): Promise<{ chain_verified: boolean; scope: string }> =>
  (await api.get('/audit/verify')).data;

export const getIntelStatus = async (): Promise<IntelStatus> => (await api.get('/intel/status')).data;

export const getIntelMatches = async (limit = 50): Promise<{ items: IntelMatchLog[] }> =>
  (await api.get('/intel/matches', { params: { limit } })).data;

export const refreshIntelFeeds = async (): Promise<IntelStatus & { results: Record<string, number> }> =>
  (await api.post('/intel/refresh')).data;

export const getComponents = async (): Promise<ComponentsStatus> => (await api.get('/health/components')).data;

// ── Cases and investigation agents (P2) ──────────────────────────────────────────────────────

export const listCases = async (params: { status?: CaseStatus; severity?: Severity; limit?: number } = {}): Promise<{ items: CaseSummary[]; counts: CaseCounts }> =>
  (await api.get('/cases', { params })).data;
export const getCase = async (caseId: string): Promise<CaseDetail> => (await api.get(`/cases/${encodeURIComponent(caseId)}`)).data;
export const investigateCase = async (caseId: string): Promise<AgentRun> =>
  (await api.post(`/cases/${encodeURIComponent(caseId)}/investigate`, {})).data;
export const assignCase = async (caseId: string, assignee?: string): Promise<CaseSummary> =>
  (await api.post(`/cases/${encodeURIComponent(caseId)}/assign`, assignee ? { assignee } : {})).data;
export const addCaseNote = async (caseId: string, text: string): Promise<{ ok: boolean }> =>
  (await api.post(`/cases/${encodeURIComponent(caseId)}/notes`, { text })).data;
export const recordApproval = async (caseId: string, action: string, approve: boolean): Promise<{ ok: boolean; executed: boolean; note: string }> =>
  (await api.post(`/cases/${encodeURIComponent(caseId)}/approval`, { action, approve })).data;
export const resolveCase = async (caseId: string, outcome: Outcome, note?: string): Promise<CaseSummary> =>
  (await api.post(`/cases/${encodeURIComponent(caseId)}/resolve`, note ? { outcome, note } : { outcome })).data;
export const getAgentCatalog = async (): Promise<{ agents: AgentSpec[]; control_plane: Record<string, string | number> }> =>
  (await api.get('/agents/catalog')).data;
export const listAgentRuns = async (limit = 20): Promise<{ items: RunSummary[] }> => (await api.get('/agents/runs', { params: { limit } })).data;
export const getAgentRun = async (runId: string): Promise<AgentRun> => (await api.get(`/agents/runs/${encodeURIComponent(runId)}`)).data;
export const getAgentFeedback = async (): Promise<FeedbackReport> => (await api.get('/agents/feedback')).data;
export const getCredentialWorkspace = async (): Promise<import('../types/cases').CredentialWorkspace> =>
  (await api.get('/agents/credentials')).data;
