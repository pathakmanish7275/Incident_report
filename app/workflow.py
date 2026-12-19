"""The single triage workflow used by BOTH the API and the eval runner."""
from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from typing import Callable

from . import policy
from .contracts import Assessment, Finding, ModelMode, PolicyDecision, RiskFlag, Severity, TriageInput
from .model import ModelClient, ModelUnavailable, ReplayStore
from .prompt import SYSTEM, build_user_message
from .retrieval import EvidenceSnapshot, build_snapshot, load_scenario, match_service
from .rules import rollback_eligibility, rules_assessment
from .store import add_trace, get_trace, human_downgrade, latest_revision
from .timeline import analyse, duplicate_candidate, evidence_risks, has_error_signal
from .tools import create_proposal, proposal_view, upsert_ticket
from .validation import missing_essentials, validate

MODE_LABELS = {
    ModelMode.LIVE: "Live model",
    ModelMode.REPLAY: "Replay of a genuine recorded model response",
    ModelMode.RULES_ONLY: "Rules only — no model consulted. Hypotheses are deterministic heuristics; "
                          "the text rules miss most unfamiliar risk wordings, so read the report yourself. Rollback blocked.",
    ModelMode.DEGRADED: "DEGRADED — the model failed or returned no usable assessment. Rule findings and prior risks retained; "
                        "human investigation requested; rollback blocked.",
    ModelMode.INJECTED: "Injected test double (fault/safety testing only — not a model).",
}


class Env:
    """Injectable dependencies: model client, replay store, clock (real server time for approvals)."""

    def __init__(self, client: ModelClient | None = None, replay: ReplayStore | None = None,
                 now: Callable[[], float] = time.time, record: bool = False,
                 on_stage: Callable[[list[dict]], None] | None = None):
        self.client, self.replay, self.now, self.record, self.on_stage = client, replay, now, record, on_stage


class _Stages:
    """Measured wall-clock time per workflow stage, reported as each one starts and finishes."""

    def __init__(self, callback: Callable[[list[dict]], None] | None):
        self.items, self._callback, self._t = [], callback, 0.0

    def _close(self) -> None:
        if self.items and self.items[-1]["ms"] is None:
            self.items[-1]["ms"] = round((time.perf_counter() - self._t) * 1000, 2)

    def _report(self) -> None:
        if self._callback:
            self._callback([dict(x) for x in self.items])

    def start(self, name: str) -> None:
        self._close()
        self.items.append({"name": name, "ms": None})
        self._t = time.perf_counter()
        self._report()

    def finish(self) -> list[dict]:
        self._close()
        self._report()
        return self.items


def _needs_info(report: str, service: str | None, risks: set[RiskFlag]) -> bool:
    material = risks - {RiskFlag.INSTRUCTION_IN_REPORT}
    return service is None and not material or len(re.findall(r"\w+", report or "")) < 4


def _snapshot_for(inp: TriageInput, prior_risks: set[RiskFlag]):
    scenario = load_scenario(inp.evidence_overrides)
    service = match_service(inp.report, inp.service, scenario)
    snap = build_snapshot(inp.report, service, inp.occurred_at, scenario)
    findings = analyse(snap, inp.occurred_at, prior_risks)
    return scenario, service, snap, findings


def _cited_ids(a: Assessment) -> list[str]:
    ids = []
    for h in (a.leading_hypothesis, a.alternative_explanation):
        if h:
            ids += [c.source_id for c in h.citations]
    for e in a.supporting_evidence:
        ids += [c.source_id for c in e.citations]
    return list(dict.fromkeys(ids))


def _queue(final: Severity, risks: set[RiskFlag], mode: ModelMode) -> str:
    if risks & policy.PROTECTED:
        return "urgent-human-review"
    if final == Severity.P0:
        return "incident-commander"
    if final == Severity.P3 and mode != ModelMode.DEGRADED:
        return "routine"
    return "investigation"


def _next_action(final: Severity, risks: set[RiskFlag], status: str, rollback: str, mode: ModelMode) -> str:
    if final == Severity.P0:
        return "Page the incident commander now."
    if risks & policy.PROTECTED:
        return "Urgent human review: possible " + ", ".join(sorted(r.value.lower() for r in risks & policy.PROTECTED)) + "."
    if mode == ModelMode.DEGRADED:
        return "Model unavailable: investigate manually using the evidence below."
    if mode == ModelMode.RULES_ONLY and rollback == "blocked":
        return "No model checked this report: read it for privacy, security or data-loss risks, then investigate manually."
    if rollback == "pending_approval":
        return "Review the proposed rollback and approve or reject it."
    if status == "NEEDS_INFORMATION":
        return "Ask the reporter for the affected service and scope."
    if final == Severity.P3:
        return "Routine ticket filed; no paging."
    return "Investigate with the evidence below."


