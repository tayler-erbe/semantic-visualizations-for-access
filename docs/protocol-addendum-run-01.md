# Protocol addendum: run 01

Written on 16 December 2026, **before** any model saw the 100 test charts. The original
protocol (`evaluation-protocol.md`) is unchanged. This file records every place run 01
departs from it and why. Results that depend on a change say so.

## What stays the same

- The five conditions: R (rules), A1 (image), A2 (data table), A3 (image and table),
  A4 (AI rephrase of the rules' facts, followed by a number check).
- The five hypotheses and their pass bars (section 2), unchanged.
- 120 charts stratified by type and complexity; 20 development charts, 100 test charts
  frozen before the final run.
- An answer key per chart computed by a separate script from the chart data.
- Automatic scoring of factual claims; no model grades another model for the main measures.
- One frozen prompt for every model and condition; 5 runs per chart, condition and model.
- Cost and time recorded per description.

## Changes

### 1. Public charts instead of work charts

The original plan used charts from an internal platform. Run 01 uses **public charts only**,
so that everything can be published and re-run by anyone.

- **Source:** Our World in Data grapher CSVs (licence CC BY 4.0). The datasets used and their
  sources are listed in `eval/corpus/build_charts.py` and saved with every chart in `spec.json`.
- **Rendering:** I drew the charts myself with matplotlib from those CSVs, so every chart has
  exact underlying data. Types: bar, horizontal bar, line, area, grouped bar, stacked bar.
- **Strata:** chart type × complexity (1 series, 2 to 4, 5 or more), 120 charts in total.
- **Split:** fixed random seed (20261216), 20 development and 100 test charts. The split file
  `eval/charts/split.json` records a SHA-256 hash of every test file. Test-set hash:
  `fbb67607c542f474`.

### 2. A new, independent rules describer

The original "system under test" was the rules engine in the internal platform. Run 01 uses a
**fresh implementation written for this study** (`eval/describer/rules.py`). It shares no code
with any other system. It states, in order: what the chart shows, the trend, the highest and
lowest values, the biggest change between neighbouring points, the rank order or largest part,
and a comparison at the latest point.

### 3. The answer key is independent code, but the same author

`eval/factsheet/factsheet.py` computes the fact sheets in plain Python (no pandas), from the
CSVs, separately from the describer (which uses pandas). It is not the describer graded against
itself. **But I wrote both**, so shared blind spots are possible. Two checks reduce that risk:

- a hand check of 15 fact sheets against the charts (below);
- the scorer is built and tuned on the 20 development charts only.

### 4. Models

The original plan named one closed frontier model, one or two open vision models and one open
text model. Run 01 tests **every chat model available to me on a hosted open-weight model
service**, through an OpenAI-compatible API, and **no closed frontier model**.

| Model | Image input | Conditions |
| --- | --- | --- |
| gemma-4-31b-it | yes | A1, A2, A3, A4 |
| inkling-2-mini | yes | A1, A2, A3, A4 |
| ornith-1.0-35b | yes | A1, A2, A3, A4 |
| qwen3.8-27b | yes | A1, A2, A3, A4 |
| qwen3.8-flash | yes | A1, A2, A3, A4 |
| qwen4-35b-a3b | yes | A1, A2, A3, A4 |
| nemotron-3-super-120b-a12b | no | A2, A4 |
| muse-glimmer-30b | no | A2, A4 |

Model names are recorded with every output. The service does not publish dated version
strings, so I record the run date instead. Reasoning ("thinking") output is turned off where
the service supports it, and any reasoning text is stripped before scoring.

### 5. Temperature

The original plan ran temperature 0, plus the default temperature for the consistency test
(H3). Run 01 runs **all 5 runs at temperature 0.7** and reports accuracy as the average over
those runs. This makes H3 a test of normal use and keeps the run to one pass.

### 6. Number of descriptions

100 test charts × (6 models × 4 conditions + 2 models × 2 conditions) × 5 runs
= **14,000 AI descriptions**, plus the rule descriptions.

### 7. Scoring rules, written down

`eval/scorer/claims.py` splits each description into sentences and checks claims of these
types: number, direction, extreme (highest or lowest), comparison, rank order, count and
chart type.

- **Numbers** are correct if they match a fact-sheet number within the chart's display
  precision or 2% (as in the protocol), preferring numbers about the entities the sentence
  (or the sentence before it) names. Years, and numbers that are part of the title or the unit
  ("deaths per 100 births"), are not claims.
- **Directions, extremes and comparisons** are decided from the fact sheet over the years or
  categories the sentence names; with none named, over the whole series. Ties count as correct.
- Anything that looks like a claim but cannot be decided this way is counted as **unscored**,
  never as right or wrong. Unscored counts are reported for every condition.
- Statements about causes or context are counted as **unsupported** (Level 4), separately, as
  the protocol says.

Sanity check on the development set: the rules' own descriptions score 100% (2,042 of 2,042
claims across all 120 charts). That number shows the scorer reads the rules' phrasing; it is
**not** evidence for H1, which is tested on the test set only and depends on the shared-author
caveat above.

### 8. Level labels: exploratory only

The protocol requires level labels that agree with the published four-level corpus at kappa
≥ 0.7. My fixed rules (`eval/scorer/levels.py`) reach **kappa 0.32** (accuracy 51%) on the
2,147 published sentences. That is below the bar, so **level mix is reported as exploratory**
and not used for any hypothesis.

### 9. Human checks: one annotator, about an hour

The protocol called for two annotators on 30 charts. Run 01 has **one annotator** (me), on a
smaller sample, and every result that depends on it is labelled "single annotator":

- 15 test fact sheets checked against their charts;
- 60 non-numeric claims (flagged, unscored and a random sample), across conditions;
- 40 sentences labelled Level 1 to 4.

### 10. A4 number check

The number checker flags any number in the rephrase that does not appear in the rules' facts.
H5's "no unflagged numeric errors" means: no claim the scorer marks wrong whose number the
checker did not flag.

## What this run cannot show

- It says nothing about closed frontier models.
- The charts are clean and drawn by me; real-world charts are messier.
- Rules and answer key share an author.
- Level labels are not validated.
