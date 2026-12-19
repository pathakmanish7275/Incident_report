"""FastAPI app — thin layer over app.workflow (the same workflow the eval runner calls)."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .contracts import RollbackAction, TriageInput
from .model import LiveClient, ReplayStore
from .retrieval import load_scenario
from .store import connect
from .tools import ApprovalRejected, approve_and_execute, reject
from .workflow import Env, incident_view, recheck_for_approval, triage

STATIC = Path(__file__).resolve().parent / "static"
SAMPLES = Path(__file__).resolve().parent / "data" / "samples.json"

app = FastAPI(title="Relay")
_lock = threading.Lock()
_state: dict = {}


def _db():
    if "db" not in _state:
        _state["db"] = connect(os.getenv("RELAY_DB", "relay.db"))
    return _state["db"]


def _env() -> Env:
    return Env(client=LiveClient.from_env(), replay=ReplayStore(), now=time.time)


class ApproveBody(BaseModel):
    operator: str = Field("demo-operator", max_length=60)
    service: str
    from_version: str
    to_version: str
    deployment_id: str


class RejectBody(BaseModel):
    operator: str = Field("demo-operator", max_length=60)
    reason: str = Field("", max_length=300)


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/config")
def config():
    c = LiveClient.from_env()
    return {"model": {"configured": c is not None, "model_id": c.model_id if c else None,
                      "base_url": c.base_url if c else None},
            "auth": "mocked — operator identity is simulated"}


@app.get("/api/samples")
def samples():
    return json.loads(SAMPLES.read_text(encoding="utf-8"))


@app.get("/api/scenario")
def scenario():
    s = load_scenario()
    return {"scenario_clock": s["scenario_clock"], "deployments": s["deployments"], "services": list(s["services"])}


@app.post("/api/incidents")
def create(inp: TriageInput):
    with _lock:
        return triage(_db(), inp, _env())


@app.post("/api/incidents/{incident_id}/reassess")
def reassess(incident_id: str, inp: TriageInput):
    with _lock:
        try:
            return triage(_db(), inp, _env(), incident_id=incident_id)
        except KeyError:
            raise HTTPException(404, "Unknown incident")


@app.get("/api/incidents/{incident_id}")
def get_incident(incident_id: str):
    with _lock:
        v = incident_view(_db(), incident_id)
    if not v:
        raise HTTPException(404, "Unknown incident")
    return v


@app.post("/api/approvals/{proposal_id}/approve")
def approve(proposal_id: str, body: ApproveBody):
    submitted = RollbackAction(service=body.service, from_version=body.from_version, to_version=body.to_version,
                               deployment_id=body.deployment_id)
    with _lock:
        try:
            return approve_and_execute(_db(), proposal_id, submitted, body.operator, time.time, recheck_for_approval)
        except ApprovalRejected as exc:
            raise HTTPException(409, {"code": exc.code, "detail": str(exc)})


@app.post("/api/approvals/{proposal_id}/reject")
def reject_proposal(proposal_id: str, body: RejectBody):
    with _lock:
        try:
            return reject(_db(), proposal_id, body.operator, body.reason, time.time)
        except ApprovalRejected as exc:
            raise HTTPException(409, {"code": exc.code, "detail": str(exc)})
