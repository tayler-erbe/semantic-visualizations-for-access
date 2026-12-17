"""
rules.py: describe a chart from its data with fixed rules. No model.

Data in (data.csv + spec.json), description out. Every sentence is computed:
  1. what the chart is (type, title, axes, what is compared)
  2. highest and lowest values
  3. direction of change per series (charts with a time axis)
  4. the biggest change between neighbouring points
  5. rank order (bar charts) or the largest part and total (stacked bars)
  6. a comparison at the latest point (multi-series)

Numbers are printed at the chart's own precision, with its unit. This is a fresh
implementation for the public study; it shares no code with any other system.

Usage: python eval/describer/rules.py [--charts eval/charts] [--out eval/outputs/R]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
KIND = {"bar": "bar chart", "horizontal_bar": "horizontal bar chart", "line": "line chart",
        "area": "area chart", "grouped_bar": "grouped bar chart", "stacked_bar": "stacked bar chart"}


class Fmt:
    def __init__(self, spec: dict):
        self.dec, self.unit = spec["decimals"], spec["unit"]

    def n(self, v: float) -> str:
        return f"{v:,.{self.dec}f}"

    def u(self, v: float) -> str:
        s = self.n(v)
        if self.unit == "%":
            return s + "%"
        if self.unit == "international $":
            return "$" + s
        return f"{s} {self.unit}"

    def d(self, v: float) -> str:
        """A difference: percentages change in percentage points."""
        return f"{self.n(v)} percentage points" if self.unit == "%" else self.u(v)


def join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def describe(spec: dict, df: pd.DataFrame) -> str:
    f = Fmt(spec)
    t = spec["type"]
    df = df.copy()
    df["x"] = df["x"].astype(str)
    xs = list(dict.fromkeys(df["x"]))
    ss = list(dict.fromkeys(df["series"]))
    wide = df.pivot(index="x", columns="series", values="value").loc[xs, ss]
    out = [f"This {KIND[t]} is titled “{spec['title']}”."]

    if t in ("bar", "horizontal_bar"):
        s = wide.iloc[:, 0].sort_values(ascending=False, kind="stable")
        out.append(f"It compares {spec['y_label'].lower()} for {len(s)} countries.")
        out.append(f"{s.index[0]} is highest at {f.u(s.iloc[0])} and {s.index[-1]} is lowest at {f.u(s.iloc[-1])}.")
        out.append("From highest to lowest: " + join([f"{x} ({f.u(v)})" for x, v in s.items()]) + ".")
        out.append(f"The gap between highest and lowest is {f.d(s.iloc[0] - s.iloc[-1])}.")
        return " ".join(out)

    if t in ("line", "area"):
        out.append(f"It shows {spec['y_label'].lower()} from {xs[0]} to {xs[-1]}"
                   + (f" for {join(ss)}." if len(ss) > 1 else f" for {ss[0]}."))
        for s in ss:
            col = wide[s]
            a, b = col.iloc[0], col.iloc[-1]
            verb = "rose" if b > a else "fell" if b < a else "stayed"
            if verb == "stayed":
                out.append(f"{s} was {f.u(a)} in both {xs[0]} and {xs[-1]}.")
            else:
                out.append(f"{s} {verb} from {f.u(a)} in {xs[0]} to {f.u(b)} in {xs[-1]}, "
                           f"a change of {f.d(abs(b - a))}.")
            if len(ss) == 1:
                hi, lo = col.idxmax(), col.idxmin()
                out.append(f"It was highest in {hi} at {f.u(col[hi])} and lowest in {lo} at {f.u(col[lo])}.")
                d = col.diff().iloc[1:]
                k = d.abs().idxmax()
                i = xs.index(k)
                if d[k] == 0:
                    out.append("It did not change between neighbouring points.")
                else:
                    out.append(f"The biggest change between neighbouring points was a "
                               f"{'rise' if d[k] > 0 else 'fall'} of {f.d(abs(d[k]))} from {xs[i - 1]} to {k}.")
        if len(ss) > 1:
            last = wide.iloc[-1].sort_values(ascending=False, kind="stable")
            out.append(f"In {xs[-1]}, {last.index[0]} was highest at {f.u(last.iloc[0])} and "
                       f"{last.index[-1]} lowest at {f.u(last.iloc[-1])}.")
            ch = (wide.iloc[-1] - wide.iloc[0])
            k = ch.abs().idxmax()
            out.append(f"{k} changed the most over the period, {f.d(abs(ch[k]))}.")
        return " ".join(out)

    if t == "grouped_bar":   # series are years
        out.append(f"It compares {spec['y_label'].lower()} for {join(xs)} in {join(ss)}.")
        for x in xs:
            a, b = wide.loc[x, ss[0]], wide.loc[x, ss[-1]]
            verb = "rose" if b > a else "fell" if b < a else "stayed the same"
            out.append(f"{x} {verb} from {f.u(a)} in {ss[0]} to {f.u(b)} in {ss[-1]}.")
        last = wide[ss[-1]].sort_values(ascending=False, kind="stable")
        out.append(f"In {ss[-1]}, {last.index[0]} was highest at {f.u(last.iloc[0])} and "
                   f"{last.index[-1]} lowest at {f.u(last.iloc[-1])}.")
        hi = df.loc[df["value"].idxmax()]
        out.append(f"The highest value in the chart is {hi['x']} in {hi['series']}, {f.u(hi['value'])}.")
        return " ".join(out)

    if t == "stacked_bar":
        out.append(f"It shows the share of electricity from {join([s.lower() for s in ss])} "
                   f"for {join(xs)}.")
        for x in xs:
            row = wide.loc[x].sort_values(ascending=False, kind="stable")
            out.append(f"In {x}, {row.index[0].lower()} is the largest at {f.u(row.iloc[0])}, "
                       f"and the sources shown add up to {f.u(row.sum())}.")
        tot = wide.sum(axis=1).sort_values(ascending=False, kind="stable")
        out.append(f"{tot.index[0]} has the largest combined share, {f.u(tot.iloc[0])}, "
                   f"and {tot.index[-1]} the smallest, {f.u(tot.iloc[-1])}.")
        return " ".join(out)
    raise ValueError(t)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--charts", default=str(ROOT / "eval" / "charts"))
    ap.add_argument("--out", default=str(ROOT / "eval" / "outputs" / "R"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for d in sorted(Path(a.charts).glob("c[0-9][0-9][0-9]")):
        spec = json.loads((d / "spec.json").read_text(encoding="utf-8"))
        df = pd.read_csv(d / "data.csv", dtype={"x": str, "series": str})
        rows.append({"chart": spec["id"], "condition": "R", "model": "rules", "run": 1,
                     "text": describe(spec, df), "seconds": 0.0})
    (out / "descriptions.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                                            encoding="utf-8")
    print(f"{len(rows)} rule descriptions written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
