"""
factsheet.py: the answer key. Computes every checkable fact about a chart from its data.

Written separately from the describer (eval/describer/rules.py) and in a different style
(plain Python, no pandas) so the rules are not graded against their own code. It is the
only thing the scorer trusts.

A fact sheet lists:
  values       every (x, series, value)
  series       per series: first, last, change, percent change, max, min, mean, direction,
               largest step between neighbouring points (ordered charts only)
  categories   per x: highest and lowest series, total (stacked)
  overall      highest and lowest value in the chart
  ranks        per series, the x values from highest to lowest (unordered charts)
  numbers      every number a correct description could state, with what it means:
               values, changes, differences between any two values in the same series
               or at the same x, totals, means, percent changes
  entities     names a sentence can refer to (countries, series, years)

"Ordered" means the chart has a time axis: line and area charts are ordered along x;
grouped bar charts in this set use years as series, so they are ordered along series.

Usage: python eval/factsheet/factsheet.py [--charts eval/charts] [--out eval/factsheets]
"""
from __future__ import annotations

import argparse
import csv
import json
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def read(chart_dir: Path) -> tuple[dict, list[tuple[str, str, float]]]:
    spec = json.loads((chart_dir / "spec.json").read_text(encoding="utf-8"))
    with (chart_dir / "data.csv").open(encoding="utf-8") as fh:
        rows = [(r["x"], r["series"], float(r["value"])) for r in csv.DictReader(fh)]
    return spec, rows


def ordered_list(items):
    out = []
    for i in items:
        if i not in out:
            out.append(i)
    return out


def direction(a: float, b: float) -> str:
    if b > a:
        return "up"
    if b < a:
        return "down"
    return "flat"


def build(spec: dict, rows: list[tuple[str, str, float]]) -> dict:
    xs = ordered_list(r[0] for r in rows)
    ss = ordered_list(r[1] for r in rows)
    val = {(x, s): v for x, s, v in rows}
    kind = spec["type"]
    time_along = "x" if kind in ("line", "area") else ("series" if kind == "grouped_bar" else None)
    numbers: list[dict] = []

    def num(v, what):
        numbers.append({"value": round(v, 6), "what": what})

    for x, s, v in rows:
        num(v, f"value {s} at {x}")

    # a "track" is one line through time: a series along x, or (grouped) one x across series
    tracks = {}
    if time_along == "x":
        tracks = {s: [(x, val[(x, s)]) for x in xs] for s in ss}
    elif time_along == "series":
        tracks = {x: [(s, val[(x, s)]) for s in ss] for x in xs}

    series_facts = {}
    for name, pts in tracks.items():
        vals = [v for _, v in pts]
        first, last = pts[0], pts[-1]
        steps = [(pts[i][0], pts[i + 1][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1)]
        big = max(steps, key=lambda t: abs(t[2])) if steps else None
        hi = max(pts, key=lambda p: p[1])
        lo = min(pts, key=lambda p: p[1])
        f = {"first": {"at": first[0], "value": first[1]}, "last": {"at": last[0], "value": last[1]},
             "change": last[1] - first[1], "direction": direction(first[1], last[1]),
             "pct_change": (last[1] - first[1]) / abs(first[1]) * 100 if first[1] else None,
             "max": {"at": hi[0], "value": hi[1]}, "min": {"at": lo[0], "value": lo[1]},
             "mean": sum(vals) / len(vals),
             "largest_step": {"from": big[0], "to": big[1], "change": big[2]} if big else None,
             "steps": [{"from": a, "to": b, "change": d, "direction": direction(0, d)} for a, b, d in steps]}
        series_facts[name] = f
        num(abs(f["change"]), f"change {name} {first[0]} to {last[0]}")
        num(f["mean"], f"mean {name}")
        if f["pct_change"] is not None:
            num(abs(f["pct_change"]), f"percent change {name}")
        for (a, va), (b, vb) in combinations(pts, 2):
            num(abs(vb - va), f"change {name} {a} to {b}")
            if va:
                num(abs((vb - va) / va * 100), f"percent change {name} {a} to {b}")

    # unordered series (bars): ranks and differences within the series
    ranks = {}
    for s in ss:
        col = [(x, val[(x, s)]) for x in xs]
        if time_along != "x":
            ranks[s] = [x for x, _ in sorted(col, key=lambda p: -p[1])]
        if s not in series_facts:
            hi = max(col, key=lambda p: p[1]); lo = min(col, key=lambda p: p[1])
            series_facts[s] = {"max": {"at": hi[0], "value": hi[1]}, "min": {"at": lo[0], "value": lo[1]},
                               "mean": sum(v for _, v in col) / len(col)}
            num(series_facts[s]["mean"], f"mean {s}")
        for (a, va), (b, vb) in combinations(col, 2):
            num(abs(va - vb), f"difference {s}: {a} vs {b}")
            if vb:
                num(va / vb, f"ratio {s}: {a} / {b}")
            if va:
                num(vb / va, f"ratio {s}: {b} / {a}")

    cats = {}
    for x in xs:
        col = [(s, val[(x, s)]) for s in ss]
        hi = max(col, key=lambda p: p[1]); lo = min(col, key=lambda p: p[1])
        c = {"max": {"series": hi[0], "value": hi[1]}, "min": {"series": lo[0], "value": lo[1]}}
        if kind == "stacked_bar":
            c["total"] = sum(v for _, v in col)
            num(c["total"], f"total at {x}")
        cats[x] = c
        for (a, va), (b, vb) in combinations(col, 2):
            num(abs(va - vb), f"difference at {x}: {a} vs {b}")
    if kind == "stacked_bar":
        tot = sorted(((x, cats[x]["total"]) for x in xs), key=lambda p: -p[1])
        ranks["_total"] = [x for x, _ in tot]
        for (a, va), (b, vb) in combinations(tot, 2):
            num(abs(va - vb), f"difference in total: {a} vs {b}")

    allv = sorted(rows, key=lambda r: r[2])
    entities = {"x": xs, "series": ss}
    return {"id": spec["id"], "type": kind, "complexity": spec["complexity"], "unit": spec["unit"],
            "decimals": spec["decimals"], "x_is_year": spec["x_is_year"], "time_along": time_along,
            "title": spec["title"], "x_label": spec["x_label"], "y_label": spec["y_label"],
            "values": [{"x": x, "series": s, "value": v} for x, s, v in rows],
            "series": series_facts, "categories": cats, "ranks": ranks,
            "overall": {"max": {"x": allv[-1][0], "series": allv[-1][1], "value": allv[-1][2]},
                        "min": {"x": allv[0][0], "series": allv[0][1], "value": allv[0][2]}},
            "numbers": numbers, "entities": entities}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--charts", default=str(ROOT / "eval" / "charts"))
    ap.add_argument("--out", default=str(ROOT / "eval" / "factsheets"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for d in sorted(Path(a.charts).glob("c[0-9][0-9][0-9]")):
        spec, rows = read(d)
        (out / f"{spec['id']}.json").write_text(json.dumps(build(spec, rows), indent=1, ensure_ascii=False),
                                                encoding="utf-8")
        n += 1
    print(f"{n} fact sheets written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
