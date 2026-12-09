"""Bounded multi-agent case investigation.

Each runtime agent has one responsibility, a typed output, an allow-list of read-only tools, a step
budget and a timeout. Agents never call payment gateways and never change a decision: the policy
engine stays the final authority, and every consequential recommendation needs a human approval.

Agents in this module are deterministic: they reason over the case evidence with explicit rules, so
the same case gives the same findings and nothing leaves the process. Every finding must cite
evidence ids; the Evidence Verification agent drops any finding whose citations do not resolve to
an evidence record of the same tenant.

Control plane: structured state, typed tools, least privilege, per-agent step limits and timeouts,
one retry per agent, cancellation between agents, a checkpoint after every agent, and a full trace.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set
import uuid

from backend.cases.store import CaseStore

# ── types ────────────────────────────────────────────────────────────────────────────────────


class BudgetExceeded(Exception):
    pass


class ToolNotPermitted(Exception):
    pass


@dataclass
class Finding:
    claim: str
    strength: str                 # strong | moderate | weak | context
    evidence_ids: List[str]
    agent: str = ""

    def to_dict(self) -> dict:
        return {"claim": self.claim, "strength": self.strength, "evidence_ids": self.evidence_ids, "agent": self.agent}


@dataclass
class AgentSpec:
    name: str
    title: str
    responsibility: str
    tools: List[str]
    depends_on: List[str]
    max_steps: int = 4
    timeout_ms: int = 2000
    output: str = "findings"

    def public(self) -> dict:
        return {"name": self.name, "title": self.title, "responsibility": self.responsibility,
                "tools": self.tools, "depends_on": self.depends_on, "max_steps": self.max_steps,
                "timeout_ms": self.timeout_ms, "output": self.output, "mode": "deterministic"}


@dataclass
class RunState:
    run_id: str
    tenant_id: str
    case: dict
    evidence: Dict[str, dict]
    outputs: Dict[str, dict] = field(default_factory=dict)
    trace: List[dict] = field(default_factory=list)


# ── evidence registry ────────────────────────────────────────────────────────────────────────


def build_evidence(tenant_id: str, case: dict, related: List[dict]) -> Dict[str, dict]:
    """Turn the case snapshot into addressable evidence records. Agents may only cite these."""
    snap = case.get("snapshot") or {}
    cid = case["case_id"]
    observed = snap.get("observed_at") or case.get("created_at")
    ev: Dict[str, dict] = {}

    def add(kind: str, source: str, summary: str, data: Optional[dict] = None) -> str:
        eid = f"ev_{cid[-8:]}_{len(ev) + 1:02d}"
        ev[eid] = {"id": eid, "kind": kind, "source": source, "summary": summary, "data": data or {},
                   "tenant_id": tenant_id, "observed_at": observed}
        return eid

    add("decision", "policy-engine",
        f"Policy decision {case['decision']} with reasons {', '.join(snap.get('reason_codes') or []) or 'none'}",
        {"decision": case["decision"], "reason_codes": snap.get("reason_codes") or [], "audit_id": case.get("audit_id")})
    if snap.get("amount") is not None:
        add("transaction", "webhook", f"Amount {snap.get('amount')} {snap.get('currency') or ''}".strip(),
            {"amount": snap.get("amount"), "currency": snap.get("currency")})
    for f in snap.get("risk_factors") or []:
        add("risk_factor", "risk-engine", f"{f.get('description')} (+{f.get('score_impact')})", f)
    for m in snap.get("missing_inputs") or []:
        add("missing_input", "risk-engine", f"Input '{m}' was missing", {"input": m})
    obs = snap.get("observed") or {}
    if obs.get("velocity_1h") is not None:
        add("velocity", "behaviour-tracker", f"{obs['velocity_1h']} payments by this customer in the last hour",
            {"velocity_1h": obs["velocity_1h"]})
    if obs.get("recent_reuse_count") is not None:
        add("token_reuse", "behaviour-tracker", f"Dead credential reused {obs['recent_reuse_count']} times in 24 h",
            {"recent_reuse_count": obs["recent_reuse_count"]})
    z = snap.get("zombie") or {}
    for sig in z.get("signals") or []:
        add("credential_signal", "zombie-card-saver", f"Credential signal {sig}",
            {"signal": sig, "severity": z.get("severity"), "lifecycle": z.get("lifecycle")})
    for m in snap.get("threat_matches") or []:
        add("threat_intel", m.get("source") or "threat-intel",
            f"{m.get('category')} match from {m.get('source')} (confidence {m.get('confidence')}"
            f"{', stale' if m.get('stale') else ''})", m)
    if snap.get("ml"):
        add("ml_score", "ml-second-opinion", f"ML fraud probability {snap['ml'].get('probability')}", snap["ml"])
    for r in related:
        add("related_case", "case-store",
            f"Case {r['case_id']} ({r['decision']}, {r['status']}) shares {', '.join(r['shared'])}",
            {"case_id": r["case_id"], "shared": r["shared"], "decision": r["decision"], "outcome": r.get("outcome")})
    return ev


def ids_of(state: RunState, *kinds: str) -> List[str]:
    return [e["id"] for e in state.evidence.values() if e["kind"] in kinds]


# ── tool broker ──────────────────────────────────────────────────────────────────────────────


class ToolBroker:
    """Read-only tools. The tenant comes from the case, never from the agent."""

    def __init__(self, state: RunState, spec: AgentSpec, entry: dict):
        self.state, self.spec, self.entry = state, spec, entry
        self.started = time.perf_counter()

    def call(self, tool: str, **args) -> Any:
        if tool not in self.spec.tools:
            raise ToolNotPermitted(f"{self.spec.name} may not call {tool}")
        if len(self.entry["tool_calls"]) >= self.spec.max_steps:
            raise BudgetExceeded(f"{self.spec.name} exceeded {self.spec.max_steps} tool calls")
        if (time.perf_counter() - self.started) * 1000 > self.spec.timeout_ms:
            raise BudgetExceeded(f"{self.spec.name} exceeded {self.spec.timeout_ms} ms")
        t0 = time.perf_counter()
        result = TOOLS[tool](self.state, **args)
        self.entry["tool_calls"].append({"tool": tool, "args": args, "ms": round((time.perf_counter() - t0) * 1000, 2),
                                         "result": _summarize(result)})
        return result


def _summarize(result: Any) -> str:
    if isinstance(result, list):
        return f"{len(result)} item(s)"
    if isinstance(result, dict):
        return f"{len(result)} field(s)"
    return str(result)[:80]


def _tool_snapshot(state: RunState) -> dict:
    return state.case.get("snapshot") or {}


def _tool_evidence(state: RunState, kinds: Optional[List[str]] = None) -> List[dict]:
    return [e for e in state.evidence.values() if not kinds or e["kind"] in kinds]


def _tool_upstream(state: RunState, agents: List[str]) -> Dict[str, dict]:
    return {a: state.outputs.get(a, {}) for a in agents}


TOOLS: Dict[str, Callable[..., Any]] = {
    "get_case_snapshot": _tool_snapshot,
    "get_evidence": _tool_evidence,
    "get_upstream_findings": _tool_upstream,
}

# ── agents ───────────────────────────────────────────────────────────────────────────────────

SPECS: List[AgentSpec] = [
    AgentSpec("transaction_risk", "Transaction Risk", "Explain the deterministic risk factors behind the decision.",
              ["get_case_snapshot", "get_evidence"], []),
    AgentSpec("behavioural", "Behavioural Intelligence", "Compare activity with observed velocity and prior cases.",
              ["get_evidence"], []),
    AgentSpec("credential_lifecycle", "Credential Lifecycle", "Assess expired, replaced, revoked or compromised credentials.",
              ["get_evidence"], []),
    AgentSpec("threat_intel", "Threat Intelligence", "Weigh indicator matches by provenance, freshness and confidence.",
              ["get_evidence"], []),
    AgentSpec("fraud_network", "Fraud Network", "Link this case to others sharing pseudonymized entities.",
              ["get_evidence"], []),
    AgentSpec("evidence_verifier", "Evidence Verification", "Reject findings whose evidence does not exist or crosses tenants.",
              ["get_upstream_findings"],
              ["transaction_risk", "behavioural", "credential_lifecycle", "threat_intel", "fraud_network"],
              output="verification"),
    AgentSpec("investigation", "Investigation",
              "Combine verified findings, flag gaps and contradictions, propose a disposition or abstain.",
              ["get_upstream_findings", "get_evidence"], ["evidence_verifier"]),
    AgentSpec("response", "Response Recommendation", "Recommend a policy-permitted action and the approvals it needs.",
              ["get_upstream_findings", "get_case_snapshot"], ["investigation"], output="recommendation"),
]
SPEC_BY_NAME = {s.name: s for s in SPECS}
DOMAIN_AGENTS = ["transaction_risk", "behavioural", "credential_lifecycle", "threat_intel", "fraud_network"]


def agent_transaction_risk(state: RunState, tools: ToolBroker) -> dict:
    snap = tools.call("get_case_snapshot")
    factors = tools.call("get_evidence", kinds=["risk_factor", "transaction", "missing_input"])
    findings = []
    for e in factors:
        if e["kind"] == "risk_factor" and e["data"].get("score_impact", 0) > 0:
            impact = float(e["data"]["score_impact"])
            strength = "strong" if impact >= 40 else "moderate" if impact >= 20 else "weak"
            findings.append(Finding(f"Risk factor: {e['data'].get('description')}", strength, [e["id"]]))
        elif e["kind"] == "missing_input":
            findings.append(Finding(f"Evidence gap: {e['data']['input']} missing, so risk is unknown rather than low",
                                    "context", [e["id"]]))
    summary = f"Risk score {snap.get('risk_score')} ({snap.get('risk_level')}) from {len(findings)} factor(s)."
    return {"findings": findings, "summary": summary}


def agent_behavioural(state: RunState, tools: ToolBroker) -> dict:
    ev = tools.call("get_evidence", kinds=["velocity", "related_case"])
    findings = []
    for e in ev:
        if e["kind"] == "velocity":
            v = e["data"]["velocity_1h"]
            if v >= 5:
                findings.append(Finding(f"High velocity: {v} payments in one hour", "strong", [e["id"]]))
            elif v >= 3:
                findings.append(Finding(f"Elevated velocity: {v} payments in one hour", "weak", [e["id"]]))
    same_customer = [e for e in ev if e["kind"] == "related_case" and "customer" in e["data"]["shared"]]
    if same_customer:
        findings.append(Finding(f"Customer appears in {len(same_customer)} other case(s)",
                                "moderate" if len(same_customer) >= 2 else "weak", [e["id"] for e in same_customer]))
    summary = "No behavioural deviation observed." if not findings else f"{len(findings)} behavioural signal(s)."
    return {"findings": findings, "summary": summary}


def agent_credential(state: RunState, tools: ToolBroker) -> dict:
    ev = tools.call("get_evidence", kinds=["credential_signal", "token_reuse"])
    findings = []
    for e in ev:
        if e["kind"] == "credential_signal":
            sig = e["data"]["signal"]
            strong = sig in ("REVOKED_TOKEN_REUSE", "COMPROMISED_SOURCE", "HIGH_VELOCITY_REUSE")
            findings.append(Finding(f"Credential: {sig.replace('_', ' ').lower()}", "strong" if strong else "moderate",
                                    [e["id"]]))
        elif e["data"]["recent_reuse_count"] > 0:
            findings.append(Finding(f"Dead credential reused {e['data']['recent_reuse_count']} time(s) in 24 h",
                                    "moderate", [e["id"]]))
    summary = "Credential lifecycle is clean." if not findings else f"{len(findings)} credential signal(s)."
    return {"findings": findings, "summary": summary}


def agent_threat_intel(state: RunState, tools: ToolBroker) -> dict:
    ev = tools.call("get_evidence", kinds=["threat_intel"])
    findings = []
    for e in ev:
        d = e["data"]
        conf = float(d.get("confidence") or 0)
        if d.get("stale"):
            strength, note = "weak", " from a stale feed"
        else:
            strength, note = ("strong" if conf >= 0.85 else "moderate" if conf >= 0.6 else "weak"), ""
        findings.append(Finding(f"Indicator match: {d.get('category')} via {d.get('source')}{note}. "
                                "A match is evidence, not confirmed fraud.", strength, [e["id"]]))
    return {"findings": findings, "summary": f"{len(findings)} indicator match(es)." if findings else "No indicator matches."}


def agent_network(state: RunState, tools: ToolBroker) -> dict:
    ev = tools.call("get_evidence", kinds=["related_case"])
    findings = []
    nodes = [{"id": state.case["case_id"], "type": "case", "label": state.case["case_id"],
              "decision": state.case["decision"]}]
    edges = []
    entities = (state.case.get("snapshot") or {}).get("entities") or {}
    for kind, ref in entities.items():
        if ref:
            nodes.append({"id": ref, "type": kind, "label": ref})
            edges.append({"source": state.case["case_id"], "target": ref, "relation": kind, "basis": "observed"})
    for e in ev:
        other = e["data"]["case_id"]
        nodes.append({"id": other, "type": "case", "label": other, "decision": e["data"]["decision"]})
        for kind in e["data"]["shared"]:
            if entities.get(kind):
                edges.append({"source": other, "target": entities[kind], "relation": kind, "basis": "observed"})
    confirmed = [e for e in ev if e["data"].get("outcome") == "confirmed_fraud"]
    if confirmed:
        findings.append(Finding(f"Linked to {len(confirmed)} case(s) confirmed as fraud", "strong",
                                [e["id"] for e in confirmed]))
    if len(ev) >= 3:
        findings.append(Finding(f"Cluster of {len(ev) + 1} cases sharing entities; an association, not proof",
                                "moderate", [e["id"] for e in ev]))
    elif ev:
        findings.append(Finding(f"Shares entities with {len(ev)} other case(s)", "weak", [e["id"] for e in ev]))
    return {"findings": findings, "graph": {"nodes": nodes, "edges": edges},
            "summary": f"{len(ev)} related case(s)." if ev else "No related cases."}


ALTERNATIVES = {
    "high amount": "A legitimate large purchase by a known customer.",
    "velocity": "A genuine retry burst after declined attempts, or a shared family account.",
    "credential": "A merchant retrying with a stale token after the card was reissued.",
    "indicator": "A shared or VPN IP address used by many legitimate customers.",
}


def agent_investigation(state: RunState, tools: ToolBroker) -> dict:
    upstream = tools.call("get_upstream_findings", agents=DOMAIN_AGENTS)
    all_f: List[Finding] = [f for out in upstream.values() for f in out.get("findings", [])]
    strong = [f for f in all_f if f.strength == "strong"]
    moderate = [f for f in all_f if f.strength == "moderate"]
    gaps = [f for f in all_f if f.claim.startswith("Evidence gap")]
    decision_ev = tools.call("get_evidence", kinds=["decision"])
    contradictions = []
    if state.case["decision"] == "BLOCK" and not strong and not moderate:
        contradictions.append("Blocked by policy, but no agent found strong or moderate supporting evidence.")
    if state.case["decision"] == "REVIEW" and len(strong) >= 2:
        contradictions.append("Only sent to review, yet two or more strong signals are present.")
    alternatives = sorted({text for key, text in ALTERNATIVES.items()
                           if any(key in f.claim.lower() for f in all_f)})
    # Corroboration rule: one signal source alone never makes a fraud call. The benchmark showed a
    # lone amount rule is the main source of false positives, so it leads to step-up, not decline.
    strong_agents = {f.agent for f in strong}
    support_agents = strong_agents | {f.agent for f in moderate}
    independent = {"credential_lifecycle", "threat_intel", "fraud_network"}
    if len(strong_agents) >= 2:
        disposition, confidence = "likely_fraud", "high"
    elif strong_agents and len(support_agents) >= 2:
        disposition, confidence = "likely_fraud", "medium"
    elif len(support_agents) >= 2 or (strong_agents & independent):
        disposition, confidence = "suspicious", "medium"
    elif strong or moderate or gaps or not all_f:
        disposition, confidence = "insufficient_evidence", "low"
    else:
        disposition, confidence = "likely_legitimate", "low"
    cited = [e["id"] for e in decision_ev] + [i for f in strong + moderate for i in f.evidence_ids][:6]
    findings = [Finding(f"Disposition: {disposition.replace('_', ' ')} ({confidence} confidence)", "context", cited)]
    if citation_problem(state, findings[0]):  # cannot happen with verified inputs; fail closed if it does
        raise RuntimeError("investigation produced an unverifiable citation")
    return {"findings": findings, "disposition": disposition, "confidence": confidence,
            "abstained": disposition == "insufficient_evidence", "contradictions": contradictions,
            "gaps": [f.claim for f in gaps], "alternatives": alternatives,
            "counts": {"strong": len(strong), "moderate": len(moderate), "weak": len(all_f) - len(strong) - len(moderate)},
            "summary": f"{disposition.replace('_', ' ').capitalize()} from {len(strong)} strong and {len(moderate)} moderate finding(s)."}


def citation_problem(state: RunState, f: Finding) -> Optional[str]:
    """Why a finding's citations fail, or None when every cited record exists for this tenant."""
    if not f.evidence_ids:
        return "no citation"
    if any(i not in state.evidence for i in f.evidence_ids):
        return "unknown evidence"
    if any(state.evidence[i]["tenant_id"] != state.tenant_id for i in f.evidence_ids):
        return "cross-tenant"
    if any((state.evidence[i].get("observed_at") or 0) > time.time() + 60 for i in f.evidence_ids):
        return "future timestamp"
    return None


