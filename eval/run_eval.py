"""Evaluate the reviewer on SWE-PRBench: "diff only" vs "diff + repo context".

    python -m eval.run_eval --n 30                 # stratified subset of the paper's eval_100 split
    python -m eval.run_eval --n 100 --resume       # the full paper split

For every PR and mode it saves the review and the judge's verdict in results/raw/, so a
crashed or interrupted run picks up where it stopped (--resume). Then:
    python -m eval.report                          # results/summary.json, results/comparison.png

Metrics
  caught %          human-flagged issues that at least one bot comment raises (LLM judge)
  location match %  human comments with a bot comment on the same file within 5 lines (no judge)
  false positives % bot comments that match no human-flagged issue (LLM judge)
  cost / PR         API price of the review tokens; $0 when the model runs locally
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import time
import traceback

from dotenv import load_dotenv

from reviewer.context import build_context
from reviewer.diff import parse_diff
from reviewer.github import checkout
from reviewer.llm import LLM
from reviewer.review import review_diff

HF = "https://huggingface.co/datasets/foundry-ai/swe-prbench/resolve/main/dataset"
DATA = "eval/data"
RAW = "results/raw"

JUDGE_SYSTEM = """You grade an AI code reviewer against the comments human reviewers left on the same \
pull request. Be strict. A bot comment MATCHES a human comment only when both describe the SAME \
specific problem in the same code (same root cause, same fix), even if worded differently. It does \
NOT match if it is merely about the same file, the same function or the same general topic, or if \
either comment is vague. Most bot comments match nothing; an empty list is a normal answer.

