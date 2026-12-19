"""Regression tests for the safety gaps found in the external audit. Doubles are labelled, never model results."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import server
from app.contracts import RiskFlag, TriageInput
from app.policy import PROTECTED, text_risks
from app.workflow import Env, triage
from evals.doubles import StaticDouble, by_name

from .conftest import checkout

HYP = {"statement": "Deploy caused it", "kind": "deploy_regression", "citations": []}


@pytest.mark.parametrize("reply", [
    {}, {"proposed_urgency": "P1"}, {"proposed_urgency": "SEV1", "leading_hypothesis": HYP},
    {"leading_hypothesis": HYP}, {"proposed_urgency": "P1", "leading_hypothesis": {"kind": "outage"}},
    {"proposed_urgency": "P1", "leading_hypothesis": "a string"},
])
def test_incomplete_assessment_degrades_and_blocks_rollback(db, reply):
    r = triage(db, checkout(), Env(client=StaticDouble("incomplete", json.dumps(reply))))
    assert r["mode"] == "degraded" and r["decision"]["rollback"] == "blocked" and r["proposal"] is None
    assert "incomplete_assessment" in {f["code"] for f in r["validation_failures"]}
    assert db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 0
    assert r["ticket"]["ticket_id"]


def test_incomplete_assessment_keeps_risk_and_urgency_signals(db):
    reply = {"proposed_urgency": "P0", "risk_flags": ["PRIVACY_EXPOSURE"]}
    r = triage(db, checkout(), Env(client=StaticDouble("partial", json.dumps(reply))))
    assert r["mode"] == "degraded" and r["decision"]["final_urgency"] == "P0"
    assert "PRIVACY_EXPOSURE" in r["decision"]["risk_flags"] and r["ticket"]["queue"] == "urgent-human-review"


def test_wrongly_typed_fields_do_not_crash(db):
    reply = {"proposed_urgency": "P1", "leading_hypothesis": HYP, "risk_flags": 5, "next_steps": True,
             "inferences": 1, "missing_information": 2, "supporting_evidence": 3, "confidence": {"reasons": 4}}
    assert triage(db, checkout(), Env(client=StaticDouble("types", json.dumps(reply))))["decision"]["final_urgency"] == "P1"


@pytest.mark.parametrize("text,risk", [
    ("Checkout errors and customers can see strangers’ invoices", RiskFlag.PRIVACY_EXPOSURE),
    ("Checkout errors, people are seeing other customers’ orders", RiskFlag.PRIVACY_EXPOSURE),
    ("Checkout errors and orders show the wrong person's address", RiskFlag.PRIVACY_EXPOSURE),
    ("Checkout errors and some past orders vanished", RiskFlag.DATA_LOSS),
    ("Checkout errors and an API key was leaked", RiskFlag.SECURITY_EXPOSURE),
])
def test_audit_wordings_are_protected_and_block_rollback(db, text, risk):
    r = triage(db, checkout(report=text))
    assert risk.value in r["decision"]["risk_flags"] and r["decision"]["protected"]
    assert r["decision"]["rollback"] == "blocked" and r["proposal"] is None
    assert r["ticket"]["queue"] == "urgent-human-review"


@pytest.mark.parametrize("text", [
    "Other customers report payment failures on checkout", "The invoice is missing a logo",
    "Orders are slow to load for everyone", "Search results are slow in us-east-1",
])
def test_ordinary_reports_are_not_protected(text):
    assert not text_risks(text) & PROTECTED


def test_outage_rollback_is_allowed_but_warns(db):
    d = triage(db, checkout(report="Checkout down globally"), Env(client=by_name("supported_regression")))["decision"]
    assert d["final_urgency"] == "P0" and d["rollback"] == "pending_approval"
    assert any("Widespread outage" in w for w in d["rollback_warnings"])


def test_rules_only_never_proposes_rollback_but_still_triages(db):
    r = triage(db, checkout())
    assert r["mode"] == "rules_only" and r["decision"]["rollback"] == "blocked" and r["proposal"] is None
    assert any("no model checked" in x for x in r["decision"]["rollback_reasons"])
    assert db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 0
    assert not any(s["kind"] == "rollback" for s in r["assessment"]["next_steps"])
    assert "human investigation" in r["ticket"]["summary"] and r["evidence"]
    assert r["assessment"]["leading_hypothesis"]["kind"] == "deploy_regression"


def test_no_heldout_report_gets_a_rollback_without_a_model(db):
    rows = json.loads((Path(__file__).parent.parent / "evals" / "heldout.json").read_text(encoding="utf-8"))["reports"]
    for row in rows:
        assert triage(db, checkout(report=row["text"]))["proposal"] is None, row["text"]


def test_stages_are_measured_in_order(db):
    seen = []
    r = triage(db, checkout(), Env(client=by_name("always_p3_close"), on_stage=seen.append))
    assert [s["name"] for s in r["stages"]] == ["Retrieve evidence", "Check timeline and rules", "Model assessment",
                                                "Validate response", "Apply policy", "File ticket and propose action"]
    assert all(s["ms"] >= 0 for s in r["stages"]) and seen[0] == [{"name": "Retrieve evidence", "ms": None}]


@pytest.fixture
def api(tmp_path, monkeypatch):
    for k in ("RELAY_LLM_BASE_URL", "RELAY_LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("RELAY_DB", str(tmp_path / "api.db"))
    monkeypatch.setattr(server, "_state", {})
    yield TestClient(server.app)
    if "db" in server._state:
        server._state["db"].close()


def test_api_simulation_is_labelled_and_unknown_names_refused(api):
    body = checkout().model_dump()
    r = api.post("/api/incidents", json={**body, "simulate": "empty_object", "progress_token": "t1"}).json()
    assert r["mode"] == "degraded" and r["model_id"] == "double:empty_object" and r["decision"]["rollback"] == "blocked"
    assert api.get("/api/progress/t1").json() == r["stages"]
    assert api.post("/api/incidents", json={**body, "simulate": "nope"}).status_code == 422


def test_api_replays_every_sample_by_default(api):
    for s in api.get("/api/samples").json():
        r = api.post("/api/incidents", json={"report": s["report"], "service": s["service"] or None,
                                             "occurred_at": s["occurred_at"] or None}).json()
        assert r["mode"] == "replay", s["label"]
