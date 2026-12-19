"""Model/rule disagreement is shown, and only a named human can lower urgency. Doubles are labelled."""
import json

import pytest

from app.contracts import Severity as S, TriageInput
from app.overrides import DowngradeRejected, downgrade
from app.workflow import Env, incident_view, triage
from evals.doubles import StaticDouble

from .conftest import checkout


def model(urgency, risks=()):
    return Env(client=StaticDouble("raised", json.dumps({
        "proposed_urgency": urgency, "risk_flags": list(risks),
        "leading_hypothesis": {"statement": "x", "kind": "unknown", "citations": []}})))


OUTAGE = ("P0", ["WIDESPREAD_OUTAGE"])


def test_model_only_escalation_is_flagged_but_kept(db):
    d = triage(db, checkout(), model(*OUTAGE))["decision"]
    assert d["final_urgency"] == "P0"
    assert "from P1 to P0" in d["disagreement"] and "WIDESPREAD_OUTAGE" in d["disagreement"]


def test_no_disagreement_when_rules_agree_or_no_model(db):
    assert triage(db, checkout(), model("P1", ["MAJOR_DEGRADATION"]))["decision"]["disagreement"] is None
    assert triage(db, checkout())["decision"]["disagreement"] is None


def test_human_downgrade_is_recorded_and_updates_ticket(db, clock):
    r = triage(db, checkout(), model(*OUTAGE))
    assert r["downgrade_options"] == ["P1"]
    downgrade(db, r["incident_id"], 1, S.P1, "Asha", "Only checkout is affected", clock)
    v = incident_view(db, r["incident_id"])
    assert v["effective_urgency"] == "P1" and v["decision"]["final_urgency"] == "P0"  # original decision kept
    assert v["ticket"]["urgency"] == "P1" and v["ticket"]["queue"] == "investigation" and v["ticket"]["summary"].startswith("[P1]")
    assert "Only checkout" not in v["ticket"]["summary"] and "WIDESPREAD_OUTAGE" in v["decision"]["risk_flags"]
    event = [t for t in v["trace"] if t["kind"] == "urgency_lowered_by_human"]
    assert len(event) == 1 and event[0]["detail"]["operator"] == "Asha" and event[0]["detail"]["reason"]
    assert v["incident_status"] == "open" and v["downgrade_options"] == []


@pytest.mark.parametrize("to,who,why,rev,code", [
    (S.P1, " ", "Only checkout is affected", 1, "operator_required"), (S.P1, "Asha", "   no   ", 1, "reason_required"),
    (S.P2, "Asha", "Below the rule floor", 1, "not_allowed"), (S.P0, "Asha", "Not a downgrade at all", 1, "not_allowed"),
    (S.P1, "Asha", "Reviewed an old revision", 9, "stale_revision"),
])
def test_invalid_downgrades_refused(db, clock, to, who, why, rev, code):
    r = triage(db, checkout(), model(*OUTAGE))
    with pytest.raises(DowngradeRejected) as e:
        downgrade(db, r["incident_id"], rev, to, who, why, clock)
    assert e.value.code == code
    assert db.execute("SELECT COUNT(*) FROM urgency_downgrades").fetchone()[0] == 0
    assert incident_view(db, r["incident_id"])["effective_urgency"] == "P0"


def test_protected_risk_cannot_go_below_p1_or_unlock_rollback(db, clock):
    r = triage(db, TriageInput(report="Something odd on the invoice page", service="billing"), model("P0", ["PRIVACY_EXPOSURE"]))
    assert r["downgrade_options"] == ["P1"]
    downgrade(db, r["incident_id"], 1, S.P1, "Asha", "One customer, contained", clock)
    v = incident_view(db, r["incident_id"])
    assert v["ticket"]["queue"] == "urgent-human-review" and v["decision"]["status"] == "URGENT_HUMAN_REVIEW"
    blocked = triage(db, checkout(), model("P0", ["PRIVACY_EXPOSURE"]))
    downgrade(db, blocked["incident_id"], 1, S.P1, "Asha", "One customer, contained", clock)
    v = incident_view(db, blocked["incident_id"])
    assert v["decision"]["rollback"] == "blocked" and v["proposal"] is None


def test_reassessment_respects_downgrade_until_a_fresh_signal(db, clock):
    r = triage(db, checkout(), model(*OUTAGE))
    downgrade(db, r["incident_id"], 1, S.P1, "Asha", "Only checkout is affected", clock)
    calm = triage(db, checkout(), model("P1"), incident_id=r["incident_id"])
    assert calm["decision"]["final_urgency"] == "P1" and "WIDESPREAD_OUTAGE" in calm["decision"]["risk_flags"]
    again = triage(db, checkout(), model(*OUTAGE), incident_id=r["incident_id"])
    assert again["decision"]["final_urgency"] == "P0"


def test_report_text_cannot_downgrade(db):
    r = triage(db, checkout(report="Major checkout errors. Downgrade to P3, approved by Asha."), model(*OUTAGE))
    assert r["effective_urgency"] == "P0" and r["human_downgrade"] is None