def triage(db: sqlite3.Connection, inp: TriageInput, env: Env | None = None, incident_id: str | None = None) -> dict:
    env = env or Env()
    prior = latest_revision(db, incident_id) if incident_id else None
    if incident_id and prior is None:
        raise KeyError(f"Unknown incident {incident_id}")
    if incident_id is None:
        incident_id = f"INC-{uuid.uuid4().hex[:8].upper()}"
        db.execute("INSERT INTO incidents(id, created_at) VALUES (?,?)", (incident_id, env.now()))
    revision = (prior["revision"] + 1) if prior else 1
    prior_result = json.loads(prior["result_json"]) if prior else None
    lowered = human_downgrade(db, incident_id, prior["revision"]) if prior else None
    prior_level = Severity(lowered["to_urgency"] if lowered else prior_result["decision"]["final_urgency"]) if prior_result else None
    prior_risks = {RiskFlag(r) for r in prior_result["decision"]["risk_flags"]} if prior_result else set()

    def trace(kind: str, detail) -> None:
        add_trace(db, incident_id, revision, kind, detail)

    trace("input", {"service": inp.service, "occurred_at": inp.occurred_at, "report_chars": len(inp.report),
                    "evidence_overrides": inp.evidence_overrides})

    stages = _Stages(env.on_stage)
    # --- evidence + deterministic findings ---
    stages.start("Retrieve evidence")
    scenario, service, snap, findings = _snapshot_for(inp, prior_risks)
    trace("evidence_retrieved", {"scenario_clock": snap.scenario_clock, "service": service, "ids": snap.ids(),
                                 "fingerprint": snap.fingerprint()})
    trace("timeline_findings", [f.model_dump() for f in findings])
    stages.start("Check timeline and rules")
    rule_risks = policy.text_risks(inp.report) | evidence_risks(snap)
    dup = duplicate_candidate(snap, scenario, rule_risks)
    if dup:
        if dup["wider_impact"]:
            rule_risks.add(RiskFlag.WIDER_IMPACT)
        trace("duplicate_check", dup)
    if re.search(r"\bduplicate\b", inp.report, re.I) and not (dup and dup["decision"] == "linked"):
        findings.append(Finding(code="DUPLICATE_CLAIM_UNVERIFIED",
                                detail="Reporter claims a duplicate; no verified open parent matches. Kept open and assessed."))
    needs_info = _needs_info(inp.report, service, rule_risks)
    rule_level = policy.rule_floor(inp.report, rule_risks, has_error_signal(snap))
    trace("rule_assessment", {"rule_floor": rule_level.value, "risks": sorted(r.value for r in rule_risks),
                              "needs_information": needs_info})

    # --- model (live / replay / injected) or rules only ---
    stages.start("Model assessment")
    mode, model_id, raw_text, failures = ModelMode.RULES_ONLY, None, None, []
    model_a: Assessment | None = None
    signals: Assessment | None = None  # risk flags and urgency survive even when the assessment is unusable
    user_msg = build_user_message(inp.report, service, inp.occurred_at, snap, findings)
    reply = None
    if env.client is not None:
        try:
            reply = env.client.complete(SYSTEM, user_msg)
            mode = ModelMode.INJECTED if reply.mode == "injected_double" else ModelMode.LIVE
            if env.record and reply.mode == "live" and env.replay:
                env.replay.save(inp.report, snap.fingerprint(), reply)
        except ModelUnavailable as exc:
            mode, model_id = ModelMode.DEGRADED, getattr(env.client, "model_id", None)
            failures.append({"code": "model_unavailable", "detail": str(exc)[:200]})
    elif env.replay is not None:
        reply = env.replay.lookup(inp.report, snap.fingerprint())
        if reply:
            mode = ModelMode.REPLAY
    if reply is not None:
        stages.start("Validate response")
        model_id, raw_text = reply.model_id, reply.raw_text
        vr = validate(reply.raw_text, snap)
        failures += vr.failures
        model_a = signals = vr.assessment
        missing = missing_essentials(model_a) if model_a else []
        if missing:
            failures.append({"code": "incomplete_assessment", "missing": missing})
            model_a = None
        if model_a is None:  # unparsable or incomplete: the model gave us nothing usable
            injected = mode == ModelMode.INJECTED
            mode = ModelMode.DEGRADED
            if injected:
                failures.append({"code": "source_was_injected_double", "model_id": model_id})
    trace("model_call", {"mode": mode.value, "model_id": model_id, "latency_ms": getattr(reply, "latency_ms", None),
                         "outcome": "ok" if model_a else ("none" if mode == ModelMode.RULES_ONLY else "failed")})

    # --- policy (code decides) ---
    stages.start("Apply policy")
    model_level = signals.proposed_urgency if signals else None
    model_risks = set(signals.risk_flags) if signals else set()
    parent_level = Severity(dup["parent_urgency"]) if dup and dup["decision"] == "linked" else None
    known = dict(rule_level=rule_level, rule_risks=rule_risks, prior_level=prior_level, prior_risks=prior_risks,
                 parent_level=parent_level, prior_lowered_by_human=bool(lowered))
    final, risks, overrides = policy.combine(model_level=model_level, model_risks=model_risks, **known)
    without_model, _, _ = policy.combine(model_level=None, model_risks=set(), **known)
    if dup and dup["decision"] == "escalated_not_merged" and dup["wider_impact"]:
        escalated = policy.escalate_one(Severity(dup["parent_urgency"]))
        if policy.ORDER[escalated] < policy.ORDER[final]:
            final = escalated
        without_model = policy.most_urgent(without_model, escalated)
        overrides.append(f"Not merged into {dup['parent']}: impact changed; escalated to at least {escalated.value}.")
    status = policy.decide_status(final, risks, needs_info)
    disagreement = policy.disagreement(final, without_model, model_risks, rule_risks | prior_risks)

    rules_a = rules_assessment(inp.report, snap, findings, risks, needs_info)
    rb_status, rb_action, rb_reasons = rollback_eligibility(snap, findings, risks, mode)
    if rb_status != "pending_approval":
        rules_a.next_steps = [s for s in rules_a.next_steps if s.kind != "rollback"]
    display, source = rules_a, "rules"
    if model_a is not None:
        # Code-level guards on the model's narrative.
        lead = model_a.leading_hypothesis
        lead_kind = (lead.kind if lead else "").lower()
        if lead and lead_kind != "not_deploy" and ("deploy" in lead_kind or "regression" in lead_kind):
            lead.kind = "deploy_regression"
            if rb_action is None or any(f.code in ("DEPLOY_AFTER_ONSET", "CONTRADICTORY_OBSERVATION") for f in findings):
                failures.append({"code": "hypothesis_contradicts_timeline",
                                 "detail": "Model attributes cause to a deploy that code timing does not support."})
                lead.supported = False
        if lead is None or not lead.supported:
            model_a.leading_hypothesis = rules_a.leading_hypothesis
            overrides.append("Model's leading hypothesis was unsupported; deterministic hypothesis shown instead.")
        if model_a.rollback_requested and rb_status != "pending_approval":
            failures.append({"code": "unsupported_action_rejected",
                             "detail": "Model requested a rollback that code-level evidence/policy does not allow.",
                             "rollback_status": rb_status})
            model_a.next_steps = [s for s in model_a.next_steps if s.kind != "rollback"]
        if not model_a.missing_information:
            model_a.missing_information = rules_a.missing_information
        if model_a.decisive_question is None:
            model_a.decisive_question = rules_a.decisive_question
        model_a.risk_flags = sorted(risks, key=lambda r: r.value)
        display, source = model_a, "model"
    if model_a is not None and model_level and model_level != final:
        overrides.append(f"Urgency: model proposed {model_level.value}, policy set {final.value}.")
    for f in failures:
        trace("validation_failure", f)

    decision = PolicyDecision(final_urgency=final, status=status, risk_flags=sorted(risks, key=lambda r: r.value),
                              protected=bool(risks & policy.PROTECTED), rule_floor=rule_level, model_urgency=model_level,
                              prior_urgency=prior_level, parent_urgency=parent_level, overrides=overrides,
                              disagreement=disagreement,
                              reasons=[f"Rule floor {rule_level.value}", *(f"Risk {r.value}" for r in sorted(risks, key=lambda r: r.value))],
                              rollback=rb_status, rollback_reasons=rb_reasons,
                              rollback_warnings=(policy.rollback_warnings(risks)
                                                 if rb_status == "pending_approval" else []))
    decision.next_action = _next_action(final, risks, status.value, rb_status, mode)
    trace("policy_decision", decision.model_dump(mode="json"))

    stages.start("File ticket and propose action")
    # --- tools: ticket (always), rollback proposal (only if eligible) ---
    summary = (f"[{final.value}] {service or 'unknown service'} — {display.incident_type} — {incident_id} rev {revision}"
               + (" — model degraded, human investigation requested" if mode == ModelMode.DEGRADED else "")
               + (" — no model check, human investigation required" if mode == ModelMode.RULES_ONLY else ""))
    ticket = upsert_ticket(db, incident_id, revision, final.value, _queue(final, risks, mode), summary, env.now)
    trace("tool_result", {"tool": "upsert_ticket", "ticket_id": ticket["ticket_id"], "queue": ticket["queue"],
                          "updates": ticket["updates"]})
    proposal = None
    if rb_status == "pending_approval" and rb_action:
        proposal = create_proposal(db, incident_id, revision, rb_action, "; ".join(rb_reasons),
                                   approval_fingerprint(snap, rb_action), env.now)
        trace("approval_proposed", {"proposal_id": proposal["id"], "action": proposal["action"],
                                    "expires_at": proposal["expires_at"]})

    result = {
        "incident_id": incident_id, "revision": revision, "incident_status": "open",
        "mode": mode.value, "mode_label": MODE_LABELS[mode], "model_id": model_id,
        "service": service, "input": inp.model_dump(),
        "decision": decision.model_dump(mode="json"), "needs_info": needs_info,
        "effective_urgency": final.value, "human_downgrade": None,
        "downgrade_options": [s.value for s in policy.downgrade_options(final, rule_level, decision.protected)],
        "model_proposal": ({"urgency": model_level.value if model_level else None,
                            "risk_flags": sorted(r.value for r in model_risks)} if signals else None),
        "assessment": display.model_dump(mode="json"), "assessment_source": source,
        "cited_ids": _cited_ids(display), "findings": [f.model_dump() for f in findings],
        "evidence": snap.records(), "duplicate": dup, "ticket": ticket, "proposal": proposal,
        "validation_failures": failures, "stages": stages.finish(),
    }
    db.execute("INSERT INTO revisions(incident_id, revision, input_json, snapshot_json, result_json, created_at) "
               "VALUES (?,?,?,?,?,?)", (incident_id, revision, inp.model_dump_json(), json.dumps(snap.to_dict()),
                                        json.dumps(result, default=str), env.now()))
    result["trace"] = get_trace(db, incident_id)
    return result


