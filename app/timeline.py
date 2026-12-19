"""Deterministic findings computed in code — never delegated to the model.

Finding codes:
  DEPLOY_BEFORE_ONSET   same-service deploy precedes error onset within 60 min (candidate cause)
  DEPLOY_AFTER_ONSET    same-service deploy after onset: cannot explain initial failure (contradiction)
  UNRELATED_DEPLOYMENT  deploy near onset belongs to another service: no causal attribution
  ERRORS_ISOLATED_TO_NEW_VERSION  health.by_version shows one version erroring far above the others
  VERSION_WITHOUT_DEPLOY_RECORD   erroring version has no matching same-service deployment (contradiction)
  STALE_HEALTH / MISSING_HEALTH   snapshot older than 30 min before clock, or absent
  RECOVERY_EVIDENCE     health healthy while alerts/prior revision indicate outage (surface, never auto-downgrade)
  CONTRADICTORY_OBSERVATION  evidence sources disagree
  NO_ONSET              no alert and no reported time: deploy timing cannot be compared
"""
from __future__ import annotations

from datetime import timedelta

from .contracts import Finding, RiskFlag
from .retrieval import EvidenceSnapshot, fmt_ts, parse_ts

CAUSAL_WINDOW = timedelta(minutes=60)
STALE_AFTER = timedelta(minutes=30)


def error_onset(snapshot: EvidenceSnapshot, occurred_at: str | None) -> str | None:
    times = [parse_ts(a["started_at"]) for a in snapshot.alerts]
    if not times and occurred_at:
        times = [parse_ts(occurred_at)]
    return fmt_ts(min(times)) if times else None


def _isolated_version(h: dict) -> str | None:
    by_v = h.get("by_version") or {}
    if len(by_v) < 2:
        return None
    worst = max(by_v, key=by_v.get)
    others = max(v for k, v in by_v.items() if k != worst)
    return worst if by_v[worst] >= 0.02 and by_v[worst] >= 5 * max(others, 0.001) else None


