"""
Export runs from one or more run files to a CSV for BLIND human labelling.

Usage (from the project root):
    python -m evals.export_labels results/runs/<run_id>.jsonl
    python -m evals.export_labels results/runs/<run_id>.jsonl results/runs/bad_examples.jsonl
    python -m evals.export_labels ... --overwrite

Blind means the CSV reveals nothing that could sway the labeller:
  - no judge verdict or reasoning, no code-check results
  - no "seeded_bad" flag, and no run_id (the bad examples' run_id would give them away)
  - rows from all files are shuffled together (fixed seed, so it's repeatable)

Each row's run_key is an opaque hash of (run_id, case_id, run_number).
To join labels back to the run files later, recompute make_run_key(row) for
each row in the run files and match it to the CSV.

Refuses to overwrite an existing labels.csv (which may hold your labels)
unless --overwrite is given.
"""

import argparse
import csv
import hashlib
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTCASES = ROOT / "data" / "testcases.jsonl"
LABELS_CSV = ROOT / "results" / "labels.csv"
SHUFFLE_SEED = 42

COLUMNS = ["run_key", "case_id", "customer_messages", "final_reply",
           "final_basket", "judge_criteria", "human_label"]


def make_run_key(row):
    """Opaque, stable id for one run of one case: same row -> same key."""
    raw = f'{row["run_id"]}:{row["case_id"]}:{row["run_number"]}'
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def basket_text(basket):
    """Readable basket for a human, e.g. 'Full Cream Milk 2L (P001) x1'."""
    if not basket or not basket["basket"]:
        return "(empty)"
    return "; ".join(f'{i["name"]} {i["size"]} ({i["product_id"]}) x{i["quantity"]}'
                     for i in basket["basket"])


def main():
    parser = argparse.ArgumentParser(description="Export runs to a CSV for blind labelling.")
    parser.add_argument("run_files", nargs="+", help="one or more results/runs/*.jsonl files")
    parser.add_argument("--overwrite", action="store_true", help="replace an existing labels.csv")
    args = parser.parse_args()

    if LABELS_CSV.exists() and not args.overwrite:
        raise SystemExit(f"{LABELS_CSV} already exists. Use --overwrite to replace it.")

    # judge_criteria comes from the test cases (it is not stored in the run file).
    with open(TESTCASES, encoding="utf-8") as f:
        criteria = {c["id"]: c["expected"].get("judge_criteria", "")
                    for c in map(json.loads, filter(str.strip, f))}

    # Read every row from every file into one list.
    rows = []
    for path in args.run_files:
        with open(path, encoding="utf-8") as f:
            rows += [json.loads(line) for line in f if line.strip()]

    # Shuffle so seeded examples are not grouped together or at the end.
    random.Random(SHUFFLE_SEED).shuffle(rows)

    LABELS_CSV.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig adds a BOM so Excel opens the file with the right encoding.
    with open(LABELS_CSV, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for r in rows:
            # Only these fields are written. Anything else in the row
            # (judge, checks, seeded_bad, run_id, ...) never reaches the CSV.
            writer.writerow({
                "run_key": make_run_key(r),
                "case_id": r["case_id"],
                "customer_messages": "\n".join(r["messages"]),
                "final_reply": r["reply"] or "",
                "final_basket": basket_text(r["basket"]),
                "judge_criteria": criteria.get(r["case_id"], ""),
                "human_label": "",  # left empty for you to fill in
            })

    print(f"Exported {len(rows)} runs from {len(args.run_files)} file(s) to {LABELS_CSV}")


if __name__ == "__main__":
    main()
