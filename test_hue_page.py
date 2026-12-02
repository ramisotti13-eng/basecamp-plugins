#!/usr/bin/env python3
"""Hue plugin page (BaseCamp 4.0 window): no GUI, no network.

    BASECAMP_TEST_RUNNER=1 python3 test_hue_page.py
"""
import importlib.util
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.environ.get("BASECAMP_APP", os.path.expanduser("~/mountain-time-sync"))
if not os.path.isfile(os.path.join(APP, "core", "plugin_pages.py")):
    print("skip: no BaseCamp 4.0.2 or later at %s (set BASECAMP_APP)" % APP)
    sys.exit(0)
sys.path.insert(0, APP)
os.environ["HOME"] = tempfile.mkdtemp(prefix="basecamp-hue-page-")
os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp(prefix="basecamp-hue-page-run-")
from core.plugin_pages import sanitize, control_keys  # noqa: E402

failures = []
n_checks = 0


def check(name, ok, detail=""):
    global n_checks
    n_checks += 1
    print(("ok    " if ok else "FAIL  ") + "%-60s %s" % (name, detail))
    if not ok:
        failures.append("%s: %s" % (name, detail))


spec = importlib.util.spec_from_file_location("plugin_hue", os.path.join(HERE, "hue_control", "__init__.py"))
hue = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = hue
spec.loader.exec_module(hue)


class Ctx:
    def __init__(self):
        self.cfg = {"hue_control": {"bridge_ip": "10.0.0.2", "api_key": "KEY"}}
        self.refreshes = []
        self.tr = {}
        self.used = set()

    def load_plugin_config(self, pid):
        return dict(self.cfg.get(pid, {}))

    def save_plugin_config(self, pid, data):
        self.cfg[pid] = dict(data)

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
        fn()

    def get_displaypad(self):
        return None

    def get_displaypad_actions(self, page=None):
        return []

    def get_displaypad_current_page(self):
        return 0

    def push_displaypad_image(self, *a):
        pass


class Bridge:
    """Canned bridge: 2 groups, 3 lights, 2 scenes. Records every call."""

    def __init__(self):
        self.calls = []
        self.pair_ok = True
        self.gate = None        # an Event: calls wait for it while it is clear
        self.reset()

    def reset(self):
        self.lights = {
            "1": {"name": "Desk", "state": {"on": True, "bri": 127, "colormode": "ct", "ct": 300}},
            "2": {"name": "Ceiling", "state": {"on": False, "bri": 254}},
            "3": {"name": "Strip", "state": {"on": True, "bri": 254, "colormode": "xy", "xy": [0.3, 0.3]}},
        }
        self.groups = {
            "1": {"name": "Office", "type": "Room", "state": {"any_on": True},
                  "action": {"on": True, "bri": 127}},
            "2": {"name": "Hall", "type": "Zone", "state": {"any_on": False}, "action": {"on": False, "bri": 254}},
            "9": {"name": "Sync", "type": "Entertainment", "state": {"any_on": False}, "action": {}},
        }
        self.scenes = {
            "sa": {"name": "Relax", "type": "GroupScene", "group": "1"},
            "sb": {"name": "Bright", "type": "GroupScene", "group": "2"},
        }

    def __call__(self, method, ip, key, path, data=None):
        self.calls.append((method, path, data))
        if self.gate is not None:
            self.gate.wait(5)
        if key is None:
            return [{"success": {"username": "NEWKEY"}}] if self.pair_ok else [{"error": {}}]
        if method == "GET":
            return {"lights": self.lights, "groups": self.groups, "scenes": self.scenes}.get(path)
        if method == "PUT":
            p = path.split("/")
            if p[0] == "lights" and p[1] in self.lights:
                self.lights[p[1]]["state"].update(data)
            elif p[0] == "groups" and p[1] in self.groups and "scene" not in data:
                self.groups[p[1]]["action"].update(data)
                if "on" in data:
                    self.groups[p[1]]["state"]["any_on"] = data["on"]
            elif p[0] == "groups" and p[1] == "0":
                for l in self.lights.values():
                    l["state"]["on"] = data["on"]
            return [{"success": {}}]

    def puts(self):
        return [(p, d) for m, p, d in self.calls if m == "PUT"]


