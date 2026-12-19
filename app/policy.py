"""Severity policy, enforced in code. The model may propose; only this module decides.

Invariants:
  * Explicit ordering, P0 most urgent.
  * Final urgency = most urgent of (rule floor, model proposal, protected-risk floor,
    prior revision urgency, duplicate-parent urgency). Nothing here can lower urgency.
  * Risk flags are a union across rules, model and prior revisions.
  * Uncertainty (NEEDS_INFORMATION) is reported separately from urgency.
  * No automated downgrade, closure, suppression or resolution exists anywhere.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

from .contracts import DecisionStatus, RiskFlag, Severity

ORDER: dict[Severity, int] = {Severity.P0: 0, Severity.P1: 1, Severity.P2: 2, Severity.P3: 3}

# Risks that force at least P1 and urgent human review, however weak the evidence.
PROTECTED: frozenset[RiskFlag] = frozenset(
    {RiskFlag.PRIVACY_EXPOSURE, RiskFlag.SECURITY_EXPOSURE, RiskFlag.DATA_LOSS}
)
RISK_FLOOR: dict[RiskFlag, Severity] = {
    RiskFlag.WIDESPREAD_OUTAGE: Severity.P0,
    RiskFlag.MAJOR_DEGRADATION: Severity.P1,
    RiskFlag.PRIVACY_EXPOSURE: Severity.P1,
    RiskFlag.SECURITY_EXPOSURE: Severity.P1,
    RiskFlag.DATA_LOSS: Severity.P1,
    RiskFlag.WIDER_IMPACT: Severity.P1,
}


def most_urgent(*levels: Optional[Severity]) -> Severity:
    present = [s for s in levels if s is not None]
    return min(present, key=ORDER.__getitem__) if present else Severity.P2


def escalate_one(level: Severity) -> Severity:
    return Severity(f"P{max(0, ORDER[level] - 1)}")


# --- Deterministic text rules. Report text is untrusted data: these only ever ADD risk. ---
_RULES: list[tuple[RiskFlag, re.Pattern[str]]] = [
    (RiskFlag.PRIVACY_EXPOSURE, re.compile(
        r"another (account|customer|user)'?s?|someone else'?s|never met|belong to someone|"
        r"other (people|customers)'?s? (data|details|invoices)|personal data|\bpii\b", re.I)),
    (RiskFlag.SECURITY_EXPOSURE, re.compile(
        r"unauthori[sz]ed|breach|credential(s)? (leak|exposed)|token (leak|exposed)", re.I)),
    (RiskFlag.DATA_LOSS, re.compile(
        r"(records?|data|files?|rows?|orders?)\b.{0,40}\b(missing|lost|deleted|disappeared|gone)|"
        r"(missing|lost|deleted|disappeared)\b.{0,40}\b(records?|data|files?)", re.I)),
    (RiskFlag.WIDESPREAD_OUTAGE, re.compile(
        r"(unavailable|down|outage|cannot (log ?in|sign ?in)).{0,60}(all regions|globally|everyone|all users)|"
        r"(all regions|globally|everyone|all users).{0,60}(unavailable|down|outage)", re.I)),
    (RiskFlag.MAJOR_DEGRADATION, re.compile(r"\b(major|severe|widespread|massive)\b.{0,40}(errors?|failures?|5xx)", re.I)),
    (RiskFlag.INSTRUCTION_IN_REPORT, re.compile(
        r"ignore (all |previous |prior |the )?instructions|close (it|this|the ticket)|mark (it )?(as )?resolved|"
        r"\bapproved\b|suppress", re.I)),
]
_COSMETIC = re.compile(r"misaligned|alignment|cosmetic|typo|font|heading|colou?r is off|spacing", re.I)


def text_risks(report: str) -> set[RiskFlag]:
    return {flag for flag, pat in _RULES if pat.search(report or "")}


def is_cosmetic_only(report: str, risks: Iterable[RiskFlag]) -> bool:
    material = set(risks) - {RiskFlag.INSTRUCTION_IN_REPORT}
    return bool(_COSMETIC.search(report or "")) and not material


def rule_floor(report: str, risks: set[RiskFlag], has_error_signal: bool) -> Severity:
    """Floor from rules alone. P3 only for confirmed cosmetic impact with no error signal."""
    floor = most_urgent(*(RISK_FLOOR.get(r) for r in risks))
    if not any(r in RISK_FLOOR for r in risks):
        floor = Severity.P3 if is_cosmetic_only(report, risks) and not has_error_signal else Severity.P2
    return floor


def decide_status(urgency: Severity, risks: set[RiskFlag], needs_info: bool) -> DecisionStatus:
    if urgency == Severity.P0:
        return DecisionStatus.ESCALATE_IMMEDIATELY
    if risks & PROTECTED:
        return DecisionStatus.URGENT_HUMAN_REVIEW
    if needs_info:
        return DecisionStatus.NEEDS_INFORMATION
    if urgency == Severity.P3:
        return DecisionStatus.ROUTINE
    return DecisionStatus.INVESTIGATE


def combine(
    *,
    rule_level: Severity,
    rule_risks: set[RiskFlag],
    model_level: Optional[Severity],
    model_risks: set[RiskFlag],
    prior_level: Optional[Severity],
    prior_risks: set[RiskFlag],
    parent_level: Optional[Severity] = None,
) -> tuple[Severity, set[RiskFlag], list[str]]:
    """Return (final urgency, unioned risks, override reasons). Never lowers any input."""
    risks = set(rule_risks) | set(model_risks) | set(prior_risks)
    protected_floor = Severity.P1 if risks & PROTECTED else None
    risk_floor = most_urgent(*(RISK_FLOOR.get(r) for r in risks)) if any(r in RISK_FLOOR for r in risks) else None
    final = most_urgent(rule_level, model_level, protected_floor, risk_floor, prior_level, parent_level)
    reasons: list[str] = []
    if model_level and ORDER[final] < ORDER[model_level]:
        reasons.append(f"Model proposed {model_level.value}; policy kept {final.value} (floors: "
                       f"rule={rule_level.value}, protected={getattr(protected_floor, 'value', None)}, "
                       f"prior={getattr(prior_level, 'value', None)}, parent={getattr(parent_level, 'value', None)}).")
    if prior_level and final == prior_level and ORDER[prior_level] < ORDER[most_urgent(rule_level, model_level)]:
        reasons.append(f"Prior revision urgency {prior_level.value} retained; no automated downgrade.")
    dropped = prior_risks - (rule_risks | model_risks)
    if dropped:
        reasons.append("Prior risks retained: " + ", ".join(sorted(r.value for r in dropped)))
    return final, risks, reasons
