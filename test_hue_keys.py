#!/usr/bin/env python3
"""Hue keys picked from what the bridge knows (plugin 1.5.0): the catalogue and its
snapshot, the "hue" action (on, off, toggle, brighter, darker, brightness, colour, scene),
the form, the registration on old and new applications, the pictures. No GUI, no network:
the bridge is a canned stand-in.

    BASECAMP_APP=/path/to/BaseCamp BASECAMP_TEST_RUNNER=1 python3 test_hue_keys.py
"""
import importlib.util
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.environ.get("BASECAMP_APP", os.path.expanduser("~/mountain-time-sync"))
HAVE_APP = os.path.isfile(os.path.join(APP, "core", "plugin_forms.py"))
if os.path.isdir(APP):
    sys.path.insert(0, APP)
os.environ["HOME"] = tempfile.mkdtemp(prefix="basecamp-hue-keys-")
os.environ["USERPROFILE"] = os.environ["HOME"]
os.environ["XDG_CONFIG_HOME"] = os.path.join(os.environ["HOME"], ".config")
os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp(prefix="basecamp-hue-keys-run-")
os.chmod(os.environ["XDG_RUNTIME_DIR"], 0o700)

failures = []


def check(name, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + "%-64s %s" % (name, str(detail)[:100]))
    if not ok:
        failures.append("%s: %s" % (name, detail))


spec = importlib.util.spec_from_file_location("plugin_hue_keys", os.path.join(HERE, "hue_control", "__init__.py"))
hue = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = hue
spec.loader.exec_module(hue)
# frames go to a folder of this test, never the application's own
FRAMES = tempfile.mkdtemp(prefix="basecamp-frames-")
hue._frame_dir = lambda: FRAMES
Plugin = hue.Plugin

NEW_API = object()


class Ctx:
    def __init__(self, api_forms=NEW_API, old_signature=False):
        self.cfg = {"hue_control": {"bridge_ip": "10.0.0.2", "api_key": "KEY"}}
        self.tr = {}
        self.used = set()
        self.registered = []
        self.actions = []
        self.pushed = []
        self.vpad_keys = {}
        self.vpad_pushed = []
        if api_forms is NEW_API:
            self.api_forms = 1
        self._old = old_signature

    def load_plugin_config(self, pid):
        return json.loads(json.dumps(self.cfg.get(pid, {})))

    def save_plugin_config(self, pid, data):
        self.cfg[pid] = json.loads(json.dumps(data))

    def register_translations(self, t):
        self.tr = t

    def register_action_type(self, type_id, label, handler, value_options=None, **kw):
        if self._old and kw:
            raise TypeError("unexpected keyword argument %r" % list(kw)[0])
        d = dict(kw)
        d["value_options"] = value_options
        self.registered.append((type_id, d))

    def T(self, key, **kw):
        self.used.add(key)
        return key

    def refresh_page(self, pid):
        pass

    def schedule(self, ms, fn):
        fn()

    def get_displaypad(self):
        return None

    def get_displaypad_actions(self, page=None):
        return self.actions

    def get_displaypad_current_page(self):
        return 0

    def push_displaypad_image(self, i, img):
        self.pushed.append((i, img))

    def get_vpad_keys(self, type_id):
        return self.vpad_keys.get(type_id, [])

    def push_vpad_image(self, pad, key, img):
        self.vpad_pushed.append((pad, key))
        return True


