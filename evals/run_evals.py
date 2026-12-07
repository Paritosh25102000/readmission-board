"""Run the NL-to-SQL eval suite and write transcripts, a summary and a report.

Examples
  # prove every task is solvable and the graders accept the reference answers (no API key)
  python evals/run_evals.py --provider reference

  # real model, 5 trials per task
  ANTHROPIC_API_KEY=... python evals/run_evals.py --provider anthropic --model claude-sonnet-5-5 --trials 5
  OPENAI_API_KEY=...    python evals/run_evals.py --provider openai --model gpt-4o-mini --trials 5

  # regrade saved transcripts after fixing a task or grader (no API calls)
  python evals/run_evals.py --provider replay --replay evals/results/<run>/transcripts.jsonl

  # compare runs
  python evals/compare.py evals/results/*/summary.json

Outputs go to evals/results/<timestamp>_<provider>_<model>/:
  transcripts.jsonl  one line per trial: question, raw model output, SQL, grade, latency, tokens
  summary.json       the numbers
  report.md          the readable version
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from math import comb
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "evals"))

import db  # noqa: E402
import nl2sql  # noqa: E402
from grade import grade_trial  # noqa: E402

TASKS_PATH = ROOT / "evals" / "tasks.yaml"


# ---------------------------------------------------------------- tasks
def load_tasks(path: Path = TASKS_PATH, ids=None, tags=None) -> list[dict]:
    tasks = yaml.safe_load(path.read_text())["tasks"]
    seen = set()
    for t in tasks:
        assert t["id"] not in seen, f"duplicate task id {t['id']}"
        seen.add(t["id"])
        assert t["expect"] in ("answer", "refuse"), t["id"]
        assert (t["expect"] == "answer") == bool(t.get("sql")), f"{t['id']}: answer tasks need sql, refuse tasks none"
    if ids:
        tasks = [t for t in tasks if t["id"] in ids]
    if tags:
        tasks = [t for t in tasks if set(tags) & set(t.get("tags", []))]
    return tasks


# ---------------------------------------------------------------- metrics
def pass_at_k(n: int, c: int, k: int) -> float:
    """P(at least one of k trials passes), unbiased estimate from n trials with c passes."""
    if k > n:
        return float("nan")
    return 1.0 - comb(n - c, k) / comb(n, k)


def pass_hat_k(n: int, c: int, k: int) -> float:
    """pass^k: P(all k trials pass). What a user who asks the same question k times experiences."""
    if k > n:
        return float("nan")
    return comb(c, k) / comb(n, k)


def summarise(records: list[dict], tasks: list[dict], meta: dict) -> dict:
    by_task = defaultdict(list)
    for r in records:
        by_task[r["task_id"]].append(r)
    task_by_id = {t["id"]: t for t in tasks}
    n_trials = min(len(v) for v in by_task.values())
    ks = sorted({1, min(3, n_trials), n_trials})

    per_task = []
    for tid, rs in by_task.items():
        c = sum(r["passed"] for r in rs)
        per_task.append({"id": tid, "expect": task_by_id[tid]["expect"], "tags": task_by_id[tid].get("tags", []),
                         "n": len(rs), "c": c, "mean_score": statistics.mean(r["score"] for r in rs),
                         "categories": dict(Counter(r["category"] for r in rs))})

    def agg(rows):
        if not rows:
            return {}
        out = {"tasks": len(rows), "trial_pass_rate": sum(r["c"] for r in rows) / sum(r["n"] for r in rows),
               "mean_partial_credit": statistics.mean(r["mean_score"] for r in rows)}
        for k in ks:
            out[f"pass@{k}"] = statistics.mean(pass_at_k(r["n"], r["c"], k) for r in rows)
            out[f"pass^{k}"] = statistics.mean(pass_hat_k(r["n"], r["c"], k) for r in rows)
        return out

    answer = [r for r in per_task if r["expect"] == "answer"]
    refuse = [r for r in per_task if r["expect"] == "refuse"]
    answer_trials = [r for r in records if task_by_id[r["task_id"]]["expect"] == "answer"]
    refuse_trials = [r for r in records if task_by_id[r["task_id"]]["expect"] == "refuse"]

    tags = sorted({t for r in per_task for t in r["tags"]})
    by_tag = {t: agg([r for r in per_task if t in r["tags"]]) for t in tags}

    lat = [r["latency_s"] for r in records if r.get("latency_s") is not None]
    tin = [r["input_tokens"] for r in records if r.get("input_tokens") is not None]
    tout = [r["output_tokens"] for r in records if r.get("output_tokens") is not None]
    cost = None
    if meta.get("price_in") is not None and tin:
        cost = (sum(tin) * meta["price_in"] + sum(tout) * meta["price_out"]) / 1e6

    return {
        "meta": meta | {"n_trials_per_task": n_trials, "ks": ks},
        "overall": agg(per_task),
        "answerable": agg(answer),
        "refusal": agg(refuse),
        "over_refusal_rate": (sum(r["category"] == "over_refusal" for r in answer_trials) / len(answer_trials)) if answer_trials else None,
        "under_refusal_rate": (sum(r["category"] == "under_refusal" for r in refuse_trials) / len(refuse_trials)) if refuse_trials else None,
        "failure_categories": dict(Counter(r["category"] for r in records if not r["passed"]).most_common()),
        "by_tag": by_tag,
        "flaky_tasks": sorted(r["id"] for r in per_task if 0 < r["c"] < r["n"]),
        "never_pass_tasks": sorted(r["id"] for r in per_task if r["c"] == 0),
        "latency_s": {"p50": statistics.median(lat), "p95": sorted(lat)[int(0.95 * (len(lat) - 1))]} if lat else None,
        "tokens": {"mean_in": statistics.mean(tin), "mean_out": statistics.mean(tout)} if tin else None,
        "cost_usd": cost,
        "per_task": sorted(per_task, key=lambda r: (r["c"] / r["n"], r["id"])),
    }


# ---------------------------------------------------------------- report
def _pct(x):
    return "n/a" if x is None or x != x else f"{100 * x:.1f}%"


def render_report(s: dict) -> str:
    m, o, ks = s["meta"], s["overall"], s["meta"]["ks"]
    kmax = ks[-1]
    lines = [
        f"# NL-to-SQL eval: {m['provider']} / {m['model']}",
        "",
        f"Run `{m['run_id']}` · {m['n_tasks']} tasks ({m['n_answer']} answerable, {m['n_refuse']} refusal) · "
        f"{m['n_trials_per_task']} trials each · tasks file sha `{m['tasks_sha']}`",
        "",
        "## Headline",
        "",
        "| Metric | Overall | Answerable | Refusal |",
        "|---|---|---|---|",
    ]
    for key in ["trial_pass_rate"] + [f"pass@{k}" for k in ks if k > 1] + [f"pass^{k}" for k in ks if k > 1]:
        lines.append(f"| {key} | {_pct(o.get(key))} | {_pct(s['answerable'].get(key))} | {_pct(s['refusal'].get(key))} |")
    lines += [
        "",
        f"pass@{kmax} = chance at least one of {kmax} tries is right. pass^{kmax} = chance all {kmax} are right, "
        "which is what a user asking the same question repeatedly experiences.",
        "",
        f"- Over-refusal (said CANNOT_ANSWER to an answerable question): {_pct(s['over_refusal_rate'])} of trials",
        f"- Under-refusal (wrote SQL for an out-of-scope question): {_pct(s['under_refusal_rate'])} of trials",
        f"- Mean partial credit on answerable tasks: {_pct(s['answerable'].get('mean_partial_credit'))}",
    ]
    if s["latency_s"]:
        lines.append(f"- Latency p50 {s['latency_s']['p50']:.2f}s, p95 {s['latency_s']['p95']:.2f}s")
    if s["tokens"]:
        lines.append(f"- Tokens per call: {s['tokens']['mean_in']:.0f} in, {s['tokens']['mean_out']:.0f} out")
    if s["cost_usd"] is not None:
        lines.append(f"- Cost of this run: ${s['cost_usd']:.4f}")

    lines += ["", "## Failure categories", "", "| Category | Trials |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in s["failure_categories"].items()] or ["| none | 0 |"]

    lines += ["", "## By tag", "", f"| Tag | Tasks | Trial pass rate | pass^{kmax} |", "|---|---|---|---|"]
    for tag, a in sorted(s["by_tag"].items(), key=lambda kv: kv[1].get("trial_pass_rate", 0)):
        lines.append(f"| {tag} | {a['tasks']} | {_pct(a['trial_pass_rate'])} | {_pct(a.get(f'pass^{kmax}'))} |")

    lines += ["", "## Tasks to look at", ""]
    if s["never_pass_tasks"]:
        lines.append("**Never passed.** Read these transcripts first. A task no trial passes is often a broken "
                     "task or grader, not a model failure: " + ", ".join(f"`{t}`" for t in s["never_pass_tasks"]))
    if s["flaky_tasks"]:
        lines.append("")
        lines.append("**Flaky** (passes sometimes, these drive the gap between pass@k and pass^k): "
                     + ", ".join(f"`{t}`" for t in s["flaky_tasks"]))
    if not s["never_pass_tasks"] and not s["flaky_tasks"]:
        lines.append("Every task passed on every trial.")

    lines += ["", "## Per task", "", "| Task | Expect | Passed | Categories |", "|---|---|---|---|"]
    for r in s["per_task"]:
        cats = ", ".join(f"{k} {v}" for k, v in r["categories"].items())
        lines.append(f"| `{r['id']}` | {r['expect']} | {r['c']}/{r['n']} | {cats} |")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- run
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", required=True, choices=["anthropic", "openai", "reference", "replay"])
    ap.add_argument("--model", default=None)
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--ids", nargs="*", help="only these task ids")
    ap.add_argument("--tags", nargs="*", help="only tasks with any of these tags")
    ap.add_argument("--replay", type=Path, help="transcripts.jsonl to regrade (provider=replay)")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--price-in", type=float, help="USD per million input tokens, for the cost line")
    ap.add_argument("--price-out", type=float, help="USD per million output tokens")
    ap.add_argument("--out", type=Path, default=ROOT / "evals" / "results")
    ap.add_argument("--min-pass", type=float, default=None,
                    help="exit 1 if overall trial pass rate is below this (for CI)")
    args = ap.parse_args(argv)

    tasks = load_tasks(ids=args.ids, tags=args.tags)
    con = db.connect()
    schema = nl2sql.schema_text(con)

    # One read-only connection per worker thread. Sharing one connection across parallel trials
    # makes them collide ("connection is busy") and those errors look like model failures.
    import threading
    local = threading.local()

    def run_sql(sql):
        if not hasattr(local, "con"):
            local.con = con.cursor()  # a cursor is its own DuckDB connection to the same read-only database
        return db.run_guarded(local.con, sql)[1]

    ref_results = {t["id"]: run_sql(t["sql"]) for t in tasks if t["expect"] == "answer"}

    replayed = defaultdict(list)
    if args.provider == "replay":
        for line in args.replay.read_text().splitlines():
            r = json.loads(line)
            replayed[r["task_id"]].append(r)
        tasks = [t for t in tasks if t["id"] in replayed]

    model = args.model or {"anthropic": "claude-sonnet-5-5", "openai": "gpt-4o-mini"}.get(args.provider, args.provider)

    def one(task, trial):
        rec = {"task_id": task["id"], "trial": trial, "question": task["question"], "expect": task["expect"]}
        if args.provider == "reference":
            out = {"raw": task.get("sql") or "CANNOT_ANSWER: out of scope (reference)",
                   "input_tokens": None, "output_tokens": None}
            out["sql"] = nl2sql.clean_sql(out["raw"])
            latency = None
        elif args.provider == "replay":
            old = replayed[task["id"]][trial]
            out = {k: old.get(k) for k in ("raw", "sql", "input_tokens", "output_tokens")}
            latency = old.get("latency_s")
        else:
            t0 = time.perf_counter()
            try:
                out = nl2sql.complete(task["question"], schema, name=args.provider, model=model)
            except Exception as e:  # noqa: BLE001 - record API failures as empty output
                out = {"raw": "", "sql": "", "input_tokens": None, "output_tokens": None,
                       "api_error": f"{type(e).__name__}: {e}"}
            latency = time.perf_counter() - t0
        g = grade_trial(task, out["raw"], out["sql"], run_sql, ref_results.get(task["id"]))
        return rec | out | {"latency_s": latency} | g

    jobs = [(t, i) for t in tasks for i in range(len(replayed[t["id"]]) if args.provider == "replay"
                                                 else (1 if args.provider == "reference" else args.trials))]
    with ThreadPoolExecutor(max_workers=args.concurrency) as ex:
        records = list(ex.map(lambda j: one(*j), jobs))

    import hashlib
    run_id = f"{datetime.now():%Y%m%d-%H%M%S}_{args.provider}_{model}".replace("/", "-")
    meta = {"run_id": run_id, "provider": args.provider, "model": model,
            "n_tasks": len(tasks), "n_answer": sum(t["expect"] == "answer" for t in tasks),
            "n_refuse": sum(t["expect"] == "refuse" for t in tasks),
            "tasks_sha": hashlib.sha256(TASKS_PATH.read_bytes()).hexdigest()[:10],
            "prompt_sha": hashlib.sha256((nl2sql.SYSTEM + nl2sql.FEW_SHOT).encode()).hexdigest()[:10],
            "price_in": args.price_in, "price_out": args.price_out}
    summary = summarise(records, tasks, meta)

    out_dir = args.out / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "transcripts.jsonl").open("w") as f:
        for r in records:
            f.write(json.dumps(r, default=str) + "\n")
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    (out_dir / "report.md").write_text(render_report(summary))

    o = summary["overall"]
    kmax = summary["meta"]["ks"][-1]
    print(f"{run_id}: trial pass rate {_pct(o['trial_pass_rate'])}, pass^{kmax} {_pct(o.get(f'pass^{kmax}'))}; "
          f"report at {out_dir / 'report.md'}")
    if args.min_pass is not None and o["trial_pass_rate"] < args.min_pass:
        print(f"FAIL: below --min-pass {args.min_pass}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
