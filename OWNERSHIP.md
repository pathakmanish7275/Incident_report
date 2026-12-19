# Ownership notes

Short answers to likely questions, with where to look.

**1. Why does deterministic code set final urgency?**
The same inputs must always give the same decision, and it must be testable. Nemotron rated the same case P0 in one run and P1 in the next. Code takes the most urgent of the rules, model, earlier revision and linked duplicate.
→ `combine()` in `app/policy.py`; `tests/test_policy.py`

**2. Why may the model raise urgency?**
It understands wording the rules miss. In case 06, with someone else's details on an invoice, Nemotron saw the privacy risk itself. The reverse also happens: Qwen missed it and a rule caught it. Taking the more urgent view means one of them can be wrong. The cost is false alarms, which the page labels as a disagreement.
→ `disagreement()` in `app/policy.py`; `test_model_only_escalation_is_flagged_and_kept`

**3. Why is rollback blocked when no model has assessed the report?**
The text rules miss most unfamiliar risk wording. In an audit, 42 of 60 risky reports got a rollback proposal when checkout evidence was present. Blocking it removes the harm without pretending the rules are better than they are.
→ `rollback_eligibility()` in `app/rules.py`; `test_no_heldout_report_gets_a_rollback_without_a_model`

**4. Why are protected incidents never downgraded within Relay?**
The brief forbids it, and Relay cannot prove a risk is gone. We briefly had a human downgrade. It broke that rule and reverted on the second reassessment, so we removed it. There is no downgrade operation for any incident. A widespread outage is locked for urgency but can still be rolled back with approval, because those are separate decisions.
→ `URGENCY_LOCKED` and `PROTECTED` in `app/policy.py`; `tests/test_urgency_lock.py`

**5. How are hallucinated citations handled?**
The source ID must be in the evidence we retrieved, and any quote must appear in that source, ignoring case and spacing. Bad citations are dropped with the steps that rely on them, and an unsupported main hypothesis is replaced by the rules' one. Risk flags survive. Limits: a citation with no quote passes on its ID alone, and a real quote can still support a wrong conclusion.
→ `app/validation.py`; `test_wrong_quote_rejected_and_dependent_rollback_step_dropped`, eval case 11

**6. How are prompt-injection attempts handled?**
Mainly by giving the model no power. It returns JSON, cannot call tools, and cannot close, approve or lower anything. The report is marked as untrusted data, and instruction-like text is flagged. Injection could still make the model understate a risk; then only the rules protect us.
→ `app/prompt.py`; `test_report_saying_approved_is_not_authorization`, eval case 10

**7. How are stale, expired and replayed approvals prevented?**
The server stores the exact action, revision, evidence fingerprint and a 5-minute expiry. On approval it checks status, expiry, target, latest revision, fingerprint and policy again. It then marks the approval used and records the effect in one SQLite transaction, with a unique constraint as backup.
→ `approve_and_execute()` in `app/tools.py`; `tests/test_safety.py`

**8. What did the 18/60 held-out result reveal?**
That 14/14 on our own cases was misleading, because the rules were written with those cases in view. We did not tune the rules to the new set, since that would spoil it as a test. We changed the design instead: no model, no rollback.
→ `evals/heldout.json`; `python -m evals --heldout`

**9. Why keep the genuine Nemotron failure?**
It is real evidence. It shows the cost of never lowering urgency, and that the model varies. Swapping in the later 14/14 recording would hide both.
→ `evals/results/live-nemotron-*.json`; `python -m evals --replay`

**10. What must change before production?**
- Real authentication and roles, so an approval means something.
- A much larger, independently labelled evaluation set, with repeated runs per model.
- Better risk detection than regular expressions.
- Real ticketing, health and deploy integrations, with a tested way to reverse a rollback.
- Privacy review of sending reports to a hosted model, plus redaction and retention rules.
- A multi-user database, monitoring, and alerts when the model degrades.
- A reclassification process outside Relay, with its own audit trail.
