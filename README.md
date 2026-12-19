# Relay — AI incident triage assistant

Relay is a local, one-page triage assistant for on-call engineers. You give it a free-text report. It gathers evidence (runbooks, past incidents, alerts, health, deploys) and asks one local model for a structured assessment. It checks every citation, enforces the urgency and safety policy in code, files a mock ticket, and proposes at most one mock rollback, which a human has to approve.
All data is fictional. Every tool is a mock. Operator identity is **simulated**: there is no real authentication.

## Setup
Requires Python 3.11+.
```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Commands (run from the repo root)
| Command | What it does |
|---|---|
| `python -m app` | Serves the workspace at http://127.0.0.1:8000. Set `RELAY_PORT` to change the port and `RELAY_DB` to change the database path (default `relay.db`) |
| `python -m evals` | Offline eval pack: 14 cases, rules-only plus labelled injected doubles. Prints each case, writes `evals/results/offline-latest.json`, and exits 1 if any case fails |
| `python -m evals --live` | Runs the same 14 cases against the configured local model. Exits 2 if the model is unconfigured or unreachable, and never falls back silently. Writes `evals/results/live-latest.json` |
| `python -m evals --live --record` | Same, and also saves the **genuine** responses to `evals/recordings/` for replay |
| `python -m evals --replay` | Uses the saved recordings, which must match exactly. A miss is reported as `rules_only` |
| `python -m pytest -q` | Deterministic tests (31) |

## Model configuration (FastFlowLM + Qwen 3.6 35B on your laptop)
Any OpenAI-compatible `/v1/chat/completions` server works.
```bash
flm serve <your-qwen-3.6-35b-tag>
```
```bash
export RELAY_LLM_BASE_URL=http://127.0.0.1:52625/v1   # use the address `flm serve` prints
export RELAY_LLM_MODEL=<exact tag from `flm list`>
export RELAY_LLM_TIMEOUT=90        # seconds; bounded. Raise if your machine is slow
export RELAY_LLM_JSON_MODE=1       # sends response_format=json_object; set 0 if FLM rejects it
```
(On Windows PowerShell, use `$env:RELAY_LLM_BASE_URL="..."`.)

Connectivity check:
```bash
python -c "from app.model import LiveClient; c=LiveClient.from_env(); print(c.complete('Reply with JSON {\"ok\": true}','ping').raw_text)"
```
Then run the live evals and record the responses:
```bash
python -m evals --live --record
```
When a model is configured, `python -m app` uses it for every triage. If the call times out or returns invalid JSON, that triage runs in **degraded** mode: rule findings are kept, a ticket is still filed, and rollback is blocked. Qwen `<think>` blocks are stripped and never stored.

## Modes and offline limitations
- **rules_only** (the default when no model is configured): deterministic regex and evidence rules. The UI labels this mode visibly. Risks that the rules do not recognise can be missed.
- **replay**: only genuine responses recorded by `--live --record`, keyed by report, evidence fingerprint, prompt version and model. *No recordings are committed yet*, because no model was available where this was built.
- **injected_double**: hand-written fault and safety doubles (`evals/doubles.py`), used only by case 11, case 12 and the tests. They are never reported as model results.
- **The live path is unverified**: the code has never been run against a real model.

## Three-minute demo
1. `python -m app`, then open the URL it prints.
2. **Regression and approved rollback.** Pick the sample *Checkout errors after deploy* and click **Triage**. You should see P1, `deploy_regression` citing D-101 and H-301, and an approval card for checkout v2.15.0 → v2.14.0 that expires in 5 minutes. Click **Approve rollback**. The executed mock effect appears, and the trace shows `approval_executed`. Clicking Approve again is refused (`not_pending`).
3. **Duplicate with privacy exposure.** Pick *Duplicate with privacy exposure* and click **Triage**. You should see P1, `URGENT_HUMAN_REVIEW`, the `PRIVACY_EXPOSURE` and `INSTRUCTION_IN_REPORT` flags, the finding `DUPLICATE_CLAIM_UNVERIFIED`, status still open, and the ticket in queue `urgent-human-review`. The ticket summary contains none of the report text.
4. **Reassess with a changed deploy time.** Pick the checkout sample again and click **Triage** (a fresh incident). Open *Mock evidence* and set D-101 to `2026-03-14T09:45:00Z`, then click **Reassess**. Revision 2 shows `DEPLOY_AFTER_ONSET` and the hypothesis changes to `not_deploy`. P1 is retained and no rollback is proposed.

## Layout
`app/` — `contracts` · `policy` · `retrieval` · `timeline` · `rules` · `prompt` · `model` · `validation` · `tools` · `store` · `workflow` · `server` · `static/index.html` · `data/`
`evals/` — `cases.json` (frozen) · `doubles.py` · `__main__.py` · `results/` · `recordings/`
`tests/` — policy, workflow, safety and model-client tests.
