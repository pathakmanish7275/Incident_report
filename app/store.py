"""SQLite persistence. Tables:
  incidents(id PK, created_at, status CHECK(status='open'))         -- no closed state exists
  revisions(incident_id, revision, input_json, snapshot_json, result_json, created_at, PK(incident_id, revision))
  tickets(incident_id UNIQUE, ticket_id, queue, urgency, summary, updated_at)  -- one per incident, upsert
  proposals(id PK, incident_id, revision, action_json, fingerprint, created_at, expires_at,
            status CHECK(status IN ('pending','rejected','consumed')), decided_by, decided_at)
  tool_effects(id PK, proposal_id UNIQUE, incident_id, effect_json, operator, executed_at)
  trace(id PK, incident_id, revision, ts, kind, detail_json)
"""
from __future__ import annotations

import sqlite3


def connect(path: str = "relay.db") -> sqlite3.Connection:
    raise NotImplementedError("TODO: open, PRAGMA foreign_keys=ON, create tables if missing")
