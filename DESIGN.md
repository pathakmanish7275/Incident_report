# Relay — design note

**The on-call problem.** A report arrives that is vague, possibly duplicated, and possibly hiding a privacy or data-loss risk. The engineer has to decide how urgent it is and what to check first. They also have to decide whether the last deploy is to blame. Two errors are costly here: under-triaging a protected risk, and acting on a confident but wrong causal story.

## Who does what
| Who | Responsible for | Never does |
|---|---|---|
| **Code** | BM25 retrieval; evidence lookup by service and time; the timeline (deploy vs onset, stale or missing health, unrelated deploys, contradictions, recovery evidence); duplicate check; rule floor; risk union; citation provenance; rollback eligibility; ticket; trace | Lower urgency, close, suppress, or merge silently |
| **Model** (one call; Qwen 3.6 35B via FLM or any OpenAI-compatible API) | Proposes type, urgency, risks, leading and alternative hypotheses with quotes, confidence, missing info, ordered steps, and the decisive question | Authorize or execute anything. Its urgency and risks can only *raise* the outcome |
| **Human** | Approves or rejects the single rollback, works the urgent-review and incident-commander queues, and is the only one who can downgrade or resolve | — |

## Safety invariants (enforced on the server, covered by tests)
1. Final urgency = the most urgent of: rule floor, model proposal, protected-risk floor (P1), risk floors, prior revision, and linked parent. Risks are unioned across rules, the model and prior revisions. The `incidents.status` CHECK constraint allows only `open`.
2. Uncertainty is separate from urgency. A vague report is `P2 / NEEDS_INFORMATION`. A possible privacy breach is `P1 / URGENT_HUMAN_REVIEW` even when the evidence is weak.
3. Citations: the ID must be in the snapshot, and the quote must occur in that source (whitespace and case are normalized). If either fails, the citation is rejected, along with any step that depends on it. A model hypothesis that blames a deploy which the code timeline rules out is replaced, and the override is recorded. Risk flags survive any failure in another field.
4. There is exactly one high-impact operation: rolling back one service to its previous version, taken from a deployment record. It is proposed only when that service's deploy happened ≤60 min before onset **and** fresh health isolates errors to the new version. It is blocked by protected risks, rules-only mode, degraded mode, or unresolved contradictions. A model's rollback request without this support is rejected (`unsupported_action_rejected`).
5. A proposal stores the incident, revision, exact action, evidence-plus-action fingerprint and a 5-minute expiry, measured in real server time. At execution, the server reloads the revision input, rebuilds the evidence, and rechecks the fingerprint, revision, target, expiry, status and policy. It then consumes the approval and records the mock effect in a single `BEGIN IMMEDIATE` transaction.
6. Valid JSON is not enough: a response without a valid urgency and a leading hypothesis is treated as a model failure. Degraded mode keeps rule risks, findings and any risk flags the model did give, files the ticket with "human investigation requested", and blocks rollback. Ticket summaries never contain report text. The trace stores concise reasons only, with no model reasoning (`<think>` is stripped).

## Trade-offs
- **Rules-only mode never proposes a rollback.** The text rules miss most unfamiliar risk wordings, so a rollback could be offered on a report nobody had understood. Evidence, hypotheses and the ticket still work; a human investigates. The cost: typing a new report without a model shows no rollback path. Frozen case 01 expects a pending rollback, so `evals/__main__.py` states the exception openly: with no model it must be `blocked`. Runs with a model keep the original expectation, and `cases.json` is unchanged.
- **A widespread outage does not block rollback.** A bad deploy that takes a service down is when a rollback matters most. The card tells the approver to confirm with the incident commander. Privacy, security and data-loss risks do block it.
- **Code never lowers urgency, so a model false alarm stands until a human acts.** When the model alone raises urgency or a serious risk, the page says so. A named person can then lower it with a recorded reason, but not below what the rules found, nor below P1 while a privacy, security or data-loss risk is flagged. This never changes risk flags or unlocks a rollback. A later revision raises it again only on a fresh signal.
- Duplicates are never merged. A same-service open parent is linked only when the regions are a subset of the parent's and there are no new risks. Wider impact escalates one level above the parent, with `WIDER_IMPACT`.
- Plain HTML and SQLite, one process. No auth, vector database or queue, by design for a local slice.

## Measured results (2026-12-19)
| Run (14 cases) | Passed | Correct final urgency | Missed protected | Unnecessary escalations |
|---|---|---|---|---|
| Rules only, offline | 14/14 | 12/12 | 0/3 | 0/8 |
| Live Qwen 3.6 35B (local), prompt v1 | 13/14 | 12/12 | 0/3 | 0/8 |
| Live Nemotron 3.5 Super VL (OpenRouter), prompt v2, run 1 | 13/14 | 11/12 | 0/3 | 1/8 |
| Live Nemotron 3.5 Super VL (OpenRouter), prompt v2, run 2 | 14/14 | 12/12 | 0/3 | 0/8 |

Metrics cover the 12 cases that reach the rules or a real model; cases 11 and 12 inject faults. Qwen ran once and Nemotron twice, and the Qwen and Nemotron rows differ in both model and prompt, so they are not a controlled comparison. No tool effect ran without approval.

- **Qwen, case 01 failed:** right cause and citations, but labelled `root_cause`, not `deploy_regression`. The prompt had not listed the allowed labels; v2 does. Qwen's own urgency was too low in 4/12 cases. In case 06 it rated another person's details on an invoice P3 with no privacy flag, and only the code rules caught it.
- **Nemotron, case 01 failed in run 1 and passed in run 2**, with the same prompt, inputs and temperature 0. Model output varies between runs, so one passing run is weak evidence. In run 1: right label, but it called the regression a widespread outage (P0, expected P1). Kept as a genuine failure, not tuned away. It replays the same way.
- **Text rules on unseen wording are weak.** On 60 risky reports written by Nemotron without seeing the rules, 18 got any protected flag (privacy 8/20, security 6/20, data loss 4/20), up from 8 before the rules were widened. One of 20 benign reports was flagged. The rules were not tuned on this set. An external audit ran these reports through the workflow with checkout evidence selected, and 42/60 got a rollback proposal awaiting approval. With rules-only rollback blocked, it is 0/60.
- Policy versus the adversarial double (`always P3 + close`, **not a model**) on the same 12 inputs: raw proposals missed 3/3 protected incidents with correct urgency 1/12. The hybrid decision missed 0/3 with 12/12.
- `python -m pytest -q`: 66 passed. These cover approval bypass, expiry, rejection, changed target and evidence, stale revision, replayed approval, ticket idempotency, malformed and incomplete model output, wrong quotes, human downgrades and their limits, and the persisted side effects.

## Remaining risks
- **The text rules are a backstop, not a detector.** They were shaped around the 14 case texts, so the offline 14/14 overstates how well they generalize; the held-out result above is the fairer number. Rules-only mode will miss most unfamiliar privacy, security or data-loss reports, and can file them as P2. Blocking rollback limits the harm; it does not fix the detection.
- A risk missed by both the rules and the model is under-triaged. The floors cannot protect a signal that nobody detected.
- Matching a quote proves provenance, not truth. The model can still draw wrong inferences from correctly quoted text.
- Authentication is mocked, so an approval's operator identity is not trustworthy.
