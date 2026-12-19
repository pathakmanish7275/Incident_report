# Relay — design (framework stage)

**Problem.** An on-call engineer gets a free-text report and has to decide what to investigate first.
They also have to decide whether the report is urgent, and whether a recent deploy should be rolled back.
Relay gathers the evidence, proposes an assessment, and enforces the urgency and safety policy in code.

## Responsibilities
| Who | Does | Never does |
|---|---|---|
| **Code** | Retrieves evidence (BM25 + service/time lookup), computes the timeline (deploy vs onset, stale health, unrelated deploys, contradictions), sets the urgency floor, unions risks, validates citations, decides rollback eligibility, writes the ticket | Lowers urgency, closes, suppresses |
| **Model** (one call, local Qwen via FLM) | Proposes type, urgency, risks, hypotheses, cited evidence, confidence, missing info, next steps, decisive question | Authorizes, executes, or lowers anything. Raw proposals never run tools |
| **Human** | Approves or rejects the single rollback, handles urgent-review queues, resolves incidents | — |

## Module map
`contracts.py` (types) · `policy.py` (severity order, floors, status) · `retrieval.py` (snapshot, BM25) ·
`timeline.py` (deterministic findings, duplicate check) · `prompt.py` · `model.py` (live/replay clients) ·
`validation.py` (provenance) · `tools.py` (ticket, rollback proposal/approval) · `store.py` (SQLite) ·
`workflow.py` (the single pipeline used by the API **and** the evals) · `server.py` + `static/index.html`.

## Safety invariants
1. Final urgency is the most urgent of: rule floor, model proposal, protected-risk floor (P1), prior revision, duplicate parent.
2. Risk flags are unioned across rules, the model and prior revisions. No incident can be closed: the DB has no closed state.
3. Every cited ID must exist in the snapshot, and every quote must occur verbatim in its source. Otherwise the citation is rejected, and so is any step that depends on it. A failed field never discards a risk flag from another field.
4. There is exactly one high-impact tool: rolling back one service to its previous version. Server code proposes it from a deployment record, and only when that service's deploy happened before onset and errors are isolated to the new version. It is blocked for protected risks, degraded mode, or unresolved contradictions.
5. Approval is a separate human action, with a 5-minute expiry on real server time. It is checked against reloaded state, fingerprint, revision and target. It is consumed in the same transaction as the mock effect. Report or model text saying "approved" carries no weight.
6. Degraded mode (timeout, invalid JSON, unreachable model) keeps rule risks and findings, still writes the ticket, and blocks rollback.

## Model modes
**live** (configured OpenAI-compatible endpoint, bounded timeout) · **replay** (genuine recordings matched on exact report, evidence fingerprint, prompt version and model) · **rules_only** (no model, shown with a visible label) · **degraded** · **injected_double** (tests only). Results are reported separately for each mode.

Trade-off: in rules_only mode, rollback can still be *proposed* when the code-level evidence fully supports it. Case 01 depends on this, and a human must still approve. In degraded mode, rollback is blocked.

## Known limitations
- Text rules are regex-based. A risk that neither the rules nor the model spots can still be under-triaged.
- Matching a quote proves provenance, not that the claim is true.
- Authentication is mocked: the operator identity is simulated.
- Measured results: none yet. The workflow is not implemented, and no live model has been run.
