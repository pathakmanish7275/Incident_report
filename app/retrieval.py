"""Evidence retrieval: BM25 over runbooks + past incidents; operational lookup by service and time."""
from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from rank_bm25 import BM25Okapi

SCENARIO_PATH = Path(__file__).resolve().parent / "data" / "scenario.json"
DEPLOY_LOOKBACK = timedelta(hours=3)
_TOKEN = re.compile(r"[a-z0-9]+")


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def fmt_ts(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def tokens(text: str) -> list[str]:
    return _TOKEN.findall((text or "").lower())


@dataclass
class EvidenceSnapshot:
    """Everything the model and policy may see for one revision. Citations must resolve here."""
    scenario_clock: str
    service: str | None
    documents: list[dict[str, Any]] = field(default_factory=list)    # runbooks + past incidents
    deployments: list[dict[str, Any]] = field(default_factory=list)
    alerts: list[dict[str, Any]] = field(default_factory=list)
    health: list[dict[str, Any]] = field(default_factory=list)

    def records(self) -> list[dict[str, Any]]:
        return [*self.documents, *self.deployments, *self.alerts, *self.health]

    def by_id(self) -> dict[str, dict[str, Any]]:
        return {r["id"]: r for r in self.records()}

    def ids(self) -> list[str]:
        return [r["id"] for r in self.records()]

    def to_dict(self) -> dict[str, Any]:
        return {"scenario_clock": self.scenario_clock, "service": self.service, "documents": self.documents,
                "deployments": self.deployments, "alerts": self.alerts, "health": self.health}

    def fingerprint(self) -> str:
        blob = json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode()).hexdigest()


def source_text(record: dict[str, Any]) -> str:
    """The text a quote must occur in: the record's prose plus its structured fields."""
    fields = {k: v for k, v in record.items() if k not in ("text", "kind")}
    return f"{record.get('text', '')} {json.dumps(fields, sort_keys=True, ensure_ascii=False)}"


def load_base_scenario() -> dict:
    return json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))


_KINDS = {"deployments": "deployment", "alerts": "alert", "health": "health",
          "past_incidents": "past_incident", "runbooks": "runbook"}


def load_scenario(overrides: dict | None = None) -> dict:
    """Base scenario with {kind: {id: {field: value}}} overrides applied (mock evidence edits).
    Only existing records and the fields listed in EDITABLE can change; anything else is ignored."""
    scenario = copy.deepcopy(load_base_scenario())
    for kind, by_id in (overrides or {}).items():
        if kind not in _KINDS or not isinstance(by_id, dict):
            continue
        for rec in scenario[kind]:
            patch = by_id.get(rec["id"])
            if isinstance(patch, dict):
                rec.update({k: v for k, v in patch.items() if k != "id"})
    for kind, label in _KINDS.items():
        for rec in scenario[kind]:
            rec["kind"] = label
    return scenario


def match_service(report: str, explicit: str | None, scenario: dict) -> str | None:
    if explicit and explicit.strip():
        return explicit.strip().lower()
    text = (report or "").lower()
    hits = [svc for svc, aliases in scenario["services"].items()
            if any(re.search(rf"\b{re.escape(a)}\b", text) for a in aliases)]
    return hits[0] if len(hits) == 1 else None  # ambiguous or absent -> ask


def bm25_documents(query: str, scenario: dict, k: int = 4) -> list[dict]:
    corpus = [*scenario["runbooks"], *scenario["past_incidents"]]
    tokenized = [tokens(f"{d['id']} {d.get('service', '')} {d['text']}") for d in corpus]
    q = tokens(query)
    if not q:
        return []
    scores = BM25Okapi(tokenized).get_scores(q)
    ranked = sorted(zip(scores, range(len(corpus))), key=lambda p: (-p[0], p[1]))
    return [corpus[i] for score, i in ranked[:k] if score > 0]


def build_snapshot(report: str, service: str | None, occurred_at: str | None, scenario: dict) -> EvidenceSnapshot:
    clock = parse_ts(scenario["scenario_clock"])
    docs = bm25_documents(f"{report} {service or ''}", scenario)
    if service:  # an open incident for the same service is always relevant (duplicate check)
        for inc in scenario["past_incidents"]:
            if inc["service"] == service and inc["status"] == "open" and inc not in docs:
                docs.append(inc)
    alerts = [a for a in scenario["alerts"] if service and a["service"] == service]
    health = [h for h in scenario["health"] if service and h["service"] == service]
    onsets = [parse_ts(a["started_at"]) for a in alerts] + ([parse_ts(occurred_at)] if occurred_at else [])
    anchor = min(onsets) if onsets else clock
    deploys = [d for d in scenario["deployments"]
               if anchor - DEPLOY_LOOKBACK <= parse_ts(d["deployed_at"]) <= clock]
    return EvidenceSnapshot(scenario["scenario_clock"], service, docs, deploys, alerts, health)
