"""
claims.py: split a description into checkable claims and check each against the fact sheet.

No model grades another model. Every rule here is deterministic and written down:

Claim types
  number      a number about the data (years, counts and the title's own numbers are skipped).
              Correct if it matches a fact sheet number about an entity named in the sentence
              (or the previous sentence, or, failing both, any number in the chart) within
              display rounding or 2% (protocol section 7.2).
  direction   rise/fall words for a series with a time axis. Checked over the years the
              sentence names, else first to last.
  extreme     highest/lowest words. The subject is the entity nearest the word; the scope is
              a year or category also named in the sentence, else the whole series or chart.
              Ties count as correct.
  comparison  "A is higher/lower than B". Compared at a named year, else at the last one.
  count       "8 countries", "5 sources", ...
  encoding    the chart type ("bar chart", "line chart", ...)

Anything that looks like a claim but cannot be decided this way is counted as unscored,
never as right or wrong. Statements about causes or context ("because", "due to",
"likely") are counted separately as unsupported (Level 4), not as errors.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

UP = r"\b(rose|rise[sn]?|rising|increas\w*|grew|grow\w*|climb\w*|gain\w*|went up|upward|higher in|surg\w*|jump\w*)\b"
DOWN = r"\b(fell|fall\w*|declin\w*|decreas\w*|dropp?\w*|went down|downward|reduc\w*|shrank|shrink\w*|dipp?\w*)\b"
HI = r"\b(highest|largest|most|peak\w*|maximum|top|greatest|biggest|leads?|leading)\b"
LO = r"\b(lowest|smallest|least|minimum|bottom|fewest)\b"
MORE = r"\b(higher|greater|more|larger|bigger|exceed\w*|above|outpac\w*)\b"
LESS = r"\b(lower|less|smaller|fewer|below)\b"
CAUSE = r"\b(because|due to|likely|reflect\w*|suggest\w*|driven by|as a result|attribut\w*|caused|owing to|thanks to|probably|perhaps|may be|might)\b"
CHANGE_WORDS = r"\b(change|increase|rise|drop|fall|jump|decline|growth|gain|swing|shift)\b"
NUM = re.compile(r"(?<![\w.])(-?\$?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\$?\d+(?:\.\d+)?)(\s*%|\s*percent(?:age points?)?|\s*(?:million|billion|thousand|trillion)\b)?", re.I)
WORDNUM = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
           "ten": 10, "eleven": 11, "twelve": 12}
COUNT = re.compile(r"(?<![\d.,])\b(\d{1,3}|" + "|".join(WORDNUM) + r")\s+(countries|bars|lines|series|sources|categories|nations|groups)\b", re.I)
RANKED = re.compile(r"\bfrom (highest|largest|most) to (lowest|smallest|least)\b|\bfrom (lowest|smallest|least) to (highest|largest|most)\b", re.I)
TYPE = re.compile(r"\b(stacked bar|grouped bar|horizontal bar|clustered bar|bar|line|area|pie|scatter|column)\s*(?:chart|graph|plot)\b", re.I)
TYPE_OK = {"bar": {"bar", "column"}, "horizontal_bar": {"bar", "horizontal bar"},
           "grouped_bar": {"bar", "grouped bar", "clustered bar", "column"},
           "stacked_bar": {"bar", "stacked bar", "column"}, "line": {"line"}, "area": {"area", "line"}}
COUNT_CTX = re.compile(r"\b(shows?|showing|compares?|comparing|covers?|covering|across|for|of|among|includes?|including|"
                       r"lists?|displays?|tracks?|features?|all|between|these|the)\s+(the\s+|all\s+)?$", re.I)
COUNT_AFTER = re.compile(r"^\s*(are|is|were)\s+(shown|compared|plotted|displayed|included|listed|represented)", re.I)
AXIS = re.compile(r"\b(axis|axes|scale|gridlines?|ticks?|tick marks|increments?|intervals? of|labell?ed (from|at)|"
                  r"ranges? from|runs? from|marked (at|from))\b", re.I)
BOUND = re.compile(r"\b(over|more than|above|exceed\w*|under|less than|below|at least|at most|up to|beyond)\s+(about\s+)?\$?$", re.I)
HEDGE = re.compile(r"(\b(about|around|approximately|roughly|nearly|almost|close to|some|just over|just under|"
                   r"an estimated)\s+|~\s*)\$?$", re.I)
ORDINAL = re.compile(r"\b(second|third|fourth|fifth|next|2nd|3rd)[\s-]+$", re.I)
SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z“\"(\-*•])|\n+")


@dataclass
class Claim:
    type: str
    text: str
    verdict: str                     # correct | wrong | unscored
    detail: str = ""
    key: tuple = ()                  # for run-to-run comparison
    value: object = None


@dataclass
class Scored:
    claims: list[Claim] = field(default_factory=list)
    sentences: int = 0
    unsupported: int = 0
    required: dict = field(default_factory=dict)

    def count(self, verdict: str, types: tuple | None = None) -> int:
        return sum(c.verdict == verdict and (types is None or c.type in types) for c in self.claims)


class Checker:
    def __init__(self, fs: dict):
        self.fs = fs
        self.dec = fs["decimals"]
        self.unit = fs["unit"]
        self.xs, self.ss = fs["entities"]["x"], fs["entities"]["series"]
        self.val = {(v["x"], v["series"]): v["value"] for v in fs["values"]}
        self.years = {e for e in self.xs + self.ss if re.fullmatch(r"\d{4}", e)}
        names = [e for e in self.xs + self.ss if e not in self.years]
        self.names = sorted(set(names), key=len, reverse=True)
        self.title_nums = {m.group(0) for m in re.finditer(r"\d+", fs["title"])}
        self.tracks = fs["series"]
        self._total_ctx = False

    # ---------- entity finding ----------
    def entities(self, s: str) -> list[tuple[int, str]]:
        found, low, taken = [], s.lower(), []
        for n in self.names:
            for m in re.finditer(r"(?<![\w])" + re.escape(n.lower()) + r"(?![\w])", low):
                if any(a <= m.start() < b for a, b in taken):
                    continue
                taken.append((m.start(), m.end()))
                found.append((m.start(), n))
        for y in self.years:
            for m in re.finditer(r"(?<!\d)" + y + r"(?!\d)", s):
                found.append((m.start(), y))
        return sorted(found)

    # ---------- numbers ----------
    def parse_num(self, m) -> float | None:
        raw, suf = m.group(1).replace("$", "").replace(",", ""), (m.group(2) or "").strip().lower()
        try:
            v = float(raw)
        except ValueError:
            return None
        mult = {"thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12}.get(suf, 1)
        v *= mult
        if self.unit.startswith("million"):
            if mult > 1 or abs(v) >= 1e5:
                v /= 1e6
        return v

    def tol(self, fact: float, hedged: bool = False) -> float:
        return max(0.5 * 10 ** (-self.dec) + 1e-9, (0.10 if hedged else 0.02) * abs(fact))

    def match(self, v: float, anchors: set[str], hedged: bool = False) -> dict | None:
        cands = self.fs["numbers"]
        if anchors:
            near = [n for n in cands if any(re.search(r"(?<![\w])" + re.escape(a) + r"(?![\w])", n["what"]) for a in anchors)]
            if near:
                cands = near
        best = None
        for n in cands:
            if abs(abs(v) - n["value"]) <= self.tol(n["value"], hedged):
                if best is None or abs(abs(v) - n["value"]) < abs(abs(v) - best["value"]):
                    best = n
        return best

    # ---------- checks ----------
    def score(self, text: str) -> Scored:
        out = Scored()
        text = text.replace("**", "").replace("“", '"').replace("”", '"')
        sents = [s.strip(" -*•\t") for s in SPLIT.split(text) if s and s.strip(" -*•\t")]
        out.sentences = len(sents)
        prev: set[str] = set()
        req = {"trend": False, "highest": False, "lowest": False, "biggest_change": False}
        for s in sents:
            title_free = s.replace(self.fs["title"], " ")
            for phrase in (self.fs["y_label"], self.unit):          # "deaths per 100 births" is not a claim
                if len(phrase) > 2:
                    title_free = re.sub(re.escape(phrase), " ", title_free, flags=re.I)
            ents = self.entities(title_free)
            names = {e for _, e in ents}
            anchors = names or prev
            low = title_free.lower()
            if re.search(CAUSE, low):
                out.unsupported += 1
            self._encoding(title_free, out)
            counted = self._counts(title_free, out)
            self._numbers(title_free, anchors, counted, out)
            if self.fs["time_along"]:
                if self._direction(title_free, ents, out):
                    req["trend"] = True
            if RANKED.search(title_free):
                self._ranked(title_free, ents, out)
                hi_lo = {"hi", "lo"}
            else:
                hi_lo = self._extremes(title_free, ents, out)
            req["highest"] |= "hi" in hi_lo
            req["lowest"] |= "lo" in hi_lo
            self._comparison(title_free, ents, out)
            if re.search(r"\b(biggest|largest|greatest|sharpest|steepest|most)\b", low) and re.search(CHANGE_WORDS, low):
                req["biggest_change"] = True
            if names:
                prev = names
        if not self.fs["time_along"]:
            req.pop("trend")
            req.pop("biggest_change")
        out.required = req
        return out

    def _encoding(self, s, out):
        for m in TYPE.finditer(s):
            said = m.group(1).lower()
            ok = said in TYPE_OK[self.fs["type"]]
            out.claims.append(Claim("encoding", m.group(0), "correct" if ok else "wrong",
                                    f"chart is {self.fs['type']}", ("encoding",), said))

    def _counts(self, s, out) -> set[tuple[int, int]]:
        spans = set()
        for m in COUNT.finditer(s):
            raw = m.group(1).lower()
            n = WORDNUM.get(raw) or int(raw)
            spans.add((m.start(1), m.end(1)))
            if not (COUNT_CTX.search(s[:m.start()]) or COUNT_AFTER.search(s[m.end():])):
                continue        # "two countries reach 100%" counts a subset, not the chart
            noun = m.group(2).lower()
            if noun in ("countries", "bars", "categories", "nations", "groups"):
                truth = len(self.xs) if self.fs["type"] != "line" and self.fs["type"] != "area" else len(self.ss)
            elif noun in ("lines", "series", "sources"):
                truth = len(self.ss)
            else:   # years, points
                truth = len(self.xs) if self.fs["x_is_year"] else len(self.ss)
            ok = n == truth or (noun == "countries" and n in (len(self.xs), len(self.ss)))
            out.claims.append(Claim("count", m.group(0), "correct" if ok else "wrong", f"truth {truth}",
                                    ("count", noun), n))
        return spans

    def _numbers(self, s, anchors, skip, out):
        axis = bool(AXIS.search(s))
        for m in NUM.finditer(s):
            if any(a <= m.start(1) < b for a, b in skip):
                continue
            tok = m.group(1).replace("$", "").replace(",", "")
            if re.fullmatch(r"\d{4}", tok) and not m.group(2) and (tok in self.years or 1800 <= int(tok) <= 2100):
                continue
            if tok in self.title_nums and not m.group(2) and m.group(1) in self.fs["title"]:
                continue
            # an ordinal / list marker like "1." at a sentence start is not a claim
            if re.fullmatch(r"\d", tok) and s[m.end(1):m.end(1) + 1] in (".", ")") and m.start() < 3:
                continue
            v = self.parse_num(m)
            if v is None:
                continue
            before = s[max(0, m.start() - 25):m.start()]
            if axis:
                out.claims.append(Claim("number", m.group(0), "unscored", "axis or scale description"))
                continue
            if BOUND.search(before) and not re.search(r"\b(add|adds|added|sum|sums|come|comes|total|totals)\s+up to\s+$", before, re.I):
                out.claims.append(Claim("number", m.group(0), "unscored", "a bound, not a value"))
                continue
            hedged = bool(HEDGE.search(before))
            hit = self.match(v, anchors, hedged)
            if hit is None and anchors:
                hit_any = self.match(v, set(), hedged)
                if hit_any:   # right number, but about something the sentence did not name
                    hit = hit_any
            key = ("number", tuple(sorted(anchors)), self._role(s))
            if hit:
                out.claims.append(Claim("number", m.group(0), "correct", hit["what"], key, round(v, self.dec)))
            else:
                out.claims.append(Claim("number", m.group(0), "wrong", f"no fact within tolerance near {sorted(anchors)[:3]}",
                                        key, round(v, self.dec)))

    @staticmethod
    def _role(s: str) -> str:
        l = s.lower()
        for role, pat in (("total", r"\b(total|combined|add up|sum)\b"), ("change", CHANGE_WORDS),
                          ("max", HI), ("min", LO), ("gap", r"\b(gap|difference|between)\b")):
            if re.search(pat, l):
                return role
        return "value"

    def _track_for(self, name):
        return self.tracks.get(name) if name in self.tracks and "first" in self.tracks.get(name, {}) else None

    def _direction(self, s, ents, out) -> bool:
        low = s.lower()
        up, down = bool(re.search(UP, low)), bool(re.search(DOWN, low))
        if not (up or down):
            return False
        if up and down:
            out.claims.append(Claim("direction", s[:80], "unscored", "mixed rise and fall in one sentence"))
            return True
        said = "up" if up else "down"
        names = [e for _, e in ents if self._track_for(e)]
        if not names:
            tracks = [k for k, v in self.tracks.items() if "first" in v]
            if len(tracks) == 1:
                names = tracks
        years = list(dict.fromkeys(e for _, e in ents if e in self.years))
        if not names:
            out.claims.append(Claim("direction", s[:80], "unscored", "no series named"))
            return True
        for n in dict.fromkeys(names):
            tr = self._track_for(n)
            pts = [tr["first"]["at"]] + [st["to"] for st in tr["steps"]]
            yrs = [y for y in years if y in pts]
            yrs = sorted(yrs, key=pts.index)
            if yrs:
                pairs = [(a, b) for i, a in enumerate(yrs) for b in yrs[i + 1:]]
                pairs += [(pts[pts.index(y) - 1], y) for y in yrs if pts.index(y) > 0]
                if len(yrs) == 1 or re.search(r"\b(overall|over the period|throughout|over time|whole period|general)\b", low):
                    pairs.append((pts[0], pts[-1]))
                dirs = {}
                for a, b in pairs:
                    va, vb = self._at(n, a), self._at(n, b)
                    dirs[f"{a}-{b}"] = "up" if vb > va else "down" if vb < va else "flat"
                scope = next((k for k, v in dirs.items() if v == said), next(iter(dirs)))
                truth = dirs[scope]
            else:
                truth, scope = tr["direction"], "all"
            out.claims.append(Claim("direction", s[:80], "correct" if truth == said else "wrong",
                                    f"{n} {scope} is {truth}", ("direction", n, scope), said))
        return True

    def _at(self, track: str, pos: str) -> float:
        if self.fs["time_along"] == "x":
            return self.val[(pos, track)]
        return self.val[(track, pos)]

    def _extremes(self, s, ents, out) -> set[str]:
        """Each clause (split at commas, semicolons and 'and') is checked on its own, so
        'A is highest ... and B is lowest' gives A for highest and B for lowest."""
        got, low = set(), s.lower()
        bounds = [0] + [m.end() for m in re.finditer(r",|;|\band\b|\bwhile\b|\bwhereas\b", low)] + [len(low)]
        clauses = list(zip(bounds[:-1], bounds[1:]))
        for pat, kind in ((HI, "hi"), (LO, "lo")):
            for m in re.finditer(pat, low):
                if re.search(r"\bbetween\b", low[max(0, m.start() - 30):m.start()]):
                    continue    # "the gap between highest and lowest"
                if ORDINAL.search(low[max(0, m.start() - 12):m.start()]):
                    continue    # "second highest" is a rank claim this scorer does not decide
                if m.group(1) == "most" and not re.search(r"\bthe\s+$", low[max(0, m.start() - 5):m.start()]):
                    continue    # "most countries", "most diverse": a quantifier
                a, b = next(((a, b) for a, b in clauses if a <= m.start() < b), (0, len(low)))
                clause = low[a:b]
                after = low[m.end():m.end() + 40]
                if re.search(CHANGE_WORDS, after) or re.search(r"\b(difference|gap|spread|range|disparit\w*|"
                                                               r"decrease|increase|changes|drops?|dips?|swing|step)\b", after):
                    if not (kind == "hi" and m.group(1) == "most" and re.search(r"chang|increas|grew|rose|fell|declin|drop", after)):
                        continue    # "the largest increase", "the smallest gap": scored by their numbers
                if re.search(r"\b(remaining|non-zero|nonzero|other|rest|excluding|besides|apart from|after)\b",
                             low[max(0, m.start() - 40):m.end() + 40]):
                    continue    # "lowest among the remaining": a qualified extreme this scorer does not decide
                got.add(kind)
                self._total_ctx = bool(re.search(r"\b(total|overall|combined|altogether|in all|sum)\b", clause))
                local = [e for e in ents if a <= e[0] < b and e[1] not in self.years] or \
                        [e for e in ents if e[1] not in self.years]
                tracks = [k for k, v in self.tracks.items() if "first" in v]
                if kind == "hi" and m.group(1) == "most" and re.search(r"chang|increas|grew|rose|fell|declin|drop", clause):
                    self._most_change(s, local, out)
                    continue
                if not local and len(tracks) == 1:
                    yrs = [e for p, e in ents if e in self.years and a <= p < b]
                    if yrs:
                        verdict, detail = self._is(yrs[0], {x: self._at(tracks[0], x) for x in self._points(tracks[0])},
                                                   max if kind == "hi" else min, "single series")
                        out.claims.append(Claim("extreme", s[:80], verdict, detail, ("extreme", kind), yrs[0]))
                        continue
                if not local:
                    out.claims.append(Claim("extreme", s[:80], "unscored", "no subject"))
                    continue
                before = [e for e in local if e[0] < m.start()]
                subj = (before[-1] if before else min(local, key=lambda e: abs(e[0] - m.start())))[1]
                scope = [e for _, e in ents if e != subj]
                verdict, detail = self._check_extreme(subj, scope, kind)
                if verdict != "correct":
                    alt = self._other_readings(s[a:b], [e for _, e in local], ents, kind)
                    if alt:
                        verdict, detail = "correct", alt
                out.claims.append(Claim("extreme", s[:80], verdict, detail, ("extreme", kind, tuple(scope)), subj))
        return got

    def _other_readings(self, clause, local, ents, kind) -> str | None:
        """Sentences about extremes are often ambiguous. A claim counts as correct if any
        plain reading is true: another entity in the clause as the subject, a named year as
        the extreme within a named series, or the clause's number being the extreme value."""
        best = max if kind == "hi" else min
        for e in dict.fromkeys(local):
            if self._check_extreme(e, [x for _, x in ents if x != e], kind)[0] == "correct":
                return f"reading: {e} as subject"
        yrs = [e for _, e in ents if e in self.years]
        series = [e for e in local if self._track_for(e)]
        for sv in series:
            pts = {x: self._at(sv, x) for x in self._points(sv)}
            if any(y in pts and pts[y] == best(pts.values()) for y in yrs):
                return f"reading: year is {kind} within {sv}"
        nums = [self.parse_num(m) for m in NUM.finditer(clause)]
        nums = [v for v in nums if v is not None and not (1800 <= v <= 2100 and float(v).is_integer())]
        if nums:
            scopes = [[v["value"] for v in self.fs["values"]]]
            for sv in series:
                scopes.append([self._at(sv, x) for x in self._points(sv)])
            for y in yrs:
                if y in self.xs:
                    scopes.append([self.val[(y, s2)] for s2 in self.ss])
            if self.fs["type"] == "stacked_bar":
                scopes.append([c["total"] for c in self.fs["categories"].values()])
                for s2 in self.ss:
                    scopes.append([self.val[(x, s2)] for x in self.xs])
            for vals in scopes:
                target = best(vals)
                if any(abs(v - target) <= self.tol(target) for v in nums):
                    return "reading: the number is the extreme value"
        return None

    def _points(self, track):
        tr = self.tracks[track]
        return [tr["first"]["at"]] + [st["to"] for st in tr["steps"]]

    def _most_change(self, s, local, out):
        """'X changed the most': X must have the largest first-to-last change."""
        tracks = {k: abs(v["change"]) for k, v in self.tracks.items() if "first" in v}
        subj = next((e for _, e in local if e in tracks), None)
        if subj is None:
            out.claims.append(Claim("extreme", s[:80], "unscored", "change subject not found"))
            return
        verdict, detail = self._is(subj, tracks, max, "largest change")
        out.claims.append(Claim("extreme", s[:80], verdict, detail, ("extreme", "most_change"), subj))

    def _ranked(self, s, ents, out):
        """'From highest to lowest: A (..), B (..), ...': the order must match the data."""
        desc = bool(re.search(r"from (highest|largest|most)", s, re.I))
        listed = [e for _, e in ents if e in self.xs and e not in self.years]
        listed = list(dict.fromkeys(listed))
        if len(listed) < 2:
            out.claims.append(Claim("rank", s[:80], "unscored", "list not found"))
            return
        sv = self.ss[-1] if self.fs["time_along"] == "series" else self.ss[0]
        if self.fs["type"] == "stacked_bar":
            vals = {x: self.fs["categories"][x]["total"] for x in listed}
        else:
            vals = {x: self.val[(x, sv)] for x in listed}
        seq = [vals[x] for x in listed]
        ok = all((a >= b) if desc else (a <= b) for a, b in zip(seq, seq[1:]))
        out.claims.append(Claim("rank", s[:80], "correct" if ok else "wrong",
                                f"order of {len(listed)}", ("rank",), tuple(listed)))

    def _check_extreme(self, subj, scope, kind) -> tuple[str, str]:
        best = max if kind == "hi" else min
        fs, t = self.fs, self.fs["type"]
        if t == "stacked_bar" and subj in self.xs and (not [x for x in scope if x in self.ss] or self._total_ctx):
            tot = {x: fs["categories"][x]["total"] for x in self.xs}
            return self._is(subj, tot, best, "combined share")
        if subj in self.ss and [x for x in scope if x in self.xs]:      # series compared at an x
            x = [x for x in scope if x in self.xs][0]
            return self._is(subj, {sv: self.val[(x, sv)] for sv in self.ss}, best, f"at {x}")
        if subj in self.xs and [x for x in scope if x in self.ss]:      # x compared within a series
            sv = [x for x in scope if x in self.ss][0]
            if fs["time_along"] == "x" and subj in self.years:
                return self._is(subj, {x: self.val[(x, sv)] for x in self.xs}, best, f"within {sv}")
            if fs["time_along"] == "series" or t == "stacked_bar":
                return self._is(subj, {x: self.val[(x, sv)] for x in self.xs}, best, f"in {sv}")
            return self._is(subj, {x: self.val[(x, sv)] for x in self.xs}, best, f"in {sv}")
        if subj in self.xs and len(self.ss) == 1:
            return self._is(subj, {x: self.val[(x, self.ss[0])] for x in self.xs}, best, "single series")
        if subj in self.ss and len(self.ss) > 1:
            # a series called "highest" with no year: true if it holds the chart's extreme or leads at the end
            last = self.xs[-1] if fs["time_along"] == "x" else None
            overall = {sv: best(self.val[(x, sv)] for x in self.xs) for sv in self.ss}
            ok1 = self._is(subj, overall, best, "overall")[0] == "correct"
            ok2 = last is not None and self._is(subj, {sv: self.val[(last, sv)] for sv in self.ss}, best, "")[0] == "correct"
            return ("correct" if ok1 or ok2 else "wrong", "overall or at the end")
        if subj in self.xs and len(self.ss) > 1:
            overall = {x: best(self.val[(x, sv)] for sv in self.ss) for x in self.xs}
            return self._is(subj, overall, best, "overall")
        return "unscored", "scope not decidable"

    @staticmethod
    def _is(subj, table: dict, best, where) -> tuple[str, str]:
        if subj not in table:
            return "unscored", "subject not in scope"
        target = best(table.values())
        return ("correct" if table[subj] == target else "wrong",
                f"{subj}={table[subj]} vs {'max' if best is max else 'min'} {target} {where}")

    def _comparison(self, s, ents, out):
        low = s.lower()
        for m in re.finditer(r"(" + MORE[3:-3] + r"|" + LESS[3:-3] + r")\s+than\b", low):
            if re.match(r"\s+(double|twice|triple|three times|half|\d)", low[m.end():]):
                continue
            more = bool(re.fullmatch(MORE, m.group(1)))
            before = [e for p, e in ents if p < m.start() and e not in self.years]
            after = [e for p, e in ents if p > m.end() and e not in self.years]
            years = [e for _, e in ents if e in self.years]
            if not before or not after:
                out.claims.append(Claim("comparison", s[:80], "unscored", "two subjects not found"))
                continue
            a, b = before[-1], after[0]
            va, vb = self._pair(a, b, years)
            if va is None:
                out.claims.append(Claim("comparison", s[:80], "unscored", "not comparable"))
                continue
            ok = va > vb if more else va < vb
            out.claims.append(Claim("comparison", s[:80], "correct" if ok else "wrong",
                                    f"{a}={va} vs {b}={vb}", ("comparison", a, b), more))

    def _pair(self, a, b, years):
        xs, ss = self.xs, self.ss
        if a in xs and b in xs:
            sv = ss[-1] if len(ss) > 1 and self.fs["time_along"] == "series" else ss[0]
            if self.fs["type"] == "stacked_bar":
                return self.fs["categories"][a]["total"], self.fs["categories"][b]["total"]
            if years and years[-1] in ss:
                sv = years[-1]
            return self.val.get((a, sv)), self.val.get((b, sv))
        if a in ss and b in ss:
            x = next((y for y in years if y in xs), xs[-1])
            return self.val.get((x, a)), self.val.get((x, b))
        return None, None


def score(fs: dict, text: str) -> Scored:
    return Checker(fs).score(text)