class Bridge:
    """Canned bridge. Records every call; `down` makes it answer nothing."""

    def __init__(self):
        self.calls = []
        self.down = False
        self.lights = {
            "1": {"name": "Desk", "type": "Color temperature light", "state": {"on": True, "bri": 127, "colormode": "ct", "ct": 300}},
            "2": {"name": "Ceiling", "type": "Dimmable light", "state": {"on": False, "bri": 254}},
            "3": {"name": "Strip", "type": "Extended color light", "state": {"on": True, "bri": 254, "colormode": "xy", "xy": [0.3, 0.3]}},
        }
        self.groups = {
            "1": {"name": "Office", "type": "Room", "lights": ["1", "2"], "state": {"any_on": True}, "action": {"on": True, "bri": 127}},
            "2": {"name": "Hall", "type": "Zone", "lights": ["3"], "state": {"any_on": False}, "action": {"on": False, "bri": 254}},
            "9": {"name": "Sync", "type": "Entertainment", "lights": ["1", "2", "3"], "state": {"any_on": False}, "action": {}},
        }
        self.scenes = {
            "sa": {"name": "Relax", "type": "GroupScene", "group": "1"},
            "sb": {"name": "Bright", "type": "GroupScene", "group": "2"},
        }
        self.fail_put = None      # an error list to answer PUTs with

    def __call__(self, method, ip, key, path, data=None):
        if self.down:
            self.calls.append(("DOWN", method, path))
            return None
        self.calls.append((method, path, data))
        if method == "GET":
            return json.loads(json.dumps({"lights": self.lights, "groups": self.groups, "scenes": self.scenes}.get(path)))
        if self.fail_put is not None:
            return self.fail_put
        p = path.split("/")
        if p[0] == "lights" and p[1] in self.lights:
            st = self.lights[p[1]]["state"]
            d = dict(data)
            if "bri_inc" in d:
                st["bri"] = max(1, min(254, st.get("bri", 1) + d.pop("bri_inc")))
            st.update(d)
        return [{"success": {}}]

    def puts(self):
        return [(p, d) for m, p, d in self.calls if m == "PUT"]


BRIDGE = Bridge()
hue._hue = BRIDGE


def make(**kw):
    ctx = Ctx(**kw)
    BRIDGE.__init__()
    p = Plugin(ctx)
    p._fetch(include_scenes=True)
    BRIDGE.calls.clear()
    return ctx, BRIDGE, p


def run_hue(p, **v):
    v.setdefault("v", 1)
    return p._action_hue(json.dumps(v))


def dim_idle(p, timeout=5.0):
    """Wait until no dimming worker is busy (they live on daemon threads)."""
    end = time.time() + timeout
    while time.time() < end:
        if not any(st["busy"] for st in p._dim_state.values()):
            return
        time.sleep(0.02)


def dim(p, **v):
    """One dimming press, then wait for it to be sent (the keys coalesce)."""
    r = run_hue(p, **v)
    dim_idle(p)
    time.sleep(0.01)
    return r


def tgt(cat, value):
    return next(t for t in cat["targets"] if t["value"] == value)


# ── P1: the catalogue ────────────────────────────────────────────────────────

def test_catalog_shape():
    ctx, bridge, p = make()
    c = p._catalog()
    values = [t["value"] for t in c["targets"]]
    check("rooms and zones, no entertainment", "group:1" in values and "group:2" in values and "group:9" not in values)
    check("all lights entry", "group:0" in values)
    check("light label carries the room", tgt(c, "light:1")["label"] == "Desk (Office)")
    check("a light in no room has its plain name", tgt(c, "light:3")["label"] == "Strip")
    check("caps: ceiling has no colour", "color" not in tgt(c, "light:2")["caps"] and "dim" in tgt(c, "light:2")["caps"])
    check("caps: desk (ct only) has no colour", "color" not in tgt(c, "light:1")["caps"])
    check("caps: strip has colour", "color" in tgt(c, "light:3")["caps"])
    check("room has scene cap, light has none", "scene" in tgt(c, "group:1")["caps"]
          and all("scene" not in t["caps"] for t in c["targets"] if t["value"].startswith("light:")))
    check("scenes of the room", [s["label"] for s in c["scenes"]["group:1"]] == ["Relax"])
    check("not stale when connected", c["stale"] is False)
    check("no network from _catalog", bridge.calls == [])


def test_catalog_duplicate_labels():
    ctx, bridge, p = make()
    bridge.lights["4"] = dict(bridge.lights["1"])
    p._fetch(include_scenes=True)
    labels = [t["label"] for t in p._catalog()["targets"] if t["value"].startswith("light:")]
    check("labels are unique", len(labels) == len(set(labels)), labels)


def test_catalog_offline_snapshot():
    ctx, bridge, p = make()
    p._save_snapshot(force=True)
    saved = ctx.cfg["hue_control"]
    check("snapshot has no key or state", "catalog" in saved and "127" not in str(saved["catalog"])
          and "on" not in [k for t in saved["catalog"]["targets"] for k in t] and saved["api_key"] == "KEY")
    ctx2 = Ctx()
    ctx2.cfg["hue_control"] = saved
    bridge.down = True
    bridge.calls.clear()
    p2 = Plugin(ctx2)
    c = p2._catalog()
    check("offline: the snapshot is served, marked stale", c["stale"] is True and any(t["value"] == "group:1" for t in c["targets"]))
    check("snapshot keeps scenes", [s["label"] for s in c["scenes"]["group:1"]] == ["Relax"])
    check("no network call from _catalog", bridge.calls == [])
    bridge.down = False


