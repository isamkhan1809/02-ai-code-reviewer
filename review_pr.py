"""Review any public PR from the command line, without installing the App.

    python review_pr.py owner/repo 123                 # prints comments (dry run)
    python review_pr.py owner/repo 123 --diff-only
    python review_pr.py owner/repo 123 --post          # posts the review with your own token

Uses GITHUB_TOKEN from the environment or `gh auth token` for reading (and posting with --post).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import tempfile

from dotenv import load_dotenv

from reviewer.context import build_context
from reviewer.diff import parse_diff
from reviewer.github import GitHub, checkout
from reviewer.llm import LLM
from reviewer.review import review_diff


def token() -> str:
    t = os.getenv("GITHUB_TOKEN")
    if t:
        return t
    return subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True).stdout.strip()


def main():
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("repo")
    ap.add_argument("number", type=int)
    ap.add_argument("--diff-only", action="store_true")
    ap.add_argument("--budget", type=int, default=6000)
    ap.add_argument("--post", action="store_true")
    a = ap.parse_args()

    gh = GitHub(token())
    pr = gh.pr(a.repo, a.number)
    diff = gh.pr_diff(a.repo, a.number)
    context, stats = None, None
    if not a.diff_only:
        dest = os.path.join(tempfile.gettempdir(), "ai-reviewer-repos", a.repo.replace("/", "__"))
        checkout(pr["head"]["repo"]["full_name"] if pr["head"].get("repo") else a.repo, pr["head"]["sha"], dest)
        context, stats = build_context(dest, parse_diff(diff), a.budget, gh.related_prs(a.repo, pr["title"], a.number))
        print(f"context: {stats}")
    rv = review_diff(LLM(), diff, pr["title"], pr.get("body") or "", context, stats)
    for c in rv.comments:
        print(f"{c.file}:{c.line} [{c.severity}] {c.body}")
    print(f"\n{len(rv.comments)} comments · {rv.llm.input_tokens} in / {rv.llm.output_tokens} out tokens · "
          f"{rv.llm.seconds:.1f}s · ${rv.llm.cost_usd:.4f} ({rv.llm.model})")
    if a.post and rv.comments:
        gh.post_review(a.repo, a.number, pr["head"]["sha"], rv.comments, "AI review")
        print("posted")


if __name__ == "__main__":
    main()
