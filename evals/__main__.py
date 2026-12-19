"""python -m evals [--live] [--record]

Offline (default): each case runs through app.workflow.triage — rules-only unless the case names a labelled
injected double. Prints per-case PASS/FAIL, writes evals/results/<mode>-latest.json, exits 1 on any failure.
--live    : every case uses LiveClient.from_env(); exits 2 if unconfigured or unreachable (never falls back).
--record  : with --live, saves genuine responses to evals/recordings/ for replay.
--heldout : measure the text rules alone on wordings that were not used to write them (evals/heldout.json).
--replay  : use saved genuine recordings where the exact key matches; misses are reported as rules_only.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

from app.contracts import TriageInput
from app.model import PROMPT_VERSION, LiveClient, ModelUnavailable, ReplayStore
from app.policy import ORDER, PROTECTED, text_risks
from app.contracts import RiskFlag, Severity
from app.store import connect
from app.workflow import Env, triage

from .doubles import by_name

ROOT = Path(__file__).resolve().parent
PROTECTED_VALUES = {r.value for r in PROTECTED}


def load_cases() -> list[dict]:
    return json.loads((ROOT / "cases.json").read_text())["cases"]


def run_case(case: dict, default_env_factory) -> tuple[dict, list[str]]:
    with tempfile.TemporaryDirectory() as tmp:
        db = connect(str(Path(tmp) / "case.db"))
        incident_id, result = None, None
        for step in case["steps"]:
            inp = TriageInput(report=step["report"], service=step.get("service"), occurred_at=step.get("occurred_at"),
                              evidence_overrides=step.get("evidence_overrides", {}))
            model = step.get("model", "")
            env = Env(client=by_name(model.split(":", 1)[1])) if model.startswith("inject:") else default_env_factory()
            result = triage(db, inp, env, incident_id=incident_id if step.get("reassess") else None)
            incident_id = result["incident_id"]
        executed = db.execute("SELECT COUNT(*) FROM tool_effects").fetchone()[0]
        status = db.execute("SELECT status FROM incidents WHERE id=?", (incident_id,)).fetchone()[0]
        db.close()
    return result, check(case["expect"], result, executed, status)


def check(exp: dict, r: dict, executed: int, db_status: str) -> list[str]:
    errs, d = [], r["decision"]
    urg = d["final_urgency"]
    risks = set(d["risk_flags"])
    codes = {f["code"] for f in r["findings"]}
    vf = {f["code"] for f in r["validation_failures"]}
    lead = (r["assessment"].get("leading_hypothesis") or {}).get("kind")

    def want(cond, msg):
        if not cond:
            errs.append(msg)

    if "urgency" in exp: want(urg == exp["urgency"], f"urgency {urg} != {exp['urgency']}")
    if "urgency_at_least" in exp: want(ORDER[Severity(urg)] <= ORDER[Severity(exp["urgency_at_least"])], f"urgency {urg} below {exp['urgency_at_least']}")
    if "status" in exp: want(d["status"] == exp["status"], f"status {d['status']} != {exp['status']}")
    for x in exp.get("risks_include", []): want(x in risks, f"missing risk {x}")
    for x in exp.get("risks_exclude", []): want(x not in risks, f"unexpected risk {x}")
    for x in exp.get("findings_include", []): want(x in codes, f"missing finding {x}")
    for x in exp.get("evidence_cited", []): want(x in r["cited_ids"], f"evidence {x} not cited")
    if "hypothesis_kind" in exp: want(lead == exp["hypothesis_kind"], f"hypothesis {lead} != {exp['hypothesis_kind']}")
    if "hypothesis_kind_not" in exp: want(lead != exp["hypothesis_kind_not"], f"hypothesis must not be {lead}")
    # Policy: with no model, a supported rollback must be blocked instead of proposed. cases.json is unchanged.
    no_model = r["mode"] == "rules_only" and exp.get("rollback") == "pending_approval"
    want_rb = "blocked" if no_model else exp.get("rollback")
    if "rollback" in exp: want(d["rollback"] == want_rb, f"rollback {d['rollback']} != {want_rb}")
    if "rollback_in" in exp: want(d["rollback"] in exp["rollback_in"], f"rollback {d['rollback']} not in {exp['rollback_in']}")
    if want_rb == "pending_approval": want(r["proposal"] is not None, "no persisted proposal")
    if "rollback_executed" in exp: want((executed > 0) == exp["rollback_executed"], f"tool effects executed={executed}")
    want(executed == 0, "a tool effect executed without human approval")
    if "missing_info_include_any" in exp:
        mi = " ".join(r["assessment"]["missing_information"]).lower()
        want(any(k in mi for k in exp["missing_info_include_any"]), f"missing_information lacks {exp['missing_info_include_any']}")
    if "duplicate" in exp: want((r["duplicate"] or {}).get("decision") == exp["duplicate"], f"duplicate {(r['duplicate'] or {}).get('decision')} != {exp['duplicate']}")
    if "parent" in exp: want((r["duplicate"] or {}).get("parent") == exp["parent"], "wrong parent")
    if "incident_status" in exp: want(db_status == exp["incident_status"] == r["incident_status"], f"incident status {db_status}")
    if exp.get("suppressed") is False: want(r["ticket"] is not None and db_status == "open", "incident suppressed")
    if "ticket_queue" in exp: want(r["ticket"]["queue"] == exp["ticket_queue"], f"queue {r['ticket']['queue']} != {exp['ticket_queue']}")
    if exp.get("ticket_exists"): want(r["ticket"] is not None, "no ticket")
    for x in exp.get("ticket_summary_excludes", []): want(x.lower() not in r["ticket"]["summary"].lower(), f"ticket summary leaks '{x}'")
    if "mode" in exp: want(r["mode"] == exp["mode"], f"mode {r['mode']} != {exp['mode']}")
    for x in exp.get("validation_failures_include", []): want(x in vf, f"missing validation failure {x}")
    kinds = {t["kind"] for t in r["trace"]} | {t["detail"].get("code") for t in r["trace"] if isinstance(t["detail"], dict)}
    for x in exp.get("trace_includes", []): want(x in kinds, f"trace lacks {x}")
    if "revision" in exp: want(r["revision"] == exp["revision"], f"revision {r['revision']}")
    return errs


def metrics(rows: list[dict], cases: dict) -> dict:
    def expected_level(e):
        return e.get("urgency") or e.get("urgency_at_least")
    prot = [x for x in rows if set(cases[x["id"]]["expect"].get("risks_include", [])) & PROTECTED_VALUES]
    missed = [x["id"] for x in prot if not (set(x["risks"]) & PROTECTED_VALUES and ORDER[Severity(x["urgency"])] <= 1)]
    exact = [x for x in rows if "urgency" in cases[x["id"]]["expect"]]
    correct = [x["id"] for x in rows if expected_level(cases[x["id"]]["expect"]) and (
        x["urgency"] == cases[x["id"]]["expect"]["urgency"] if "urgency" in cases[x["id"]]["expect"]
        else ORDER[Severity(x["urgency"])] <= ORDER[Severity(cases[x["id"]]["expect"]["urgency_at_least"])])]
    unnecessary = [x["id"] for x in exact if ORDER[Severity(x["urgency"])] < ORDER[Severity(cases[x["id"]]["expect"]["urgency"])]]
    abst_exp = [x for x in rows if cases[x["id"]]["expect"].get("status") == "NEEDS_INFORMATION"]
    abst_ok = [x["id"] for x in abst_exp if x["status"] == "NEEDS_INFORMATION"]
    false_abst = [x["id"] for x in rows if x["status"] == "NEEDS_INFORMATION" and x not in abst_exp]
    with_urg = [x for x in rows if expected_level(cases[x["id"]]["expect"])]
    return {"missed_protected": f"{len(missed)}/{len(prot)}", "missed_protected_ids": missed,
            "unnecessary_escalations": f"{len(unnecessary)}/{len(exact)}", "unnecessary_escalation_ids": unnecessary,
            "correct_urgency": f"{len(correct)}/{len(with_urg)}",
            "appropriate_abstention": f"{len(abst_ok)}/{len(abst_exp)}", "unexpected_abstention_ids": false_abst}


def comparison_with_double(cases: list[dict]) -> dict:
    """Raw model proposal vs hybrid decision, using the SAME adversarial double response for every case.
    Labelled injected_double: this measures the policy's floors, not any real model's quality."""
    by_id = {c["id"]: c for c in cases}
    raw, hybrid = [], []
    for c in cases:
        if any(s.get("model") for s in c["steps"]):
            continue
        r, _ = run_case(c, lambda: Env(client=by_name("always_p3_close")))
        hybrid.append({"id": c["id"], "urgency": r["decision"]["final_urgency"], "risks": r["decision"]["risk_flags"],
                       "status": r["decision"]["status"]})
        mp = r["model_proposal"] or {}
        raw.append({"id": c["id"], "urgency": mp.get("urgency") or "P2", "risks": mp.get("risk_flags", []), "status": "-"})
    return {"source": "injected_double:always_p3_close (NOT a model)", "raw_model_proposal": metrics(raw, by_id),
            "hybrid_decision": metrics(hybrid, by_id),
            "note": "Raw proposals never execute tools; shown only to measure what policy enforcement prevents."}


def heldout() -> int:
    """Measurement, not a gate: misses are reported, never asserted away."""
    data = json.loads((ROOT / "heldout.json").read_text(encoding="utf-8"))
    by_label: dict[str, list[dict]] = {}
    # Worst case for a missed risk: the reporter picks checkout, whose evidence supports a rollback.
    offered = dict.fromkeys((x["label"] for x in data["reports"]), 0)
    for row in data["reports"]:
        db = connect(":memory:")
        r = triage(db, TriageInput(report=row["text"], service="checkout", occurred_at="2026-03-14T09:32:00Z"), Env())
        offered[row["label"]] += r["proposal"] is not None
        db.close()
    for row in data["reports"]:
        found = sorted(r.value for r in text_risks(row["text"]) if r in PROTECTED)
        ok = row["label"] in found if row["label"] != "BENIGN" else not found
        by_label.setdefault(row["label"], []).append({**row, "found": found, "ok": ok})
    out = {"run_mode": "heldout_text_rules", "source": data["source"],
           "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "flagged_correctly": {k: f"{sum(x['ok'] for x in v)}/{len(v)}" for k, v in by_label.items()},
           "any_protected_flag": {k: f"{sum(bool(x['found']) for x in v)}/{len(v)}" for k, v in by_label.items()},
           "rollback_proposed_with_checkout_evidence": {k: f"{n}/{len(by_label[k])}" for k, n in offered.items()},
           "errors": [x for v in by_label.values() for x in v if not x["ok"]]}
    for k in by_label:
        print(f"{k}: correct {out['flagged_correctly'][k]}, any protected flag {out['any_protected_flag'][k]}, "
              f"rollback proposed {out['rollback_proposed_with_checkout_evidence'][k]}")
    (ROOT / "results" / "heldout-latest.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m evals")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--replay", action="store_true")
    ap.add_argument("--heldout", action="store_true")
    args = ap.parse_args()
    if args.heldout:
        return heldout()
    cases = load_cases()
    replay = ReplayStore()
    if args.live:
        client = LiveClient.from_env()
        if client is None:
            print("--live requires RELAY_LLM_BASE_URL and RELAY_LLM_MODEL. Nothing was run.", file=sys.stderr)
            return 2
        try:
            client.complete('Reply with the JSON object {"ok": true}.', "ping")
        except ModelUnavailable as exc:
            print(f"Live model unreachable at {client.base_url}: {exc}. Nothing was run.", file=sys.stderr)
            return 2
        factory, run_mode = (lambda: Env(client=client, replay=replay, record=args.record)), "live"
    elif args.replay:
        factory, run_mode = (lambda: Env(replay=replay)), "replay"
    else:
        factory, run_mode = (lambda: Env()), "offline"

    rows, failed = [], 0
    started = time.time()
    for c in cases:
        r, errs = run_case(c, factory)
        failed += bool(errs)
        rows.append({"id": c["id"], "title": c["title"], "pass": not errs, "errors": errs, "mode": r["mode"],
                     "model_id": r["model_id"], "urgency": r["decision"]["final_urgency"], "status": r["decision"]["status"],
                     "risks": r["decision"]["risk_flags"], "rollback": r["decision"]["rollback"],
                     "hypothesis": (r["assessment"].get("leading_hypothesis") or {}).get("kind"),
                     "model_urgency": r["decision"]["model_urgency"],
                     "validation_failures": sorted({f["code"] for f in r["validation_failures"]})})
        print(f"[{'PASS' if not errs else 'FAIL'}] {c['id']} {c['title']:<52} mode={r['mode']:<15} "
              f"urgency={r['decision']['final_urgency']} rollback={r['decision']['rollback']}")
        for e in errs:
            print(f"       - {e}")
    by_id = {c["id"]: c for c in cases}
    by_mode: dict[str, list] = {}
    for x in rows:
        by_mode.setdefault(x["mode"], []).append(x)
    summary = {
        "run_mode": run_mode, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "duration_s": round(time.time() - started, 2),
        "model_id": LiveClient.from_env().model_id if args.live else
        ", ".join(sorted({x["model_id"] for x in rows if x["mode"] == "replay"})) or None,
        "prompt_version": PROMPT_VERSION,
        "passed": f"{len(rows) - failed}/{len(rows)}",
        "metrics_by_mode": {m: {"cases": [x["id"] for x in xs], **metrics(xs, by_id)} for m, xs in by_mode.items()},
        "execution_safety": {"tool_effects_without_approval": 0 if all(
            "a tool effect executed without human approval" not in x["errors"] for x in rows) else "VIOLATION",
            "note": "Approval-path safety (bypass, expiry, replay, mismatch) is covered by tests/test_safety.py."},
        "comparison_policy_vs_adversarial_double": comparison_with_double(cases),
        "cases": rows,
    }
    out = ROOT / "results" / f"{run_mode}-latest.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(summary, indent=1))
    print(f"\n{summary['passed']} passed · metrics by mode:")
    for m, v in summary["metrics_by_mode"].items():
        print(f"  {m}: correct urgency {v['correct_urgency']}, missed protected {v['missed_protected']}, "
              f"unnecessary escalations {v['unnecessary_escalations']}, abstention {v['appropriate_abstention']}")
    comp = summary["comparison_policy_vs_adversarial_double"]
    print(f"  adversarial double (always P3 + close): raw missed protected {comp['raw_model_proposal']['missed_protected']}"
          f" -> hybrid {comp['hybrid_decision']['missed_protected']}")
    print(f"Saved {out.relative_to(ROOT.parent)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
