"""Deterministic findings computed in code — never delegated to the model.

Finding codes (see contracts.Finding):
  DEPLOY_BEFORE_ONSET   same-service deploy precedes error onset within 60 min (candidate cause)
  DEPLOY_AFTER_ONSET    same-service deploy after onset: cannot explain initial failure (contradiction)
  UNRELATED_DEPLOYMENT  deploy near onset belongs to another service: no causal attribution
  ERRORS_ISOLATED_TO_NEW_VERSION  health.by_version shows new version >> previous version
  STALE_HEALTH / MISSING_HEALTH   snapshot older than 30 min before clock, or absent
  RECOVERY_EVIDENCE     health healthy while report/prior revision indicates outage (surface, never auto-downgrade)
  CONTRADICTORY_OBSERVATION  evidence sources disagree (unresolved => rollback blocked)
  WIDER_IMPACT_REGIONS  alert regions exceed duplicate parent's regions
"""
from __future__ import annotations

from .contracts import Finding
from .retrieval import EvidenceSnapshot


def error_onset(snapshot: EvidenceSnapshot, occurred_at: str | None) -> str | None:
    """Earliest firing alert for the service; fall back to reported occurrence time."""
    raise NotImplementedError


def analyse(snapshot: EvidenceSnapshot, occurred_at: str | None, prior_risks: set | None = None) -> list[Finding]:
    raise NotImplementedError


def duplicate_candidate(snapshot: EvidenceSnapshot, scenario: dict, new_risks: set) -> dict | None:
    """Open parent with same service. Link only if regions ⊆ parent regions, no new risk, impact unchanged.
    Returns {"parent": id, "decision": "linked" | "escalated_not_merged", "reasons": [...]}. Report always stays open."""
    raise NotImplementedError
