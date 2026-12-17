"""
build_charts.py: build the run-01 chart set from Our World in Data CSVs.

Each chart gets three files, made from the same numbers:
  data.csv    x, series, value   (already rounded to the precision the chart implies)
  spec.json   type, title, axis labels, unit, decimals, source, license
  chart.png   rendered with matplotlib from data.csv

The set is stratified by chart type and number of series, as in the protocol
(section 3). A fixed seed makes it reproducible: the same raw files give the same
charts. The dev/test split is written to eval/charts/split.json with a hash of every
file, before any model sees a chart.

Usage: python eval/corpus/build_charts.py --raw <folder with OWID csv + metadata json>
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "eval" / "charts"
SEED = 20261216
RETRIEVED = "2026-12-16"
LICENSE = "CC BY 4.0 (Our World in Data)"

# slug: (column, label, unit, decimals, scale)
DATASETS = {
    "life-expectancy": ("life_expectancy_0", "Life expectancy at birth", "years", 1, 1),
    "co-emissions-per-capita": ("emissions_total_per_capita", "CO2 emissions per person", "tonnes", 1, 1),
    "share-of-population-urban": ("share__area_type_urban__data_type_estimates", "Share of people living in cities", "%", 1, 1),
    "gdp-per-capita-worldbank": ("ny_gdp_pcap_pp_kd", "GDP per person", "international $", 0, 1),
    "share-of-the-population-with-access-to-electricity": ("eg_elc_accs_zs", "Share of people with electricity", "%", 1, 1),
    "child-mortality": ("child_mortality_rate", "Child mortality", "deaths per 100 births", 1, 1),
    "share-of-individuals-using-the-internet": ("it_net_user_zs", "Share of people using the internet", "%", 1, 1),
    "children-born-per-woman": ("fertility_rate_hist", "Children born per woman", "births per woman", 2, 1),
    "population": ("population_historical", "Population", "million people", 1, 1e-6),
    "annual-co2-emissions-per-country": ("emissions_total", "Annual CO2 emissions", "million tonnes", 1, 1e-6),
    "median-age": ("median_age__sex_all__age_all__variant_estimates", "Median age", "years", 1, 1),
}
STACK_SLUG = "share-elec-by-source"
SOURCES = {"coal": "Coal", "gas": "Gas", "hydro": "Hydro", "nuclear": "Nuclear", "solar": "Solar",
           "wind": "Wind", "oil": "Oil", "bioenergy": "Bioenergy"}

# (type, complexity, count). complexity: 1 series, "2-4", "5+"
PLAN = [("bar", "1", 24), ("line", "1", 16), ("line", "2-4", 16), ("line", "5+", 12),
        ("grouped_bar", "2-4", 16), ("grouped_bar", "5+", 4), ("stacked_bar", "2-4", 8),
        ("stacked_bar", "5+", 8), ("horizontal_bar", "1", 8), ("area", "1", 8)]
DEV_PER_STRATUM = {("bar", "1"): 4, ("line", "1"): 3, ("line", "2-4"): 3, ("line", "5+"): 2,
                   ("grouped_bar", "2-4"): 2, ("grouped_bar", "5+"): 1, ("stacked_bar", "2-4"): 1,
                   ("stacked_bar", "5+"): 2, ("horizontal_bar", "1"): 1, ("area", "1"): 1}


def load(raw: Path):
    tables, cites = {}, {}
    for slug, (col, *_rest) in DATASETS.items():
        df = pd.read_csv(raw / f"{slug}.csv")
        df = df[df["code"].notna() & ~df["code"].astype(str).str.startswith("OWID")
                & ~df["entity"].str.contains(r"\(", regex=True)]          # drop "(UN)" style regions
        tables[slug] = df[["entity", "year", col]].dropna().rename(columns={col: "value"})
        cites[slug] = _cite(raw / f"{slug}.metadata.json")
    st = pd.read_csv(raw / f"{STACK_SLUG}.csv")
    st = st[st["code"].notna() & ~st["code"].astype(str).str.startswith("OWID")
            & ~st["entity"].str.contains(r"\(", regex=True)]
    tables[STACK_SLUG] = st
    cites[STACK_SLUG] = _cite(raw / f"{STACK_SLUG}.metadata.json")
    return tables, cites


def _cite(p: Path) -> str:
    d = json.loads(p.read_text(encoding="utf-8"))
    col = next(iter(d.get("columns", {}).values()), {})
    return (col.get("citationShort") or "").replace("–", "-")


def pivot(df: pd.DataFrame) -> pd.DataFrame:
    return df.pivot_table(index="year", columns="entity", values="value")


def pick_complete(rng, wide: pd.DataFrame, years: list[int], k: int):
    sub = wide.loc[wide.index.isin(years)]
    if len(sub) < len(years):
        return None
    ok = [c for c in sub.columns if sub[c].notna().all()]
    if len(ok) < k:
        return None
    return sorted(rng.sample(ok, k))


def make(rng, kind: str, cx: str, tables) -> dict | None:
    if kind == "stacked_bar":
        return make_stacked(rng, cx, tables)
    slug = rng.choice(list(DATASETS))
    col, label, unit, dec, scale = DATASETS[slug]
    wide = pivot(tables[slug]) * scale
    if kind in ("bar", "horizontal_bar"):
        year = rng.choice([y for y in wide.index if 1990 <= y <= 2023 and wide.loc[y].notna().sum() > 30] or [None])
        if year is None:
            return None
        n = rng.randint(5, 8) if kind == "bar" else rng.randint(8, 12)
        ents = pick_complete(rng, wide, [year], n)
        if not ents:
            return None
        rows = [(e, label, wide.loc[year, e]) for e in ents]
        title = f"{label} by country, {year}"
        return spec(kind, cx, slug, title, "Country", f"{label} ({unit})", unit, dec, rows, x_is_year=False)
    if kind in ("line", "area"):
        k = {"1": 1, "2-4": rng.randint(2, 4), "5+": rng.randint(5, 6)}[cx]
        step = rng.choice([1, 2, 5])
        npts = rng.randint(6, 12)
        start = rng.choice([y for y in wide.index if 1960 <= y <= 2023 - step * (npts - 1)] or [None])
        if start is None:
            return None
        years = [start + step * i for i in range(npts)]
        ents = pick_complete(rng, wide, years, k)
        if not ents:
            return None
        rows = [(y, e, wide.loc[y, e]) for e in ents for y in years]
        who = ents[0] if k == 1 else f"{k} countries"
        title = f"{label}, {who}, {years[0]}-{years[-1]}"
        return spec(kind, cx, slug, title, "Year", f"{label} ({unit})", unit, dec, rows, x_is_year=True)
    if kind == "grouped_bar":
        k = rng.randint(2, 4) if cx == "2-4" else 5
        gap = rng.choice([5, 10])
        last = rng.choice([y for y in wide.index if 1990 + gap * (k - 1) <= y <= 2023] or [None])
        if last is None:
            return None
        years = [last - gap * (k - 1 - i) for i in range(k)]
        ents = pick_complete(rng, wide, years, rng.randint(3, 5))
        if not ents:
            return None
        rows = [(e, str(y), wide.loc[y, e]) for e in ents for y in years]
        title = f"{label} by country, {years[0]} to {years[-1]}"
        return spec(kind, cx, slug, title, "Country", f"{label} ({unit})", unit, dec, rows, x_is_year=False)
    raise ValueError(kind)


def make_stacked(rng, cx, tables):
    st = tables[STACK_SLUG]
    k = rng.randint(2, 4) if cx == "2-4" else rng.randint(5, 6)
    # Many countries have no nuclear value (missing, not zero), so the 5+ charts leave it out.
    pool = [x for x in SOURCES if k < 5 or x != "nuclear"]
    srcs = sorted(rng.sample(pool, k), key=list(SOURCES).index)
    cols = [f"{s}_share_of_electricity__pct" for s in srcs]
    year = rng.choice(list(range(2010, 2024)))
    sub = st[st["year"] == year].dropna(subset=cols)
    if len(sub) < 6:
        return None
    ents = sorted(rng.sample(list(sub["entity"]), rng.randint(4, 6)))
    rows = []
    for e in ents:
        r = sub[sub["entity"] == e].iloc[0]
        rows += [(e, SOURCES[s], r[c]) for s, c in zip(srcs, cols)]
    names = [SOURCES[s].lower() for s in srcs]
    title = f"Share of electricity from {', '.join(names[:-1])} and {names[-1]}, {year}"
    return spec("stacked_bar", cx, STACK_SLUG, title, "Country", "Share of electricity (%)", "%", 1, rows, x_is_year=False)


def spec(kind, cx, slug, title, xl, yl, unit, dec, rows, x_is_year):
    rows = [(x, s, round(float(v), dec)) for x, s, v in rows]
    return {"type": kind, "complexity": cx, "dataset": slug, "title": title, "x_label": xl, "y_label": yl,
            "unit": unit, "decimals": dec, "x_is_year": x_is_year, "rows": rows}


def render(c: dict, path: Path):
    df = pd.DataFrame(c["rows"], columns=["x", "series", "value"])
    series = list(dict.fromkeys(df["series"]))
    xs = list(dict.fromkeys(df["x"]))
    # wider canvas: the legend sits outside the plot so it can never hide a bar or a line
    fig, ax = plt.subplots(figsize=(9.5, 5), dpi=100)
    t = c["type"]
    if t in ("line", "area"):
        for s in series:
            d = df[df["series"] == s]
            ax.plot(d["x"], d["value"], marker="o", label=s)
            if t == "area":
                ax.fill_between(d["x"], d["value"], alpha=0.3)
        ax.set_xticks(xs)
        ax.tick_params(axis="x", rotation=45)
    elif t in ("bar", "horizontal_bar"):
        d = df.set_index("x").loc[xs, "value"]
        (ax.barh if t == "horizontal_bar" else ax.bar)(xs, d.values)
        if t == "bar":
            ax.tick_params(axis="x", rotation=30)
    elif t == "grouped_bar":
        w = 0.8 / len(series)
        for i, s in enumerate(series):
            d = df[df["series"] == s].set_index("x").loc[xs, "value"]
            ax.bar([j + i * w - 0.4 + w / 2 for j in range(len(xs))], d.values, width=w, label=s)
        ax.set_xticks(range(len(xs)), xs)
        ax.tick_params(axis="x", rotation=30)
    elif t == "stacked_bar":
        bottom = [0.0] * len(xs)
        for s in series:
            d = df[df["series"] == s].set_index("x").loc[xs, "value"].tolist()
            ax.bar(xs, d, bottom=bottom, label=s)
            bottom = [a + b for a, b in zip(bottom, d)]
        ax.tick_params(axis="x", rotation=30)
    ax.set_title(c["title"], fontsize=12)
    ax.set_xlabel(c["y_label"] if t == "horizontal_bar" else c["x_label"])
    ax.set_ylabel(c["x_label"] if t == "horizontal_bar" else c["y_label"])
    ax.grid(axis="x" if t == "horizontal_bar" else "y", alpha=0.3)
    if len(series) > 1:
        ax.legend(fontsize=9, loc="upper left", bbox_to_anchor=(1.01, 1.0), borderaxespad=0.0, frameon=False)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True)
    a = ap.parse_args()
    tables, cites = load(Path(a.raw))
    rng = random.Random(SEED)
    charts, seen = [], set()
    for kind, cx, n in PLAN:
        got, tries = 0, 0
        while got < n:
            tries += 1
            if tries > 2000:
                raise SystemExit(f"could not build {n} {kind} {cx}")
            c = make(rng, kind, cx, tables)
            if not c or c["title"] in seen:
                continue
            seen.add(c["title"])
            charts.append(c)
            got += 1
    rng.shuffle(charts)
    OUT.mkdir(parents=True, exist_ok=True)
    split = {"seed": SEED, "built": RETRIEVED, "dev": [], "test": [], "files": {}}
    dev_left = dict(DEV_PER_STRATUM)
    for i, c in enumerate(charts, 1):
        cid = f"c{i:03d}"
        d = OUT / cid
        d.mkdir(exist_ok=True)
        with (d / "data.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["x", "series", "value"])
            w.writerows(c["rows"])
        meta = {k: v for k, v in c.items() if k != "rows"}
        meta.update(id=cid, source=f"Our World in Data, grapher/{c['dataset']}; {cites[c['dataset']]}",
                    source_url=f"https://ourworldindata.org/grapher/{c['dataset']}", license=LICENSE,
                    retrieved=RETRIEVED)
        (d / "spec.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        render(c, d / "chart.png")
        key = (c["type"], c["complexity"])
        part = "dev" if dev_left.get(key, 0) > 0 else "test"
        if part == "dev":
            dev_left[key] -= 1
        split[part].append(cid)
        split["files"][cid] = {f: sha(d / f) for f in ("data.csv", "spec.json", "chart.png")}
    split["test_hash"] = hashlib.sha256(json.dumps(
        {c: split["files"][c] for c in split["test"]}, sort_keys=True).encode()).hexdigest()
    (OUT / "split.json").write_text(json.dumps(split, indent=2), encoding="utf-8")
    print(f"{len(charts)} charts: {len(split['dev'])} dev, {len(split['test'])} test; test hash {split['test_hash'][:16]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
