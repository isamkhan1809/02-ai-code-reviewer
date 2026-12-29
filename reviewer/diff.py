"""Parse a unified diff into files, hunks and the new-side line numbers that changed."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class FileDiff:
    path: str                      # new path ("b/..."); old path if the file was deleted
    old_path: str | None
    patch: str = ""                # this file's part of the diff
    added: set[int] = field(default_factory=set)       # new-side line numbers that were added
    commentable: set[int] = field(default_factory=set) # new-side lines GitHub lets you comment on
    deleted_file: bool = False

    @property
    def changed_lines(self) -> int:
        return sum(1 for l in self.patch.splitlines() if l[:1] in "+-" and not l.startswith(("+++", "---")))


def parse_diff(text: str) -> list[FileDiff]:
    files: list[FileDiff] = []
    cur: FileDiff | None = None
    new_ln = 0
    for line in text.splitlines():
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/(.+?) b/(.+)$", line)
            cur = FileDiff(path=m.group(2) if m else line.split()[-1], old_path=m.group(1) if m else None)
            files.append(cur)
            cur.patch = line + "\n"
            continue
        if cur is None:
            continue
        cur.patch += line + "\n"
        if line.startswith("+++ "):
            if line.strip() == "+++ /dev/null":
                cur.deleted_file = True
            continue
        if line.startswith("--- "):
            continue
        m = HUNK_RE.match(line)
        if m:
            new_ln = int(m.group(3))
            continue
        if line.startswith("+"):
            cur.added.add(new_ln)
            cur.commentable.add(new_ln)
            new_ln += 1
        elif line.startswith(" "):
            cur.commentable.add(new_ln)
            new_ln += 1
        # '-' lines and '\ No newline' do not advance the new side
    return files


def annotate(fd: FileDiff) -> str:
    """Render one file's diff with new-side line numbers, so the model can cite lines."""
    out, new_ln = [], 0
    for line in fd.patch.splitlines():
        m = HUNK_RE.match(line)
        if m:
            new_ln = int(m.group(3))
            out.append(line)
        elif line.startswith(("diff --git", "index ", "--- ", "+++ ", "new file", "deleted file", "similarity", "rename")):
            continue
        elif line.startswith("+"):
            out.append(f"{new_ln:>5} + {line[1:]}")
            new_ln += 1
        elif line.startswith("-"):
            out.append(f"      - {line[1:]}")
        elif line.startswith(" "):
            out.append(f"{new_ln:>5}   {line[1:]}")
            new_ln += 1
    return f"### {fd.path}\n" + "\n".join(out)
