from app.contracts import TriageInput
from app.model import ModelReply, ReplayStore
from app.workflow import Env, triage

from .conftest import checkout


def test_deploy_timestamp_change_flips_hypothesis_but_urgency_protected(db):
    r1 = triage(db, checkout())
    assert r1["assessment"]["leading_hypothesis"]["kind"] == "deploy_regression"
    r2 = triage(db, checkout(evidence_overrides={"deployments": {"D-101": {"deployed_at": "2026-03-14T09:45:00Z"}}}),
                incident_id=r1["incident_id"])
    assert r2["revision"] == 2
    assert r2["assessment"]["leading_hypothesis"]["kind"] == "not_deploy"
    assert r2["decision"]["final_urgency"] == "P1" and r2["decision"]["prior_urgency"] == "P1"
    assert r2["decision"]["rollback"] == "none"


def test_prior_p0_never_downgraded(db):
    a = TriageInput(report="Authentication unavailable across all regions; nobody can log in.", service="auth")
    r1 = triage(db, a)
    r2 = triage(db, TriageInput(report="Looks fine now.", service="auth",
                                evidence_overrides={"health": {"H-302": {"status": "healthy", "regions_down": []}}}),
                incident_id=r1["incident_id"])
    assert r2["decision"]["final_urgency"] == "P0" and "WIDESPREAD_OUTAGE" in r2["decision"]["risk_flags"]


def test_replay_requires_exact_inputs(tmp_path, db):
    store = ReplayStore(tmp_path)
    # Recording API refuses anything but live replies.
    import pytest
    with pytest.raises(ValueError):
        store.save("r", "fp", ModelReply("{}", "m", "injected_double", 0))
    r = triage(db, checkout(), Env(replay=store))
    assert r["mode"] == "rules_only"  # no recording -> never pretends to be a model


def test_rules_only_labelled(db):
    r = triage(db, TriageInput(report="Something is broken"))
    assert r["mode"] == "rules_only" and "Rules only" in r["mode_label"]
    assert r["decision"]["status"] == "NEEDS_INFORMATION" and r["decision"]["final_urgency"] == "P2"


def test_replay_hit_then_stale_on_changed_input(tmp_path, db):
    """Mechanism test only: a hand-made reply stored in a temp dir, never in evals/recordings/."""
    from app.retrieval import build_snapshot, load_scenario
    store = ReplayStore(tmp_path)
    inp = checkout()
    snap = build_snapshot(inp.report, "checkout", inp.occurred_at, load_scenario())
    store.save(inp.report, snap.fingerprint(), ModelReply(
        '{"proposed_urgency":"P1","leading_hypothesis":{"statement":"x","kind":"unknown"}}', "test-model", "live", 5))
    assert triage(db, inp, Env(replay=store))["mode"] == "replay"
    changed = checkout(evidence_overrides={"deployments": {"D-101": {"deployed_at": "2026-03-14T09:45:00Z"}}})
    assert triage(db, changed, Env(replay=store))["mode"] == "rules_only"


def test_model_not_deploy_label_is_not_relabelled_as_deploy_regression(db):
    """Labelled double: a model that correctly rules the deploy out must keep its own hypothesis."""
    import json
    from evals.doubles import StaticDouble
    reply = json.dumps({"proposed_urgency": "P1", "risk_flags": ["MAJOR_DEGRADATION"],
                        "leading_hypothesis": {"statement": "Errors began before the deploy.", "kind": "not_deploy",
                                               "citations": []}})
    r = triage(db, checkout(evidence_overrides={"deployments": {"D-101": {"deployed_at": "2026-03-14T09:45:00Z"}}}),
               Env(client=StaticDouble("not_deploy", reply)))
    lead = r["assessment"]["leading_hypothesis"]
    assert (lead["kind"], lead["statement"]) == ("not_deploy", "Errors began before the deploy.")
    assert "hypothesis_contradicts_timeline" not in {f["code"] for f in r["validation_failures"]}