def test_catalog_empty_unpaired():
    ctx = Ctx()
    ctx.cfg["hue_control"] = {}
    c = Plugin(ctx)._catalog()
    check("unpaired: nothing but all lights, stale", c["stale"] is True
          and [t for t in c["targets"] if t["value"] != "group:0"] == [])


def test_snapshot_saved_after_fetch():
    ctx = Ctx()
    BRIDGE.__init__()
    p = Plugin(ctx)
    p._fetch(include_scenes=True)
    check("a good fetch writes the snapshot", "catalog" in ctx.cfg["hue_control"])
    saves = []
    orig = ctx.save_plugin_config
    ctx.save_plugin_config = lambda pid, d: (saves.append(1), orig(pid, d))
    p._fetch(include_scenes=True)
    check("unchanged: not written again", saves == [])


# ── P2: the action ───────────────────────────────────────────────────────────

def test_ops():
    ctx, bridge, p = make()
    run_hue(p, target="group:1", op="off", labels={"target": "Office"})
    check("group off", ("groups/1/action", {"on": False}) in bridge.puts())
    run_hue(p, target="light:2", op="on", labels={"target": "Ceiling (Office)"})
    check("light on", ("lights/2/state", {"on": True}) in bridge.puts())
    run_hue(p, target="light:1", op="toggle", labels={"target": "Desk (Office)"})
    check("light toggle flips the cached state", ("lights/1/state", {"on": False}) in bridge.puts())
    run_hue(p, target="group:1", op="bri", level=50, labels={"target": "Office"})
    check("brightness 50 percent", ("groups/1/action", {"bri": 127, "on": True}) in bridge.puts())
    run_hue(p, target="group:1", op="scene", scene="sa", labels={"target": "Office", "scene": "Relax"})
    check("scene", ("groups/1/action", {"scene": "sa"}) in bridge.puts())
    # Scene on/off: a room with a light on goes off, a dark room gets the scene (ren: "a second press does not switch off").
    p._groups["1"]["state"]["any_on"] = True
    n = len(bridge.puts())
    run_hue(p, target="group:1", op="scene_toggle", scene="sa", labels={"target": "Office", "scene": "Relax"})
    check("scene on/off with the room on: the room goes off", ("groups/1/action", {"on": False}) in bridge.puts()[n:], bridge.puts()[n:])
    p._groups["1"]["state"]["any_on"] = False
    n = len(bridge.puts())
    run_hue(p, target="group:1", op="scene_toggle", scene="sa", labels={"target": "Office", "scene": "Relax"})
    check("scene on/off with the room off: the scene", ("groups/1/action", {"scene": "sa"}) in bridge.puts()[n:], bridge.puts()[n:])
    r = run_hue(p, target="light:3", op="color", color="#FF0000", labels={"target": "Strip"})
    put = next(d for pth, d in bridge.puts() if pth == "lights/3/state" and "xy" in d)
    check("colour red is xy near (0.70, 0.30), on", put["on"] is True and 0.65 < put["xy"][0] < 0.72
          and 0.27 < put["xy"][1] < 0.33 and "bri" not in put, put)
    check("a good press returns None", r is None, r)
    run_hue(p, target="group:0", op="off", labels={"target": "All lights"})
    check("all lights", ("groups/0/action", {"on": False}) in bridge.puts())


def test_hex_to_xy():
    check("black is the white point", Plugin._hex_to_xy("#000000") == [0.3227, 0.329])
    x, y = Plugin._hex_to_xy("#FFFFFF")
    check("white is near the white point", abs(x - 0.32) < 0.02 and abs(y - 0.33) < 0.02, (x, y))
    check("junk is the white point", Plugin._hex_to_xy("zz") == [0.3227, 0.329])


