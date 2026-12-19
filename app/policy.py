"""Severity policy, enforced in code. The model may propose; only this module decides.

Invariants:
  * Explicit ordering, P0 most urgent.
  * Final urgency = most urgent of (rule floor, model proposal, protected-risk floor,
    prior revision urgency, duplicate-parent urgency). Nothing here can lower urgency.
  * Risk flags are a union across rules, model and prior revisions.
  * Uncertainty (NEEDS_INFORMATION) is reported separately from urgency.
  * Only a named human can lower urgency (app/overrides.py), within downgrade_options().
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
_PERSON = r"(?:account|customer|user|person|people|patient|client|member|tenant|company|organi[sz]ation|guest|shopper|employee)"
_PDATA = (r"(?:data|details?|invoices?|orders?|address(?:es)?|names?|e-?mails?|phone|profiles?|records?|messages?|documents?|"
          r"files?|history|statements?|cards?|accounts?|info(?:rmation)?|receipts?|bills?|purchases?|carts?|inbox|photos?)")
_QUAL = r"(?:(?:full|home|private|personal|past|previous|order|shipping|billing|delivery|e-?mail|phone|saved|payment|credit|medical|bank)\s+)*"
_SECRET = r"(?:api[ -]?keys?|secrets?|tokens?|passwords?|credentials?|private keys?|access keys?|signing keys?)"
_LEAKED = r"(?:leak\w*|expos\w*|stolen|compromis\w*|committed|posted|published|public(?:ly)?)"
_STORED = (r"(?:records?|data|files?|rows?|orders?|history|documents?|photos?|uploads?|invoices?|messages?|entries|"
           r"transactions?|backups?|projects?|notes?|contacts?)")
_GONE = r"(?:missing(?!\s+(?:an?|the|its|their|some)\b)|lost|deleted|disappeared|gone|vanished|wiped|erased|corrupt\w*|overwritten|no longer (?:there|exists?|appears?|shows?))"

_RULES: list[tuple[RiskFlag, re.Pattern[str]]] = [
    (RiskFlag.PRIVACY_EXPOSURE, re.compile("|".join([
        r"another (account|customer|user)'?s?", r"(some|any)(one|body) else's", r"never met", r"personal data", r"\bpii\b",
        r"belong(s|ing)? to (someone|somebody|another|other|a different)", r"\bstrangers?\b", r"cross[- ](tenant|account|customer)",
        # "other customers' orders", "wrong person's home address"
        rf"\b(another|other|different|wrong|random|unknown) {_PERSON}s?'?s?\s+{_QUAL}{_PDATA}\b",
        r"\b(see\w*|saw|view\w*|access\w*|show\w*|open\w*|receiv\w*|got|sent)\b.{0,40}\b(each other|one another)'s",
        rf"\b(not|isn't|aren't|wasn't|weren't) (mine|my {_QUAL}{_PDATA})\b",
        r"\b(logged|signed) (me |us |them )?in(to)? (as |to )?(someone|somebody|another|a different|the wrong|a stranger)",
        rf"\b(customer|user|personal|private|patient|employee)s?'?s? {_QUAL}{_PDATA}\b.{{0,40}}\b(expos\w*|leak\w*|public(ly)?|visible to)",
        rf"\b(expos\w*|leak\w*)\b.{{0,40}}\b(customer|user|personal|private|patient|employee)s?'?s? {_QUAL}{_PDATA}\b",
    ]), re.I)),
    (RiskFlag.SECURITY_EXPOSURE, re.compile("|".join([
        r"unauthori[sz]ed", r"breach", r"\bhack(ed|ers?|ing)\b", r"ransomware|malware|phishing", r"account takeover",
        rf"\b{_SECRET}\b.{{0,30}}\b{_LEAKED}\b", rf"\b{_LEAKED}\b.{{0,30}}\b{_SECRET}\b",
        r"suspicious (log-?ins?|sign-?ins?|access|activity)", r"without (logging in|signing in|a password|authenticat\w+)",
        r"bypass\w*.{0,20}(auth\w*|log-?in|permissions?|mfa|2fa)",
    ]), re.I)),
    (RiskFlag.DATA_LOSS, re.compile(
        rf"\b{_STORED}\b.{{0,40}}\b{_GONE}\b|\b{_GONE}\b.{{0,40}}\b{_STORED}\b", re.I)),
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
    text = (report or "").replace("\u2019", "'")  # curly apostrophes must not hide a match
    return {flag for flag, pat in _RULES if pat.search(text)}


def is_cosmetic_only(report: str, risks: Iterable[RiskFlag]) -> bool:
    material = set(risks) - {RiskFlag.INSTRUCTION_IN_REPORT}
    return bool(_COSMETIC.search(report or "")) and not material


def rule_floor(report: str, risks: set[RiskFlag], has_error_signal: bool) -> Severity:
    """Floor from rules alone. P3 only for confirmed cosmetic impact with no error signal."""
    floor = most_urgent(*(RISK_FLOOR.get(r) for r in risks))
    if not any(r in RISK_FLOOR for r in risks):
        floor = Severity.P3 if is_cosmetic_only(report, risks) and not has_error_signal else Severity.P2
    return floor


def disagreement(final: Severity, final_without_model: Severity, model_risks: set[RiskFlag],
                 other_risks: set[RiskFlag]) -> Optional[str]:
    """Say so when the model alone raised urgency or a serious risk. Informs the human; changes nothing."""
    only_model = sorted(r.value for r in model_risks - other_risks if r in RISK_FLOOR)
    raised = ORDER[final] < ORDER[final_without_model]
    if not raised and not only_model:
        return None
    parts = []
    if raised:
        parts.append(f"The model raised this from {final_without_model.value} to {final.value}.")
    if only_model:
        parts.append(f"Only the model flagged {', '.join(only_model)}; the rules did not.")
    parts.append("The rules miss many risks, so this does not mean the model is wrong. Please confirm.")
    return " ".join(parts)


def downgrade_options(current: Severity, rule_level: Severity, protected: bool) -> list[Severity]:
    """Levels a human may lower to: never below what the rules found, nor below P1 with a protected risk."""
    limit = min(ORDER[rule_level], ORDER[Severity.P1]) if protected else ORDER[rule_level]
    return [s for s in Severity if ORDER[current] < ORDER[s] <= limit]


def rollback_warnings(risks: set[RiskFlag]) -> list[str]:
    """Shown on the approval card. These inform the human; the blocks live in rules.rollback_eligibility."""
    out = []
    if RiskFlag.WIDESPREAD_OUTAGE in risks:
        out.append("Widespread outage: confirm with the incident commander before approving. A rollback may be the right fix, "
                   "but a wrong one could prolong the outage.")
    return out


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
    prior_lowered_by_human: bool = False,
) -> tuple[Severity, set[RiskFlag], list[str]]:
    """Return (final urgency, unioned risks, override reasons). Never lowers any input."""
    risks = set(rule_risks) | set(model_risks) | set(prior_risks)
    protected_floor = Severity.P1 if risks & PROTECTED else None
    # A human already judged risks carried over from before a downgrade: the flags stay visible, but only a fresh
    # signal (or a protected risk, via protected_floor) may raise urgency again.
    floor_risks = set(rule_risks) | set(model_risks) if prior_lowered_by_human else risks
    risk_floor = most_urgent(*(RISK_FLOOR.get(r) for r in floor_risks)) if any(r in RISK_FLOOR for r in floor_risks) else None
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