def agent_verifier(state: RunState, tools: ToolBroker) -> dict:
    upstream = tools.call("get_upstream_findings", agents=DOMAIN_AGENTS)
    checked = rejected = 0
    problems = []
    for agent, out in upstream.items():
        kept = []
        for f in out.get("findings", []):
            checked += 1
            problem = citation_problem(state, f)
            if problem:
                rejected += 1
                problems.append({"agent": agent, "claim": f.claim, "reason": problem})
            else:
                kept.append(f)
        out["findings"] = kept  # downstream agents only ever see verified findings
    status = "verified" if not rejected else "partially_verified"
    return {"findings": [], "checked": checked, "rejected": rejected, "problems": problems, "status": status,
            "summary": f"{checked - rejected} of {checked} finding(s) verified against evidence."}


def agent_response(state: RunState, tools: ToolBroker) -> dict:
    up = tools.call("get_upstream_findings", agents=["investigation", "credential_lifecycle"])
    snap = tools.call("get_case_snapshot")
    disposition = up["investigation"].get("disposition", "insufficient_evidence")
    decision = state.case["decision"]
    cred_strong = any(f.strength == "strong" for f in up["credential_lifecycle"].get("findings", []))
    actions = []
    if disposition in ("likely_fraud", "suspicious"):
        actions.append({"action": "keep_blocked" if decision == "BLOCK" else "decline_payment",
                        "why": "Supporting evidence outweighs alternatives.", "requires_approval": decision != "BLOCK"})
        if cred_strong:
            actions.append({"action": "recommend_token_revocation",
                            "why": "Strong credential lifecycle signal. Netvrio does not revoke tokens itself; "
                                   "the merchant or issuer acts on this.", "requires_approval": True})
    elif disposition == "likely_legitimate":
        actions.append({"action": "approve_payment", "why": "No strong or moderate evidence of fraud.",
                        "requires_approval": True})
    else:
        actions.append({"action": "request_step_up", "why": "Evidence is insufficient either way; ask the customer to verify.",
                        "requires_approval": True})
    return {"findings": [], "actions": actions, "policy_decision": decision,
            "policy_authority": "The deterministic policy engine's decision stands until an analyst approves a change.",
            "rollback": "Approvals are recorded only; nothing is sent to a gateway, so there is nothing to roll back.",
            "risk_score": snap.get("risk_score"),
            "summary": f"Recommend {actions[0]['action'].replace('_', ' ')}; human approval required."}


