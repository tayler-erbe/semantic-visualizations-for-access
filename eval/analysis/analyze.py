"""
analyze.py: score every description and test H1-H5 exactly as pre-registered (protocol
section 2), with the run-01 changes in docs/protocol-addendum-run-01.md.

Inputs : eval/outputs/R/descriptions.jsonl (rules) and one or more AI description files
Outputs: results/<run>/
  per_description.csv   one row per description: claims correct/wrong/unscored, coverage, levels
  by_condition.csv      statement accuracy etc. per condition and model, with confidence intervals
  leaderboard.csv       models ranked by statement accuracy (data-based conditions and image-based)
  hypotheses.json       H1-H5: the numbers, the bar, pass or fail
  summary.json          everything RESULTS.md quotes
No description text is written here (raw outputs stay in the private repo).

Statistics: Wilson intervals for pooled proportions; bootstrap over charts (10,000 draws,
fixed seed) for statement accuracy and for paired differences; one-sided p = share of
bootstrap draws on the wrong side of zero.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from eval.scorer.claims import NUM, score  # noqa: E402
from eval.scorer.levels import level  # noqa: E402

B = 10_000
SEED = 7


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - r) / d, (c + r) / d)


def fk_grade(text: str) -> float:
    words = re.findall(r"[A-Za-z]+", text)
    sents = max(1, len(re.findall(r"[.!?](\s|$)", text)))
    syl = sum(max(1, len(re.findall(r"[aeiouy]+", w.lower())) - (w.lower().endswith("e") and len(w) > 2)) for w in words)
    n = max(1, len(words))
    return 0.39 * n / sents + 11.8 * syl / n - 15.59


def load(paths: list[Path]) -> list[dict]:
    rows = []
    for p in paths:
        for l in p.read_text(encoding="utf-8").splitlines():
            if l.strip():
                rows.append(json.loads(l))
    return rows


def numbers_in(text: str) -> set[str]:
    return {m.group(1).replace(",", "").replace("$", "").rstrip("0").rstrip(".") for m in NUM.finditer(text)}


def boot_mean(vals: list[float], rng) -> tuple[float, float]:
    if not vals:
        return (float("nan"), float("nan"))
    ms = sorted(sum(rng.choice(vals) for _ in vals) / len(vals) for _ in range(B))
    return ms[int(0.025 * B)], ms[int(0.975 * B)]


def paired(diff: list[float], rng) -> tuple[float, float, float, float]:
    """Mean difference, 95% CI and one-sided p for 'difference > 0'."""
    if not diff:
        return (float("nan"),) * 4
    ms = sorted(sum(rng.choice(diff) for _ in diff) / len(diff) for _ in range(B))
    p = sum(m <= 0 for m in ms) / B
    return sum(diff) / len(diff), ms[int(0.025 * B)], ms[int(0.975 * B)], p


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ai", nargs="+", required=True, help="AI descriptions.jsonl files")
    ap.add_argument("--split", default="test")
    ap.add_argument("--out", default=str(ROOT / "results" / "run-01"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    split = json.loads((ROOT / "eval" / "charts" / "split.json").read_text(encoding="utf-8"))
    charts = set(split[a.split])
    fs = {c: json.loads((ROOT / "eval" / "factsheets" / f"{c}.json").read_text(encoding="utf-8")) for c in charts}
    rules = [r for r in load([ROOT / "eval" / "outputs" / "R" / "descriptions.jsonl"]) if r["chart"] in charts]
    rule_text = {r["chart"]: r["text"] for r in rules}
    ai = [r for r in load([Path(p) for p in a.ai]) if r["chart"] in charts]
    # rules are deterministic; describe each chart five times to show it (H3)
    from eval.describer.rules import describe
    import pandas as pd
    rule_runs = []
    for c in sorted(charts):
        spec = json.loads((ROOT / "eval" / "charts" / c / "spec.json").read_text(encoding="utf-8"))
        df = pd.read_csv(ROOT / "eval" / "charts" / c / "data.csv", dtype={"x": str, "series": str})
        for r in range(1, 6):
            rule_runs.append({"chart": c, "condition": "R", "model": "rules", "run": r, "status": "ok",
                              "text": describe(spec, df), "seconds": 0.0})

    per, claims_by = [], defaultdict(list)
    for d in rule_runs + ai:
        row = {k: d.get(k) for k in ("chart", "condition", "model", "run", "status", "seconds")}
        f = fs[d["chart"]]
        row.update(type=f["type"], complexity=f["complexity"])
        u = d.get("usage") or {}
        row.update(prompt_tokens=u.get("prompt_tokens"), completion_tokens=u.get("completion_tokens"))
        if d.get("status") != "ok":
            row.update(correct=0, wrong=0, unscored=0, fully_correct=None)
            per.append(row)
            continue
        sc = score(f, d["text"])
        c, w, un = sc.count("correct"), sc.count("wrong"), sc.count("unscored")
        nums_c, nums_w = sc.count("correct", ("number",)), sc.count("wrong", ("number",))
        req = sc.required
        sents = [s for s in re.split(r"(?<=[.!?])\s+", d["text"]) if s.strip()]
        lv = [level(s) for s in sents]
        row.update(correct=c, wrong=w, unscored=un, number_correct=nums_c, number_wrong=nums_w,
                   accuracy=c / (c + w) if c + w else None, fully_correct=int(w == 0),
                   unsupported=sc.unsupported, sentences=sc.sentences,
                   required_stated=sum(req.values()), required_total=len(req),
                   l1=lv.count(1), l2=lv.count(2), l3=lv.count(3), l4=lv.count(4),
                   fk_grade=round(fk_grade(d["text"]), 1), words=len(d["text"].split()))
        if d["condition"] == "A4":
            # the number checker: any number in the rephrase that is not in the rule text is flagged
            extra = numbers_in(d["text"]) - numbers_in(rule_text[d["chart"]])
            wrong_nums = [cl for cl in sc.claims if cl.type == "number" and cl.verdict == "wrong"]
            flagged = bool(extra)
            unflagged = [cl for cl in wrong_nums
                         if cl.text.strip().replace(",", "").replace("$", "").split()[0].rstrip("%").rstrip("0").rstrip(".")
                         not in extra]
            row.update(checker_flagged=int(flagged), unflagged_numeric_errors=len(unflagged))
        per.append(row)
        claims_by[(d["chart"], d["condition"], d["model"])].append(
            {(cl.key, cl.verdict == "correct"): cl.value for cl in sc.claims if cl.key and cl.verdict != "unscored"})

    with (out / "per_description.csv").open("w", newline="", encoding="utf-8") as fh:
        cols = sorted({k for r in per for k in r})
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(per)

    rng = random.Random(SEED)
    groups = defaultdict(list)
    for r in per:
        groups[(r["condition"], r["model"])].append(r)

    def chart_acc(rows):
        by = defaultdict(lambda: [0, 0])
        for r in rows:
            if r["status"] == "ok":
                by[r["chart"]][0] += r["correct"]
                by[r["chart"]][1] += r["correct"] + r["wrong"]
        return {c: k / n for c, (k, n) in by.items() if n}

    def conflicts(key):
        """A chart's runs conflict if two runs state different values for the same claim key."""
        n_conf, n = 0, 0
        by_chart = defaultdict(list)
        for (c, cond, m), runs in claims_by.items():
            if (cond, m) == key:
                by_chart[c] = runs
        for c, runs in by_chart.items():
            if len(runs) < 2:
                continue
            n += 1
            seen = defaultdict(set)
            for run in runs:
                for (k, _ok), v in run.items():
                    seen[k].add(json.dumps(v, default=str))
            n_conf += any(len(v) > 1 for v in seen.values())
        return n_conf, n

    table, acc_by = [], {}
    for (cond, m), rows in sorted(groups.items()):
        ok = [r for r in rows if r["status"] == "ok"]
        k = sum(r["correct"] for r in ok)
        n = sum(r["correct"] + r["wrong"] for r in ok)
        ca = chart_acc(rows)
        acc_by[(cond, m)] = ca
        lo, hi = wilson(k, n)
        blo, bhi = boot_mean(list(ca.values()), rng)
        conf_k, conf_n = conflicts((cond, m))
        secs = [r["seconds"] for r in ok if r.get("seconds") is not None]
        toks = [(r.get("prompt_tokens") or 0) + (r.get("completion_tokens") or 0) for r in ok]
        req = sum(r["required_stated"] for r in ok), sum(r["required_total"] for r in ok)
        lv = [sum(r[f"l{i}"] for r in ok) for i in (1, 2, 3, 4)]
        table.append({
            "condition": cond, "model": m, "descriptions": len(rows), "failed_or_empty": len(rows) - len(ok),
            "claims_checked": n, "correct": k, "wrong": n - k,
            "unscored": sum(r["unscored"] for r in ok),
            "statement_accuracy": round(k / n, 4) if n else None,
            "wilson_low": round(lo, 4), "wilson_high": round(hi, 4),
            "chart_mean_accuracy": round(sum(ca.values()) / len(ca), 4) if ca else None,
            "boot_low": round(blo, 4), "boot_high": round(bhi, 4),
            "fully_correct_share": round(sum(r["fully_correct"] for r in ok) / len(ok), 4) if ok else None,
            "number_accuracy": round(sum(r["number_correct"] for r in ok) /
                                     max(1, sum(r["number_correct"] + r["number_wrong"] for r in ok)), 4),
            "unsupported_per_description": round(sum(r["unsupported"] for r in ok) / max(1, len(ok)), 3),
            "required_fact_coverage": round(req[0] / req[1], 4) if req[1] else None,
            "level_mix": "/".join(f"{x / max(1, sum(lv)):.2f}" for x in lv),
            "charts_with_conflicting_runs": conf_k, "charts_with_repeats": conf_n,
            "mean_seconds": round(sum(secs) / len(secs), 2) if secs else None,
            "mean_tokens": round(sum(toks) / len(toks)) if toks else None,
            "mean_words": round(sum(r["words"] for r in ok) / max(1, len(ok)), 1),
            "fk_grade": round(sum(r["fk_grade"] for r in ok) / max(1, len(ok)), 1),
            "a4_checker_flagged": sum(r.get("checker_flagged", 0) for r in ok) if cond == "A4" else None,
            "a4_unflagged_numeric_errors": sum(r.get("unflagged_numeric_errors", 0) for r in ok) if cond == "A4" else None,
        })
    with (out / "by_condition.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(table[0]))
        w.writeheader()
        w.writerows(table)

    T = {(t["condition"], t["model"]): t for t in table}
    R = T[("R", "rules")]
    hyp = {}
    # H1
    hyp["H1"] = {"claim": "Rules are factually correct", "bar": ">= 99% of claims correct, lower 95% bound >= 98%",
                 "statement_accuracy": R["statement_accuracy"], "wilson_low": R["wilson_low"],
                 "claims": R["claims_checked"],
                 "pass": R["statement_accuracy"] >= 0.99 and R["wilson_low"] >= 0.98}
    # H2
    h2 = []
    for (cond, m), ca in acc_by.items():
        if cond == "R":
            continue
        common = sorted(set(ca) & set(acc_by[("R", "rules")]))
        diff = [acc_by[("R", "rules")][c] - ca[c] for c in common]
        md, lo, hi, p = paired(diff, rng)
        h2.append({"condition": cond, "model": m, "charts": len(common), "rules_minus_ai": round(md, 4),
                   "ci_low": round(lo, 4), "ci_high": round(hi, 4), "p_one_sided": round(p, 4), "pass": p < 0.05})
    hyp["H2"] = {"claim": "Every AI condition is less accurate than the rules", "bar": "paired per chart, p < 0.05",
                 "comparisons": h2, "passed": sum(x["pass"] for x in h2), "total": len(h2),
                 "pass": bool(h2) and all(x["pass"] for x in h2)}
    # H3
    rk, rn = R["charts_with_conflicting_runs"], R["charts_with_repeats"]
    h3 = [{"condition": t["condition"], "model": t["model"], "charts_with_conflicts": t["charts_with_conflicting_runs"],
           "charts": t["charts_with_repeats"]} for t in table if t["condition"] != "R"]
    hyp["H3"] = {"claim": "AI descriptions vary between runs; rules do not",
                 "bar": "AI: share of charts with conflicting facts across 5 runs > 0; rules: exactly 0",
                 "rules_conflicts": rk, "rules_charts": rn, "ai": h3,
                 "pass": rk == 0 and bool(h3) and all(x["charts_with_conflicts"] > 0 for x in h3)}
    # H4
    h4 = []
    models = {m for (c, m) in acc_by if c == "A1"}
    for m in sorted(models):
        if ("A2", m) not in acc_by:
            continue
        a1, a2 = acc_by[("A1", m)], acc_by[("A2", m)]
        common = sorted(set(a1) & set(a2))
        md, lo, hi, p = paired([a2[c] - a1[c] for c in common], rng)
        h4.append({"model": m, "charts": len(common), "data_minus_image": round(md, 4), "ci_low": round(lo, 4),
                   "ci_high": round(hi, 4), "p_one_sided": round(p, 4), "pass": p < 0.05})
    hyp["H4"] = {"claim": "Data beats image for AI", "bar": "A2 > A1 statement accuracy, paired p < 0.05",
                 "by_model": h4, "passed": sum(x["pass"] for x in h4), "total": len(h4),
                 "pass": bool(h4) and all(x["pass"] for x in h4)}
    # H5
    h5 = []
    for (cond, m), t in T.items():
        if cond != "A4":
            continue
        within = t["statement_accuracy"] is not None and t["statement_accuracy"] >= R["statement_accuracy"] - 0.01
        h5.append({"model": m, "statement_accuracy": t["statement_accuracy"], "rules": R["statement_accuracy"],
                   "within_1_point": within, "checker_flagged": t["a4_checker_flagged"],
                   "unflagged_numeric_errors": t["a4_unflagged_numeric_errors"],
                   "pass": within and t["a4_unflagged_numeric_errors"] == 0})
    hyp["H5"] = {"claim": "Rules plus an AI rephrase, with a number checker, match the rules",
                 "bar": "within 1 point of the rules, no unflagged numeric errors",
                 "by_model": h5, "passed": sum(x["pass"] for x in h5), "total": len(h5),
                 "pass": bool(h5) and all(x["pass"] for x in h5)}
    (out / "hypotheses.json").write_text(json.dumps(hyp, indent=2), encoding="utf-8")

    board = sorted([t for t in table if t["condition"] != "R"],
                   key=lambda t: -(t["statement_accuracy"] or 0))
    with (out / "leaderboard.csv").open("w", newline="", encoding="utf-8") as fh:
        cols = ["condition", "model", "statement_accuracy", "wilson_low", "wilson_high", "fully_correct_share",
                "required_fact_coverage", "charts_with_conflicting_runs", "mean_seconds", "mean_tokens"]
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for t in board:
            w.writerow({c: t[c] for c in cols})
    (out / "summary.json").write_text(json.dumps({"split": a.split, "charts": len(charts),
                                                  "descriptions": len(per), "conditions": table,
                                                  "hypotheses": {k: v["pass"] for k, v in hyp.items()}}, indent=2),
                                      encoding="utf-8")
    for k, v in hyp.items():
        print(k, "PASS" if v["pass"] else "FAIL")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
