"""GitHub helpers: App auth (JWT -> installation token), PR data, posting a review, repo checkout."""
from __future__ import annotations

import os
import shutil
import subprocess
import time

import httpx
import jwt

API = "https://api.github.com"


def app_jwt(app_id: str, private_key_pem: str) -> str:
    now = int(time.time())
    return jwt.encode({"iat": now - 60, "exp": now + 540, "iss": app_id}, private_key_pem, algorithm="RS256")


def installation_token(app_id: str, private_key_pem: str, installation_id: int) -> str:
    r = httpx.post(f"{API}/app/installations/{installation_id}/access_tokens",
                   headers={"Authorization": f"Bearer {app_jwt(app_id, private_key_pem)}",
                            "Accept": "application/vnd.github+json"})
    r.raise_for_status()
    return r.json()["token"]


class GitHub:
    def __init__(self, token: str):
        self.token = token
        self.http = httpx.Client(base_url=API, timeout=60, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"})

    def pr(self, repo: str, number: int) -> dict:
        r = self.http.get(f"/repos/{repo}/pulls/{number}")
        r.raise_for_status()
        return r.json()

    def pr_diff(self, repo: str, number: int) -> str:
        r = self.http.get(f"/repos/{repo}/pulls/{number}", headers={"Accept": "application/vnd.github.diff"})
        r.raise_for_status()
        return r.text

    def related_prs(self, repo: str, title: str, exclude: int, k: int = 2) -> list[str]:
        """Closed PRs whose titles share words with this one (GitHub search)."""
        words = [w for w in title.split() if len(w) > 3][:5]
        if not words:
            return []
        q = f"repo:{repo} is:pr is:merged " + " ".join(words)
        r = self.http.get("/search/issues", params={"q": q, "per_page": k + 1})
        if r.status_code != 200:
            return []
        out = []
        for it in r.json().get("items", []):
            if it["number"] != exclude and len(out) < k:
                out.append(f"#{it['number']} {it['title']}\n{(it.get('body') or '')[:400]}")
        return out

    def post_review(self, repo: str, number: int, commit_id: str, comments: list, summary: str) -> dict:
        """One review with inline comments on the new side of the diff."""
        body = {"commit_id": commit_id, "event": "COMMENT", "body": summary,
                "comments": [{"path": c.file, "line": c.line, "side": "RIGHT",
                              "body": f"**{c.severity}**: {c.body}"} for c in comments]}
        r = self.http.post(f"/repos/{repo}/pulls/{number}/reviews", json=body)
        r.raise_for_status()
        return r.json()


def checkout(repo: str, sha: str, dest: str, token: str | None = None) -> str:
    """Shallow-fetch one commit of a GitHub repo into dest (reused between runs)."""
    url = f"https://github.com/{repo}.git"
    if token:
        url = f"https://x-access-token:{token}@github.com/{repo}.git"
    if not os.path.isdir(os.path.join(dest, ".git")):
        shutil.rmtree(dest, ignore_errors=True)
        os.makedirs(dest, exist_ok=True)
        subprocess.run(["git", "init", "-q", dest], check=True)
    run = lambda *a: subprocess.run(["git", "-C", dest, *a], check=True, capture_output=True, timeout=600)
    run("fetch", "-q", "--depth", "1", url, sha)
    run("checkout", "-q", "--force", "FETCH_HEAD")
    return dest
