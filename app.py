"""The GitHub App: wakes up when a pull request opens, reviews it, posts line comments.

    uvicorn app:app --port 3000
    npx smee-client --url https://smee.io/<your-channel> --target http://localhost:3000/webhook

Needs in .env: GITHUB_APP_ID, GITHUB_PRIVATE_KEY_PATH, GITHUB_WEBHOOK_SECRET (see README).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import tempfile

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request

from reviewer.context import build_context
from reviewer.diff import parse_diff
from reviewer.github import GitHub, checkout, installation_token
from reviewer.llm import LLM
from reviewer.review import review_diff

load_dotenv()
log = logging.getLogger("reviewer")
logging.basicConfig(level=logging.INFO)
app = FastAPI(title="AI code reviewer")

USE_CONTEXT = os.getenv("REVIEW_WITH_CONTEXT", "1") == "1"
CONTEXT_BUDGET = int(os.getenv("CONTEXT_BUDGET_TOKENS", "6000"))
WORKDIR = os.getenv("REVIEW_WORKDIR", os.path.join(tempfile.gettempdir(), "ai-reviewer-repos"))


def verify(secret: str, payload: bytes, signature: str | None) -> bool:
    if not signature:
        return False
    digest = "sha256=" + hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, signature)


def review_pull_request(repo: str, number: int, installation_id: int) -> None:
    with open(os.environ["GITHUB_PRIVATE_KEY_PATH"]) as f:
        key = f.read()
    token = installation_token(os.environ["GITHUB_APP_ID"], key, installation_id)
    gh = GitHub(token)
    pr = gh.pr(repo, number)
    diff = gh.pr_diff(repo, number)
    head = pr["head"]["sha"]
    context, stats = None, None
    if USE_CONTEXT:
        dest = os.path.join(WORKDIR, repo.replace("/", "__"))
        checkout(pr["head"]["repo"]["full_name"] if pr["head"].get("repo") else repo, head, dest, token)
        related = gh.related_prs(repo, pr["title"], number)
        context, stats = build_context(dest, parse_diff(diff), CONTEXT_BUDGET, related)
    rv = review_diff(LLM(), diff, pr["title"], pr.get("body") or "", context, stats)
    log.info("PR %s#%s: %d comments, %d in / %d out tokens, %.1fs, $%.4f", repo, number, len(rv.comments),
             rv.llm.input_tokens, rv.llm.output_tokens, rv.llm.seconds, rv.llm.cost_usd)
    summary = (f"AI review ({rv.llm.model}{', with repo context' if context else ', diff only'}): "
               f"{len(rv.comments)} comment(s).")
    if rv.comments:
        gh.post_review(repo, number, head, rv.comments, summary)


@app.post("/webhook")
async def webhook(request: Request, background: BackgroundTasks,
                  x_github_event: str = Header(None), x_hub_signature_256: str = Header(None)):
    payload = await request.body()
    if not verify(os.environ["GITHUB_WEBHOOK_SECRET"], payload, x_hub_signature_256):
        raise HTTPException(401, "bad signature")
    data = await request.json()
    if x_github_event == "pull_request" and data.get("action") in {"opened", "reopened", "synchronize", "ready_for_review"}:
        if data["pull_request"].get("draft"):
            return {"skipped": "draft"}
        background.add_task(review_pull_request, data["repository"]["full_name"],
                            data["pull_request"]["number"], data["installation"]["id"])
        return {"queued": True}
    return {"ignored": x_github_event}


@app.get("/health")
def health():
    return {"ok": True}
