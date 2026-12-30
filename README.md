<p align="center">
  <img src="https://capsule-render.vercel.app/api?type=waving&height=220&text=AI+Code+Reviewer&fontAlign=50&fontAlignY=40&color=timeGradient&customColorList=6,8,12,14,20&fontColor=ffffff&fontSize=40&animation=fadeIn&desc=02+%C2%B7+GitHub+App+%E2%86%92+diff+%2B+repo+context+%E2%86%92+line+comments&descAlignY=62&descSize=16" width="100%" />
</p>

<p align="center">
  <img src="https://readme-typing-svg.demolab.com?font=JetBrains+Mono&weight=600&size=22&pause=1000&color=9333EA&center=true&vCenter=true&multiline=true&repeat=true&width=720&height=120&lines=A+GitHub+App+that+reviews+your+pull+requests;Webhook+%E2%80%A2+diff+%E2%80%A2+tree-sitter+context+%E2%80%A2+LLM+%E2%80%A2+line+comments;Benchmarked+on+SWE-PRBench%3A+diff+only+vs+diff+%2B+context;Runs+free+on+a+local+model+or+on+Claude" alt="Typing SVG" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.13+-9333ea?style=for-the-badge&logo=python&logoColor=white" />
  <img src="https://img.shields.io/badge/FastAPI-webhook-9333ea?style=for-the-badge&logo=fastapi&logoColor=white" />
  <img src="https://img.shields.io/badge/GitHub_App-JWT_auth-9333ea?style=for-the-badge&logo=github&logoColor=white" />
  <img src="https://img.shields.io/badge/tree--sitter-5_languages-9333ea?style=for-the-badge" />
  <img src="https://img.shields.io/badge/Ollama-qwen2.5--coder-9333ea?style=for-the-badge&logo=ollama&logoColor=white" />
  <img src="https://img.shields.io/badge/Claude-optional-9333ea?style=for-the-badge&logo=anthropic&logoColor=white" />
  <img src="https://img.shields.io/badge/SWE--PRBench-29_PRs-9333ea?style=for-the-badge" />
</p>

<p align="center">
  <img src="assets/stats.svg" width="100%" alt="Eval summary cards" />
</p>

---

## Overview

A GitHub App like CodeRabbit: it wakes up when a pull request opens, reads the diff, pulls in
context from the rest of the repository (the functions the diff touches and who calls them), asks an
LLM for a review, and posts the comments on the exact lines.

