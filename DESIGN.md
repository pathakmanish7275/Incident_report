# Relay: design note

**Problem.** An on-call engineer gets a vague report that may be a duplicate or hide a privacy leak. They must decide how urgent it is, what to check first and whether the last deploy is to blame. Two mistakes cost most: missing a serious risk, and acting on a confident but wrong explanation.

**Approach.** Report → retrieve evidence → compute timeline facts → **one model call** → check citations → apply policy → file ticket → a human approves or rejects any rollback.

| Who | Does | Never does |
|---|---|---|
| **Code** | Retrieval, deploy timing, risk rules, citation checks, final urgency, rollback eligibility, trace | Lowers urgency, closes or hides an incident |
| **Model** | Proposes urgency, risks, competing causes with quotes, missing information, next steps | Approves, executes, closes, or lowers urgency |
| **Human** | Investigates; approves or rejects the one mock rollback | Lowers urgency inside Relay |

## Safety decisions
- **Code sets final urgency:** the most urgent of the rules, model, earlier revision and linked duplicate. The model varies between runs; this rule does not. The model may raise urgency because it catches wording the rules miss. If it alone did so, the page says so.
- **No downgrades, for anyone.** The brief forbids downgrading possible privacy, security, data-loss or widespread-outage incidents, so Relay has no downgrade operation. Recovery evidence is shown but changes nothing. Reclassify outside Relay.
- **Rollback is a separate decision.** It needs a same-service deploy up to 60 minutes before the errors, and fresh health data tying them to the new version. Privacy, security or data-loss risk, contradictory evidence, a failed model or no model blocks it. A widespread outage only adds a warning, because that is when undoing a bad deploy matters most.
- **No model, no rollback,** because the text rules miss most unfamiliar risk wording.
- **Approval** works once and expires in 5 minutes. Target, revision, evidence and policy are rechecked in the transaction that records the mock rollback.

## Measured results (14 frozen cases; 12 reach the rules or a real model, 2 inject faults)
| Run | Passed | Correct urgency | Protected risks missed | Over-escalated |
|---|---|---|---|---|
| Rules only, offline | 14/14 | 12/12 | 0/3 | 0/8 |
| Qwen 3.6 35B, local, prompt v1 | 13/14 | 12/12 | 0/3 | 0/8 |
| Nemotron 3.5 Super VL, prompt v2, run 1 (replayed) | 13/14 | 11/12 | 0/3 | 1/8 |
| Nemotron 3.5 Super VL, prompt v2, run 2 | 14/14 | 12/12 | 0/3 | 0/8 |

Qwen's failure was a wrong cause label. Nemotron's was rating case 01 P0 instead of P1. With no model, case 01's expected rollback must be *blocked*; the eval runner states this exception and the case file is unchanged.

## Trade-offs and limits
- **False alarms stand.** We accept over-escalation to avoid hiding a real risk.
- **The text rules are weak:** they flagged 18 of 60 unseen risky reports and 1 of 20 benign ones. A risk missed by both rules and model is rated too low.
- **Small evidence base.** The rules were written with the 14 cases in view, and each model ran once or twice.
- **Quotes prove origin, not truth.** Code checks deploy claims against timing, but not other suggested causes.
- **Simulated:** all data, tools and operator identities. There is no authentication.