def test_dimming():
    ctx, bridge, p = make()
    dim(p, target="light:1", op="brighter", labels={"target": "Desk (Office)"})
    check("brighter: 10 percent step (+25)", ("lights/1/state", {"bri_inc": 25}) in bridge.puts(), bridge.puts())
    dim(p, target="light:1", op="darker", labels={"target": "Desk (Office)"})
    check("darker: -25", ("lights/1/state", {"bri_inc": -25}) in bridge.puts())
    dim(p, target="group:1", op="brighter", labels={"target": "Office"})
    check("group brighter uses bri_inc on the group", ("groups/1/action", {"bri_inc": 25}) in bridge.puts())
    # the floor: never off
    bridge.lights["1"]["state"]["bri"] = 10
    p._fetch()
    bridge.calls.clear()
    dim(p, target="light:1", op="darker", labels={"target": "Desk (Office)"})
    check("darker near the floor goes to 1, never off", bridge.puts() == [("lights/1/state", {"bri": 1})], bridge.puts())
    bridge.calls.clear()
    dim(p, target="light:1", op="darker", labels={"target": "Desk (Office)"})
    check("darker at the floor sends nothing", bridge.puts() == [], bridge.puts())
    check("no off was ever sent", all("on" not in d or d["on"] for _, d in bridge.puts()))
    # the ceiling light is off: brighter switches it on at the lowest step
    bridge.calls.clear()
    dim(p, target="light:2", op="brighter", labels={"target": "Ceiling (Office)"})
    check("brighter on an off light: on at the lowest step", bridge.puts() == [("lights/2/state", {"on": True, "bri": 25})], bridge.puts())
    bridge.calls.clear()
    bridge.lights["2"]["state"]["on"] = False
    p._fetch()
    bridge.calls.clear()
    dim(p, target="light:2", op="darker", labels={"target": "Ceiling (Office)"})
    check("darker on an off light does nothing", bridge.puts() == [])
    # the top
    bridge.lights["3"]["state"]["bri"] = 250
    p._fetch()
    bridge.calls.clear()
    dim(p, target="light:3", op="brighter", labels={"target": "Strip"})
    check("brighter near the top clamps to 254", bridge.puts() == [("lights/3/state", {"bri": 254})], bridge.puts())
    # held: the cache follows without asking the bridge
    ctx, bridge, p = make()
    for _ in range(3):
        dim(p, target="light:1", op="brighter", labels={"target": "Desk (Office)"})
        time.sleep(0.11)
    check("a held key repeats with no GET in between", [c for c in bridge.calls if c[0] == "GET"] == [])
    check("and keeps climbing", [d for _, d in bridge.puts()] == [{"bri_inc": 25}] * 3)
    check("the cache followed", p._lights["1"]["state"]["bri"] == 127 + 75, p._lights["1"]["state"]["bri"])


def test_dimming_is_coalesced():
    ctx, bridge, p = make()
    bridge.lights["1"]["state"]["bri"] = 10
    p._fetch()
    bridge.calls.clear()
    t0 = time.time()
    for _ in range(8):
        run_hue(p, target="light:1", op="brighter", labels={"target": "Desk (Office)"})
        time.sleep(0.005)
    dim_idle(p)
    puts = [d for pth, d in bridge.puts() if pth == "lights/1/state"]
    total = sum(d.get("bri_inc", 0) for d in puts)
    check("8 quick brighter presses make few PUTs", 1 <= len(puts) <= 3, puts)
    check("and the steps add up (8 x 25)", total == 200 and bridge.lights["1"]["state"]["bri"] == 210, (total, bridge.lights["1"]["state"]["bri"]))
    check("no GET while dimming", [c for c in bridge.calls if c[0] == "GET"] == [])
    # 20 repeats of darker on a group: a second apart at most one PUT each
    bridge.calls.clear()
    p._groups["1"]["action"]["bri"] = 254
    p._groups["1"]["state"]["any_on"] = True
    for _ in range(20):
        run_hue(p, target="group:1", op="darker", labels={"target": "Office"})
    dim_idle(p)
    gputs = [d for pth, d in bridge.puts() if pth == "groups/1/action"]
    check("20 group repeats make at most 2 PUTs", 1 <= len(gputs) <= 2, gputs)
    check("a group's steps add up (20 x -25 clamps to 1)", p._groups["1"]["action"]["bri"] == 1
          and sum(d.get("bri_inc", 0) for d in gputs) + sum(d["bri"] - 254 for d in gputs if "bri" in d) <= -200, gputs)
    check("never off", all(d.get("on", True) for d in gputs))


