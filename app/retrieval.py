"""Evidence retrieval: BM25 over runbooks + past incidents; operational lookup by service and time."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class EvidenceSnapshot:
    """Everything the model and policy may see for one revision. Citations must resolve here."""
    scenario_clock: str
    service: str | None
    documents: list[dict[str, Any]] = field(default_factory=list)    # runbooks + past incidents (BM25 top-k)
    deployments: list[dict[str, Any]] = field(default_factory=list)
    alerts: list[dict[str, Any]] = field(default_factory=list)
    health: list[dict[str, Any]] = field(default_factory=list)

    def by_id(self) -> dict[str, dict[str, Any]]:
        return {r["id"]: r for r in [*self.documents, *self.deployments, *self.alerts, *self.health]}

    def fingerprint(self) -> str:
        raise NotImplementedError("TODO: sha256 of canonical JSON of all records (sorted keys)")


def load_scenario(overrides: dict | None = None) -> dict:
    """Load app/data/scenario.json and apply {kind: {id: {field: value}}} overrides (mock evidence edits)."""
    raise NotImplementedError


def match_service(report: str, explicit: str | None, scenario: dict) -> str | None:
    """Explicit service wins; else alias match from scenario['services']; else None (=> NEEDS_INFORMATION)."""
    raise NotImplementedError


def bm25_documents(query: str, scenario: dict, k: int = 4) -> list[dict]:
    """rank_bm25.BM25Okapi over runbooks + past incidents, lowercase word tokens. Stable IDs preserved."""
    raise NotImplementedError


def build_snapshot(report: str, service: str | None, occurred_at: str | None, scenario: dict) -> EvidenceSnapshot:
    """Docs via BM25; alerts/health for the service; ALL deployments within [onset-3h, clock] (to flag unrelated ones)."""
    raise NotImplementedError
