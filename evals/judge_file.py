"""
Run the LLM judge over an existing run file, e.g. the seeded bad examples.

Usage (from the project root):
    python -m evals.judge_file results/runs/bad_examples.jsonl

The agent is NOT re-run: the judge grades the replies already in the file.
For rows marked "seeded_bad": true, a correct judge says FAIL, so we report
how many of them it caught, and list the ones it wrongly PASSED.

Verdicts are saved to <run file name>.judged.jsonl next to the input file.
"""

import argparse
import json
from pathlib import Path

from evals.judges import judge

ROOT = Path(__file__).resolve().parent.parent
TESTCASES = ROOT / "data" / "testcases.jsonl"


def main():
    parser = argparse.ArgumentParser(description="Run the judge on an existing run file.")
    parser.add_argument("run_file")
    args = parser.parse_args()

    with open(TESTCASES, encoding="utf-8") as f:
        cases = {c["id"]: c for c in map(json.loads, filter(str.strip, f))}
    run_file = Path(args.run_file)
    with open(run_file, encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]

    out_path = run_file.with_suffix(".judged.jsonl")
    out_path.unlink(missing_ok=True)  # start fresh each time

    caught, missed = 0, []
    seeded_total = 0
    for row in rows:
        case = cases[row["case_id"]]
        if "judge_criteria" not in case["expected"]:
            continue  # nothing for the judge to grade

        # A run row has the same reply/basket/tool_calls keys as an agent result.
        verdict = judge(case, row)
        row["judge"] = verdict
        row["judge_passed"] = verdict["verdict"] == "PASS"
        with open(out_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

        label = f'case {row["case_id"]:>2} run {row["run_number"]}: {verdict["verdict"]}'
        if row.get("seeded_bad"):
            seeded_total += 1
            if verdict["verdict"] == "FAIL":
                caught += 1
            else:
                missed.append(row)
            label += f'   (seeded bad: {row.get("seeded_reason", "")})'
        print(label)

    if seeded_total:
        print(f"\nJudge correctly FAILED {caught}/{seeded_total} seeded bad examples "
              f"({100 * caught / seeded_total:.0f}%).")
        for row in missed:
            print(f'\nMISSED case {row["case_id"]} ({row["seeded_reason"]}):')
            print(f'  reply:  {row["reply"]}')
            print(f'  judge:  {row["judge"]["reasoning"]}')
    print(f"\nVerdicts saved to {out_path}")


if __name__ == "__main__":
    main()