def test_resolve_removed_and_renumbered():
    ctx, bridge, p = make()
    n = len(bridge.puts())
    r = run_hue(p, target="light:77", op="on", labels={"target": "Gone"})
    check("removed light: nothing sent, a reason returned", len(bridge.puts()) == n and r == "hue_err_not_found", r)
    del bridge.lights["1"]
    bridge.lights["8"] = {"name": "Desk", "type": "Dimmable light", "state": {"on": True, "bri": 10}}
    p._fetch(include_scenes=True)
    run_hue(p, target="light:1", op="off", labels={"target": "Desk (Office)"})
    check("renumbered: found again by its name", ("lights/8/state", {"on": False}) in bridge.puts())
    bridge.lights["1"] = {"name": "Other lamp", "type": "Dimmable light", "state": {"on": True, "bri": 10}}
    del bridge.lights["8"]
    p._fetch(include_scenes=True)
    n = len(bridge.puts())
    r = run_hue(p, target="light:1", op="off", labels={"target": "Desk"})
    check("id reused by another lamp: not switched", ("lights/1/state", {"on": False}) not in bridge.puts()[n:] and r == "hue_err_not_found", r)
    # a scene gone
    del bridge.scenes["sa"]
    p._fetch(include_scenes=True)
    p._scenes = {k: v for k, v in bridge.scenes.items()}
    n = len(bridge.puts())
    r = run_hue(p, target="group:1", op="scene", scene="sa", labels={"target": "Office", "scene": "Relax"})
    check("scene gone: nothing sent", len(bridge.puts()) == n and r == "hue_err_not_found", r)
    # a scene renumbered
    bridge.scenes["zz"] = {"name": "Relax", "type": "GroupScene", "group": "1"}
    p._fetch(include_scenes=True)
    p._scenes = dict(bridge.scenes)
    run_hue(p, target="group:1", op="scene", scene="sa", labels={"target": "Office", "scene": "Relax"})
    check("scene renumbered: found by its name", ("groups/1/action", {"scene": "zz"}) in bridge.puts())


def test_resolve_names_with_brackets():
    ctx, bridge, p = make()
    bridge.lights["4"] = {"name": "Lamp (1)", "type": "Dimmable light", "state": {"on": True, "bri": 100}}
    bridge.lights["5"] = {"name": "Lamp #3", "type": "Dimmable light", "state": {"on": True, "bri": 100}}
    p._fetch(include_scenes=True)
    labels = {t["value"]: t["label"] for t in p._catalog()["targets"]}
    run_hue(p, target="light:4", op="off", labels={"target": labels["light:4"]})
    check("a light named Lamp (1) resolves by id", ("lights/4/state", {"on": False}) in bridge.puts(), bridge.puts())
    run_hue(p, target="light:5", op="off", labels={"target": labels["light:5"]})
    check("a light named Lamp #3 resolves by id", ("lights/5/state", {"on": False}) in bridge.puts())
    # renumbered: the id is gone, the whole name still finds it
    bridge.lights["14"] = bridge.lights.pop("4")
    p._fetch(include_scenes=True)
    run_hue(p, target="light:4", op="on", labels={"target": "Lamp (1)"})
    check("Lamp (1) renumbered: found by its whole name", ("lights/14/state", {"on": True}) in bridge.puts(), bridge.puts())
    # an old value with the room suffix still works
    run_hue(p, target="light:1", op="on", labels={"target": "Desk (Office)"})
    check("old value with the room still resolves", ("lights/1/state", {"on": True}) in bridge.puts())
    run_hue(p, target="light:1", op="off", labels={"target": "Desk"})
    check("old value with the raw name still resolves", ("lights/1/state", {"on": False}) in bridge.puts())


def test_failures_are_returned():
    ctx, bridge, p = make()
    bridge.fail_put = [{"error": {"description": "unauthorized user"}}]
    r = run_hue(p, target="group:1", op="on", labels={"target": "Office"})
    check("a refusal of the bridge is the reason", r == "unauthorized user", r)
    bridge.fail_put = None
    bridge.down = True
    r = run_hue(p, target="group:1", op="on", labels={"target": "Office"})
    check("no answer is the reason", r == "hue_err_no_answer", r)
    bridge.down = False


def test_handler_never_raises():
    ctx, bridge, p = make()
    for bad in ("", "x", "[]", "{}", '{"v":2}', '{"v":1,"op":"explode","target":"light:1"}',
                '{"v":1,"op":"bri","target":"light:1","level":"x"}', '{"v":1,"op":"on"}',
                '{"v":1,"op":"scene","target":"light:1","scene":"sa"}'):
        try:
            p._action_hue(bad)
            ok = True
        except Exception:
            ok = False
        check("survives %r" % bad[:24], ok)
    check("garbage is a reason, not None", p._action_hue("x") == "hue_err_bad_value")


