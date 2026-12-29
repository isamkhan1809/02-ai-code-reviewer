"""Re-grade saved reviews with the current judge and human-comment filter (no new reviews).

    python -m eval.rejudge --n 30
"""
from __future__ import annotations

import argparse
import json
import os

from dotenv import load_dotenv

from eval.run_eval import RAW, judge, load_tasks, location_hits
from reviewer.llm import LLM


def main():
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    grader = LLM(provider=os.getenv("JUDGE_PROVIDER"), model=os.getenv("JUDGE_MODEL"))
    for task in load_tasks(args.n, args.seed):
        for mode in ("diff_only", "diff_plus_context"):
            path = f"{RAW}/{task['task_id']}__{mode}.json"
            if not os.path.exists(path):
                continue
            rec = json.load(open(path))
            if "error" in rec:
                continue
            comments = rec["review"]["comments"]
            rec.setdefault("judge_v1", rec["judge"])
            rec["judge"] = judge(grader, task, comments)
            rec["n_human"] = len(task["human"])
            rec["location_hits"] = location_hits(task, comments)
            json.dump(rec, open(path, "w"), indent=1)
            print(f"{task['task_id']:<40} {mode:<18} caught {len({m['human'] for m in rec['judge']['matches']})}"
                  f"/{rec['n_human']} (was {len({m['human'] for m in rec['judge_v1']['matches']})})", flush=True)


if __name__ == "__main__":
    main()
