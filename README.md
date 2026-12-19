# Relay — AI incident triage assistant (framework)

> **Status: framework only.** Contracts, the severity policy, the frozen eval cases (`evals/cases.json`), scenario fixtures, the live model client and the policy tests are in place.
> Retrieval, timeline, validation, store, tools, workflow, UI and the eval runner are interface stubs that raise `NotImplementedError`. See `DESIGN.md`.

## Setup (laptop)
```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m pytest -q
```

## Local model via FastFlowLM (Qwen 3.6 35B)
Start FLM's OpenAI-compatible server, then point Relay at it:
```bash
flm serve <your-qwen-3.6-35b-tag>
```
```bash
export RELAY_LLM_BASE_URL=http://127.0.0.1:52625/v1   # use the address `flm serve` prints
export RELAY_LLM_MODEL=<exact tag from `flm list`>
export RELAY_LLM_TIMEOUT=90                           # a 35B model can be slow; keep it bounded
export RELAY_LLM_JSON_MODE=1                          # set 0 if the server rejects response_format
```
Quick connectivity check:
```bash
python -c "from app.model import LiveClient; c=LiveClient.from_env(); print(c.complete('Reply with JSON {\"ok\": true}','ping').raw_text)"
```
Qwen3-family `<think>…</think>` blocks are stripped before validation, and they are never stored.

## Commands (targets; most are stubs for now)
| Command | Purpose |
|---|---|
| `python -m app` | Serve the one-page workspace on 127.0.0.1:8000 |
| `python -m evals` | Offline eval pack (rules-only plus labelled injected doubles); writes JSON and exits non-zero on failure |
| `python -m evals --live [--record]` | Run against the configured model and fail clearly if it is unreachable. `--record` saves genuine responses for replay |
| `python -m pytest -q` | Deterministic tests |

All data is fictional. There are no real ticketing, paging or deployment integrations.
