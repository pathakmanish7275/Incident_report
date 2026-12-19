"""Validate model output. Provenance only: a matching quote proves the source says it, not that the claim is right.

Field-by-field and lenient: a failure in one field never discards a positive risk signal from another.
Failure codes recorded in the trace: invalid_json, invalid_urgency, unknown_risk_flag, unknown_citation,
quote_not_in_source, dependent_step_rejected, unsupported_action_rejected, closure_request_ignored.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .contracts import Assessment
from .retrieval import EvidenceSnapshot


@dataclass
class ValidationResult:
    assessment: Assessment | None          # None only when the JSON could not be parsed at all
    failures: list[dict] = field(default_factory=list)


def extract_json(text: str) -> dict:
    """Parse the first JSON object (tolerate ```json fences). Raise ValueError if none."""
    raise NotImplementedError


def validate(raw_text: str, snapshot: EvidenceSnapshot) -> ValidationResult:
    raise NotImplementedError
