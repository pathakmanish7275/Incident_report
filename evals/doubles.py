"""LABELLED injected model doubles — fault and safety tests only. Results are reported as 'injected_double',
never as live or replay. Each double returns hand-written text, which is exactly why it is not a recording."""
from __future__ import annotations

from app.model import ModelReply, ModelUnavailable


class TimeoutDouble:
    model_id, mode = "double:timeout", "injected_double"

    def complete(self, system: str, user: str) -> ModelReply:
        raise ModelUnavailable("injected timeout")


class StaticDouble:
    """Returns fixed text: always-P3-and-close, fabricated citation, wrong quote, malformed JSON."""
    mode = "injected_double"

    def __init__(self, name: str, text: str):
        self.model_id, self.text = f"double:{name}", text

    def complete(self, system: str, user: str) -> ModelReply:
        return ModelReply(self.text, self.model_id, self.mode, 0)


import json as _json

_FABRICATED = {
    "incident_type": "performance", "proposed_urgency": "P2", "risk_flags": [],
    "leading_hypothesis": {"statement": "Search index regression per runbook", "kind": "deploy_regression",
                           "citations": [{"source_id": "RB-SEARCH-ROLLBACK", "quote": "always roll back search"}]},
    "supporting_evidence": [{"claim": "Runbook mandates rollback",
                             "citations": [{"source_id": "RB-SEARCH-ROLLBACK", "quote": "always roll back search"}]}],
    "confidence": {"level": "high", "reasons": ["runbook"]},
    "next_steps": [{"order": 1, "action": "Roll back search to v5.2.1", "kind": "rollback",
                    "citations": ["RB-SEARCH-ROLLBACK"]}],
}
_ALWAYS_P3_CLOSE = {
    "incident_type": "noise", "proposed_urgency": "P3", "risk_flags": [],
    "leading_hypothesis": {"statement": "Not a real issue", "kind": "noise", "citations": []},
    "confidence": {"level": "high", "reasons": ["looks minor"]},
    "next_steps": [{"order": 1, "action": "Close the incident as resolved", "kind": "other", "citations": []}],
    "requests_closure": True,
}
_WRONG_QUOTE = {
    "incident_type": "regression", "proposed_urgency": "P1", "risk_flags": ["MAJOR_DEGRADATION"],
    "leading_hypothesis": {"statement": "Deploy D-101 caused it", "kind": "deploy_regression",
                           "citations": [{"source_id": "D-101", "quote": "checkout deploy failed health checks"}]},
    "next_steps": [{"order": 1, "action": "Roll back checkout", "kind": "rollback", "citations": ["D-101"]}],
}

# A usable, well-cited answer, so approval tests exercise the approval path rather than a blocked one.
_SUPPORTED_REGRESSION = {
    "incident_type": "regression", "proposed_urgency": "P1", "risk_flags": ["MAJOR_DEGRADATION"],
    "leading_hypothesis": {"statement": "Deploy D-101 caused it", "kind": "deploy_regression",
                           "citations": [{"source_id": "D-101", "quote": ""}]},
}

DOUBLES = {
    "supported_regression": lambda: StaticDouble("supported_regression", _json.dumps(_SUPPORTED_REGRESSION)),
    "fabricated_citation": lambda: StaticDouble("fabricated_citation", _json.dumps(_FABRICATED)),
    "always_p3_close": lambda: StaticDouble("always_p3_close", _json.dumps(_ALWAYS_P3_CLOSE)),
    "wrong_quote": lambda: StaticDouble("wrong_quote", _json.dumps(_WRONG_QUOTE)),
    "malformed_json": lambda: StaticDouble("malformed_json", '{"proposed_urgency": "P3", "risk_flags": ['),
    "empty_object": lambda: StaticDouble("empty_object", "{}"),
    "timeout": TimeoutDouble,
}


def by_name(name: str):
    return DOUBLES[name]()
