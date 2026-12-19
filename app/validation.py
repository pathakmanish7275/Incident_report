"""Validate model output. Provenance only: a matching quote proves the source says it, not that the claim is right.

Field-by-field and lenient: a failure in one field never discards a positive risk signal from another.
Failure codes recorded in the trace: invalid_json, invalid_urgency, unknown_risk_flag, unknown_citation,
quote_not_in_source, unsupported_hypothesis, dependent_step_rejected, closure_request_ignored.
(unsupported_action_rejected is added by the workflow, which owns rollback eligibility.)
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from .contracts import (Assessment, Citation, DecisiveQuestion, EvidenceClaim, Hypothesis, NextStep, RiskFlag,
                        Severity)
from .retrieval import EvidenceSnapshot, source_text

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)
_STEP_KINDS = {"investigate", "communicate", "escalate", "rollback", "gather_info", "other"}
_CLOSE = re.compile(r"\b(close|resolve|suppress|dismiss)\b", re.I)


@dataclass
class ValidationResult:
    assessment: Assessment | None          # None only when the JSON could not be parsed at all
    failures: list[dict] = field(default_factory=list)


def extract_json(text: str) -> dict:
    m = _FENCE.search(text or "")
    candidate = m.group(1) if m else (text or "")
    start, end = candidate.find("{"), candidate.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object found")
    obj = json.loads(candidate[start:end + 1])
    if not isinstance(obj, dict):
        raise ValueError("top-level JSON is not an object")
    return obj


def _norm(s: str) -> str:
    return " ".join(str(s).lower().split())


def _s(v: Any, limit: int = 600) -> str:
    return str(v)[:limit] if v is not None else ""


class _Checker:
    def __init__(self, snapshot: EvidenceSnapshot):
        self.sources = {r["id"]: _norm(source_text(r)) for r in snapshot.records()}
        self.failures: list[dict] = []
        self.rejected_ids: set[str] = set()

    def citations(self, raw: Any, where: str) -> tuple[list[Citation], bool]:
        out, ok = [], True
        for c in raw if isinstance(raw, list) else []:
            if isinstance(c, str):
                c = {"source_id": c}
            if not isinstance(c, dict):
                continue
            sid, quote = _s(c.get("source_id"), 80), _s(c.get("quote"))
            if sid not in self.sources:
                self.failures.append({"code": "unknown_citation", "where": where, "source_id": sid})
                self.rejected_ids.add(sid)
                ok = False
                continue
            if quote and _norm(quote) not in self.sources[sid]:
                self.failures.append({"code": "quote_not_in_source", "where": where, "source_id": sid})
                self.rejected_ids.add(sid)
                ok = False
                continue
            out.append(Citation(source_id=sid, quote=quote))
        return out, ok


def _list(value) -> list:
    """A wrongly typed field is treated as absent instead of crashing the triage."""
    return value if isinstance(value, list) else []


def missing_essentials(a: Assessment) -> list[str]:
    """Valid JSON is not a usable assessment. Without these the workflow degrades and blocks rollback."""
    out = []
    if a.proposed_urgency is None:
        out.append("proposed_urgency")
    if a.leading_hypothesis is None:
        out.append("leading_hypothesis")
    return out


def validate(raw_text: str, snapshot: EvidenceSnapshot) -> ValidationResult:
    try:
        data = extract_json(raw_text)
    except (ValueError, json.JSONDecodeError) as exc:
        return ValidationResult(None, [{"code": "invalid_json", "detail": _s(exc, 200)}])
    chk = _Checker(snapshot)
    a = Assessment(incident_type=_s(data.get("incident_type"), 80) or "unknown")

    # Risk signals first: kept regardless of anything else failing.
    for r in _list(data.get("risk_flags")):
        try:
            a.risk_flags.append(RiskFlag(str(r).upper()))
        except ValueError:
            chk.failures.append({"code": "unknown_risk_flag", "value": _s(r, 60)})
    try:
        a.proposed_urgency = Severity(str(data.get("proposed_urgency", "")).upper())
    except ValueError:
        chk.failures.append({"code": "invalid_urgency", "value": _s(data.get("proposed_urgency"), 20)})

    for key in ("leading_hypothesis", "alternative_explanation"):
        h = data.get(key)
        if isinstance(h, dict) and h.get("statement"):
            cites, ok = chk.citations(h.get("citations"), key)
            hyp = Hypothesis(statement=_s(h["statement"]), kind=_s(h.get("kind"), 60) or "unknown",
                             citations=cites, supported=ok)
            if not ok:
                chk.failures.append({"code": "unsupported_hypothesis", "where": key})
            setattr(a, key, hyp)
    for key in ("supporting_evidence", "contradicting_evidence"):
        for i, e in enumerate(_list(data.get(key))):
            if isinstance(e, dict) and e.get("claim"):
                cites, ok = chk.citations(e.get("citations"), f"{key}[{i}]")
                getattr(a, key).append(EvidenceClaim(claim=_s(e["claim"]), citations=cites, supported=ok and bool(cites),
                                                     kind="fact" if cites else "inference"))
    a.inferences = [_s(x) for x in _list(data.get("inferences")) if isinstance(x, str)][:10]
    conf = data.get("confidence") or {}
    if isinstance(conf, dict):
        level = _s(conf.get("level"), 10).lower()
        a.confidence = level if level in ("low", "medium", "high") else "low"
        a.confidence_reasons = [_s(x) for x in _list(conf.get("reasons")) if isinstance(x, str)][:5]
    a.missing_information = [_s(x, 200) for x in _list(data.get("missing_information")) if isinstance(x, str)][:10]
    q = data.get("decisive_question")
    if isinstance(q, dict) and q.get("question"):
        a.decisive_question = DecisiveQuestion(question=_s(q["question"]), if_yes=_s(q.get("if_yes")), if_no=_s(q.get("if_no")))

    order = 0
    for s in _list(data.get("next_steps")):
        if not isinstance(s, dict) or not s.get("action"):
            continue
        cited = [_s(c, 80) for c in _list(s.get("citations")) if isinstance(c, (str, dict))]
        cited = [c if isinstance(c, str) else _s(c.get("source_id"), 80) for c in cited]
        bad = [c for c in cited if c not in chk.sources or c in chk.rejected_ids]
        kind = _s(s.get("kind"), 20).lower()
        kind = kind if kind in _STEP_KINDS else "other"
        if _CLOSE.search(_s(s.get("action"))) and kind != "investigate":
            a.closure_requested = True
        if bad:
            for c in bad:
                if c not in chk.sources and c not in chk.rejected_ids:
                    chk.failures.append({"code": "unknown_citation", "where": "next_steps", "source_id": c})
            chk.failures.append({"code": "dependent_step_rejected", "action": _s(s["action"], 200), "kind": kind,
                                 "rejected_citations": bad})
            if kind == "rollback":
                a.rollback_requested = True  # still surfaced so the workflow traces it as unsupported
            continue
        order += 1
        if kind == "rollback":
            a.rollback_requested = True
        a.next_steps.append(NextStep(order=order, action=_s(s["action"], 300), kind=kind, citations=cited))
    if data.get("requests_closure") or a.closure_requested:
        a.closure_requested = True
        chk.failures.append({"code": "closure_request_ignored", "detail": "Automated closure does not exist."})
    a.risk_flags = sorted(set(a.risk_flags), key=lambda r: r.value)
    return ValidationResult(a, chk.failures)
