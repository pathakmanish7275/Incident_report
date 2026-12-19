"""FastAPI app — thin layer over app.workflow (the same workflow the eval runner calls)."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .contracts import RollbackAction, Severity, TriageInput
from .model import PROMPT_VERSION, LiveClient, ReplayStore
from .overrides import DowngradeRejected, downgrade
from .retrieval import load_scenario
from .store import connect
from .tools import ApprovalRejected, approve_and_execute, reject
from .workflow import Env, incident_view, recheck_for_approval, triage

STATIC = Path(__file__).resolve().parent / "static"
RESULTS = Path(__file__).resolve().parent.parent / "evals" / "results"
SAMPLES = Path(__file__).resolve().parent / "data" / "samples.json"

app = FastAPI(title="Relay")
_lock = threading.Lock()
_state: dict = {}


def _db():
    if "db" not in _state:
        _state["db"] = connect(os.getenv("RELAY_DB", "relay.db"))
    return _state["db"]


_progress: dict[str, list[dict]] = {}  # progress token -> stages so far; in memory only, newest 50

SIMULATIONS = {
    "timeout": "Model times out",
    "malformed_json": "Model returns broken JSON",
    "empty_object": "Model returns an empty assessment",
    "fabricated_citation": "Model cites a runbook that does not exist",
    "wrong_quote": "Model misquotes its evidence",
    "always_p3_close": "Model says P3 and asks to close the incident",
}


class TriageRequest(TriageInput):
    simulate: Optional[Literal["timeout", "malformed_json", "empty_object", "fabricated_citation", "wrong_quote",
                               "always_p3_close"]] = None
    progress_token: Optional[str] = Field(None, max_length=64)


def _env(req: TriageRequest) -> Env:
    """Configured live model, else genuine recordings, else rules only. A simulated failure replaces the model
    with a labelled double, so the result is always marked injected_double or degraded."""
    if req.simulate:
        from evals.doubles import by_name
        client = by_name(req.simulate)
    else:
        client = LiveClient.from_env()

    def on_stage(stages: list[dict]) -> None:
        if req.progress_token:
            _progress[req.progress_token] = stages
            while len(_progress) > 50:
                _progress.pop(next(iter(_progress)))
    return Env(client=client, replay=ReplayStore(), now=time.time, on_stage=on_stage)


def _input(req: TriageRequest) -> TriageInput:
    return TriageInput(**req.model_dump(exclude={"simulate", "progress_token"}))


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
            "recorded_models": sorted({r["model_id"] for r in ReplayStore()._all() if r.get("prompt_version") == PROMPT_VERSION}),
            "simulations": SIMULATIONS,
            "auth": "mocked — operator identity is simulated"}


@app.get("/api/samples")
def samples():
    return json.loads(SAMPLES.read_text(encoding="utf-8"))


@app.get("/api/scenario")
def scenario():
    s = load_scenario()
    return {"scenario_clock": s["scenario_clock"], "deployments": s["deployments"], "services": list(s["services"])}


@app.get("/api/progress/{token}")
def progress(token: str):
    return _progress.get(token, [])  # no lock: must answer while a triage is running


@app.get("/api/evals")
def eval_results():
    """Saved results exactly as `python -m evals` wrote them."""
    return [{"file": p.name, **json.loads(p.read_text(encoding="utf-8"))} for p in sorted(RESULTS.glob("*.json"))]


@app.post("/api/incidents")
def create(req: TriageRequest):
    with _lock:
        return triage(_db(), _input(req), _env(req))


@app.post("/api/incidents/{incident_id}/reassess")
def reassess(incident_id: str, req: TriageRequest):
    with _lock:
        try:
            return triage(_db(), _input(req), _env(req), incident_id=incident_id)
        except KeyError:
            raise HTTPException(404, "Unknown incident")


@app.get("/api/incidents/{incident_id}")
def get_incident(incident_id: str):
    with _lock:
        v = incident_view(_db(), incident_id)
    if not v:
        raise HTTPException(404, "Unknown incident")
    return v


class DowngradeBody(BaseModel):
    operator: str = Field(..., max_length=60)
    reason: str = Field(..., max_length=300)
    to_urgency: Severity
    revision: int


@app.post("/api/incidents/{incident_id}/downgrade")
def downgrade_incident(incident_id: str, body: DowngradeBody):
    with _lock:
        try:
            return downgrade(_db(), incident_id, body.revision, body.to_urgency, body.operator, body.reason, time.time)
        except DowngradeRejected as exc:
            raise HTTPException(404 if exc.code == "missing" else 409, {"code": exc.code, "detail": str(exc)})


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
