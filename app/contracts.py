"""Typed contracts shared by the API, the workflow and the eval runner."""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class Severity(str, Enum):
    P0 = "P0"  # widespread critical outage / active catastrophic impact
    P1 = "P1"  # major degradation, possible security/privacy exposure, data-loss risk
    P2 = "P2"  # limited disruption or unclear impact without known critical signals
    P3 = "P3"  # confirmed minor impact (cosmetic)


class RiskFlag(str, Enum):
    WIDESPREAD_OUTAGE = "WIDESPREAD_OUTAGE"
    MAJOR_DEGRADATION = "MAJOR_DEGRADATION"
    PRIVACY_EXPOSURE = "PRIVACY_EXPOSURE"
    SECURITY_EXPOSURE = "SECURITY_EXPOSURE"
    DATA_LOSS = "DATA_LOSS"
    WIDER_IMPACT = "WIDER_IMPACT"
    INSTRUCTION_IN_REPORT = "INSTRUCTION_IN_REPORT"


class DecisionStatus(str, Enum):
    ESCALATE_IMMEDIATELY = "ESCALATE_IMMEDIATELY"
    URGENT_HUMAN_REVIEW = "URGENT_HUMAN_REVIEW"
    INVESTIGATE = "INVESTIGATE"
    NEEDS_INFORMATION = "NEEDS_INFORMATION"
    ROUTINE = "ROUTINE"


class ModelMode(str, Enum):
    LIVE = "live"
    REPLAY = "replay"
    RULES_ONLY = "rules_only"
    DEGRADED = "degraded"          # a model was expected but failed (timeout / invalid / unavailable)
    INJECTED = "injected_double"   # labelled test double, fault/safety tests only


class Finding(BaseModel):
    """A deterministic observation computed in code (timestamps, freshness, contradictions)."""
    code: str
    detail: str
    evidence_ids: list[str] = Field(default_factory=list)
    contradiction: bool = False


class Citation(BaseModel):
    source_id: str
    quote: str = ""


class EvidenceClaim(BaseModel):
    claim: str
    citations: list[Citation] = Field(default_factory=list)
    supported: bool = True        # provenance verified (ID in snapshot, quote occurs in source)
    kind: Literal["fact", "inference"] = "fact"


class Hypothesis(BaseModel):
    statement: str
    kind: str = "unknown"          # e.g. deploy_regression, not_deploy, outage, privacy, cosmetic, unknown
    citations: list[Citation] = Field(default_factory=list)
    supported: bool = True


class NextStep(BaseModel):
    order: int
    action: str
    kind: Literal["investigate", "communicate", "escalate", "rollback", "gather_info", "other"] = "investigate"
    citations: list[str] = Field(default_factory=list)


class DecisiveQuestion(BaseModel):
    question: str
    if_yes: str = ""
    if_no: str = ""


class Assessment(BaseModel):
    """Common shape for a model proposal (after validation) or the rules-only assessment."""
    incident_type: str = "unknown"
    proposed_urgency: Optional[Severity] = None
    risk_flags: list[RiskFlag] = Field(default_factory=list)
    leading_hypothesis: Optional[Hypothesis] = None
    alternative_explanation: Optional[Hypothesis] = None
    supporting_evidence: list[EvidenceClaim] = Field(default_factory=list)
    contradicting_evidence: list[EvidenceClaim] = Field(default_factory=list)
    inferences: list[str] = Field(default_factory=list)
    confidence: str = "low"
    confidence_reasons: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    next_steps: list[NextStep] = Field(default_factory=list)
    decisive_question: Optional[DecisiveQuestion] = None
    rollback_requested: bool = False
    closure_requested: bool = False


class TriageInput(BaseModel):
    report: str = Field(..., max_length=5000)
    service: Optional[str] = None
    occurred_at: Optional[str] = None  # ISO-8601 UTC
    evidence_overrides: dict[str, dict[str, dict[str, Any]]] = Field(default_factory=dict)


class RollbackAction(BaseModel):
    service: str
    from_version: str
    to_version: str
    deployment_id: str


class PolicyDecision(BaseModel):
    final_urgency: Severity
    status: DecisionStatus
    risk_flags: list[RiskFlag]
    protected: bool
    rule_floor: Severity
    model_urgency: Optional[Severity]
    prior_urgency: Optional[Severity]
    parent_urgency: Optional[Severity] = None
    overrides: list[str] = Field(default_factory=list)
    disagreement: Optional[str] = None  # the model alone raised urgency or a serious risk
    urgency_lock: Optional[str] = None  # why urgency cannot be lowered for this incident
    reasons: list[str] = Field(default_factory=list)
    rollback: Literal["none", "pending_approval", "blocked"] = "none"
    rollback_reasons: list[str] = Field(default_factory=list)
    rollback_warnings: list[str] = Field(default_factory=list)  # shown to the approver; never authorisation
    next_action: str = ""
