"""
Compare two eval runs (e.g. prompt v1 vs v2) case by case.

Usage (from the project root):
    python -m evals.compare results/runs/<v1_run>.jsonl results/runs/<v2_run>.jsonl

Uses the COMBINED verdict ("passed": code checks AND judge) of each run.

Prints:
  1. pass rate per case and per tag for A and B, each with a 95% Wilson
     confidence interval, and the difference B - A
  2. every case whose pass count changed, with one example reply per version
  3. McNemar's test on paired results (same case + same run number)
  4. a short plain-English summary
"""

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTCASES = ROOT / "data" / "testcases.jsonl"
Z = 1.96  # z-score for a 95% confidence interval


# ----------------------------------------------------------------- statistics

def wilson_interval(passes, n):
    """95% Wilson score interval for a pass rate, as (low, high) in 0..1.

    Better than the simple p +/- 1.96*sqrt(p(1-p)/n) for small n and for
    rates near 0% or 100%: e.g. 3/3 gives roughly 44%-100%, not 100%-100%.
    """
    if n == 0:
        return (0.0, 1.0)
    p = passes / n
    denom = 1 + Z**2 / n
    centre = (p + Z**2 / (2 * n)) / denom
    half_width = Z * math.sqrt(p * (1 - p) / n + Z**2 / (4 * n**2)) / denom
    return (max(0.0, centre - half_width), min(1.0, centre + half_width))


def mcnemar_exact(b, c):
    """Two-sided exact McNemar p-value.

    b = pairs where A passed and B failed, c = pairs where A failed and B passed.
    Pairs where both agree tell us nothing about which is better, so only
    b and c matter. If A and B were equally good, each disagreement would be
    a coin flip, so we use the exact binomial test with p = 0.5. That is
    accurate for the small counts we have, unlike the chi-squared version.
    """
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n  # P(X <= k)
    return min(1.0, 2 * tail)


# ----------------------------------------------------------------- loading