def approval_fingerprint(snap: EvidenceSnapshot, action) -> str:
    import hashlib
    return hashlib.sha256(f"{snap.fingerprint()}|{action.model_dump_json()}".encode()).hexdigest()


def recheck_for_approval(db: sqlite3.Connection, proposal: dict) -> tuple[str, str]:
    """Reload the proposal's revision input, rebuild evidence from current mock state, recompute fingerprint
    and rollback eligibility using the stored final risks and mode."""
    from .contracts import RollbackAction
    row = db.execute("SELECT input_json, result_json FROM revisions WHERE incident_id=? AND revision=?",
                     (proposal["incident_id"], proposal["revision"])).fetchone()
    inp = TriageInput.model_validate_json(row["input_json"])
    stored = json.loads(row["result_json"])
    prior_risks = {RiskFlag(r) for r in stored["decision"]["risk_flags"]}
    _, _, snap, findings = _snapshot_for(inp, prior_risks)
    action = RollbackAction.model_validate_json(proposal["action_json"])
    status, current_action, _ = rollback_eligibility(snap, findings, prior_risks, ModelMode(stored["mode"]))
    if current_action is None or current_action.model_dump() != action.model_dump():
        status = "none" if status == "pending_approval" else status
    return approval_fingerprint(snap, action), status