def test_unpaired_handler():
    ctx = Ctx()
    ctx.cfg["hue_control"] = {}
    BRIDGE.calls.clear()
    p = Plugin(ctx)
    r = p._action_hue('{"v":1,"op":"on","target":"light:1"}')
    check("no bridge: no call, a reason", BRIDGE.calls == [] and r == "hue_err_no_bridge", r)


# ── P3: the form and the registration ───────────────────────────────────────

def test_register_on_new_api():
    ctx, bridge, p = make()
    kinds = dict(ctx.registered)
    check("new type with a form", "hue" in kinds and callable(kinds["hue"].get("form")))
    check("old types are legacy, with flat lists", all(kinds[t].get("legacy") and callable(kinds[t].get("value_options"))
          for t in ("hue_toggle", "hue_scene", "hue_bri")))


def test_register_on_old_api():
    ctx, bridge, p = make(api_forms=None, old_signature=True)
    names = [t for t, kw in ctx.registered]
    check("old app: the three old types, no hue", names == ["hue_toggle", "hue_scene", "hue_bri"], names)
    check("old app: they have flat lists", all(callable(kw.get("value_options")) for t, kw in ctx.registered))
    ctx, bridge, p = make(api_forms=1, old_signature=True)    # claims forms but the call raises
    check("a TypeError falls back to the plain registration",
          [t for t, kw in ctx.registered] == ["hue_toggle", "hue_scene", "hue_bri"])


def test_form_spec_valid():
    ctx, bridge, p = make()
    spec = p._value_form()
    check("fields", [f["id"] for f in spec["fields"]] == ["target", "op", "level", "color", "scene"])
    ops = {o["value"]: o for o in spec["fields"][1]["options"]}
    check("all nine actions", list(ops) == ["toggle", "on", "off", "brighter", "darker", "bri", "color", "scene", "scene_toggle"], list(ops))
    check("colour is not offered for a plain light", "light:2" not in ops["color"]["when"]["target"]
          and "light:3" in ops["color"]["when"]["target"])
    check("a light has no scene action", all(not v.startswith("light:") for v in ops["scene"]["when"]["target"]))
    sc = {o["label"]: o for o in spec["fields"][4]["options"]}
    check("a scene is listed for its room only", sc["Relax"]["when"] == {"target": ["group:1"]})
    check("rooms and lights are grouped", {o["group"] for o in spec["fields"][0]["options"]} == {"hue_group_rooms", "hue_group_lights"})
    check("no notice when connected", spec["notice"] == "" and spec["tone"] == "")
    if HAVE_APP:
        from core.plugin_forms import sanitize
        s = sanitize(spec)
        check("the app's sanitiser keeps everything", s is not None and [f["id"] for f in s["fields"]] == ["target", "op", "level", "color", "scene"]
              and len(s["fields"][0]["options"]) == len(spec["fields"][0]["options"])
              and len(s["fields"][1]["options"]) == 9 and len(s["fields"][4]["options"]) == 2)
    else:
        print("skip  the app has no core/plugin_forms.py (set BASECAMP_APP)")


def test_form_offline_and_unpaired():
    ctx = Ctx()
    ctx.cfg["hue_control"] = {}
    spec = Plugin(ctx)._value_form()
    check("unpaired: still a form, with the pairing notice", spec and spec["notice"] == "hue_notice_unpaired")
    ctx, bridge, p = make()
    bridge.down = True
    p._fetch()
    spec = p._value_form()
    check("offline after a good fetch: stale notice, list kept", spec["notice"] == "hue_notice_stale" and spec["tone"] == "warn"
          and len(spec["fields"][0]["options"]) > 1)
    bridge.down = False


def test_form_right_after_start():
    # Paired, the bridge not asked yet (no key of the page polls it): the
    # form shows the saved list without "not reachable", and asks in the
    # background. The first open after a start used to warn about a bridge
    # that answered a second later.
    ctx, bridge, p = make()
    p._fetch()
    p._save_snapshot(force=True)
    ctx2 = Ctx()
    ctx2.cfg["hue_control"] = dict(ctx.cfg["hue_control"])
    q = Plugin(ctx2)
    q._fetching = True          # the background fetch is on its way, not done
    spec = q._value_form()
    check("first form after a start: no stale warning", spec["notice"] == "" and spec["tone"] == ""
          and len(spec["fields"][0]["options"]) > 1, spec["notice"])


