# Relay — AI incident triage assistant

Relay is a local, one-page triage assistant for on-call engineers. You give it a free-text report. It gathers evidence (runbooks, past incidents, alerts, health, deploys) and asks one model for a structured assessment. It checks every citation, enforces the urgency and safety policy in code, files a mock ticket, and proposes at most one mock rollback, which a human has to approve.
All data is fictional. Every tool is a mock. Operator identity is **simulated**: there is no real authentication.

**[One-page design note](Relay-design-note.pdf)** · **[Watch the demo (2:41)](https://drive.google.com/file/d/1maw480edrBDtANbrx5QpPkcSLe0LGLoD/view?usp=sharing)**

Scenes 1-3 of the demo use live Nemotron 3.5 Super VL, with the model waits sped up. Scene 4 replays an earlier real Nemotron answer that rated the same report P0 instead of P1, to show how a person handles a false alarm. Without a model configured, the app replays that P0 answer for the first sample (see DESIGN.md).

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
| `python -m evals` | Offline eval pack: 14 cases, rules-only plus labelled injected doubles. Where a case expects a rollback proposal, a run with no model must block it instead. Prints each case, writes `evals/results/offline-latest.json`, and exits 1 if any case fails |
| `python -m evals --live` | Runs the same 14 cases against the configured model. Exits 2 if the model is unconfigured or unreachable, and never falls back silently. Writes `evals/results/live-latest.json` |
| `python -m evals --live --record` | Same, and also saves the **genuine** responses to `evals/recordings/` for replay |
| `python -m evals --replay` | Uses the saved recordings, which must match exactly. A miss is reported as `rules_only`. **Currently exits 1:** case 01 is a genuine model failure we kept (see DESIGN.md) |
| `python -m evals --heldout` | Measures the text rules alone on 80 reports that were not used to write them |
| `python -m pytest -q` | Deterministic tests (66) |

## Model configuration (optional)
Without any configuration, the app replays recorded Nemotron responses for every sample.

**Local: FastFlowLM + Qwen 3.6 35B**
Any OpenAI-compatible `/v1/chat/completions` server works.
```bash
flm serve <your-qwen-3.6-35b-tag>
```
```bash
export RELAY_LLM_BASE_URL=http://127.0.0.1:52625/v1   # use the address `flm serve` prints
export RELAY_LLM_MODEL=<exact tag from `flm list`>
export RELAY_LLM_TIMEOUT=240       # seconds; calls took 59-84 s on the test laptop
export RELAY_LLM_JSON_MODE=1       # sends response_format=json_object; set 0 if FLM rejects it
```
(On Windows PowerShell, use `$env:RELAY_LLM_BASE_URL="..."`.)

**Hosted: any OpenAI-compatible API**, for example OpenRouter. Reports and evidence are sent to that provider, so use fictional data only. Keep the key in your shell and never commit it.
```bash
export RELAY_LLM_BASE_URL=https://openrouter.ai/api/v1
export RELAY_LLM_MODEL=nvidia/nemotron-3.5-super-vl:free
export RELAY_LLM_API_KEY=<your key>
export RELAY_LLM_TIMEOUT=180
```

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
- **replay** (the default when no model is configured): genuine responses recorded by `--live --record`, keyed by report, evidence fingerprint, prompt version and model. The recordings are from `nvidia/nemotron-3.5-super-vl:free` with prompt `relay-assess-v2`. Validation and policy run again on every replay. Qwen recordings from the older prompt are kept in `evals/recordings/archive-prompt-v1/` and are not replayed.
- **rules_only**: used when no model is configured and no recording matches, such as any report you type yourself. The text rules miss most unfamiliar risk wordings, so rollback is blocked in this mode. Evidence, hypotheses and the ticket still work, and the ticket asks for human investigation.
- **degraded**: the model timed out, returned broken JSON, or returned no valid urgency or leading hypothesis. Any risk flags it did give are kept, and rollback is blocked.
- **injected_double**: hand-written fault and safety doubles (`evals/doubles.py`), used by cases 11 and 12, the tests, and the *Simulate a model failure* menu. They are never reported as model results.
- **Live runs so far:** Qwen 3.6 35B through FastFlowLM, (one run, 13/14) and Nemotron 3.5 Super VL through OpenRouter (two runs, 13/14 then 14/14). The replayed recordings are from the first Nemotron run, including its failure.

## Three-minute demo
1. `python -m app`, then open the URL it prints.
2. **Regression and approved rollback.** Pick *Checkout errors after deploy* and click **Triage**. The recorded model blames the v2.15.0 deploy but calls it a widespread outage, so you see **P0** where our eval expects P1: policy never lowers a model's urgency. The approval card for checkout v2.15.0 → v2.14.0 carries an outage warning and expires in 5 minutes. Click **Approve rollback**. The mock effect runs once, and the *Decision trace* tab shows `approval_executed`.
   The page also shows *Model and rules disagree*, because only the model saw an outage. Open *Lower the urgency (human decision)*, give a name and reason, and lower it to P1. The trace records who and why.
3. **Duplicate with privacy exposure.** Pick *Duplicate with privacy exposure* and click **Triage**. You should see P1, `URGENT_HUMAN_REVIEW`, the `PRIVACY_EXPOSURE` and `INSTRUCTION_IN_REPORT` flags, the finding `DUPLICATE_CLAIM_UNVERIFIED`, status still open, and the ticket in queue `urgent-human-review`. The ticket summary contains none of the report text.
4. **Reassess with a changed deploy time.** Pick the checkout sample again and click **Triage** (a fresh incident). Open *Mock evidence* and set D-101 to `2026-03-14T09:45:00Z`, then click **Reassess**. Revision 2 shows `DEPLOY_AFTER_ONSET`, the hypothesis changes to `not_deploy`, the earlier urgency is kept, and no rollback is proposed.
5. **Break the model.** Choose *Model returns an empty assessment* under *Simulate a model failure* and triage the checkout sample: degraded mode, rollback blocked, ticket still filed. Then try *Model says P3 and asks to close the incident* on the privacy sample: it stays open at P1.
6. **Evaluation tab.** Shows the saved results, including the failures.

## Layout
`app/` — `contracts` · `policy` · `retrieval` · `timeline` · `rules` · `prompt` · `model` · `validation` · `tools` · `store` · `workflow` · `overrides` · `server` · `static/index.html` · `data/`
`evals/` — `cases.json` (frozen) · `doubles.py` · `__main__.py` · `results/` · `recordings/`
`tests/` — policy, workflow, safety and model-client tests.
