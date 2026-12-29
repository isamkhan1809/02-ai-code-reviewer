"""Summarise results/raw/*.json into results/summary.json and results/comparison.png."""
from __future__ import annotations

import glob
import json
from collections import defaultdict

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from reviewer.llm import PRICES

PRICE_MODEL = "claude-haiku-5-5"  # what the same tokens would cost on a hosted API


def summarise(recs: list[dict]) -> dict:
    ok = [r for r in recs if "error" not in r]
    human = sum(r["n_human"] for r in ok)
    caught = sum(len({m["human"] for m in r["judge"]["matches"]}) for r in ok)
    loc = sum(r["location_hits"] for r in ok)
    bot = sum(len(r["review"]["comments"]) for r in ok)
    matched_bot = sum(len({m["bot"] for m in r["judge"]["matches"]}) for r in ok)
    tin = sum(r["review"]["input_tokens"] for r in ok)
    tout = sum(r["review"]["output_tokens"] for r in ok)
    p = PRICES[PRICE_MODEL]
    n = max(1, len(ok))
    return {
        "prs": len(ok), "errors": len(recs) - len(ok), "human_comments": human, "bot_comments": bot,
        "caught_pct": round(100 * caught / max(1, human), 1),
        "location_match_pct": round(100 * loc / max(1, human), 1),
        "false_positive_pct": round(100 * (bot - matched_bot) / max(1, bot), 1),
        "comments_per_pr": round(bot / n, 2),
        "input_tokens_per_pr": round(tin / n), "output_tokens_per_pr": round(tout / n),
        "seconds_per_pr": round(sum(r["review"]["seconds"] for r in ok) / n, 1),
        "local_cost_per_pr_usd": 0.0,
        f"{PRICE_MODEL}_cost_per_pr_usd": round((tin * p[0] + tout * p[1]) / 1e6 / n, 5),
    }


def main():
    recs = [json.load(open(f)) for f in sorted(glob.glob("results/raw/*.json"))]
    by_mode = defaultdict(list)
    for r in recs:
        by_mode[r["mode"]].append(r)
    # only compare PRs that succeeded in every mode
    good = set.intersection(*[{r["task_id"] for r in rs if "error" not in r} for rs in by_mode.values()])
    summary = {"model": next((r["review"]["model"] for r in recs if "review" in r), "?"),
               "paired_prs": len(good), "modes": {}, "by_difficulty": {}}
    for mode, rs in by_mode.items():
        summary["modes"][mode] = summarise([r for r in rs if r["task_id"] in good])
        summary["modes"][mode]["errors"] = sum("error" in r for r in rs)
        for d in sorted({r.get("difficulty") for r in rs if r.get("difficulty")}):
            sub = [r for r in rs if r["task_id"] in good and r.get("difficulty") == d]
            if sub:
                summary["by_difficulty"].setdefault(d, {})[mode] = summarise(sub)["caught_pct"]
    json.dump(summary, open("results/summary.json", "w"), indent=2)
    print(json.dumps(summary, indent=2))

    modes = list(summary["modes"])
    labels = {"diff_only": "diff only", "diff_plus_context": "diff + repo context"}
    metrics = [("caught_pct", "issues caught %"), ("location_match_pct", "location match %"),
               ("false_positive_pct", "false positives %")]
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), gridspec_kw={"width_ratios": [3, 2]})
    w = 0.38
    colors = ["#9aa4b2", "#2a6fdb"]
    for j, m in enumerate(modes):
        vals = [summary["modes"][m][k] for k, _ in metrics]
        bars = axes[0].bar([i + (j - 0.5) * w for i in range(len(metrics))], vals, w, label=labels.get(m, m), color=colors[j % 2])
        axes[0].bar_label(bars, fmt="%.1f", fontsize=9)
    axes[0].set_xticks(range(len(metrics)), [t for _, t in metrics])
    axes[0].set_title(f"SWE-PRBench, {summary['paired_prs']} PRs · {summary['model']}")
    axes[0].legend()
    diffs = list(summary["by_difficulty"])
    for j, m in enumerate(modes):
        vals = [summary["by_difficulty"][d].get(m, 0) for d in diffs]
        bars = axes[1].bar([i + (j - 0.5) * w for i in range(len(diffs))], vals, w, color=colors[j % 2], label=labels.get(m, m))
        axes[1].bar_label(bars, fmt="%.0f", fontsize=9)
    axes[1].set_xticks(range(len(diffs)), [d.split("_")[1] for d in diffs])
    axes[1].set_title("caught % by issue type")
    for ax in axes:
        ax.grid(axis="y", alpha=0.3)
        ax.set_axisbelow(True)
    fig.tight_layout()
    fig.savefig("results/comparison.png", dpi=150)
    print("results/comparison.png")


if __name__ == "__main__":
    main()