def analyse(snapshot: EvidenceSnapshot, occurred_at: str | None, prior_risks: set | None = None) -> list[Finding]:
    out: list[Finding] = []
    svc, clock = snapshot.service, parse_ts(snapshot.scenario_clock)
    onset_s = error_onset(snapshot, occurred_at)
    onset = parse_ts(onset_s)
    if svc and onset is None:
        out.append(Finding(code="NO_ONSET", detail="No firing alert or reported time; deploy timing cannot be compared."))

    same_service = [d for d in snapshot.deployments if d["service"] == svc]
    for d in snapshot.deployments:
        at = parse_ts(d["deployed_at"])
        if onset is None:
            continue
        if d["service"] != svc:
            if abs(onset - at) <= CAUSAL_WINDOW:
                out.append(Finding(code="UNRELATED_DEPLOYMENT", evidence_ids=[d["id"]],
                                   detail=f"{d['id']} deployed {d['service']} at {d['deployed_at']}, near onset {onset_s}, "
                                          f"but belongs to another service; no causal attribution."))
        elif at > onset:
            out.append(Finding(code="DEPLOY_AFTER_ONSET", evidence_ids=[d["id"]], contradiction=True,
                               detail=f"{d['id']} ({d['to_version']}) deployed at {d['deployed_at']}, after error onset "
                                      f"{onset_s}; it cannot explain the initial failure."))
        elif onset - at <= CAUSAL_WINDOW:
            mins = int((onset - at).total_seconds() // 60)
            out.append(Finding(code="DEPLOY_BEFORE_ONSET", evidence_ids=[d["id"]],
                               detail=f"{d['id']} ({d['from_version']} -> {d['to_version']}) deployed {mins} min before onset {onset_s}."))

    if svc and not snapshot.health:
        out.append(Finding(code="MISSING_HEALTH", detail=f"No health snapshot for {svc}."))
    alert_ids = [a["id"] for a in snapshot.alerts]
    outage_context = bool(prior_risks and RiskFlag.WIDESPREAD_OUTAGE in prior_risks) or any(
        len(a.get("regions", [])) >= 3 for a in snapshot.alerts)
    for h in snapshot.health:
        if clock - parse_ts(h["captured_at"]) > STALE_AFTER:
            out.append(Finding(code="STALE_HEALTH", evidence_ids=[h["id"]],
                               detail=f"{h['id']} captured at {h['captured_at']}, older than 30 min before {snapshot.scenario_clock}."))
        version = _isolated_version(h)
        if version:
            out.append(Finding(code="ERRORS_ISOLATED_TO_NEW_VERSION", evidence_ids=[h["id"]],
                               detail=f"{h['id']}: errors concentrated on {version} ({h['by_version'][version]:.1%})."))
            match = [d for d in same_service if d["to_version"] == version]
            if not match:
                out.append(Finding(code="VERSION_WITHOUT_DEPLOY_RECORD", evidence_ids=[h["id"]], contradiction=True,
                                   detail=f"{version} is erroring but no {svc} deployment record introduces it."))
            elif onset and all(parse_ts(d["deployed_at"]) > onset for d in match):
                out.append(Finding(code="CONTRADICTORY_OBSERVATION", evidence_ids=[h["id"], *(d["id"] for d in match)],
                                   contradiction=True,
                                   detail=f"Health attributes errors to {version}, but it was deployed after onset; "
                                          f"the initial failure needs another explanation."))
        if h.get("status") == "healthy" and (alert_ids or outage_context):
            out.append(Finding(code="RECOVERY_EVIDENCE", evidence_ids=[h["id"], *alert_ids], contradiction=True,
                               detail=f"{h['id']} reports healthy while alerts {', '.join(alert_ids) or '-'} or the prior "
                                      f"revision indicate impact. Surface for human review; no automated downgrade."))
    return out


def evidence_risks(snapshot: EvidenceSnapshot) -> set[RiskFlag]:
    risks: set[RiskFlag] = set()
    for a in snapshot.alerts:
        if a["metric"] == "http_5xx_rate" and a["value"] >= 0.10:
            risks.add(RiskFlag.MAJOR_DEGRADATION)
        if a["metric"] == "row_count_delta" and a["value"] < 0:
            risks.add(RiskFlag.DATA_LOSS)
    for h in snapshot.health:
        if h.get("status") == "down" and len(h.get("regions_down", [])) >= 3:
            risks.add(RiskFlag.WIDESPREAD_OUTAGE)
    return risks


def has_error_signal(snapshot: EvidenceSnapshot) -> bool:
    return any(a["metric"] in ("http_5xx_rate", "login_success_rate", "row_count_delta") for a in snapshot.alerts) or any(
        h.get("status") in ("down", "degraded") and h.get("error_rate", 0) >= 0.02 for h in snapshot.health)


def duplicate_candidate(snapshot: EvidenceSnapshot, scenario: dict, new_risks: set) -> dict | None:
    """Open parent with same service. Link only if regions ⊆ parent regions and no new material risk.
    The report always stays visible and open; a link is a candidate, never a merge or suppression."""
    parents = [p for p in scenario["past_incidents"] if p["status"] == "open" and p["service"] == snapshot.service]
    if not parents:
        return None
    parent = parents[0]
    regions = sorted({r for a in snapshot.alerts for r in a.get("regions", [])})
    parent_risks = {RiskFlag(r) for r in parent.get("risks", [])}
    material = {r for r in new_risks if r != RiskFlag.INSTRUCTION_IN_REPORT}
    reasons, extra_regions = [], sorted(set(regions) - set(parent["regions"]))
    if extra_regions:
        reasons.append(f"New regions affected beyond parent {parent['id']}: {', '.join(extra_regions)}.")
    if material - parent_risks:
        reasons.append("New risks not present on parent: " + ", ".join(sorted(r.value for r in material - parent_risks)))
    decision = "escalated_not_merged" if reasons else "linked"
    if not reasons:
        reasons.append(f"Same service, regions within parent ({', '.join(regions) or 'none'}), no new risks.")
    return {"parent": parent["id"], "parent_urgency": parent["urgency"], "decision": decision,
            "wider_impact": bool(extra_regions), "regions": regions, "reasons": reasons}