def load_runs(path):
    """{(case_id, run_number): row} for every row that has a combined verdict."""
    with open(path, encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    return {(r["case_id"], r["run_number"]): r for r in rows if r.get("passed") is not None}


def fmt(passes, n):
    """'2/3  67% [21%-94%]'"""
    if n == 0:
        return "n/a"
    low, high = wilson_interval(passes, n)
    return f"{passes}/{n} {100 * passes / n:4.0f}% [{100 * low:3.0f}%-{100 * high:3.0f}%]"


def diff_text(pa, na, pb, nb):
    """Difference in pass rate, B minus A, in percentage points."""
    if not na or not nb:
        return ""
    return f"{100 * (pb / nb - pa / na):+5.0f} pp"


# ----------------------------------------------------------------- main

def main():
    parser = argparse.ArgumentParser(description="Compare two eval run files.")
    parser.add_argument("run_a", help="baseline run file, e.g. the v1 run")
    parser.add_argument("run_b", help="new run file, e.g. the v2 run")
    args = parser.parse_args()

    runs_a, runs_b = load_runs(args.run_a), load_runs(args.run_b)
    name_a = next(iter(runs_a.values()))["prompt_version"] if runs_a else "A"
    name_b = next(iter(runs_b.values()))["prompt_version"] if runs_b else "B"
    if name_a == name_b:  # e.g. comparing two v1 runs
        name_a, name_b = f"{name_a} (A)", f"{name_b} (B)"

    with open(TESTCASES, encoding="utf-8") as f:
        cases = {c["id"]: c for c in map(json.loads, filter(str.strip, f))}

    # Only compare cases present in both files.
    ids_a = {cid for cid, _ in runs_a}
    ids_b = {cid for cid, _ in runs_b}
    case_ids = sorted(ids_a & ids_b)
    if ids_a != ids_b:
        print(f"Note: comparing only the {len(case_ids)} cases present in both files "
              f"(only in A: {sorted(ids_a - ids_b)}, only in B: {sorted(ids_b - ids_a)}).")

    # results[version][case_id] = [True/False per run]
    def outcomes(runs):
        by_case = defaultdict(list)
        for (cid, _), row in sorted(runs.items()):
            by_case[cid].append(row["passed"])
        return by_case
    out_a, out_b = outcomes(runs_a), outcomes(runs_b)

    # ---- 1. per case ------------------------------------------------------
    print(f"\n===== Combined pass rate per case: {name_a} vs {name_b} (95% Wilson CI) =====")
    print(f'{"case":<6}{name_a:<26}{name_b:<26}diff')
    for cid in case_ids:
        a, b = out_a[cid], out_b[cid]
        print(f"{cid:<6}{fmt(sum(a), len(a)):<26}{fmt(sum(b), len(b)):<26}"
              f"{diff_text(sum(a), len(a), sum(b), len(b))}")

    # ---- per tag ----------------------------------------------------------
    print("\n===== Per tag =====")
    tag_a, tag_b = defaultdict(list), defaultdict(list)
    for cid in case_ids:
        for tag in cases[cid]["tags"]:
            tag_a[tag] += out_a[cid]
            tag_b[tag] += out_b[cid]
    print(f'{"tag":<18}{name_a:<26}{name_b:<26}diff')
    for tag in sorted(tag_a):
        a, b = tag_a[tag], tag_b[tag]
        print(f"{tag:<18}{fmt(sum(a), len(a)):<26}{fmt(sum(b), len(b)):<26}"
              f"{diff_text(sum(a), len(a), sum(b), len(b))}")

    all_a = [p for cid in case_ids for p in out_a[cid]]
    all_b = [p for cid in case_ids for p in out_b[cid]]
    print(f'{"OVERALL":<18}{fmt(sum(all_a), len(all_a)):<26}{fmt(sum(all_b), len(all_b)):<26}'
          f"{diff_text(sum(all_a), len(all_a), sum(all_b), len(all_b))}")

    # ---- 2. cases whose pass count changed ---------------------------------
    print("\n===== Cases whose pass count changed =====")
    better, worse = [], []
    for cid in case_ids:
        pa, pb = sum(out_a[cid]), sum(out_b[cid])
        # Compare pass RATES, so files with different runs per case
        # (e.g. 3 vs 10) don't count 3/3 -> 10/10 as a change. With the same
        # number of runs this is the same as comparing pass counts.
        rate_case_a, rate_case_b = pa / len(out_a[cid]), pb / len(out_b[cid])
        if rate_case_a == rate_case_b:
            continue
        improved = rate_case_b > rate_case_a
        (better if improved else worse).append(cid)
        print(f'\nCase {cid} {cases[cid]["messages"]}: {name_a} {pa}/{len(out_a[cid])} '
              f'-> {name_b} {pb}/{len(out_b[cid])}')
        # Show the example that illustrates the change: a passing reply from
        # the better version and a failing reply from the worse one.
        a_wanted, b_wanted = (False, True) if improved else (True, False)
        for name, runs, wanted in ((name_a, runs_a, a_wanted), (name_b, runs_b, b_wanted)):
            row = next((r for (c, _), r in sorted(runs.items()) if c == cid and r["passed"] == wanted), None)
            if row:
                verdict = "PASS" if row["passed"] else "FAIL"
                print(f'  {name} run {row["run_number"]} ({verdict}): {row["reply"]}')
                if row.get("judge"):
                    print(f'      judge: {row["judge"]["reasoning"]}')
    if not better and not worse:
        print("  (none)")

    # ---- 3. McNemar's test ------------------------------------------------
    # Pair runs by (case_id, run_number). Note: run numbers are arbitrary
    # (run 1 of A has no special link to run 1 of B), but pairing within the
    # same case still controls for case difficulty, which is what matters.
    pairs = [(runs_a[k]["passed"], runs_b[k]["passed"]) for k in runs_a
             if k in runs_b and k[0] in case_ids]
    b_count = sum(1 for a, b in pairs if a and not b)   # A pass, B fail
    c_count = sum(1 for a, b in pairs if not a and b)   # A fail, B pass
    p_value = mcnemar_exact(b_count, c_count)
    print("\n===== McNemar's test (paired by case and run number) =====")
    print(f"  {len(pairs)} pairs: {name_a} pass / {name_b} fail = {b_count}, "
          f"{name_a} fail / {name_b} pass = {c_count}")
    print(f"  exact two-sided p-value = {p_value:.3f}")

    # ---- 4. plain-English summary ------------------------------------------
    def describe(ids):
        return ", ".join(f'{cid} ({"/".join(cases[cid]["tags"])})' for cid in ids)

    print("\n===== Summary =====")
    rate_a = 100 * sum(all_a) / len(all_a)
    rate_b = 100 * sum(all_b) / len(all_b)
    print(f"  Overall pass rate went from {rate_a:.0f}% ({name_a}) to {rate_b:.0f}% ({name_b}).")
    print(f"  Better in {name_b}: {describe(better) if better else 'no cases'}.")
    print(f"  Worse in {name_b}:  {describe(worse) if worse else 'no cases'}.")
    if p_value < 0.05:
        print(f"  The difference is statistically significant (p = {p_value:.3f}).")
    else:
        print(f"  The overall difference is not statistically significant (p = {p_value:.3f}); "
              "it may be run-to-run noise. More runs per case would give a clearer answer.")


if __name__ == "__main__":
    main()