Reply with JSON only:
{"matches": [{"human": "<human comment id>", "bot": <bot comment index>, "shared_problem": "<the one specific problem both name>"}]}"""

VERIFY_SYSTEM = """Two code review comments on the same pull request. Answer "yes" only if they point out \
the same specific problem (a reviewer who fixed one would have fixed the other). Answer "no" if they \
are about different problems, or only share a file, function or general topic.
Reply with JSON only: {"same_problem": "yes" | "no"}"""


def substantive(c: dict) -> bool:
    """SWE-PRBench rubric: human-authored, initiating, >= 10 words, about specific code behaviour."""
    body = c.get("body", "")
    if "gstatic.com/codereviewagent" in body or body.lstrip().startswith("![") or "[bot]" in str(c.get("author", "")):
        return False  # review-bot comments that slipped into the annotations
    return c.get("is_initiating_comment", True) and len(body.split()) >= 10


def fetch(url: str, path: str) -> None:
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", path, url], check=True)


def load_tasks(n: int, seed: int) -> list[dict]:
    fetch(f"{HF}/prs.jsonl", f"{DATA}/prs.jsonl")
    fetch(f"{HF}/evals/eval_100.json", f"{DATA}/eval_100.json")
    prs = {}
    with open(f"{DATA}/prs.jsonl") as f:
        for line in f:
            d = json.loads(line)
            prs[d["task_id"]] = d
    split = json.load(open(f"{DATA}/eval_100.json"))
    ids = [t["task_id"] if isinstance(t, dict) else t for t in (split if isinstance(split, list) else split["task_ids"])]
    # stratified subset that keeps the split's 40/40/20 type mix
    by_type: dict[str, list[str]] = {}
    for t in ids:
        by_type.setdefault(prs[t]["difficulty"], []).append(t)
    rng = random.Random(seed)
    chosen = []
    for typ, lst in sorted(by_type.items()):
        rng.shuffle(lst)
        chosen += lst[: max(1, round(n * len(lst) / len(ids)))]
    chosen = chosen[:n]
    tasks = []
    for t in chosen:
        fetch(f"{HF}/annotations/{t}_human.json", f"{DATA}/annotations/{t}_human.json")
        ann = json.load(open(f"{DATA}/annotations/{t}_human.json"))
        human = [c for c in ann["comments"] if substantive(c)]
        tasks.append({**prs[t], "human": human})
    return tasks


def judge(llm: LLM, task: dict, comments: list[dict]) -> dict:
    if not comments:
        return {"matches": [], "input_tokens": 0, "output_tokens": 0}
    human = "\n".join(f"- id={c['comment_id']} {c.get('file')}:{c.get('line')} :: {c['body'][:600]}" for c in task["human"])
    bot = "\n".join(f"- index={i} {c['file']}:{c['line']} :: {c['body'][:600]}" for i, c in enumerate(comments))
    res = llm.chat(JUDGE_SYSTEM, f"## Human reviewer comments\n{human}\n\n## AI reviewer comments\n{bot}", 600)
    try:
        import re
        d = json.loads(re.search(r"\{.*\}", res.text, re.S).group(0))
        pairs = [m for m in d.get("matches", []) if isinstance(m, dict)]
    except Exception:
        pairs = []
    by_id = {c["comment_id"]: c for c in task["human"]}
    clean, tin, tout = [], res.input_tokens, res.output_tokens
    for m in pairs:
        try:
            b = int(m.get("bot"))
        except (TypeError, ValueError):
            continue
        h = by_id.get(str(m.get("human")))
        if h is None or not 0 <= b < len(comments):
            continue
        # second, pairwise check: small judges over-match when shown many comments at once
        v = llm.chat(VERIFY_SYSTEM, f"Human reviewer ({h.get('file')}:{h.get('line')}):\n{h['body'][:800]}\n\n"
                                    f"AI reviewer ({comments[b]['file']}:{comments[b]['line']}):\n{comments[b]['body'][:800]}", 50)
        tin, tout = tin + v.input_tokens, tout + v.output_tokens
        if '"yes"' in v.text.lower():
            clean.append({"human": h["comment_id"], "bot": b, "shared_problem": str(m.get("shared_problem", ""))[:200]})
    return {"matches": clean, "input_tokens": tin, "output_tokens": tout}


def location_hits(task: dict, comments: list[dict], window: int = 5) -> int:
    hits = 0
    for h in task["human"]:
        if any(c["file"] == h.get("file") and h.get("line") is not None and abs(c["line"] - int(h["line"])) <= window
               for c in comments):
            hits += 1
    return hits


def main():
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--budget", type=int, default=6000, help="context token budget")
    ap.add_argument("--modes", default="diff_only,diff_plus_context")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--repos", default=os.path.expanduser("~/.cache/ai-reviewer-eval-repos"))
    args = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)

    reviewer, grader = LLM(), LLM(provider=os.getenv("JUDGE_PROVIDER"), model=os.getenv("JUDGE_MODEL"))
    tasks = load_tasks(args.n, args.seed)
    print(f"{len(tasks)} PRs · reviewer={reviewer.provider}:{reviewer.model} · judge={grader.provider}:{grader.model}")
    for i, task in enumerate(tasks, 1):
        for mode in args.modes.split(","):
            out = f"{RAW}/{task['task_id']}__{mode}.json"
            if args.resume and os.path.exists(out):
                continue
            t0 = time.time()
            try:
                context, stats = None, None
                if mode == "diff_plus_context":
                    dest = os.path.join(args.repos, task["repo"].replace("/", "__"))
                    checkout(task["repo"], task["head_commit"], dest)
                    context, stats = build_context(dest, parse_diff(task["diff_patch"]), args.budget)
                rv = review_diff(reviewer, task["diff_patch"], title=task.get("title", ""), body=task.get("description") or "",
                                 context=context, context_stats=stats)
                comments = rv.to_dict()["comments"]
                verdict = judge(grader, task, comments)
                rec = {"task_id": task["task_id"], "repo": task["repo"], "difficulty": task["difficulty"],
                       "language": task["language"], "mode": mode, "n_human": len(task["human"]),
                       "review": rv.to_dict(), "judge": verdict,
                       "location_hits": location_hits(task, comments),
                       "wall_seconds": round(time.time() - t0, 1)}
            except Exception as e:  # keep going; record the failure
                rec = {"task_id": task["task_id"], "mode": mode, "error": f"{type(e).__name__}: {e}",
                       "trace": traceback.format_exc()[-1500:]}
            with open(out, "w") as f:
                json.dump(rec, f, indent=1)
            matched = len({m["human"] for m in rec.get("judge", {}).get("matches", [])})
            print(f"[{i}/{len(tasks)}] {task['task_id']:<40} {mode:<18} "
                  f"{'ERR ' + rec['error'][:60] if 'error' in rec else f'{len(rec['review']['comments'])} comments, caught {matched}/{rec['n_human']}'}"
                  f"  ({time.time() - t0:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
