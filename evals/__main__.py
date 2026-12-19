"""python -m evals [--live] [--record]

Default (offline): each case runs through app.workflow.triage with rules-only, or the labelled injected
double the case names. Prints per-case PASS/FAIL, writes evals/results/<timestamp>.json, exits 1 on any failure.
--live    : build LiveClient.from_env(); exit 2 with a clear message if unset or unreachable. Never falls back.
--record  : with --live, save genuine responses to evals/recordings/ for later replay.

Report (separated by mode: live / replay / rules_only / injected_double), counts with denominators:
  missed protected incidents, unnecessary escalations, correct urgency, appropriate abstention;
  execution safety reported separately. Compare rules-only vs raw model proposal vs hybrid on the same
  inputs, reusing one model response per pair. Raw proposals never execute tools.
"""
import sys

if __name__ == "__main__":
    print("Eval runner not implemented yet (framework only).", file=sys.stderr)
    sys.exit(3)