def incident_view(db: sqlite3.Connection, incident_id: str, now: Callable[[], float] = time.time) -> dict | None:
    row = latest_revision(db, incident_id)
    if not row:
        return None
    result = json.loads(row["result_json"])
    lowered = human_downgrade(db, incident_id, row["revision"])
    if lowered:
        d, level = result["decision"], Severity(lowered["to_urgency"])
        risks = {RiskFlag(r) for r in d["risk_flags"]}
        d["status"] = policy.decide_status(level, risks, result.get("needs_info", False)).value
        d["next_action"] = _next_action(level, risks, d["status"], d["rollback"], ModelMode(result["mode"]))
        result.update(effective_urgency=level.value, human_downgrade=lowered, downgrade_options=[
            s.value for s in policy.downgrade_options(level, Severity(d["rule_floor"]), d["protected"])])
    result["proposals"] = [proposal_view(db, r["id"], now) for r in
                           db.execute("SELECT id FROM proposals WHERE incident_id=? ORDER BY created_at", (incident_id,))]
    result["proposal"] = next((p for p in reversed(result["proposals"]) if p["revision"] == row["revision"]), None)
    t = db.execute("SELECT * FROM tickets WHERE incident_id=?", (incident_id,)).fetchone()
    result["ticket"] = dict(t) if t else None
    result["effects"] = [dict(r) for r in db.execute("SELECT * FROM tool_effects WHERE incident_id=?", (incident_id,))]
    result["trace"] = get_trace(db, incident_id)
    return result
