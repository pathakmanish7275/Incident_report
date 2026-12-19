"""The single triage workflow used by BOTH the API and the eval runner.

triage(db, inp, client, incident_id=None) steps:
  1. assign incident ID / next revision; load prior revision (urgency, risks) if reassessing
  2. scenario + overrides -> service match -> EvidenceSnapshot (retrieval.build_snapshot)
  3. timeline.analyse -> findings; duplicate_candidate
  4. model: client given -> complete() -> validation.validate; ModelUnavailable or unparsable -> DEGRADED
            no client -> replay lookup -> else RULES_ONLY (limitation labelled in result)
  5. rules assessment (always computed; used for display when no valid model output)
  6. policy.combine + decide_status; rollback eligibility (code only):
        same-service deploy before onset (<=60 min) AND errors isolated to new version AND fresh health
        AND no unresolved contradiction AND no protected risk AND mode not degraded
        (in live/replay, a model rollback request without this support -> unsupported_action_rejected)
  7. tools.upsert_ticket (always, including degraded); create_proposal if eligible
  8. persist revision + trace; return TriageResult (model proposal, final decision, overrides, receipt, pending approval, trace)
"""
from __future__ import annotations

import sqlite3

from .contracts import TriageInput
from .model import ModelClient


def triage(db: sqlite3.Connection, inp: TriageInput, client: ModelClient | None = None,
           incident_id: str | None = None) -> dict:
    raise NotImplementedError
