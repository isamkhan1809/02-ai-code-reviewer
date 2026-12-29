"""Gather repository context for a diff, within a token budget.

Steps (the "context engineering" part of the project):
  1. parse the diff and find the symbols it touches, with tree-sitter
     (the function / class around each changed line, and names defined in added lines)
  2. pull the full definition of each touched function from the new version of the file
  3. find callers / usages of those symbols elsewhere in the repo (git grep, word match)
  4. optionally add related PRs (title search through the GitHub API)
  5. rank everything and fit it into the budget
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

from tree_sitter import Language, Parser

from .diff import FileDiff

# ------------------------------------------------------------------ tree-sitter setup
_LANGS: dict[str, tuple[str, str]] = {  # extension -> (module, attr)
    ".py": ("tree_sitter_python", "language"),
    ".js": ("tree_sitter_javascript", "language"), ".jsx": ("tree_sitter_javascript", "language"),
    ".mjs": ("tree_sitter_javascript", "language"),
    ".ts": ("tree_sitter_typescript", "language_typescript"),
    ".tsx": ("tree_sitter_typescript", "language_tsx"),
    ".go": ("tree_sitter_go", "language"),
    ".java": ("tree_sitter_java", "language"),
}
DEF_TYPES = {
    "function_definition", "class_definition",                       # python
    "function_declaration", "method_definition", "class_declaration",  # js/ts
    "arrow_function", "function_expression", "generator_function_declaration",
    "method_declaration", "type_declaration",                         # go / java
    "constructor_declaration", "interface_declaration",
}
_parsers: dict[str, Parser] = {}


def _parser(path: str) -> Parser | None:
    ext = os.path.splitext(path)[1]
    if ext not in _LANGS:
        return None
    if ext not in _parsers:
        import importlib
        mod, attr = _LANGS[ext]
        _parsers[ext] = Parser(Language(getattr(importlib.import_module(mod), attr)()))
    return _parsers[ext]


@dataclass
class Symbol:
    name: str
    file: str
    start: int  # 1-based, inclusive
    end: int
    kind: str


def _name_of(node) -> str | None:
    n = node.child_by_field_name("name")
    if n is not None:
        return n.text.decode(errors="ignore")
    if node.type == "arrow_function" and node.parent is not None and node.parent.type == "variable_declarator":
        n = node.parent.child_by_field_name("name")
        return n.text.decode(errors="ignore") if n is not None else None
    return None


def definitions(path: str, source: bytes) -> list[Symbol]:
    p = _parser(path)
    if p is None:
        return []
    out: list[Symbol] = []
    stack = [p.parse(source).root_node]
    while stack:
        node = stack.pop()
        if node.type in DEF_TYPES:
            name = _name_of(node)
            if name:
                out.append(Symbol(name, path, node.start_point[0] + 1, node.end_point[0] + 1, node.type))
        stack.extend(node.children)
    return out


def touched_symbols(fd: FileDiff, source: bytes) -> list[Symbol]:
    """Innermost definitions that overlap an added line."""
    defs = definitions(fd.path, source)
    hits: dict[str, Symbol] = {}
    for ln in fd.added:
        enclosing = [d for d in defs if d.start <= ln <= d.end]
        if enclosing:
            d = min(enclosing, key=lambda s: s.end - s.start)
            hits.setdefault(f"{d.name}:{d.start}", d)
    return list(hits.values())


# ------------------------------------------------------------------ helpers
def tokens(text: str) -> int:
    return len(text) // 4 + 1  # rough: ~4 chars per token for code


def _read(repo: str, path: str) -> bytes | None:
    try:
        with open(os.path.join(repo, path), "rb") as f:
            return f.read()
    except OSError:
        return None


def _snippet(lines: list[str], start: int, end: int, numbered: bool = True) -> str:
    return "\n".join(f"{i:>5}  {lines[i - 1]}" if numbered else lines[i - 1]
                     for i in range(max(1, start), min(len(lines), end) + 1))


def git_grep(repo: str, word: str, limit: int = 40) -> list[tuple[str, int, str]]:
    try:
        r = subprocess.run(["git", "-C", repo, "grep", "-n", "-w", "-I", "--untracked", word],
                           capture_output=True, text=True, timeout=20)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return []
    out = []
    for line in r.stdout.splitlines()[: limit * 4]:
        parts = line.split(":", 2)
        if len(parts) == 3 and parts[1].isdigit():
            out.append((parts[0], int(parts[1]), parts[2]))
    return out[:limit]


# ------------------------------------------------------------------ main entry
@dataclass
class ContextItem:
    priority: float  # lower comes first
    title: str
    body: str


def build_context(repo: str, files: list[FileDiff], budget_tokens: int = 6000,
                  related_prs: list[str] | None = None) -> tuple[str, dict]:
    """Return (context_text, stats). `repo` must be checked out at the PR's head commit."""
    items: list[ContextItem] = []
    symbols: list[Symbol] = []
    changed_paths = {f.path for f in files}

    for fd in files:
        if fd.deleted_file:
            continue
        src = _read(repo, fd.path)
        if src is None:
            continue
        lines = src.decode("utf-8", errors="replace").splitlines()
        syms = touched_symbols(fd, src)
        symbols.extend(syms)
        # 1) full definition of each touched function/class (capped at 120 lines)
        for s in syms:
            end = min(s.end, s.start + 119)
            items.append(ContextItem(1.0, f"{fd.path}:{s.start}-{end} definition of `{s.name}` (after the change)",
                                     _snippet(lines, s.start, end)))
        # 2) file header: imports and module-level names the change may rely on
        head = [i for i, l in enumerate(lines[:60], 1) if re.match(r"\s*(import|from|#include|package|using|const|require)\b", l)]
        if head:
            items.append(ContextItem(3.0, f"{fd.path} imports", _snippet(lines, head[0], head[-1])))

    # 3) callers / usages of touched symbols outside their own definition
    seen_names = set()
    for s in symbols:
        if s.name in seen_names or len(s.name) < 3 or s.name in {"__init__", "main", "init", "run", "test"}:
            continue
        seen_names.add(s.name)
        uses = [(p, ln, txt) for p, ln, txt in git_grep(repo, s.name)
                if not (p == s.file and s.start <= ln <= s.end)]
        if not uses:
            continue
        # other files first (cross-file issues are what the diff alone cannot show), tests last
        uses.sort(key=lambda u: (u[0] in changed_paths, "test" in u[0].lower(), u[0], u[1]))
        for p, ln, _ in uses[:6]:
            src = _read(repo, p)
            if src is None:
                continue
            ls = src.decode("utf-8", errors="replace").splitlines()
            pri = 2.0 + (0.5 if "test" in p.lower() else 0) + (0.3 if p in changed_paths else 0)
            items.append(ContextItem(pri, f"{p}:{ln} uses `{s.name}`", _snippet(ls, ln - 3, ln + 3)))

    # 4) related PRs (titles + first lines of their description), when available
    for r in related_prs or []:
        items.append(ContextItem(4.0, "related PR", r))

    # 5) fit to budget, highest priority first, skipping duplicates
    items.sort(key=lambda it: it.priority)
    parts, used, kept, seen = [], 0, 0, set()
    for it in items:
        key = it.body[:200]
        if key in seen:
            continue
        cost = tokens(it.title) + tokens(it.body) + 8
        if used + cost > budget_tokens:
            continue
        seen.add(key)
        parts.append(f"--- {it.title}\n{it.body}")
        used += cost
        kept += 1
    stats = {"symbols": [s.name for s in symbols], "candidates": len(items), "kept": kept, "context_tokens": used}
    return "\n\n".join(parts), stats
