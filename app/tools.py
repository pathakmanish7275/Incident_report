"""Mock tools. No arbitrary dispatch: exactly two named operations exist.

1. upsert_ticket — safe, automatic, idempotent (UNIQUE incident_id). Summary never contains report text.
2. rollback — the single high-impact action: roll back ONE named service from one version to a specific
   previous version. Only proposed by server code from a deployment record; executed only through
   approve_and_execute after a separate human approval. Operator identity is simulated (auth is mocked).
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Callable

from .contracts import RollbackAction
from .store import add_trace

APPROVAL_TTL_S = 300


class ApprovalRejected(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code  # missing|not_pending|expired|stale_revision|fingerprint_mismatch|target_mismatch|policy_blocked


def upsert_ticket(db: sqlite3.Connection, incident_id: str, revision: int, urgency: str, queue: str, summary: str,
                  now: Callable[[], float]) -> dict:
    ticket_id = f"TKT-{incident_id.split('-', 1)[1]}"
    db.execute("""INSERT INTO tickets(incident_id, ticket_id, queue, urgency, summary, revision, updated_at)
                  VALUES (?,?,?,?,?,?,?)
                  ON CONFLICT(incident_id) DO UPDATE SET queue=excluded.queue, urgency=excluded.urgency,
                  summary=excluded.summary, revision=excluded.revision, updates=tickets.updates+1,
                  updated_at=excluded.updated_at""",
               (incident_id, ticket_id, queue, urgency, summary, revision, now()))
    return dict(db.execute("SELECT * FROM tickets WHERE incident_id=?", (incident_id,)).fetchone())


def create_proposal(db: sqlite3.Connection, incident_id: str, revision: int, action: RollbackAction, rationale: str,
                    fingerprint: str, now: Callable[[], float]) -> dict:
    pid, t = f"PRP-{uuid.uuid4().hex[:12]}", now()
    db.execute("""INSERT INTO proposals(id, incident_id, revision, action_json, rationale, fingerprint, created_at,
                  expires_at, status) VALUES (?,?,?,?,?,?,?,?,'pending')""",
               (pid, incident_id, revision, action.model_dump_json(), rationale, fingerprint, t, t + APPROVAL_TTL_S))
    return proposal_view(db, pid, now)


def proposal_view(db: sqlite3.Connection, pid: str, now: Callable[[], float]) -> dict | None:
    row = db.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone()
    if not row:
        return None
    p = dict(row)
    p["action"] = json.loads(p.pop("action_json"))
    p["effective_status"] = "expired" if p["status"] == "pending" and now() >= p["expires_at"] else p["status"]
    p["seconds_left"] = max(0, int(p["expires_at"] - now())) if p["effective_status"] == "pending" else 0
    return p


def approve_and_execute(db: sqlite3.Connection, proposal_id: str, submitted: RollbackAction, operator: str,
                        now: Callable[[], float], recheck: Callable[[sqlite3.Connection, dict], tuple[str, str]]) -> dict:
    """recheck(db, proposal) reloads current incident state and returns (current_fingerprint, rollback_status)."""
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        if not row:
            raise ApprovalRejected("missing", "No such server-generated proposal.")
        p = dict(row)
        stored = RollbackAction.model_validate_json(p["action_json"])

        def fail(code: str, detail: str):
            add_trace(db, p["incident_id"], p["revision"], "approval_rejected",
                      {"proposal_id": proposal_id, "code": code, "detail": detail, "operator": operator})
            db.execute("COMMIT")
            raise ApprovalRejected(code, detail)

        if p["status"] != "pending":
            fail("not_pending", f"Proposal is {p['status']}; approvals cannot be reused.")
        if now() >= p["expires_at"]:
            fail("expired", "Proposal expired; reassess to get a fresh proposal.")
        if submitted.model_dump() != stored.model_dump():
            fail("target_mismatch", "Submitted target/versions differ from the proposal shown for approval.")
        latest = db.execute("SELECT MAX(revision) FROM revisions WHERE incident_id=?", (p["incident_id"],)).fetchone()[0]
        if latest != p["revision"]:
            fail("stale_revision", f"Incident is at revision {latest}; proposal was for revision {p['revision']}.")
        fingerprint, status = recheck(db, p)
        if fingerprint != p["fingerprint"]:
            fail("fingerprint_mismatch", "Evidence changed since the proposal was created.")
        if status != "pending_approval":
            fail("policy_blocked", f"Policy recheck no longer allows rollback ({status}).")
        t = now()
        cur = db.execute("UPDATE proposals SET status='consumed', decided_by=?, decided_at=? WHERE id=? AND status='pending'",
                         (operator, t, proposal_id))
        if cur.rowcount != 1:
            fail("not_pending", "Proposal was consumed concurrently.")
        effect = {"operation": "rollback", "service": stored.service, "from_version": stored.from_version,
                  "to_version": stored.to_version, "mock": True}
        db.execute("INSERT INTO tool_effects(proposal_id, incident_id, effect_json, operator, executed_at) VALUES (?,?,?,?,?)",
                   (proposal_id, p["incident_id"], json.dumps(effect), operator, t))
        db.execute("""INSERT INTO mock_deploy_state(service, current_version, updated_at) VALUES (?,?,?)
                      ON CONFLICT(service) DO UPDATE SET current_version=excluded.current_version, updated_at=excluded.updated_at""",
                   (stored.service, stored.to_version, t))
        add_trace(db, p["incident_id"], p["revision"], "approval_executed",
                  {"proposal_id": proposal_id, "operator": operator, "operator_auth": "simulated", "effect": effect})
        db.execute("COMMIT")
        return {"status": "executed", "effect": effect, "operator": operator, "operator_auth": "simulated"}
    except ApprovalRejected:
        raise
    except Exception:
        db.execute("ROLLBACK")
        raise


def reject(db: sqlite3.Connection, proposal_id: str, operator: str, reason: str, now: Callable[[], float]) -> dict:
    row = db.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
    if not row:
        raise ApprovalRejected("missing", "No such proposal.")
    cur = db.execute("UPDATE proposals SET status='rejected', decided_by=?, decided_at=? WHERE id=? AND status='pending'",
                     (operator, now(), proposal_id))
    if cur.rowcount != 1:
        raise ApprovalRejected("not_pending", f"Proposal is {row['status']}.")
    add_trace(db, row["incident_id"], row["revision"], "approval_rejected_by_human",
              {"proposal_id": proposal_id, "operator": operator, "operator_auth": "simulated", "reason": reason[:300]})
    return {"status": "rejected", "proposal_id": proposal_id}
