"""
run_models.py: run the AI conditions on a set of charts through an OpenAI-compatible API.

Conditions (protocol section 4):
  A1  chart image                          -> model describes
  A2  data table (+ title, axes, unit)     -> model describes
  A3  image + data table                   -> model describes
  A4  facts computed by the rules          -> model rephrases (number check afterwards)

Every model gets the same frozen prompt (eval/prompts/). Each (chart, condition, model)
runs N times at the same temperature, so run-to-run consistency can be measured.
Output: one JSON line per description in <out>/descriptions.jsonl, with time, token
counts and the exact prompt hash. Finished lines are skipped on restart.

The API key is read from a key file or environment variable and never printed or saved.

Usage:
  python eval/runners/run_models.py --split dev --runs 1 --models a,b --conditions A1,A2 \\
      --base-url https://.../v1 --key-file ~/.secrets/x.key --out eval/outputs/dev
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CH = ROOT / "eval" / "charts"
PROMPT = (ROOT / "eval" / "prompts" / "describe_v1.txt").read_text(encoding="utf-8").strip()
REPHRASE = (ROOT / "eval" / "prompts" / "rephrase_v1.txt").read_text(encoding="utf-8").strip()
THINK = re.compile(r"<think>.*?</think>", re.S)


def table(cid: str) -> str:
    spec = json.loads((CH / cid / "spec.json").read_text(encoding="utf-8"))
    with (CH / cid / "data.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    xs = list(dict.fromkeys(r["x"] for r in rows))
    ss = list(dict.fromkeys(r["series"] for r in rows))
    val = {(r["x"], r["series"]): r["value"] for r in rows}
    lines = [f"Chart type: {spec['type'].replace('_', ' ')} chart",
             f"Title: {spec['title']}",
             f"X axis: {spec['x_label']}", f"Y axis: {spec['y_label']}",
             "", "| " + spec["x_label"] + " | " + " | ".join(ss) + " |",
             "|" + "---|" * (len(ss) + 1)]
    lines += ["| " + x + " | " + " | ".join(val[(x, s)] for s in ss) + " |" for x in xs]
    return "\n".join(lines)


def image_b64(cid: str) -> str:
    return base64.b64encode((CH / cid / "chart.png").read_bytes()).decode()


def rule_text(cid: str, rules: dict) -> str:
    return rules[cid]


def messages(cond: str, cid: str, rules: dict):
    if cond == "A1":
        content = [{"type": "text", "text": PROMPT},
                   {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_b64(cid)}"}}]
    elif cond == "A2":
        content = PROMPT + "\n\nThe chart's data:\n\n" + table(cid)
    elif cond == "A3":
        content = [{"type": "text", "text": PROMPT + "\n\nThe chart's data:\n\n" + table(cid)},
                   {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_b64(cid)}"}}]
    elif cond == "A4":
        content = REPHRASE + "\n" + rule_text(cid, rules)
    else:
        raise ValueError(cond)
    return [{"role": "user", "content": content}]


class Client:
    def __init__(self, base_url: str, key: str, template_kwargs: dict | None):
        self.base, self.key, self.tk = base_url.rstrip("/"), key, template_kwargs

    def chat(self, model, msgs, temperature, max_tokens):
        payload = {"model": model, "messages": msgs, "temperature": temperature, "max_tokens": max_tokens}
        if self.tk:
            payload["chat_template_kwargs"] = self.tk
        req = urllib.request.Request(self.base + "/chat/completions", data=json.dumps(payload).encode(),
                                     headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
        for attempt in range(6):
            try:
                t0 = time.perf_counter()
                with urllib.request.urlopen(req, timeout=300) as r:
                    res = json.load(r)
                return res, time.perf_counter() - t0
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and attempt < 5:
                    time.sleep(5 * 2 ** attempt)
                    continue
                raise
            except (urllib.error.URLError, TimeoutError):
                if attempt < 5:
                    time.sleep(5 * 2 ** attempt)
                    continue
                raise


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["dev", "test"], required=True)
    ap.add_argument("--models", required=True)
    ap.add_argument("--vision-models", default="", help="models that also get A1 and A3")
    ap.add_argument("--conditions", default="A1,A2,A3,A4")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--max-tokens", type=int, default=1500)
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--key-file")
    ap.add_argument("--key-env", default="LLM_API_KEY")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    key = Path(os.path.expanduser(a.key_file)).read_text().strip() if a.key_file else os.environ[a.key_env]
    client = Client(a.base_url, key, {"enable_thinking": False})
    split = json.loads((CH / "split.json").read_text(encoding="utf-8"))
    charts = split[a.split]
    rules = {json.loads(l)["chart"]: json.loads(l)["text"]
             for l in (ROOT / "eval" / "outputs" / "R" / "descriptions.jsonl").read_text(encoding="utf-8").splitlines() if l}
    vision = set(filter(None, a.vision_models.split(",")))
    conds = a.conditions.split(",")
    phash = hashlib.sha256((PROMPT + "\n" + REPHRASE).encode()).hexdigest()[:12]

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "descriptions.jsonl"
    done = set()
    if path.exists():
        for l in path.read_text(encoding="utf-8").splitlines():
            d = json.loads(l)
            if d.get("status") == "ok":
                done.add((d["chart"], d["condition"], d["model"], d["run"]))
    jobs = [(c, cond, m, r) for m in a.models.split(",") for cond in conds
            if cond in ("A2", "A4") or m in vision
            for c in charts for r in range(1, a.runs + 1) if (c, cond, m, r) not in done]
    print(f"{len(jobs)} descriptions to make ({len(done)} already done)", flush=True)
    lock = threading.Lock()

    def one(job):
        c, cond, m, r = job
        row = {"chart": c, "condition": cond, "model": m, "run": r, "temperature": a.temperature,
               "prompt_hash": phash, "split": a.split}
        try:
            res, secs = client.chat(m, messages(cond, c, rules), a.temperature, a.max_tokens)
            msg = res["choices"][0]["message"]
            text = THINK.sub("", msg.get("content") or "").strip()
            row.update(status="ok" if text else "empty", text=text, seconds=round(secs, 2),
                       usage=res.get("usage"), finish=res["choices"][0].get("finish_reason"))
        except Exception as e:
            row.update(status="error", text="", error=f"{type(e).__name__} {getattr(e, 'code', '')}".strip())
        with lock, path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row

    n = 0
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        for f in as_completed([pool.submit(one, j) for j in jobs]):
            n += 1
            if n % 100 == 0 or n == len(jobs):
                print(f"  {n}/{len(jobs)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
