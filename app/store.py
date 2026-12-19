"""SQLite persistence. There is deliberately no 'closed' incident state and no proposal state other than
pending / rejected / consumed (expiry is computed from expires_at against real server time)."""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents(
  id TEXT PRIMARY KEY, created_at REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK(status = 'open'));
CREATE TABLE IF NOT EXISTS revisions(
  incident_id TEXT NOT NULL REFERENCES incidents(id), revision INTEGER NOT NULL,
  input_json TEXT NOT NULL, snapshot_json TEXT NOT NULL, result_json TEXT NOT NULL, created_at REAL NOT NULL,
  PRIMARY KEY(incident_id, revision));
CREATE TABLE IF NOT EXISTS tickets(
  incident_id TEXT NOT NULL UNIQUE REFERENCES incidents(id), ticket_id TEXT NOT NULL UNIQUE,
  queue TEXT NOT NULL, urgency TEXT NOT NULL, summary TEXT NOT NULL, revision INTEGER NOT NULL,
  updates INTEGER NOT NULL DEFAULT 1, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS proposals(
  id TEXT PRIMARY KEY, incident_id TEXT NOT NULL REFERENCES incidents(id), revision INTEGER NOT NULL,
  action_json TEXT NOT NULL, rationale TEXT NOT NULL, fingerprint TEXT NOT NULL,
  created_at REAL NOT NULL, expires_at REAL NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('pending','rejected','consumed')),
  decided_by TEXT, decided_at REAL);
CREATE TABLE IF NOT EXISTS tool_effects(
  id INTEGER PRIMARY KEY AUTOINCREMENT, proposal_id TEXT NOT NULL UNIQUE REFERENCES proposals(id),
  incident_id TEXT NOT NULL, effect_json TEXT NOT NULL, operator TEXT NOT NULL, executed_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS mock_deploy_state(
  service TEXT PRIMARY KEY, current_version TEXT NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS urgency_downgrades(
  id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT NOT NULL REFERENCES incidents(id), revision INTEGER NOT NULL,
  from_urgency TEXT NOT NULL, to_urgency TEXT NOT NULL, operator TEXT NOT NULL, reason TEXT NOT NULL,
  created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS trace(
  id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT NOT NULL, revision INTEGER NOT NULL,
  ts REAL NOT NULL, kind TEXT NOT NULL, detail_json TEXT NOT NULL);
"""


def connect(path: str = "relay.db") -> sqlite3.Connection:
    db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)  # explicit BEGIN for transactions
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    return db


def add_trace(db: sqlite3.Connection, incident_id: str, revision: int, kind: str, detail: Any) -> None:
    db.execute("INSERT INTO trace(incident_id, revision, ts, kind, detail_json) VALUES (?,?,?,?,?)",
               (incident_id, revision, time.time(), kind, json.dumps(detail, default=str, ensure_ascii=False)))


def get_trace(db: sqlite3.Connection, incident_id: str) -> list[dict]:
    rows = db.execute("SELECT revision, ts, kind, detail_json FROM trace WHERE incident_id=? ORDER BY id", (incident_id,))
    return [{"revision": r["revision"], "ts": r["ts"], "kind": r["kind"], "detail": json.loads(r["detail_json"])} for r in rows]


def human_downgrade(db: sqlite3.Connection, incident_id: str, revision: int) -> dict | None:
    row = db.execute("SELECT * FROM urgency_downgrades WHERE incident_id=? AND revision=? ORDER BY id DESC LIMIT 1",
                     (incident_id, revision)).fetchone()
    return dict(row) if row else None


def latest_revision(db: sqlite3.Connection, incident_id: str) -> sqlite3.Row | None:
    return db.execute("SELECT * FROM revisions WHERE incident_id=? ORDER BY revision DESC LIMIT 1", (incident_id,)).fetchone()
