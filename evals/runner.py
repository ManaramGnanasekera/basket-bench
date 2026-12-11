"""
Eval runner: run every test case N times and report pass rates.

Usage (from the project root):
    python -m evals.runner                  # 3 runs per case, prompt v1
    python -m evals.runner --runs 5 --prompt v2

Each run's full result goes to results/runs/<run_id>.jsonl (one line per
case-run). A run PASSES only if all of its code checks pass. Cases that only
have judge_criteria have no code checks yet; they are marked "judge only" in
the summary and left out of the tag and overall pass rates.
"""

import argparse
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from agent.agent import run_conversation
from evals.checks import run_checks

ROOT = Path(__file__).resolve().parent.parent
TESTCASES = ROOT / "data" / "testcases.jsonl"
RUNS_DIR = ROOT / "results" / "runs"


def load_cases():
    with open(TESTCASES, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main():
    parser = argparse.ArgumentParser(description="Run the Basket Bench evals.")
    parser.add_argument("--runs", type=int, default=3, help="runs per test case (default 3)")
    parser.add_argument("--prompt", default="v1", help="prompt version (default v1)")
    args = parser.parse_args()

    cases = load_cases()
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    run_id = f'{datetime.now().strftime("%Y%m%d-%H%M%S")}_{args.prompt}'
    out_path = RUNS_DIR / f"{run_id}.jsonl"

    # passes[case_id] = list of True/False, one per run
    passes = defaultdict(list)

    for case in cases:
        for run_number in range(1, args.runs + 1):
            print(f'case {case["id"]:>2} run {run_number} ... ', end="", flush=True)
            try:
                result = run_conversation(case["messages"], prompt_version=args.prompt)
                checks = run_checks(case, result)
                error = None
            except Exception as e:  # e.g. an API error: record it, count the run as failed
                result = {"reply": None, "basket": None, "tool_calls": [], "trace_file": None}
                checks = []
                error = f"{type(e).__name__}: {e}"

            passed = error is None and all(c["passed"] for c in checks)
            passes[case["id"]].append(passed)
            print("PASS" if passed else "FAIL", error or "")

            # Write each result as soon as we have it, so a crash loses nothing.
            record = {
                "run_id": run_id, "prompt_version": args.prompt,
                "case_id": case["id"], "run_number": run_number,
                "messages": case["messages"], "tags": case["tags"],
                "reply": result["reply"], "basket": result["basket"],
                "tool_calls": result["tool_calls"], "checks": checks,
                "passed": passed, "error": error, "trace_file": result["trace_file"],
            }
            with open(out_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")

    print_summary(cases, passes, out_path)


def rate(results):
    """[True, False, True] -> '2/3 (67%)'"""
    return f"{sum(results)}/{len(results)} ({100 * sum(results) / len(results):.0f}%)"


def print_summary(cases, passes, out_path):
    # A case with no code-checkable fields would "pass" vacuously, so we
    # report it separately instead of letting it inflate the numbers.
    code_fields = {"acceptable_baskets", "basket_must_not_contain", "tools_must_call",
                   "tools_must_not_call", "reply_must_contain", "reply_must_not_contain"}
    judge_only = {c["id"] for c in cases if not code_fields & c["expected"].keys()}

    print("\n=== Pass rate per case ===")
    for case in cases:
        note = "  (judge only: no code checks)" if case["id"] in judge_only else ""
        print(f'  case {case["id"]:>2} [{", ".join(case["tags"])}]: {rate(passes[case["id"]])}{note}')

    print("\n=== Pass rate per tag (excluding judge-only cases) ===")
    by_tag = defaultdict(list)
    for case in cases:
        if case["id"] not in judge_only:
            for tag in case["tags"]:
                by_tag[tag] += passes[case["id"]]
    for tag in sorted(by_tag):
        print(f"  {tag:<14} {rate(by_tag[tag])}")

    overall = [p for c in cases if c["id"] not in judge_only for p in passes[c["id"]]]
    print(f"\n=== Overall (excluding judge-only cases): {rate(overall)} ===")
    print(f"Results saved to {out_path}")


if __name__ == "__main__":
    main()
