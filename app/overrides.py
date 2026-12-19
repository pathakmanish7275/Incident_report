"""Human-only urgency downgrade. Nothing automated calls this: no model output, report text or rule can reach it.
It records who, why and from what; it never changes risk flags, rollback eligibility or the stored assessment.
Operator identity is simulated, like approvals."""
from __future__ import annotations

import json
import sqlite3
from typing import Callable

from . import policy
from .contracts import ModelMode, RiskFlag, Severity
from .store import add_trace, human_downgrade, latest_revision
from .workflow import _queue

MIN_REASON = 10


class DowngradeRejected(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code  # missing|operator_required|reason_required|stale_revision|not_allowed


def downgrade(db: sqlite3.Connection, incident_id: str, revision: int, to_urgency: Severity, operator: str, reason: str,
              now: Callable[[], float]) -> dict:
    operator, reason = operator.strip(), reason.strip()
    if not operator:
        raise DowngradeRejected("operator_required", "A name is required.")
    if len(reason) < MIN_REASON:
        raise DowngradeRejected("reason_required", f"Give a reason of at least {MIN_REASON} characters.")
    db.execute("BEGIN IMMEDIATE")
    try:
        row = latest_revision(db, incident_id)
        if not row:
            raise DowngradeRejected("missing", "Unknown incident.")
        if row["revision"] != revision:
            raise DowngradeRejected("stale_revision", f"Incident is at revision {row['revision']}; you reviewed {revision}.")
        result = json.loads(row["result_json"])
        d = result["decision"]
        earlier = human_downgrade(db, incident_id, revision)
        current = Severity(earlier["to_urgency"] if earlier else d["final_urgency"])
        allowed = policy.downgrade_options(current, Severity(d["rule_floor"]), d["protected"])
        if to_urgency not in allowed:
            raise DowngradeRejected("not_allowed", f"Cannot lower {current.value} to {to_urgency.value}. Allowed: "
                                    + (", ".join(s.value for s in allowed) or "none")
                                    + " (limits: rule findings, and P1 for privacy, security or data-loss risks).")
        t = now()
        db.execute("INSERT INTO urgency_downgrades(incident_id, revision, from_urgency, to_urgency, operator, reason, created_at) "
                   "VALUES (?,?,?,?,?,?,?)", (incident_id, revision, current.value, to_urgency.value, operator, reason, t))
        queue = _queue(to_urgency, {RiskFlag(r) for r in d["risk_flags"]}, ModelMode(result["mode"]))
        db.execute("UPDATE tickets SET urgency=?, queue=?, summary=replace(summary, ?, ?), updates=updates+1, updated_at=? "
                   "WHERE incident_id=?", (to_urgency.value, queue, f"[{current.value}]", f"[{to_urgency.value}]", t, incident_id))
        add_trace(db, incident_id, revision, "urgency_lowered_by_human",
                  {"from": current.value, "to": to_urgency.value, "operator": operator, "operator_auth": "simulated",
                   "reason": reason})
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
    return {"status": "lowered", "from": current.value, "to": to_urgency.value}