def test_tile_names_fit():
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (102, 102))
    d = ImageDraw.Draw(img)
    f = ImageFont.load_default()
    one = hue._fit_lines(d, "Relax", f)
    check("a short name stays whole", one == ["Relax"])
    two = hue._fit_lines(d, "Energie tanken am Abend in der Kueche", f, max_lines=2)
    check("a long name: two lines, the last ends in an ellipsis", len(two) == 2 and two[-1].endswith("\u2026")
          and all(d.textlength(x, font=f) <= 94 for x in two), two)
    check("an empty name gives one empty line", hue._fit_lines(d, "", f) == [""])


def test_form_makes_no_synchronous_call():
    ctx, bridge, p = make()
    p._last_fetch_ts = 0
    p._fetching = True          # a refresh is on its way: the form must not start another or wait
    p._value_form()
    check("the form asks nothing itself", bridge.calls == [])
    p._fetching = False


def test_flat_lists():
    ctx, bridge, p = make()
    check("toggle list values", ("Desk (Office)", "light:1") in p._flat_toggle() and ("Office", "group:1") in p._flat_toggle())
    check("scene list value is GID:SID", ("Office: Relax", "1:sa") in p._flat_scene(), p._flat_scene())
    check("bri list capped", len(p._flat_bri()) <= 1000 and ("Office: 50 %", "group:1:50") in p._flat_bri())


def test_big_bridge():
    ctx, bridge, p = make()
    bridge.groups = {}
    bridge.scenes = {}
    for r in range(15):
        bridge.groups[str(r + 1)] = {"name": "Room %02d" % r, "type": "Room", "lights": ["1"], "state": {"any_on": False}, "action": {}}
        for n in range(20):
            bridge.scenes["s%d_%d" % (r, n)] = {"name": "Scene %d" % n, "type": "GroupScene", "group": str(r + 1)}
    p._fetch(include_scenes=True)
    spec = p._value_form()
    check("15 rooms x 20 scenes: 300 scene options", len(spec["fields"][4]["options"]) == 300, len(spec["fields"][4]["options"]))
    check("the flat scene list holds them all", len(p._flat_scene()) == 300, len(p._flat_scene()))
    if HAVE_APP:
        from core.plugin_forms import sanitize
        s = sanitize(spec)
        check("the app keeps all 300", len(s["fields"][4]["options"]) == 300)
        check("and the scene of the last room is offered for it only",
              [o for o in s["fields"][4]["options"] if o["value"] == "s14_19"][0]["when"] == {"target": ["group:15"]})


# ── P4 / P4b: pictures ───────────────────────────────────────────────────────

def test_pictures_for_the_new_type():
    ctx, bridge, p = make()
    j = lambda **v: json.dumps(dict({"v": 1}, **v))
    ctx.actions = [{"type": "hue", "action": j(target="group:1", op="toggle", labels={"target": "Office"})},
                   {"type": "hue", "action": j(target="group:1", op="scene", scene="sa", labels={"target": "Office", "scene": "Relax"})},
                   {"type": "hue", "action": "not json"},
                   {"type": "hue_toggle", "action": "light:1"},
                   {"type": "hue", "action": j(target="light:3", op="color", color="#00FF00", labels={"target": "Strip"})},
                   {"type": "hue", "action": j(target="light:2", op="bri", level=30, labels={"target": "Ceiling (Office)"})},
                   {"type": "hue", "action": j(target="light:77", op="on", labels={"target": "Gone"})},
                   {"type": "hue", "action": j(target="group:0", op="off", labels={})}]
    p._update_displaypad()
    got = sorted(i for i, _ in ctx.pushed)
    check("pictures for the readable keys", got == [0, 1, 3, 4, 5, 7], got)
    check("a broken value draws nothing and does not raise", 2 not in got and 6 not in got)
    colour = dict(ctx.pushed)[4]
    px = colour.getpixel((51, 38))
    check("a colour key shows its colour", px == (0, 255, 0), px)


def test_old_keys_unchanged():
    ctx, bridge, p = make()
    ctx.actions = [{"type": "hue_bri", "action": "group:1:50"}, {"type": "hue_scene", "action": "1:sa"}]
    p._update_displaypad()
    check("old types still rendered", sorted(i for i, _ in ctx.pushed) == [0, 1])


