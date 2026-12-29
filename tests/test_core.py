"""Fast checks for diff parsing and context gathering (no network, no LLM)."""
import os
import subprocess
import tempfile

from reviewer.context import build_context, touched_symbols
from reviewer.diff import parse_diff
from reviewer.review import _parse

DIFF = """diff --git a/shop/orders.py b/shop/orders.py
index 111..222 100644
--- a/shop/orders.py
+++ b/shop/orders.py
@@ -1,6 +1,7 @@
 def parse_order(raw):
-    return raw["id"]
+    order = raw.get("order")
+    return order["id"]
 
 
 def total(items):
"""

NEW_FILE = 'def parse_order(raw):\n    order = raw.get("order")\n    return order["id"]\n\n\ndef total(items):\n    return sum(i.price for i in items)\n'
CALLER = "from shop.orders import parse_order\n\n\ndef handle(req):\n    oid = parse_order(req.json)\n    return oid\n"


def test_parse_diff_lines():
    [fd] = parse_diff(DIFF)
    assert fd.path == "shop/orders.py"
    assert fd.added == {2, 3}
    assert {1, 2, 3, 4, 5, 6} <= fd.commentable


def test_context_finds_symbol_and_caller():
    with tempfile.TemporaryDirectory() as repo:
        os.makedirs(f"{repo}/shop")
        open(f"{repo}/shop/orders.py", "w").write(NEW_FILE)
        open(f"{repo}/shop/api.py", "w").write(CALLER)
        subprocess.run(["git", "init", "-q", repo], check=True)
        [fd] = parse_diff(DIFF)
        syms = touched_symbols(fd, NEW_FILE.encode())
        assert [s.name for s in syms] == ["parse_order"]
        ctx, stats = build_context(repo, [fd], budget_tokens=2000)
        assert "shop/api.py:5 uses `parse_order`" in ctx
        assert stats["kept"] >= 2


def test_parse_model_json():
    out = _parse('blah {"comments": [{"file": "a.py", "line": 3, "body": "x"}]} trailing')
    assert out == [{"file": "a.py", "line": 3, "body": "x"}]
