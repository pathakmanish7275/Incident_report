"""Model clients. One interface, four sources: live, replay, rules-only (no client), injected doubles.

Live targets any OpenAI-compatible server, e.g. FastFlowLM (`flm serve`) on your laptop:

    RELAY_LLM_BASE_URL=http://127.0.0.1:52625/v1   # FLM's default port; check `flm serve` output
    RELAY_LLM_MODEL=<exact tag from `flm list`>      # e.g. your Qwen 3.6 35B tag
    RELAY_LLM_API_KEY=                              # optional; FLM ignores it
    RELAY_LLM_TIMEOUT=60                            # seconds, bounded
    RELAY_LLM_JSON_MODE=1                           # send response_format=json_object (set 0 if unsupported)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx

PROMPT_VERSION = "relay-assess-v1"
RECORDINGS_DIR = Path(__file__).resolve().parent.parent / "evals" / "recordings"


class ModelUnavailable(Exception):
    """Timeout, connection failure, HTTP error. The workflow turns this into degraded mode."""


@dataclass
class ModelReply:
    raw_text: str          # exact text returned (reasoning blocks stripped), validated later
    model_id: str
    mode: str              # "live" | "replay" | "injected_double"
    latency_ms: int


class ModelClient(Protocol):
    model_id: str
    mode: str

    def complete(self, system: str, user: str) -> ModelReply: ...


_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)


def strip_reasoning(text: str) -> str:
    """Qwen3-family models may emit <think>…</think>. Hidden reasoning is never stored or traced."""
    return _THINK.sub("", text).strip()


class LiveClient:
    mode = "live"

    def __init__(self, base_url: str, model_id: str, api_key: str = "", timeout_s: float = 60.0, json_mode: bool = True):
        self.base_url, self.model_id, self.api_key = base_url.rstrip("/"), model_id, api_key
        self.timeout_s, self.json_mode = timeout_s, json_mode

    @classmethod
    def from_env(cls) -> "LiveClient | None":
        url, model = os.getenv("RELAY_LLM_BASE_URL"), os.getenv("RELAY_LLM_MODEL")
        if not url or not model:
            return None
        return cls(url, model, os.getenv("RELAY_LLM_API_KEY", ""), float(os.getenv("RELAY_LLM_TIMEOUT", "60")),
                   os.getenv("RELAY_LLM_JSON_MODE", "1") == "1")

    def complete(self, system: str, user: str) -> ModelReply:
        body = {"model": self.model_id, "temperature": 0,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if self.json_mode:
            body["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        start = time.monotonic()
        try:
            r = httpx.post(f"{self.base_url}/chat/completions", json=body, headers=headers, timeout=self.timeout_s)
            r.raise_for_status()
            text = r.json()["choices"][0]["message"]["content"] or ""
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise ModelUnavailable(f"{type(exc).__name__}: {exc}") from exc
        return ModelReply(strip_reasoning(text), self.model_id, "live", int((time.monotonic() - start) * 1000))


def replay_key(report: str, evidence_fingerprint: str, model_id: str) -> str:
    """Exact-match key: any change to report, evidence, prompt version or model misses the cache."""
    blob = json.dumps([report, evidence_fingerprint, PROMPT_VERSION, model_id], ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()


class ReplayStore:
    """Genuine recorded live responses only (written by `python -m evals --live --record`)."""

    def __init__(self, directory: Path = RECORDINGS_DIR):
        self.directory = directory

    def _all(self) -> list[dict]:
        if not self.directory.exists():
            return []
        out = []
        for p in sorted(self.directory.glob("*.json")):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return out

    def lookup(self, report: str, evidence_fingerprint: str) -> ModelReply | None:
        for rec in self._all():
            if rec.get("source") != "live" or rec.get("prompt_version") != PROMPT_VERSION:
                continue
            if rec.get("key") == replay_key(report, evidence_fingerprint, rec.get("model_id", "")):
                return ModelReply(rec["raw_text"], rec["model_id"], "replay", 0)
        return None

    def save(self, report: str, evidence_fingerprint: str, reply: ModelReply) -> Path:
        if reply.mode != "live":
            raise ValueError("Only genuine live responses may be recorded for replay.")
        key = replay_key(report, evidence_fingerprint, reply.model_id)
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{key[:16]}.json"
        path.write_text(json.dumps({"key": key, "source": "live", "model_id": reply.model_id,
                                    "prompt_version": PROMPT_VERSION, "evidence_fingerprint": evidence_fingerprint,
                                    "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                    "latency_ms": reply.latency_ms, "raw_text": reply.raw_text},
                                   indent=1, ensure_ascii=False), encoding="utf-8")
        return path