It is measured on **[SWE-PRBench](https://huggingface.co/datasets/foundry-ai/swe-prbench)**
(March 2026): real merged PRs with the issues human reviewers actually flagged. The paper's
number to beat is **15–31%** of human-flagged issues caught by 8 frontier models from the diff alone.

---

## Results

<p align="center">
  <img src="assets/eval.svg" width="100%" alt="Animated chart: diff only vs diff plus repo context" />
</p>

Local reviewer **qwen2.5-coder 7B** (Ollama, on a MacBook Air M3), 29 PRs from the paper's
`eval_100` split (stratified by issue type; 1 of 30 dropped because its head commit couldn't be
fetched), 77 substantive human comments.

| | diff only | diff + repo context |
|---|---|---|
| **Issues caught** (strict judge) | **1.3%** (1 of 77) | **0.0%** (0 of 77) |
| Issues caught (first, lenient judge) | 19.8% | 3.8% |
| Location match (same file, ±5 lines, no judge) | 7.8% | 7.8% |
| **False positives** (bot comments matching no human issue) | **99.3%** | **100%** |
| Comments per PR | 5.0 | 4.7 |
| Tokens per PR (in / out) | 3,646 / 377 | 7,350 / 373 |
| Time per PR on the M3 | 58 s | 92 s |
| **Cost per PR** | **$0** (local) · $0.0006 at Claude Haiku 5.5 prices | **$0** (local) · $0.0009 at Haiku prices |

**What this says.** A 7B model running on a laptop is nowhere near the paper's 15–31%: it writes
plausible-sounding comments that almost never land on the issue a human actually raised. Adding repo
context did not help it; it made it slightly worse under both judges, which matches the paper's own
finding that every model degrades as context grows ("attention dilution"). The one real catch:

> **Human** (protocompile#630): *Column is always positive, so this branch is redundant.*
> **Bot**: *This line will always add `column` to `offset`, even if `column` is 0. This is unnecessary…*

**Why two judges.** The first judge (one LLM call listing every comment) produced a 19.8% "caught"
rate, but when I read the matches, half were not the same problem (for example a docstring complaint
"matching" a request to rename a NOTE prefix). Some ground-truth comments were also review-bot
output or one-liners. So the final numbers (a) keep only human comments that pass the benchmark's
rubric (≥ 10 words, initiating, not a bot) and (b) confirm every match with a second, pairwise
yes/no check. Both versions are kept in `results/raw/*.json` (`judge` and `judge_v1`).

**Next step to beat the number:** run the same harness with a frontier model
(`LLM_PROVIDER=anthropic LLM_MODEL=claude-haiku-5-5`). At the token counts above, the whole 29-PR,
two-mode run would cost about **$0.05** in Haiku API fees.

---

## Features

| Feature | Details |
|---|---|
| **GitHub App webhook** | `POST /webhook` on `pull_request` opened / synchronize / reopened, HMAC-SHA256 verified |
| **App auth** | RS256 JWT → installation token, no personal token needed |
| **Diff parsing** | Files, hunks and new-side line numbers, so comments land on real diff lines |
| **Repo context** | tree-sitter finds the function/class around each change (Python, JS, TS, Go, Java) |
| **Callers** | `git grep -w` for every touched symbol, other files first, tests last |
| **Related PRs** | GitHub search for merged PRs with a similar title |
| **Token budget** | Context ranked and packed into 6,000 tokens by default |
| **Line comments** | One review with inline comments; off-diff lines snapped or dropped |
| **Any LLM** | Ollama (free, local), Anthropic or OpenAI behind one interface |
| **Benchmark harness** | Both modes on SWE-PRBench, two-step LLM judge, cost per PR at Claude prices |

---

## Architecture

```
┌──────────────────────────────────────────────────────────────────────┐
│                          AI code reviewer                            │
│                                                                      │
│  GitHub ── pull_request event ──▶ app.py  (FastAPI, HMAC check)      │
│                                      │                               │
│                                      ▼                               │
│                     reviewer/github.py  JWT → installation token     │
│                                      │                               │
│            ┌─────────────────────────┼──────────────────────────┐    │
│            ▼                         ▼                          ▼    │
│   reviewer/diff.py         reviewer/context.py           related PRs │
│   files · hunks · lines    tree-sitter definitions      (search API) │
│                            git grep callers                          │
│            └──────────── token budget (6,000) ──────────────────┘    │
│                                      │                               │
│                                      ▼                               │
│                     reviewer/review.py ──▶ reviewer/llm.py           │
│                     JSON comments        Ollama · Claude · OpenAI    │
│                                      │                               │
│                                      ▼                               │
│                  POST /pulls/{n}/reviews  (inline line comments)     │
│                                                                      │
│  eval/run_eval.py ── SWE-PRBench ── judge ──▶ eval/report.py         │
└──────────────────────────────────────────────────────────────────────┘
```

---

## Pipeline step by step

```
webhook  pull_request.opened / synchronize / reopened  (app.py, HMAC-verified)
diff     GET /repos/{repo}/pulls/{n}  (diff media type)    -> reviewer/diff.py parses files, hunks, line numbers
context  shallow-fetch the head commit                    -> reviewer/context.py
           tree-sitter: innermost function/class around each added line (Python, JS, TS, Go, Java)
           full definition of each touched function, as it is after the change
           callers / usages elsewhere in the repo (git grep -w), other files first, tests last
           related merged PRs (GitHub search on the PR title)
           ranked and packed into a token budget (6,000 by default)
review   one LLM call -> JSON comments {file, line, severity, body}   (reviewer/review.py)
           comments that point outside the diff are snapped to the nearest diff line or dropped,
           because GitHub only accepts review comments on diff lines
comment  POST /repos/{repo}/pulls/{n}/reviews with inline comments    (reviewer/github.py)
eval     eval/run_eval.py runs both modes on SWE-PRBench, an LLM judge matches bot comments to
           human comments; eval/report.py -> results/summary.json + results/comparison.png
```

---

## Quick Start

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
brew install ollama && ollama serve &   # free local model; or put an API key in .env
ollama pull qwen2.5-coder:7b
cp .env.example .env
```

**Review any public PR from the terminal** (prints comments, posts nothing):

```bash
.venv/bin/python review_pr.py stylelint/stylelint 9026
.venv/bin/python review_pr.py stylelint/stylelint 9026 --diff-only
```

**Run the benchmark:**

```bash
.venv/bin/python -m eval.run_eval --n 30      # stratified subset of the paper's eval_100 split
.venv/bin/python -m eval.report
```

**Run it as a GitHub App** (not registered yet; you create it under your own account):

1. Get a webhook proxy URL at https://smee.io and put it in `app-manifest.json`.
2. GitHub → Settings → Developer settings → GitHub Apps → New GitHub App. Permissions:
   Pull requests read & write, Contents read, Metadata read. Subscribe to "Pull request".
   Set a webhook secret.
3. Download the private key into this folder and fill `GITHUB_APP_ID`, `GITHUB_PRIVATE_KEY_PATH`
   and `GITHUB_WEBHOOK_SECRET` in `.env` (gitignored, as is `*.pem`).
4. Install the App on a test repo, then:
   ```bash
   .venv/bin/uvicorn app:app --port 3000
   npx smee-client --url https://smee.io/<channel> --target http://localhost:3000/webhook
   ```
5. Open a PR on the test repo. The review appears within a minute or two.

---

## Tests

```bash
.venv/bin/python -m pytest -q tests     # diff parsing, tree-sitter symbols, caller search, JSON parsing
```

---

## Project Structure

```
02-ai-code-reviewer/
├── app.py                    # FastAPI webhook for the GitHub App
├── review_pr.py              # review any public PR from the terminal
├── app-manifest.json         # GitHub App permissions + events
├── reviewer/
│   ├── github.py             # JWT, installation token, PR, diff, post review
│   ├── diff.py               # unified diff parser
│   ├── context.py            # tree-sitter + git grep context builder
│   ├── review.py             # prompt, JSON parsing, line snapping
│   └── llm.py                # Ollama / Anthropic / OpenAI + prices
├── eval/
│   ├── run_eval.py           # SWE-PRBench harness + judge
│   ├── rejudge.py            # re-grade saved reviews
│   └── report.py             # summary.json + comparison.png
├── assets/                   # animated SVG charts + generator
├── results/                  # summary, logs, raw per-PR reviews
└── tests/test_core.py
```

---

## Configuration

| Environment Variable | Default | Description |
|---|---|---|
| `LLM_PROVIDER` | `ollama` | `ollama`, `anthropic` or `openai` |
| `LLM_MODEL` | `qwen2.5-coder:7b` | model name for that provider |
| `REVIEW_WITH_CONTEXT` | `1` | `0` reviews from the diff only |
| `CONTEXT_BUDGET_TOKENS` | `6000` | repo-context budget per review |
| `OLLAMA_URL` | `http://localhost:11434` | local model server |
| `GITHUB_APP_ID` | | the App's id |
| `GITHUB_PRIVATE_KEY_PATH` | | the App's `.pem` (gitignored) |
| `GITHUB_WEBHOOK_SECRET` | | webhook HMAC secret |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | | only for those providers |

---

## Honest caveats

- The reviewer and the judge here are the same small local model (qwen2.5-coder 7B through Ollama),
  chosen so the whole thing runs free on a MacBook Air. The paper used frontier models and a
  GPT-5.2 judge validated at κ=0.75; my judge is not validated, so treat absolute numbers as rough
  and the *difference between the two modes* as the result. The "location match" column needs no
  judge at all: a bot comment on the same file within 5 lines of a human comment.
- 29 PRs is a small sample; the harness runs all 100 of the paper's split with `--n 100`.
- My context builder is a first version (enclosing definitions + `git grep` callers). Smarter
  selection (fewer, more relevant snippets, a summary layer like the paper's best prompt) is the
  obvious thing to try next.
- To use Claude instead: `LLM_PROVIDER=anthropic LLM_MODEL=claude-haiku-5-5` plus
  `ANTHROPIC_API_KEY` in `.env`. `eval/report.py` already prints what each mode would cost per PR at
  Claude Haiku 5.5 prices ($0.10 / $0.50 per million input / output tokens, Dec 2026).

---

<p align="center">
  <b>Part of a series of three hard AI projects</b><br/>
  <a href="https://github.com/isamkhan1809/01-llm-from-scratch">01 · LLM from scratch</a> ·
  <a href="https://github.com/isamkhan1809/02-ai-code-reviewer">02 · AI code reviewer</a> ·
  <a href="https://github.com/isamkhan1809/03-voice-agent">03 · real-time voice agent</a>
</p>

<p align="center">
  <img src="https://capsule-render.vercel.app/api?type=waving&height=120&section=footer&color=timeGradient&customColorList=6,8,12,14,20&animation=fadeIn" width="100%" />
</p>
