#!/usr/bin/env python3
"""Snippets plugin page (BaseCamp 4.0 window): no GUI, no network.

    BASECAMP_TEST_RUNNER=1 python3 test_snippets_page.py
"""
import importlib.util
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.environ.get("BASECAMP_APP", os.path.expanduser("~/mountain-time-sync"))
V4 = os.environ.get("BASECAMP_V4", os.path.expanduser("~/BaseCamp-Linux-4"))
for path in (APP, V4):
    if not os.path.isdir(path):
        print("not found: %s (BASECAMP_APP / BASECAMP_V4)" % path)
        sys.exit(0)
sys.path.insert(0, APP)
sys.path.insert(0, V4)
os.environ["HOME"] = tempfile.mkdtemp(prefix="basecamp-snip-page-")
os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp(prefix="basecamp-snip-page-run-")
from core.plugin_pages import sanitize, control_keys  # noqa: E402

failures = []
n_checks = 0


def check(name, ok, detail=""):
    global n_checks
    n_checks += 1
    print(("ok    " if ok else "FAIL  ") + "%-60s %s" % (name, detail))
    if not ok:
        failures.append("%s: %s" % (name, detail))


spec = importlib.util.spec_from_file_location("plugin_snip", os.path.join(HERE, "snippets", "__init__.py"))
sn = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = sn
spec.loader.exec_module(sn)

CONF = tempfile.mkdtemp(prefix="basecamp-snip-conf-")


class Ctx:
    def __init__(self):
        self.refreshes = []
        self.tr = {}
        self.used = set()

    def _file(self, pid):
        return os.path.join(CONF, pid + ".json")

    def load_plugin_config(self, pid):
        import json
        try:
            with open(self._file(pid)) as f:
                return json.load(f)
        except Exception:
            return {}

    def save_plugin_config(self, pid, data):
        import json
        with open(self._file(pid), "w") as f:
            json.dump(data, f)

    def register_translations(self, t):
        self.tr = t

    def register_action_type(self, *a, **k):
        pass

    def T(self, key, **kw):
        self.used.add(key)
        return key

    def refresh_page(self, pid):
        self.refreshes.append(pid)

    def schedule(self, ms, fn):
        pass


def make():
    ctx = Ctx()
    ctx.save_plugin_config("snippets", {"snippets": [
        {"label": "Greeting", "text": "Hello,\nworld", "uses": 3},
        {"label": "", "text": "second {date}", "uses": 0},
        {"label": "Sig", "text": "Regards", "uses": 12},
    ]})
    return ctx, sn.Plugin(ctx)


def find(blocks, key):
    for b in blocks:
        if b.get("key") == key:
            return b
        if b.get("blocks"):
            f = find(b["blocks"], key)
            if f:
                return f
    return None


def saved(ctx):
    return ctx.load_plugin_config("snippets")["snippets"]


ctx, p = make()
blocks = p.page()
clean, notes = sanitize(blocks)
check("sanitize() has no notes", notes == [], str(notes))
keys = control_keys(clean)
allk = []


def collect(bl):
    for b in bl:
        if b.get("key"):
            allk.append(b["key"])
        collect(b.get("blocks", []))


collect(blocks)
check("keys are unique", len(allk) == len(set(allk)) == 10, str(len(allk)))
check("all keys survive sanitize", set(allk) == set(keys))
for i in range(3):
    for part in ("label", "text", "delete"):
        check("key snip:%d:%s" % (i, part), "snip:%d:%s" % (i, part) in keys)
check("add button", keys.get("add") == "button")
check("types are field/textarea/button", keys["snip:0:label"] == "field"
      and keys["snip:0:text"] == "textarea" and keys["snip:0:delete"] == "button")
check("delete asks first", find(clean, "snip:1:delete").get("confirm") == "snip_delete_confirm")
check("values come from the snippets", find(clean, "snip:0:text")["value"] == "Hello,\nworld"
      and find(clean, "snip:0:label")["value"] == "Greeting")
check("use count is shown as muted text", any(
    b["type"] == "text" and b["tone"] == "muted" and b["text"].startswith("12 ")
    for s in clean if s["type"] == "section" for b in s["blocks"]))
check("hint is first", blocks[0]["type"] == "text" and blocks[0]["text"] == "snip_hint")

# round trips
check("label edit returns None", p.on_page("snip:1:label", "Second") is None)
check("label edit changes state", p._snippets[1]["label"] == "Second")
check("label edit saved", saved(ctx)[1]["label"] == "Second")
p.on_page("snip:2:text", "New body\nline 2")
check("text edit changes state and file", p._snippets[2]["text"] == "New body\nline 2"
      and saved(ctx)[2]["text"] == "New body\nline 2")
check("edit keeps the use count", p._snippets[2]["uses"] == 12)
check("page shows the edit", find(p.page(), "snip:2:text")["value"] == "New body\nline 2")

p.on_page("add", None)
check("add appends a snippet", len(p._snippets) == 4 and saved(ctx)[3] == {"label": "", "text": "", "uses": 0})
check("page has the new keys", "snip:3:label" in control_keys(sanitize(p.page())[0]))
check("add created no widget", p._scroll is None and p._rows == [])

p.on_page("snip:0:delete", None)
check("delete removes the first", [s["label"] for s in p._snippets] == ["Second", "Sig", ""])
check("delete saved", [s["label"] for s in saved(ctx)] == ["Second", "Sig", ""])
check("keys shrink", "snip:3:label" not in control_keys(sanitize(p.page())[0]))

# bad input
before = [dict(s) for s in p._snippets]
for k in ("snip:99:text", "snip:99:delete", "snip:x:label", "snip:0:nope", "garbage", "snip:0"):
    p.on_page(k, "v")
check("bad keys change nothing", p._snippets == before)

# empty
for i in range(3):
    p.on_page("snip:0:delete", None)
pg = p.page()
check("empty page is clean and says so", sanitize(pg)[1] == [] and any(
    b.get("text") == "snip_empty" for b in pg))

# use badge refresh hook
ctx2, p2 = make()
p2._refresh_page()
check("refresh_page hook calls ctx", ctx2.refreshes == ["snippets"])

# translations
en, de = ctx.tr["en"], ctx.tr["de"]
check("same keys in en and de", set(en) == set(de))
missing = [k for k in ctx.used if k not in en]
check("every T() key used is registered", missing == [], str(missing))

import py_compile  # noqa: E402
py_compile.compile(os.path.join(HERE, "snippets", "__init__.py"), doraise=True)
print("\n%d checks, %d failed" % (n_checks, len(failures)))
sys.exit(1 if failures else 0)