RUNNERS: Dict[str, Callable[[RunState, ToolBroker], dict]] = {
    "transaction_risk": agent_transaction_risk,
    "behavioural": agent_behavioural,
    "credential_lifecycle": agent_credential,
    "threat_intel": agent_threat_intel,
    "fraud_network": agent_network,
    "investigation": agent_investigation,
    "evidence_verifier": agent_verifier,
    "response": agent_response,
}

# ── orchestration ────────────────────────────────────────────────────────────────────────────

_cancelled: Set[str] = set()
_cancel_lock = threading.Lock()


def cancel(run_id: str) -> None:
    with _cancel_lock:
        _cancelled.add(run_id)


def _is_cancelled(run_id: str) -> bool:
    with _cancel_lock:
        return run_id in _cancelled


def _serializable(out: dict) -> dict:
    return {k: ([f.to_dict() for f in v] if k == "findings" else v) for k, v in out.items()}


def investigate(store: CaseStore, tenant_id: str, case_id: str, actor: str,
                publish: Optional[Callable[[dict], None]] = None, retries: int = 1) -> Optional[dict]:
    case = store.get(tenant_id, case_id)
    if case is None:
        return None
    entities = (case.get("snapshot") or {}).get("entities") or {}
    related = store.related(tenant_id, case_id, entities)
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    state = RunState(run_id, tenant_id, case, build_evidence(tenant_id, case, related))
    run = {"run_id": run_id, "case_id": case_id, "tenant_id": tenant_id, "status": "running",
           "started_at": time.time(), "trace": state.trace}
    store.save_run(run)
    store.add_event(tenant_id, case_id, actor, "investigation_started", {"run_id": run_id})
    emit = publish or (lambda e: None)

    for spec in SPECS:
        entry = {"agent": spec.name, "title": spec.title, "status": "running", "started_at": time.time(),
                 "tool_calls": [], "attempts": 0, "depends_on": spec.depends_on}
        state.trace.append(entry)
        if _is_cancelled(run_id):
            entry.update(status="cancelled", finished_at=time.time())
            run["status"] = "cancelled"
            break
        failed_deps = [d for d in spec.depends_on if state.outputs.get(d, {}).get("_status") == "failed"]
        emit({"type": "agent", "run_id": run_id, "case_id": case_id, "agent": spec.name, "status": "running"})
        t0 = time.perf_counter()
        out: Optional[dict] = None
        while entry["attempts"] <= retries and out is None:
            entry["attempts"] += 1
            try:
                if failed_deps:
                    raise RuntimeError(f"dependency failed: {', '.join(failed_deps)}")
                out = RUNNERS[spec.name](state, ToolBroker(state, spec, entry))
                for f in out.get("findings", []):
                    f.agent = spec.name
            except (BudgetExceeded, ToolNotPermitted) as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"
                break
            except Exception as exc:  # noqa: BLE001 - an agent failure is recorded, never raised
                entry["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
                if failed_deps:
                    break
        duration = round((time.perf_counter() - t0) * 1000, 2)
        if out is None:
            state.outputs[spec.name] = {"_status": "failed", "findings": []}
            entry.update(status="failed", duration_ms=duration, finished_at=time.time())
        else:
            out["_status"] = "abstained" if out.get("abstained") else "completed"
            state.outputs[spec.name] = out
            entry.update(status=out["_status"], duration_ms=duration, finished_at=time.time(),
                         summary=out.get("summary"))
        emit({"type": "agent", "run_id": run_id, "case_id": case_id, "agent": spec.name, "status": entry["status"]})
        store.save_run(run)  # checkpoint

    # Findings are finalized after verification removed unsupported ones.
    for entry in state.trace:
        out = state.outputs.get(entry["agent"])
        if out is not None:
            entry["output"] = _serializable({k: v for k, v in out.items() if k != "_status"})
    if run["status"] == "running":
        run["status"] = "failed" if any(e["status"] == "failed" for e in state.trace) else "completed"
    inv = state.outputs.get("investigation", {})
    resp = state.outputs.get("response", {})
    ver = state.outputs.get("evidence_verifier", {})
    run["report"] = {
        "disposition": inv.get("disposition"), "confidence": inv.get("confidence"),
        "abstained": inv.get("abstained"), "contradictions": inv.get("contradictions", []),
        "gaps": inv.get("gaps", []), "alternatives": inv.get("alternatives", []),
        "findings": [f.to_dict() for name in RUNNERS for f in state.outputs.get(name, {}).get("findings", [])
                     if name not in ("investigation",)],
        "verification": {k: ver.get(k) for k in ("status", "checked", "rejected", "problems")},
        "recommendation": {k: resp.get(k) for k in ("actions", "policy_decision", "policy_authority", "rollback")},
        "graph": state.outputs.get("fraud_network", {}).get("graph"),
        "evidence": list(state.evidence.values()),
    }
    run["finished_at"] = time.time()
    store.save_run(run)
    store.add_event(tenant_id, case_id, "agent:investigation", "investigation_finished",
                    {"run_id": run_id, "status": run["status"], "disposition": inv.get("disposition"),
                     "confidence": inv.get("confidence")})
    if case["status"] == "open":
        store.update(tenant_id, case_id, actor, "status_changed", {"to": "under_review"}, status="under_review")
    emit({"type": "agent", "run_id": run_id, "case_id": case_id, "agent": "_run", "status": run["status"]})
    return store.get_run(tenant_id, run_id)


def catalog() -> List[dict]:
    return [s.public() for s in SPECS] + [{
        "name": "feedback", "title": "Feedback and Learning",
        "responsibility": "Summarize verified analyst outcomes per reason code and propose reviews of noisy rules.",
        "tools": ["resolved_outcomes"], "depends_on": [], "max_steps": 1, "timeout_ms": 2000,
        "output": "proposals", "mode": "deterministic"}]


def feedback_report(store: CaseStore, tenant_id: str, min_cases: int = 5) -> dict:
    """Proposals only. Nothing changes a rule or model without evaluation and human approval."""
    outcomes = store.resolved_outcomes(tenant_id)
    by_code: Dict[str, Dict[str, int]] = {}
    for o in outcomes:
        for code in o["reason_codes"] or ["(none)"]:
            c = by_code.setdefault(code, {"total": 0, "legitimate": 0, "confirmed_fraud": 0})
            c["total"] += 1
            if o["outcome"] in ("legitimate", "confirmed_fraud"):
                c[o["outcome"]] += 1
    proposals = []
    for code, c in sorted(by_code.items()):
        labelled = c["legitimate"] + c["confirmed_fraud"]
        if labelled >= min_cases and c["legitimate"] / labelled >= 0.8:
            proposals.append({"reason_code": code, "proposal": "review_threshold",
                              "why": f"{c['legitimate']} of {labelled} labelled cases were legitimate.",
                              "requires": "offline evaluation + policy_admin approval"})
    return {"resolved_cases": len(outcomes), "by_reason_code": by_code, "proposals": proposals,
            "min_labelled_cases": min_cases,
            "note": "Proposals only. Rules and models change only after evaluation and approval."}
