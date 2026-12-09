# Agentic investigation (P2)

Cases, the bounded investigation agents, and the console pages that show them.

## Cases

A case opens automatically when the policy engine sends a payment to **REVIEW** or **BLOCK**
(`backend/cases/store.py`, called from the webhook pipeline; a failure there never fails the payment).

- **Snapshot**: amount, risk factors, reason codes, observed velocity, credential signals, threat-intel
  matches and entity references. Customer, token and device ids are stored as keyed HMAC digests
  (`customer_…`, `token_…`, `device_…`, key `NETVRIO_PSEUDONYM_KEY` or `FINGERPRINT_HMAC_SECRET`).
  IPs are masked to /24. No raw identifiers are stored.
- **Status** `open → under_review → resolved` is separate from the **outcome** label
  `confirmed_fraud | legitimate | disputed | unknown`, which the analyst sets on resolve.
- **Timeline**: opened, assigned, notes (PII-masked), investigation runs, approvals and resolution, each with the actor.

API (analyst writes, analyst or auditor reads, tenant from the token, 404 across tenants):
`GET /cases`, `GET /cases/{id}`, `POST /cases/{id}/investigate | assign | notes | approval | resolve`,
`GET /agents/catalog | runs | runs/{id} | feedback`.

## Agents

| Agent | Responsibility | Tools (read-only) |
|---|---|---|
| Transaction Risk | Explain the deterministic risk factors | case snapshot, evidence |
| Behavioural Intelligence | Velocity and repeat cases for the customer | evidence |
| Credential Lifecycle | Expired, replaced, revoked or compromised credentials | evidence |
| Threat Intelligence | Matches by provenance, freshness, confidence; a match is not fraud | evidence |
| Fraud Network | Cases sharing pseudonymized entities; builds the relationship graph | evidence |
| Evidence Verification | Drops findings whose citations are missing, unknown, cross-tenant or future-dated | upstream findings |
| Investigation | Combines verified findings, lists gaps, contradictions, alternative explanations; proposes a disposition or abstains | upstream findings, evidence |
| Response Recommendation | Maps the disposition to policy-permitted actions and the approvals they need | upstream findings, snapshot |
| Feedback and Learning | Outcome stats per reason code; proposes reviews of noisy rules (never changes them) | resolved outcomes |

**Corroboration rule**: one signal source never makes a fraud call. `likely_fraud` needs strong findings
from two agents (or strong plus moderate from another); `suspicious` needs two supporting agents or a strong
independent signal (credential, intel, network). A lone amount rule, the main false-positive source in the
[served-pipeline benchmark](SERVED_PIPELINE_EVALUATION.md), gives `insufficient_evidence` and a step-up recommendation.

**Control plane** (`backend/agents/orchestrator.py`): typed outputs, per-agent tool allow-list, step budget
and timeout, one retry, dependency-failure propagation, cancellation between agents, a checkpoint after
every agent, and a full trace (tool calls with arguments, timings, results, errors).

**Authority**: agents never call a gateway and never change a decision. Approvals are recorded on the
timeline with `executed: false`. The deterministic policy engine stays the final authority.

**Mode**: deterministic. Agents reason with explicit rules over the case evidence, so results are
reproducible and nothing is sent to an external model. An LLM narrative layer can be added later behind
the verifier; it would need your approval (no PII may leave, NRM-11).

## Console pages

- **Overview** (`/overview`): next decision, backlog, critical cases, agent activity, system status, charts.
- **Investigations** (`/investigations`): split-pane case queue and workspace (findings with evidence chips,
  verification, recommendation with approve/reject, evidence, related cases, timeline, notes, resolve).
- **Agentic intelligence** (`/agentic`): execution graph from the recorded trace; click a node for its
  permitted tools, tool calls, output, errors and budget use. No node is shown as working unless the trace says so.
- **Credential protection** (`/credentials`): Zombie Card Saver cases with lifecycle, signals, reuse, recommendation, recorded remediation and an explicit enforcement state (Netvrio recommends; it does not revoke at a gateway).
- **Relationship graph** (`/network`): cases and entities from recent runs, type filters, search,
  neighbour highlight, and a table view of every edge.

No new dependencies: the graphs are plain SVG.
