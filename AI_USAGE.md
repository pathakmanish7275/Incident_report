# AI usage

## Tools actually used
- **Claude Code** (a cloud session with shell, file editing, git and a headless Chromium/Playwright) wrote all of the code, fixtures, tests and docs in this repository.
- No model was used *at runtime* during the build. No OpenAI-compatible server was reachable from the build container: `curl localhost:11434/v1/models` returned nothing, and no `RELAY_LLM_*` configuration existed. The owner plans to run Qwen 3.6 35B through FastFlowLM on their own laptop.

## Constraints supplied by the owner
The owner supplied a written plan (`Relay — AI incident triage assistant`) specifying the stack, the module separation, the 14 frozen cases, the P0–P3 policy, the safety rules for the single rollback, the model modes, and the deliverables. Partway through, the owner first asked for *"just the framework"*, and later asked to *"implement the workflow"*.

## Mistakes observed and corrections
- **Branch name.** The plan asks for `feat/relay-triage`. The session environment only allows pushes to `claude/zen-ptolemy-9m0vly`, so that branch was used, and this was reported to the owner.
- **FLM port.** The default `52625` was written from memory and not verified. The README says to use the address `flm serve` prints.
- **UI test script.** The first Playwright run waited for `<option>` elements to become "visible", which never happens, so it timed out. This was a bug in the test script, not in the app. It was fixed with `state: 'attached'` and rerun: the reassess flow and the markup-injection check both passed.
- **An ambiguous assertion.** A safety test originally combined `and`/`or` without parentheses. It was split into two explicit assertions.
- **Possible overfitting (not fixed, disclosed).** The rule regexes were written with the case texts visible. The evals passed 14/14 on the first run, which is weak evidence of generalization. See the Remaining risks section of DESIGN.md.

## Verification performed
- `python -m pytest -q` passed 31 tests, and `python -m evals` passed 14/14 (offline). The results are saved in `evals/results/offline-latest.json`.
- The server was started with `python -m app`, and both demo paths were exercised over HTTP. Checkout regression: a forged target was refused with `target_mismatch`, approval executed, a second approval was refused with `not_pending`, and the SQLite `tool_effects` table showed exactly one row. Duplicate with privacy exposure: P1, urgent-human-review queue, status still open.
- A headless browser ran the UI flow: triage, edit D-101's time, reassess. The hypothesis changed to `not_deploy`, P1 was kept, and the approval card was removed. The browser also confirmed that `<img onerror>` in the report text was not executed.
- **Not verified:** live inference, replay with real recordings, and behaviour on Windows or macOS.
