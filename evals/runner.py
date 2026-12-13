"""
Eval runner: run every test case N times and report pass rates.

Usage (from the project root):
    python -m evals.runner                  # 3 runs per case, prompt v1
    python -m evals.runner --runs 5 --prompt v2
    python -m evals.runner --cases 1,17,18   # only some cases

For each run:
  1. run the agent on the case's customer messages
  2. run the code checks (evals/checks.py) on the expected fields
  3. if the case has judge_criteria, ask the LLM judge (evals/judges.py)
A run PASSES only if all code checks pass AND the judge (if any) says PASS.

Every result goes to results/runs/<run_id>.jsonl, one line per case-run.
Then three summaries are printed: code checks only, judge only, combined.
"""

import argparse
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from agent.agent import run_conversation
from evals.checks import run_checks
from evals.judges import judge

ROOT = Path(__file__).resolve().parent.parent
TESTCASES = ROOT / "data" / "testcases.jsonl"
RUNS_DIR = ROOT / "results" / "runs"


def load_cases():
    with open(TESTCASES, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def run_one(case, prompt_version):
    """Run the agent once on a case, then grade it. Returns a dict of outcomes."""
    has_judge = "judge_criteria" in case["expected"]

    # 1. Run the agent. An API error counts as a failed run, not a crash.
    try:
        result = run_conversation(case["messages"], prompt_version=prompt_version)
    except Exception as e:
        return {"result": {"reply": None, "basket": None, "tool_calls": [], "trace_file": None},
                "checks": [], "code_passed": False,
                "judge": None, "judge_passed": False if has_judge else None,
                "error": f"agent: {type(e).__name__}: {e}"}

    # 2. Code checks. With no checks, all([]) is True, but such cases are left
    #    out of the code summary (see summaries below).
    checks = run_checks(case, result)
    code_passed = all(c["passed"] for c in checks)

    # 3. LLM judge, only for cases that have judge_criteria.
    judge_result, judge_passed, error = None, None, None
    if has_judge:
        try:
            judge_result = judge(case, result)
            judge_passed = judge_result["verdict"] == "PASS"
        except Exception as e:
            judge_passed = False  # a judge error counts as a fail
            error = f"judge: {type(e).__name__}: {e}"

    return {"result": result, "checks": checks, "code_passed": code_passed,
            "judge": judge_result, "judge_passed": judge_passed, "error": error}


def main():
    parser = argparse.ArgumentParser(description="Run the Basket Bench evals.")
    parser.add_argument("--runs", type=int, default=3, help="runs per test case (default 3)")
    parser.add_argument("--prompt", default="v1", help="prompt version (default v1)")
    parser.add_argument("--cases", help="only run these case ids, comma-separated, e.g. 1,17,18")
    args = parser.parse_args()

    cases = load_cases()
    if args.cases:
        wanted = {int(x) for x in args.cases.split(",")}
        unknown = wanted - {c["id"] for c in cases}
        if unknown:
            raise SystemExit(f"Unknown case ids: {sorted(unknown)}")
        cases = [c for c in cases if c["id"] in wanted]
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    run_id = f'{datetime.now().strftime("%Y%m%d-%H%M%S")}_{args.prompt}'
    out_path = RUNS_DIR / f"{run_id}.jsonl"

    records = []
    for case in cases:
        for run_number in range(1, args.runs + 1):
            print(f'case {case["id"]:>2} run {run_number} ... ', end="", flush=True)
            outcome = run_one(case, args.prompt)
            result = outcome["result"]

            # Combined verdict: code checks AND judge (when the case has one).
            passed = (outcome["code_passed"] and outcome["judge_passed"] is not False
                      and outcome["error"] is None)

            record = {
                "run_id": run_id, "prompt_version": args.prompt,
                "case_id": case["id"], "run_number": run_number,
                "messages": case["messages"], "tags": case["tags"],
                "reply": result["reply"], "basket": result["basket"],
                "tool_calls": result["tool_calls"],
                "checks": outcome["checks"], "code_passed": outcome["code_passed"],
                "judge": outcome["judge"], "judge_passed": outcome["judge_passed"],
                "passed": passed, "error": outcome["error"],
                "trace_file": result["trace_file"],
            }
            records.append(record)
            # Write each result as soon as we have it, so a crash loses nothing.
            with open(out_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")

            judge_note = {True: "judge PASS", False: "judge FAIL", None: "no judge"}[outcome["judge_passed"]]
            print(f'{"PASS" if passed else "FAIL"}  (code {"ok" if outcome["code_passed"] else "FAIL"}, '
                  f'{judge_note}) {outcome["error"] or ""}')

    # Which cases each summary covers:
    #   code    - cases with at least one code-checkable field
    #   judge   - cases with judge_criteria
    #   combined - every case
    code_cases = [c for c in cases if CODE_FIELDS & c["expected"].keys()]
    judge_cases = [c for c in cases if "judge_criteria" in c["expected"]]

    print_summary("CODE CHECKS ONLY", code_cases, records, "code_passed")
    print_summary("JUDGE ONLY", judge_cases, records, "judge_passed")
    print_summary("COMBINED (code checks AND judge)", cases, records, "passed")
    print(f"\nResults saved to {out_path}")


CODE_FIELDS = {"acceptable_baskets", "basket_must_not_contain", "tools_must_call",
               "tools_must_not_call", "reply_must_contain", "reply_must_not_contain"}


def rate(results):
    """[True, False, True] -> '2/3 (67%)'"""
    if not results:
        return "n/a"
    return f"{sum(results)}/{len(results)} ({100 * sum(results) / len(results):.0f}%)"


def print_summary(title, cases, records, field):
    """Print pass rates per case, per tag and overall, using one True/False field."""
    # outcomes[case_id] = [True/False per run]
    outcomes = defaultdict(list)
    for r in records:
        outcomes[r["case_id"]].append(bool(r[field]))

    print(f"\n===== {title} =====")
    print("Per case:")
    for case in cases:
        print(f'  case {case["id"]:>2} [{", ".join(case["tags"])}]: {rate(outcomes[case["id"]])}')

    print("Per tag:")
    by_tag = defaultdict(list)
    for case in cases:
        for tag in case["tags"]:
            by_tag[tag] += outcomes[case["id"]]
    for tag in sorted(by_tag):
        print(f"  {tag:<14} {rate(by_tag[tag])}")

    overall = [p for case in cases for p in outcomes[case["id"]]]
    print(f"Overall: {rate(overall)}")


if __name__ == "__main__":
    main()
