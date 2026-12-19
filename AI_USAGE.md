# AI usage

## Tools and who did what
- **Claude Code** wrote the code, fixtures, tests and docs. It worked first in a cloud session, then on the owner's laptop.
- **Qwen 3.6 35B** (local, FastFlowLM) and **Nemotron 3.5 Super VL** (OpenRouter free tier) ran as the triage model in live evals.
- **Nemotron** also wrote the 80 held-out reports in `evals/heldout.json`, from category descriptions only, after the text rules were fixed.
- **The owner** supplied the written plan, chose the models, and passed on independent audits of the build and the changes they called for.

## Constraints supplied
The plan fixed the stack, module boundaries, P0-P3 policy, 14 evaluation cases, rollback safety rules, model modes and deliverables. The cases and policy were committed before the workflow. Expected outcomes were never to be changed to get a better score.

## Original implementation
The cloud session produced the workflow, policy, approval checks, one-page UI, 31 tests and the offline evals. It had no model available, so live and replay modes were untested.

## Later improvements, and the mistakes behind them
| Found by | Problem | Correction |
|---|---|---|
| Live Qwen run | The prompt never listed the allowed cause labels, so Qwen invented one and failed case 01 | Labels listed in prompt v2 |
| Code review during that fix | `not_deploy` would have been relabelled `deploy_regression` | Fixed, with a test |
| Audit 1 | `{}` from the model still allowed a rollback proposal | Incomplete answers now degrade and block rollback |
| Audit 1 | "Customers can see strangers' invoices" was missed | Rules widened; the limit is measured below |
| Held-out test | The rules flagged only 18/60 unseen risky reports (8/60 before widening) | Reported, not tuned away |
| Audit 2 | With checkout evidence, 42/60 of those reports got a rollback proposal. Our first fix had only added a warning | Rules-only mode blocks rollback: now 0/60 |
| Audit 3 | A human downgrade we had added let a possible outage be lowered, against the brief. It also reverted on the second reassessment (P0, P1, P1, P0) | Feature removed. Urgency cannot be lowered by anyone |

**Suggestion not adopted:** audit 1 proposed blocking rollback during widespread outages. We kept human approval and added a warning, because undoing a bad deploy matters most in an outage.

## Verification
- 77 automated tests, many checking what SQLite stored. Offline evals 14/14, Nemotron replay 13/14, held-out rules 18/60 risky and 1/20 benign flagged.
- Live runs: Qwen 13/14; Nemotron 13/14, then 14/14.
- Clean install, and headless-browser checks of the samples, approval, reassessment and simulated failures.
- **Test changes:** tests for the removed downgrade were replaced by tests that no route can lower urgency. Approval tests use a labelled model double, because rules-only mode can no longer propose a rollback.
- **Not verified:** more than two live runs per model, Qwen with prompt v2, the live model path after the final safety change, and Windows or macOS.