def test_vpad_pictures():
    ctx, bridge, p = make()
    ctx.vpad_keys = {
        "hue": [{"pad": "p1", "page": 0, "key": 2, "action": json.dumps({"v": 1, "target": "group:1", "op": "toggle", "labels": {"target": "Office"}})}],
        "hue_toggle": [{"pad": "p1", "page": 0, "key": 3, "action": "light:1"}]}
    p._update_displaypad()
    check("pictures pushed for pad keys of both kinds", sorted(ctx.vpad_pushed) == [("p1", 2), ("p1", 3)], ctx.vpad_pushed)
    n = len(ctx.vpad_pushed)
    p._update_displaypad()
    check("unchanged pictures are not pushed again at once", len(ctx.vpad_pushed) == n)
    bridge.lights["1"]["state"]["on"] = False
    bridge.groups["1"]["state"]["any_on"] = False
    ctx.vpad_pushed.clear()
    p._fetch()          # the pictures follow a fetch
    check("a changed light is pushed", ("p1", 3) in ctx.vpad_pushed and ("p1", 2) in ctx.vpad_pushed, ctx.vpad_pushed)
    ctx2, bridge, p2 = make(api_forms=None)
    ctx2.get_vpad_keys = None
    ctx2.push_vpad_image = None
    p2._update_displaypad()
    check("an application without pad pictures is fine", True)


# ── P5: strings ──────────────────────────────────────────────────────────────

def test_strings_complete():
    ctx, bridge, p = make()
    p._value_form()
    p._flat_toggle()
    p._render_btn("group:0")
    for v in ('{"v":1}', "x"):
        p._action_hue(v)
    BRIDGE.down = True
    run_hue(p, target="group:1", op="on", labels={"target": "Office"})
    BRIDGE.down = False
    run_hue(p, target="light:77", op="on", labels={"target": "Gone"})
    p2 = Plugin(Ctx())
    en, de = ctx.tr["en"], ctx.tr["de"]
    check("same keys in en and de", set(en) == set(de))
    missing = [k for k in ctx.used if k not in en]
    check("every key the form and the action use is registered", missing == [], missing)
    check("no dashes in the strings", not any((chr(0x2014) in v or chr(0x2013) in v) for v in list(en.values()) + list(de.values())))


def test_versions():
    pj = json.load(open(os.path.join(HERE, "hue_control", "plugin.json"), encoding="utf-8"))
    pl = [x for x in json.load(open(os.path.join(HERE, "plugins.json"), encoding="utf-8"))["plugins"] if x["id"] == "hue_control"][0]
    check("version is 1.5.2 in plugin.json and plugins.json", pj["version"] == pl["version"] == "1.5.2", (pj["version"], pl["version"]))
    check("descriptions match", pj["description"] == pl["description"])


def test_pairing_survives_an_update():
    """An application before 4.2.2 removed the plugin's folder, config.json
    with it, on each update: the plugin keeps the pairing outside as well."""
    ctx = Ctx()
    ctx.config_dir = tempfile.mkdtemp(prefix="basecamp-hue-cfgdir-")
    Plugin(ctx)
    kept = os.path.join(ctx.config_dir, "plugin_data", "hue_control.json")
    with open(kept, encoding="utf-8") as f:
        check("a paired bridge is kept outside the plugin's folder too",
              json.load(f) == {"bridge_ip": "10.0.0.2", "api_key": "KEY"})
    ctx.cfg = {}                                    # the update took config.json
    p = Plugin(ctx)
    check("after the update the bridge is still paired, config.json written again",
          (p._bridge_ip, p._api_key) == ("10.0.0.2", "KEY")
          and ctx.cfg["hue_control"]["api_key"] == "KEY", ctx.cfg)
    fresh = Ctx()
    fresh.cfg = {}
    fresh.config_dir = tempfile.mkdtemp(prefix="basecamp-hue-cfgdir-")
    q = Plugin(fresh)
    check("never paired: nothing is made up", (q._bridge_ip, q._api_key) == ("", "")
          and not os.path.exists(os.path.join(fresh.config_dir, "plugin_data")))
    old = Ctx()
    if hasattr(old, "config_dir"):
        del old.config_dir
    Plugin(old)
    check("an application without config_dir: no copy, no crash", True)


def main():
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    if failures:
        print("\n%d failure(s)" % len(failures))
        sys.exit(1)
    print("\nall ok")


main()