def settle(plugin, timeout=3.0):
    """Wait for background page actions to finish."""
    end = time.time() + timeout
    while time.time() < end:
        if not plugin._fetching:
            time.sleep(0.05)
            if not plugin._fetching:
                return
        time.sleep(0.02)


def make(connected=True):
    ctx = Ctx()
    bridge = Bridge()
    hue._hue = bridge
    p = hue.Plugin(ctx)
    if connected:
        p._fetch(include_scenes=True)
        bridge.calls.clear()
        ctx.refreshes.clear()
    return ctx, bridge, p


def find(blocks, key):
    for b in blocks:
        if b.get("key") == key:
            return b
        if b.get("blocks"):
            f = find(b["blocks"], key)
            if f:
                return f
    return None


def wait_for(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


# ── structure ────────────────────────────────────────────────────────────────
ctx, bridge, p = make()
before = len(bridge.calls)
blocks = p.page()
check("page() does no network call", len(bridge.calls) == before, str(len(bridge.calls) - before))
clean, notes = sanitize(blocks)
check("sanitize() has no notes", notes == [], str(notes))
keys = control_keys(clean)
all_keys = []


def collect(bl):
    for b in bl:
        if b.get("key"):
            all_keys.append(b["key"])
        collect(b.get("blocks", []))


collect(blocks)
check("keys are unique", len(all_keys) == len(set(all_keys)), str(len(all_keys)))
check("sanitize kept all keys", set(all_keys) == set(keys))
for k in ("ip", "pair", "group:1:on", "group:1:bri", "group:2:on", "light:1:on", "light:3:bri",
          "scene:sa", "scene:sb", "all_on", "all_off"):
    check("key present: " + k, k in keys)
check("entertainment group is not listed", "group:9:on" not in keys)
check("status line is ok with lights", blocks[0]["type"] == "status" and blocks[0]["tone"] == "ok"
      and "hue_connected" in blocks[0]["text"] and "3" in blocks[0]["text"], blocks[0]["text"])
check("group 1 slider shows 50 %", find(clean, "group:1:bri")["value"] == 50, str(find(clean, "group:1:bri")["value"]))
check("light 2 (off) slider shows 0", find(clean, "light:2:bri")["value"] == 0)
check("scene buttons are in their group's row",
      any(b["type"] == "section" and b["title"] == "Office"
          and any(r["type"] == "row" and find([r], "scene:sa") for r in b["blocks"]) for b in blocks))

# ── round trips ──────────────────────────────────────────────────────────────
def roundtrip(key, value, expect_put, check_state, label):
    ctx, bridge, p = make()
    r = p.on_page(key, value)
    ok = wait_for(lambda: expect_put in [pd for pd in bridge.puts()] and not p._fetching)
    settle(p)
    check(label + ": bridge PUT", ok, str(bridge.puts()))
    check(label + ": state changed", check_state(bridge, p), "")
    check(label + ": page refreshed", "hue_control" in ctx.refreshes)
    check(label + ": returns None", r is None, str(r))
    cl, nt = sanitize(p.page())
    check(label + ": page still clean", nt == [], str(nt))


roundtrip("group:2:on", True, ("groups/2/action", {"on": True}),
          lambda b, p: b.groups["2"]["state"]["any_on"] is True, "group on")
roundtrip("group:1:on", False, ("groups/1/action", {"on": False}),
          lambda b, p: b.groups["1"]["state"]["any_on"] is False, "group off")
roundtrip("light:2:on", True, ("lights/2/state", {"on": True}),
          lambda b, p: b.lights["2"]["state"]["on"] is True, "light on")
roundtrip("group:1:bri", 25, ("groups/1/action", {"bri": 63, "on": True}),
          lambda b, p: b.groups["1"]["action"]["bri"] == 63, "group bri")
roundtrip("light:3:bri", 100, ("lights/3/state", {"bri": 254, "on": True}),
          lambda b, p: b.lights["3"]["state"]["bri"] == 254, "light bri")
roundtrip("light:1:bri", 0, ("lights/1/state", {"on": False}),
          lambda b, p: b.lights["1"]["state"]["on"] is False, "light bri 0 = off")
roundtrip("scene:sb", None, ("groups/2/action", {"scene": "sb"}),
          lambda b, p: True, "scene")
roundtrip("all_off", None, ("groups/0/action", {"on": False}),
          lambda b, p: all(not l["state"]["on"] for l in b.lights.values()), "all off")

# optimistic: the page shows the new value straight after on_page
ctx, bridge, p = make()
p.on_page("light:2:on", True)
check("page shows the change at once", find(p.page(), "light:2:on")["value"] is True)
settle(p)

# unknown keys are harmless
ctx, bridge, p = make()
check("unknown key ignored", p.on_page("nope", 1) is None and bridge.calls == [])
check("unknown light ignored", p.on_page("light:77:on", True) is None)

# ── ip / pair ────────────────────────────────────────────────────────────────
ctx, bridge, p = make(connected=False)
ctx.cfg = {}
p = hue.Plugin(ctx)
import threading  # noqa: E402
bridge.gate = threading.Event()
check("unconfigured: no network from page()", (p.page(), bridge.calls)[1] == [])
check("unconfigured: warn status", p.page()[0]["tone"] == "warn")
check("unconfigured: no lights controls", "all_on" not in control_keys(sanitize(p.page())[0]))
check("pair without ip says so", p.on_page("pair", None) == "hue_no_bridge")
check("ip is taken", p.on_page("ip", " 10.0.0.9 ") is None and find(p.page(), "ip")["value"] == "10.0.0.9")
t0 = time.time()
msg = p.on_page("pair", None)
dt = time.time() - t0
check("pair returns the short message quickly", msg == "hue_pairing" and dt < 0.5, "%.3fs" % dt)
check("pair button disabled while pairing", find(p.page(), "pair").get("disabled") is True)
check("second pair press does not start another", p.on_page("pair", None) == "hue_pairing")
bridge.gate.set()
ok = wait_for(lambda: p._pair_state == "paired")
check("pairing finished in the background", ok, p._pair_state)
saved = ctx.cfg["hue_control"]
check("key stored", (saved["bridge_ip"], saved["api_key"]) == ("10.0.0.9", "NEWKEY")
      and set(saved) <= {"bridge_ip", "api_key", "catalog"}, str(ctx.cfg))
check("page refreshed when pairing ended", "hue_control" in ctx.refreshes)
settle(p)
check("after pairing the lights were asked", wait_for(lambda: p._connected))
check("paired text shown", any(b.get("text") == "hue_paired" for b in p.page()))

# failed pairing
ctx = Ctx(); ctx.cfg = {}
bridge = Bridge(); bridge.pair_ok = False
hue._hue = bridge
p = hue.Plugin(ctx)
p._stop.set()   # the loop ends at once
p._bridge_ip = "10.0.0.9"
p.on_page("pair", None)
p._stop.clear()
time.sleep(0.2)
p._on_paired(False)
check("failed pairing shows err text", any(b.get("tone") == "err" and b.get("text") == "hue_pair_fail" for b in p.page()))

# ── first ask kicks off a fetch in the background ────────────────────────────
ctx, bridge, p = make(connected=False)
bridge.gate = threading.Event()
first = p.page()
check("first page(): connecting status", first[0]["tone"] == "info", first[0]["text"])
bridge.gate.set()
check("fetch arrived in the background", wait_for(lambda: p._connected))
check("page refreshed after the fetch", "hue_control" in ctx.refreshes)
settle(p)
n = len(bridge.calls)
p.page(); p.page()
check("later page() calls do no network", len(bridge.calls) == n)

# disconnected with reason
ctx, bridge, p = make(connected=False)
p._last_error = "unauthorized user"
pg = p.page()
check("error status with reason", pg[0]["tone"] == "err" and "unauthorized user" in pg[0]["text"])
check("retry button present", find(pg, "retry") is not None)
p.on_page("retry", None)
check("retry fetches", wait_for(lambda: p._connected))

# ── translations ─────────────────────────────────────────────────────────────
en, de = ctx.tr["en"], ctx.tr["de"]
check("same keys in en and de", set(en) == set(de))
missing = [k for k in ctx.used if k not in en]
check("every T() key used by the page is registered", missing == [], str(missing))

import py_compile  # noqa: E402
py_compile.compile(os.path.join(HERE, "hue_control", "__init__.py"), doraise=True)

print("\n%d checks, %d failed" % (n_checks, len(failures)))
sys.exit(1 if failures else 0)
