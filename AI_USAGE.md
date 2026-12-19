# AI usage

## Tools actually used
- **Claude Code** (a cloud session with shell, file editing, git and a headless Chromium/Playwright) wrote all of the code, fixtures, tests and docs in this repository.
- No model was used at runtime during the first build, because none was reachable from the cloud container.
- **Claude Code on the owner's laptop** then ran the live evals, fixed the gaps listed below and added the simulation, trace and evaluation views.
- **Qwen 3.6 35B** (FastFlowLM, local) and **Nemotron 3.5 Super VL** (OpenRouter, free tier) ran as the triage model in the live evals. Nemotron also wrote the 80 held-out reports in `evals/heldout.json`.
- The owner supplied an **external audit** of the build, which found the three safety gaps below.

## Constraints supplied by the owner
The owner supplied a written plan (`Relay — AI incident triage assistant`) specifying the stack, the module separation, the 14 frozen cases, the P0–P3 policy, the safety rules for the single rollback, the model modes, and the deliverables. Partway through, the owner first asked for *"just the framework"*, and later asked to *"implement the workflow"*.

## Mistakes observed and corrections
- **Branch name.** The plan asks for `feat/relay-triage`. The session environment only allows pushes to `claude/zen-ptolemy-9m0vly`, so that branch was used, and this was reported to the owner.
- **FLM port.** The default `52625` was written from memory and not verified. The README says to use the address `flm serve` prints.
- **UI test script.** The first Playwright run waited for `<option>` elements to become "visible", which never happens, so it timed out. This was a bug in the test script, not in the app. It was fixed with `state: 'attached'` and rerun: the reassess flow and the markup-injection check both passed.
- **An ambiguous assertion.** A safety test originally combined `and`/`or` without parentheses. It was split into two explicit assertions.
- **Overfitting (measured, not solved).** The rule regexes were written with the case texts visible. On held-out wording the original rules flagged 8/60 risky reports and the widened ones 18/60.
- **Prompt gap.** The prompt asked for a hypothesis `kind` without listing the allowed values, so Qwen invented labels and failed case 01. Fixed in prompt v2.
- **Relabelling bug.** The workflow treated any label containing "deploy" as blaming the deploy, so `not_deploy` would have become `deploy_regression`. Fixed, with a test.
- **Incomplete model output (audit).** `{}` counted as a usable assessment and still allowed a rollback proposal. It now degrades and blocks rollback.
- **Missed privacy wording (audit).** "Customers can see strangers' invoices" was not recognised. Rules widened, with the limits stated above.
- **Rules-only rollback (second audit).** The first fix only warned the approver that no model had checked the report. The audit showed that 42/60 unfamiliar risky reports could still get a rollback proposal, so rules-only mode now blocks it.
- **Outage rollback (audit).** The audit suggested blocking rollback during widespread outages. We kept human approval and added a warning instead; DESIGN.md gives the reason.

## Verification performed
- First build: `python -m pytest -q` passed 31 tests, and `python -m evals` passed 14/14 (offline).
- The server was started with `python -m app`, and both demo paths were exercised over HTTP. Checkout regression: a forged target was refused with `target_mismatch`, approval executed, a second approval was refused with `not_pending`, and the SQLite `tool_effects` table showed exactly one row. Duplicate with privacy exposure: P1, urgent-human-review queue, status still open.
- A headless browser ran the UI flow: triage, edit D-101's time, reassess. The hypothesis changed to `not_deploy`, P1 was kept, and the approval card was removed. The browser also confirmed that `<img onerror>` in the report text was not executed.
- After the fixes: 55 tests pass, offline evals pass 14/14, and replay of the Nemotron recordings passes 13/14 with the same case 01 failure as the live run. A headless browser checked replay by default, approval, all six simulated failures, the trace and evaluation tabs, and markup injection.
- The disagreement warning and human-only downgrade came last, after the demo video; 66 tests pass with them.
- A second live Nemotron run passed 14/14; the first passed 13/14.
- **Not verified:** more than two live runs per model, Qwen with prompt v2, and behaviour on Windows or macOS.
