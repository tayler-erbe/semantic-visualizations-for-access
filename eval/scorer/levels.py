"""
levels.py: label a sentence Level 1-4 (Lundgard and Satyanarayan's four-level model) with fixed rules.

  L1  construction: chart type, title, axes, encodings, what is plotted
  L2  statistics: values, extremes, comparisons, counts
  L3  perceptual: trends, patterns, shapes, overall impressions
  L4  context: causes, explanations, domain knowledge beyond the data

The rules are checked against the published corpus labels (2,147 sentences) with
calibrate(); agreement is reported as Cohen's kappa, not assumed.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

L4 = re.compile(r"\b(because|due to|likely|reflect\w*|suggest\w*|driven by|as a result|attribut\w*|caused?|owing to|"
                r"thanks to|probably|perhaps|may be|might|policy|policies|economic|war|crisis|pandemic|important|"
                r"concern\w*|significant(ly)? (for|to)|indicat\w* that|implies|explain\w*)\b", re.I)
L1 = re.compile(r"\b(chart|graph|plot|titled|title|axis|axes|x-axis|y-axis|legend|plotted|horizontal|vertical|"
                r"colou?r(ed)?|bars? represent|each bar|each line|labels?|scale|ranges? from \d+ to \d+ (on|along)|"
                r"increments?|shows the|displays|depicts|represents|is shown)\b", re.I)
L3 = re.compile(r"\b(trend\w*|steadily|steady|gradual\w*|overall|pattern\w*|fluctuat\w*|stable|sharp\w*|steep\w*|"
                r"plateau\w*|consistent\w*|generally|mostly|roughly|similar|clusters?|spike\w*|dips?|volatil\w*|"
                r"general|tend\w*|appears?|seems?)\b", re.I)
L2 = re.compile(r"\d|\b(highest|lowest|largest|smallest|most|least|maximum|minimum|more than|less than|higher than|"
                r"lower than|average|mean|median|total|outlier\w*)\b", re.I)


MOVE = re.compile(r"\b(increas\w*|decreas\w*|grow\w*|grew|declin\w*|rise[sn]?|rising|rose|fell|falls?|falling|drop\w*|"
                  r"climb\w*|over time|throughout|over the years|across|correlat\w*|irregular|in most|majority)\b", re.I)


def level(sentence: str) -> int:
    s = sentence
    if L4.search(s):
        return 4
    if L1.search(s) and not re.search(r"\b(highest|lowest|rose|fell|increas\w*|decreas\w*)\b", s, re.I):
        return 1
    if (L3.search(s) or MOVE.search(s)) and not re.search(r"\d", s):
        return 3
    if L2.search(s):
        return 2
    if L3.search(s):
        return 3
    return 1


def kappa(a: list[int], b: list[int]) -> float:
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(a) | set(b)) / n / n
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


def calibrate(corpus: Path) -> dict:
    data = json.loads(corpus.read_text(encoding="utf-8"))
    gold, pred = [], []
    for vis in data.values():
        for d in vis["descriptions"]:
            for s in d["sentences"]:
                gold.append(int(s["semantic_level"]))
                pred.append(level(s["sentence"]))
    per = {lv: round(sum(g == p == lv for g, p in zip(gold, pred)) / max(1, gold.count(lv)), 3) for lv in (1, 2, 3, 4)}
    return {"sentences": len(gold), "kappa": round(kappa(gold, pred), 3),
            "accuracy": round(sum(g == p for g, p in zip(gold, pred)) / len(gold), 3),
            "recall_by_level": per, "gold_mix": dict(sorted(Counter(gold).items()))}


if __name__ == "__main__":
    import sys
    print(json.dumps(calibrate(Path(sys.argv[1])), indent=2))
