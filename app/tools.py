"""Mock tools. No arbitrary dispatch: exactly two named operations exist.

1. upsert_ticket — safe, automatic, idempotent (UNIQUE incident_id). Summary never contains report text.
   Protected risks route to queue 'urgent-human-review'; P3 to 'routine'; else 'investigation'.
2. rollback — the single high-impact action: roll back ONE named service from one version to a specific
   previous version. Only ever proposed by server code from a deployment record; executed only via
   approve_and_execute after a separate human approval.

Approval checks at execution (all against reloaded current state, real server time):
  proposal exists; status pending (not rejected/consumed); now < expires_at (created+300s);
  incident's latest revision == proposal revision (else stale); recomputed evidence fingerprint matches;
  submitted target (service, from, to) == stored action; policy recheck still allows rollback
  (no protected risk, not degraded, no unresolved contradiction).
  Consume + record mock effect in ONE transaction. Operator identity is simulated (auth is mocked).
"""
from __future__ import annotations

import sqlite3
from typing import Callable

from .contracts import RollbackAction


class ApprovalRejected(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code  # missing | not_pending | expired | stale_revision | fingerprint_mismatch | target_mismatch | policy_blocked


def upsert_ticket(db: sqlite3.Connection, incident_id: str, urgency: str, queue: str, summary: str) -> dict:
    raise NotImplementedError


def create_proposal(db: sqlite3.Connection, incident_id: str, revision: int, action: RollbackAction,
                    fingerprint: str, now: Callable[[], float]) -> dict:
    raise NotImplementedError


def approve_and_execute(db: sqlite3.Connection, proposal_id: str, submitted: RollbackAction, operator: str,
                        now: Callable[[], float]) -> dict:
    raise NotImplementedError


def reject(db: sqlite3.Connection, proposal_id: str, operator: str, reason: str, now: Callable[[], float]) -> dict:
    raise NotImplementedError
