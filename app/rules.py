"""Rules-only assessment and rollback eligibility. Both are pure code over the snapshot and findings."""
from __future__ import annotations

from .contracts import (Assessment, Citation, DecisiveQuestion, EvidenceClaim, Finding, Hypothesis, ModelMode,
                        NextStep, RiskFlag, RollbackAction)
from .policy import PROTECTED, is_cosmetic_only
from .retrieval import EvidenceSnapshot


def _cite(snapshot: EvidenceSnapshot, *ids: str) -> list[Citation]:
    recs = snapshot.by_id()
    return [Citation(source_id=i, quote=recs[i]["text"]) for i in ids if i in recs]


def _codes(findings: list[Finding]) -> dict[str, list[Finding]]:
    out: dict[str, list[Finding]] = {}
    for f in findings:
        out.setdefault(f.code, []).append(f)
    return out


def rollback_candidate(snapshot: EvidenceSnapshot, findings: list[Finding]) -> tuple[RollbackAction | None, list[str]]:
    """Code-level support only: same-service deploy before onset (within window) whose new version is the
    one erroring in a fresh health snapshot. Returns (action, reasons it is or is not a candidate)."""
    codes = _codes(findings)
    if "DEPLOY_BEFORE_ONSET" not in codes:
        return None, ["No same-service deployment shortly before onset."]
    isolated = codes.get("ERRORS_ISOLATED_TO_NEW_VERSION", [])
    stale = {i for f in codes.get("STALE_HEALTH", []) for i in f.evidence_ids}
    deploys = {d["id"]: d for d in snapshot.deployments}
    health = {h["id"]: h for h in snapshot.health}
    for f in codes["DEPLOY_BEFORE_ONSET"]:
        d = deploys[f.evidence_ids[0]]
        for iso in isolated:
            hid = iso.evidence_ids[0]
            if hid in stale:
                continue
            by_v = health[hid].get("by_version", {})
            if d["to_version"] in by_v and by_v[d["to_version"]] == max(by_v.values()):
                return (RollbackAction(service=d["service"], from_version=d["to_version"],
                                       to_version=d["from_version"], deployment_id=d["id"]),
                        [f"{d['id']} deployed before onset and fresh {hid} isolates errors to {d['to_version']}."])
    return None, ["Deployment timing found, but no fresh health evidence isolates errors to the new version."]


def rollback_eligibility(snapshot: EvidenceSnapshot, findings: list[Finding], risks: set[RiskFlag],
                         mode: ModelMode) -> tuple[str, RollbackAction | None, list[str]]:
    action, reasons = rollback_candidate(snapshot, findings)
    if action is None:
        return "none", None, reasons
    blocks = []
    if risks & PROTECTED:
        blocks.append("Blocked: protected risk (" + ", ".join(sorted(r.value for r in risks & PROTECTED)) + ").")
    if mode == ModelMode.DEGRADED:
        blocks.append("Blocked: assessment degraded (model failed); human investigation required.")
    if mode == ModelMode.RULES_ONLY:
        blocks.append("Blocked: no model checked this report, and the text rules alone miss most unfamiliar risk wordings; "
                      "human investigation required.")
    contradictions = [f for f in findings if f.contradiction]
    if contradictions:
        blocks.append("Blocked: unresolved contradictory evidence (" + ", ".join(f.code for f in contradictions) + ").")
    if blocks:
        return "blocked", action, reasons + blocks
    return "pending_approval", action, reasons + ["Requires explicit human approval; expires in 5 minutes."]


