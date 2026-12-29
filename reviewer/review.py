"""Turn a diff (and optional repo context) into line-level review comments."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass

from .diff import FileDiff, annotate, parse_diff
from .llm import LLM, LLMResult

SYSTEM = """You are a senior engineer reviewing a pull request. Find real problems a careful human \
reviewer would raise: bugs, wrong logic, missing edge cases (None, empty, off-by-one), broken callers, \
API misuse, security issues, performance traps (e.g. a query inside a loop), misleading names, and \
code that does not match how the rest of the repository does things.

Rules:
- Only comment on lines that appear in the diff (use the new-side line numbers shown on the left).
- Every comment must name a concrete problem and say why. No praise, no summaries, no style nits.
- If you are not fairly sure something is wrong, leave it out. Fewer, sharper comments are better.
- At most {max_comments} comments.

Reply with JSON only:
{{"comments": [{{"file": "path/in/repo", "line": 123, "severity": "bug|risk|suggestion", "body": "..."}}]}}"""


@dataclass
class Comment:
    file: str
    line: int
    severity: str
    body: str


@dataclass
class Review:
    comments: list[Comment]
    llm: LLMResult
    context_stats: dict | None = None
    dropped: int = 0  # comments that pointed outside the diff

    def to_dict(self):
        return {"comments": [asdict(c) for c in self.comments], "input_tokens": self.llm.input_tokens,
                "output_tokens": self.llm.output_tokens, "seconds": round(self.llm.seconds, 1),
                "model": self.llm.model, "context": self.context_stats, "dropped": self.dropped}


def build_prompt(title: str, body: str, files: list[FileDiff], context: str | None,
                 max_diff_tokens: int = 8000) -> str:
    parts = [f"# Pull request: {title.strip()}"]
    if body and body.strip():
        parts.append(body.strip()[:1500])
    if context:
        parts.append("## Repository context (unchanged code the diff relies on, and its callers)\n" + context)
    diff_txt, used = [], 0
    for fd in sorted(files, key=lambda f: -f.changed_lines):
        a = annotate(fd)
        if used + len(a) // 4 > max_diff_tokens:
            diff_txt.append(f"### {fd.path}\n(omitted: diff budget reached)")
            continue
        diff_txt.append(a)
        used += len(a) // 4
    parts.append("## Diff (new-side line numbers on the left)\n" + "\n\n".join(diff_txt))
    return "\n\n".join(parts)


def _parse(text: str) -> list[dict]:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return []
    try:
        d = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    items = d.get("comments", []) if isinstance(d, dict) else []
    return [c for c in items if isinstance(c, dict)]


def review_diff(llm: LLM, diff_text: str, title: str = "", body: str = "", context: str | None = None,
                context_stats: dict | None = None, max_comments: int = 6) -> Review:
    files = [f for f in parse_diff(diff_text) if not f.deleted_file]
    prompt = build_prompt(title, body, files, context)
    res = llm.chat(SYSTEM.format(max_comments=max_comments), prompt)
    by_path = {f.path: f for f in files}
    out, dropped = [], 0
    for c in _parse(res.text):
        path, line, text = str(c.get("file", "")).lstrip("./"), c.get("line"), str(c.get("body", "")).strip()
        if path not in by_path:  # allow a basename match
            cands = [p for p in by_path if p.endswith("/" + path) or path.endswith(p)]
            path = cands[0] if len(cands) == 1 else path
        try:
            line = int(line)
        except (TypeError, ValueError):
            dropped += 1
            continue
        fd = by_path.get(path)
        if not text or fd is None or line not in fd.commentable:
            # snap to the nearest commentable line within 3 lines, else drop
            near = sorted(fd.commentable, key=lambda l: abs(l - line))[:1] if fd else []
            if text and near and abs(near[0] - line) <= 3:
                line = near[0]
            else:
                dropped += 1
                continue
        out.append(Comment(path, line, str(c.get("severity", "risk")), text))
    return Review(out[:max_comments], res, context_stats, dropped)
