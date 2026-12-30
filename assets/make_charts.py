"""Animated SVG charts for the README, from results/summary.json.

    python assets/make_charts.py   ->  assets/eval.svg, assets/stats.svg
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from svgchart import MUTED, PALETTE, grouped_vbars, stat_cards, svg, text  # noqa: E402


def main():
    s = json.load(open("results/summary.json"))
    a, c = s["modes"]["diff_only"], s["modes"]["diff_plus_context"]
    W = 960
    body = [text(24, 34, f"SWE-PRBench · {s['paired_prs']} real PRs · {s['model']} (local) · strict judge", 16, weight="bold")]
    body += grouped_vbars(16, 52, 560, 340,
                          [("issues caught", [a["caught_pct"], c["caught_pct"]]),
                           ("location match", [a["location_match_pct"], c["location_match_pct"]]),
                           ("false positives", [a["false_positive_pct"], c["false_positive_pct"]])],
                          ["diff only", "diff + context"], [PALETTE[1], PALETTE[0]], ymax=110)
    body += grouped_vbars(592, 52, 352, 340,
                          [("paper min", [15]), ("paper max", [31]), ("ours", [a["caught_pct"]]),
                           ("ours+ctx", [c["caught_pct"]])],
                          [""], ["#475569", "#64748b", PALETTE[1], PALETTE[0]], title="caught % vs the paper",
                          ymax=40, delay=1.0)
    open("assets/eval.svg", "w").write(svg(W, 410, body, "Diff only vs diff plus repo context"))

    cards = [(f"{a['caught_pct']:g}%", "caught, diff only"),
             (f"{c['caught_pct']:g}%", "caught, + context"),
             (f"{a['comments_per_pr']:.1f}", "comments / PR"),
             ("$0", "cost / PR (local)"),
             (f"${c['claude-haiku-5-5_cost_per_pr_usd']:.4f}", "/ PR at Haiku prices")]
    open("assets/stats.svg", "w").write(svg(960, 102, stat_cards(12, 12, 936, cards), "Eval summary"))
    print("assets/eval.svg assets/stats.svg")


if __name__ == "__main__":
    main()