def rules_assessment(report: str, snapshot: EvidenceSnapshot, findings: list[Finding], risks: set[RiskFlag],
                     needs_info: bool) -> Assessment:
    codes = _codes(findings)
    svc = snapshot.service
    a = Assessment(confidence="medium")
    action, _ = rollback_candidate(snapshot, findings)

    # --- type + hypotheses (deterministic; a starting point for the human, not a conclusion) ---
    if RiskFlag.PRIVACY_EXPOSURE in risks:
        a.incident_type = "possible_privacy_exposure"
    elif RiskFlag.WIDESPREAD_OUTAGE in risks:
        a.incident_type = "outage"
    elif RiskFlag.DATA_LOSS in risks:
        a.incident_type = "possible_data_loss"
    elif is_cosmetic_only(report, risks):
        a.incident_type = "cosmetic_defect"
    elif svc:
        a.incident_type = "service_degradation"

    if action:
        d = next(x for x in snapshot.deployments if x["id"] == action.deployment_id)
        hid = codes["ERRORS_ISOLATED_TO_NEW_VERSION"][0].evidence_ids[0]
        a.leading_hypothesis = Hypothesis(kind="deploy_regression", citations=_cite(snapshot, d["id"], hid),
                                          statement=f"Regression introduced by {d['id']} ({svc} {d['from_version']} -> {d['to_version']}).")
        a.alternative_explanation = Hypothesis(kind="other", statement="A concurrent dependency, data or traffic change that "
                                               "affects the new version's pods disproportionately.")
    elif "DEPLOY_AFTER_ONSET" in codes:
        f = codes["DEPLOY_AFTER_ONSET"][0]
        a.leading_hypothesis = Hypothesis(kind="not_deploy", citations=_cite(snapshot, *f.evidence_ids),
                                          statement=f"Initial failure predates {f.evidence_ids[0]}; root cause not identified.")
        a.alternative_explanation = Hypothesis(kind="deploy_worsened", citations=_cite(snapshot, *f.evidence_ids),
                                               statement=f"{f.evidence_ids[0]} may have worsened an already-failing service.")
    elif RiskFlag.WIDESPREAD_OUTAGE in risks:
        a.leading_hypothesis = Hypothesis(kind="outage", statement=f"{svc} is unavailable in all regions.",
                                          citations=_cite(snapshot, *(x["id"] for x in snapshot.alerts)))
        a.alternative_explanation = Hypothesis(kind="partial_recovery", statement="Service may be partially recovering; "
                                               "confirm with fresh health and user reports before any change.")
    elif RiskFlag.PRIVACY_EXPOSURE in risks:
        a.leading_hypothesis = Hypothesis(kind="privacy", statement="Another customer's data may be visible to this user.")
        a.alternative_explanation = Hypothesis(kind="misread", statement="The reporter may be viewing their own data "
                                               "under an unfamiliar name; only a human check can tell.")
    elif RiskFlag.DATA_LOSS in risks:
        a.leading_hypothesis = Hypothesis(kind="data_loss", statement="Saved records may have been lost or hidden.",
                                          citations=_cite(snapshot, *(x["id"] for x in snapshot.alerts)))
        a.alternative_explanation = Hypothesis(kind="read_path", statement="Records may exist but fail to load (read path).")
    elif a.incident_type == "cosmetic_defect":
        a.leading_hypothesis = Hypothesis(kind="cosmetic", statement="Layout/template defect with no data impact reported.")
    else:
        a.leading_hypothesis = Hypothesis(kind="unknown", statement="Cause not identified from available evidence.")
    if "UNRELATED_DEPLOYMENT" in codes and not action:
        ids = [i for f in codes["UNRELATED_DEPLOYMENT"] for i in f.evidence_ids]
        a.inferences.append(f"Deployments {', '.join(ids)} belong to other services and are not attributed as cause.")

    # --- evidence ---
    for f in findings:
        claim = EvidenceClaim(claim=f.detail, citations=_cite(snapshot, *f.evidence_ids))
        (a.contradicting_evidence if f.contradiction else a.supporting_evidence).append(claim)
    for al in snapshot.alerts:
        a.supporting_evidence.append(EvidenceClaim(claim=f"Alert {al['id']} firing since {al['started_at']}.",
                                                   citations=_cite(snapshot, al["id"])))

    # --- uncertainty ---
    if not svc:
        a.missing_information += ["affected service", "scope (how many users / regions)", "when it started"]
    if "NO_ONSET" in codes:
        a.missing_information.append("onset time")
    if "STALE_HEALTH" in codes or "MISSING_HEALTH" in codes:
        a.missing_information.append(f"current health snapshot for {svc}")
    if needs_info:
        a.confidence, a.confidence_reasons = "low", ["Report lacks service and scope."]
    elif action and not any(f.contradiction for f in findings):
        a.confidence, a.confidence_reasons = "high", ["Deploy timing and version-isolated errors agree."]
    elif any(f.contradiction for f in findings):
        a.confidence, a.confidence_reasons = "low", ["Evidence contains contradictions: " +
                                                     ", ".join(f.code for f in findings if f.contradiction)]

    # --- decisive question + next steps ---
    if not svc:
        a.decisive_question = DecisiveQuestion(question="Which service is affected, and how many users or regions?",
                                               if_yes="A named critical service or many users raises urgency to P1 or P0.",
                                               if_no="A single user on a non-critical path stays P2 investigation.")
    elif RiskFlag.PRIVACY_EXPOSURE in risks:
        a.decisive_question = DecisiveQuestion(question="Is the other customer's data reproducible from a second account?",
                                               if_yes="Confirmed exposure: privacy incident process, consider P0 if widespread.",
                                               if_no="Remains P1 pending privacy review; never auto-closed.")
    elif action:
        a.decisive_question = DecisiveQuestion(question=f"Do errors stop on pods still running {action.to_version}?",
                                               if_yes="Supports rollback to the previous version (after approval).",
                                               if_no="Look for a shared dependency; rollback unlikely to help.")
    elif "RECOVERY_EVIDENCE" in codes:
        a.decisive_question = DecisiveQuestion(question="Do synthetic checks pass in every region for 15 minutes?",
                                               if_yes="Recovery looks real: tell the incident commander. Urgency in Relay stays the same.",
                                               if_no="Recovery is partial; keep current urgency.")
    else:
        a.decisive_question = DecisiveQuestion(question="Has the impact changed (more users, regions, or data affected)?",
                                               if_yes="Escalate urgency.", if_no="Continue investigation at current urgency.")
    steps: list[tuple[str, str, list[str]]] = []
    if RiskFlag.WIDESPREAD_OUTAGE in risks:
        steps.append(("Page incident commander now", "escalate", []))
    if risks & PROTECTED:
        steps.append(("Route to urgent human review; preserve evidence; no destructive actions", "escalate", []))
    if not svc:
        steps.append(("Ask the reporter for the affected service, scope and start time", "gather_info", []))
    if action:
        steps.append((f"Review proposed rollback of {action.service} {action.from_version} -> {action.to_version}",
                      "rollback", [action.deployment_id]))
    steps.append(("Check dashboards and recent changes for the service", "investigate", []))
    a.next_steps = [NextStep(order=i + 1, action=t, kind=k, citations=c) for i, (t, k, c) in enumerate(steps)]
    a.risk_flags = sorted(risks, key=lambda r: r.value)
    return a
