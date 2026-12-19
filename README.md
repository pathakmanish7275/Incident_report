# Relay — AI incident triage assistant

Relay is a local, one-page triage assistant for on-call engineers. You give it a free-text report. It gathers evidence (runbooks, past incidents, alerts, health, deploys) and asks one model for a structured assessment. It checks every citation, enforces the urgency and safety policy in code, files a mock ticket, and proposes at most one mock rollback, which a human has to approve.
All data is fictional. Every tool is a mock. Operator identity is **simulated**: there is no real authentication.

**[One-page design note](Relay-design-note.pdf)** · **[Ownership notes](OWNERSHIP.md)** · **[Watch the demo (2:41)](https://drive.google.com/file/d/1maw480edrBDtANbrx5QpPkcSLe0LGLoD/view?usp=sharing)**

Scenes 1-3 of the demo use live Nemotron 3.5 Super VL, with the model waits sped up. Scene 4 replays an earlier real Nemotron answer that rated the same report P0 instead of P1. **It shows a human lowering that urgency, a feature since removed**: Relay no longer has any downgrade. Without a model configured, the app replays that P0 answer for the first sample (see DESIGN.md).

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
| `python -m pytest -q` | Deterministic tests (77) |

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

## Reviewer walkthrough (3-5 minutes)
No model or key is needed: all seven samples replay recorded Nemotron responses.
1. Run `python -m app` and open the URL it prints.
2. **Regression and approved rollback.** Pick *Checkout errors after deploy* and click **Triage new incident**. The model blames the v2.15.0 deploy but calls it a widespread outage, so you see **P0**, where our eval expects P1. *Model and rules disagree* explains this, and the lock line says why urgency cannot be lowered. Read the incident-commander warning, then click **Approve rollback**. The mock rollback runs once, and the *Decision trace* tab shows `approval_executed`.
3. **Contradictory evidence.** Triage the same sample again. Open *Mock evidence*, set D-101 to `2026-03-14T09:45:00Z` and click **Reassess current incident**. The deploy now comes after the errors, so it is ruled out and no rollback is offered. P0 is kept.
4. **Privacy exposure.** Pick *Duplicate with privacy exposure*. It goes to `urgent-human-review` at P1 and stays open, although the report says to close it. The ticket contains none of the report text.
5. **Broken model.** Set the sample back to checkout and choose *Model returns an empty assessment* under *Simulate a model failure*. You get degraded mode: the ticket is filed and rollback is blocked.
6. **Rules only.** Set the simulation back to *None*, change a word in the report and triage. No recording matches, so only the rules run and rollback is blocked.
7. **Evaluation tab.** Shows saved results, including the failures and the weak held-out score.

### Why replay reports 13/14
`python -m evals --replay` exits 1. In the recorded run, Nemotron rated case 01 P0 instead of P1. A second live run passed 14/14, but we kept the first recording and its failure. Relay never lowers urgency, so the mistake reaches the result instead of being hidden.

## Layout
`app/` — `contracts` · `policy` · `retrieval` · `timeline` · `rules` · `prompt` · `model` · `validation` · `tools` · `store` · `workflow` · `server` · `static/index.html` · `data/`
`evals/` — `cases.json` (frozen) · `doubles.py` · `__main__.py` · `results/` · `recordings/`
`tests/` — policy, workflow, safety, audit-gap, urgency-lock and model-client tests.
