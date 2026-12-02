#!/usr/bin/env python3
"""Logitech battery (plugin 1.0.0): G HUB's messages into devices and batteries,
the key picture, the connection thread with its retries, the plugin's form, its
pictures on the DisplayPad and on virtual pads, and a press. No network and no
G HUB: the connection is a scripted stand-in.

    BASECAMP_APP=/path/to/BaseCamp BASECAMP_TEST_RUNNER=1 python3 test_logi_battery.py
"""
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.environ.get("BASECAMP_APP", os.path.expanduser("~/mountain-time-sync"))
if os.path.isdir(APP):
    sys.path.insert(0, APP)
os.environ["HOME"] = tempfile.mkdtemp(prefix="basecamp-logi-battery-")
os.environ["USERPROFILE"] = os.environ["HOME"]
os.environ["XDG_CONFIG_HOME"] = os.path.join(os.environ["HOME"], ".config")

failures = []


def check(name, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + "%-64s %s" % (name, str(detail)[:100]))
    if not ok:
        failures.append("%s: %s" % (name, detail))


spec = importlib.util.spec_from_file_location("plugin_logi_battery", os.path.join(HERE, "logi_battery", "__init__.py"))
LB = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = LB
spec.loader.exec_module(LB)
# frames go to a folder of this test, never the application's own
FRAMES = tempfile.mkdtemp(prefix="basecamp-frames-")
LB._frame_dir = lambda: FRAMES

# ── G HUB's messages, as they came from G HUB on a PC with an A50 ────────────

A50 = {"id": "dev00000000", "deviceModel": "a50", "displayName": "A50",
       "extendedDisplayName": "A50 Gaming Headset", "deviceType": "HEADSET", "state": "ACTIVE",
       "capabilities": {"hasBatteryStatus": True, "unifiedBattery": False}}
MOUSE = {"id": "dev00000001", "deviceModel": "g502", "displayName": "G502",
         "extendedDisplayName": "G502 HERO", "deviceType": "MOUSE", "state": "ACTIVE",
         "capabilities": {"hasBatteryStatus": False}}
OK = {"code": "SUCCESS", "what": ""}


def devices_msg(*devs):
    return {"msgId": "", "verb": "GET", "path": "/devices/list", "result": OK,
            "payload": {"deviceInfos": [dict(d) for d in devs]}}


def battery_msg(dev_id, pct, charging=False, path=None):
    return {"msgId": "", "verb": "GET" if path is None else "BROADCAST",
            "path": path or "/battery/%s/state" % dev_id, "result": OK,
            "payload": {"deviceId": dev_id, "percentage": pct, "charging": charging,
                        "mileage": 17, "maxLifeSpan": 24, "criticalLevel": False}}


# ── GHubState ────────────────────────────────────────────────────────────────

st = LB.GHubState()
first = st.requests_on_connect()
check("connect: two subscriptions and the device list",
      [(r["verb"], r["path"]) for r in first] == [("SUBSCRIBE", "/battery/state/changed"),
                                                   ("SUBSCRIBE", "/devices/state/changed"),
                                                   ("GET", "/devices/list")], first)
check("connect: nothing but GET and SUBSCRIBE, msgId empty",
      all(r["verb"] in ("GET", "SUBSCRIBE") and r["msgId"] == "" for r in first))
check("not connected yet: nohub", st.status("a50")["kind"] == "nohub")
st.connected = True
follow = st.handle(devices_msg(A50, MOUSE))
check("device list: only devices with a battery",
      st.devices() == [{"id": "dev00000000", "model": "a50", "name": "A50", "long": "A50 Gaming Headset",
                        "active": True}], st.devices())
check("device list: the battery of each is asked",
      [(r["verb"], r["path"]) for r in follow] == [("GET", "/battery/dev00000000/state")], follow)
check("no battery answer yet: off", st.status("a50")["kind"] == "off", st.status("a50"))
st.handle(battery_msg("dev00000000", 72))
s = st.status("a50")
check("battery answer: 72 %, not charging, 17 h left, the short name",
      s == {"kind": "ok", "pct": 72, "charging": False, "hours": 17.0, "name": "A50"}, s)
check("an empty choice is the first device", st.status("")["pct"] == 72)
st.handle(battery_msg("dev00000000", 71, True, path="/battery/state/changed"))
check("a change event updates it", st.status("a50")["pct"] == 71 and st.status("a50")["charging"] is True)
check("a model G HUB does not list: missing", st.status("g903")["kind"] == "missing")
bad = battery_msg("dev00000000", 5)
bad["result"] = {"code": "NO_SUCH_PATH", "what": ""}
st.handle(bad)
check("a failed battery answer: off", st.status("a50")["kind"] == "off")
st.handle(battery_msg("dev00000000", 64))
off = dict(A50, state="INACTIVE")
st.handle(devices_msg(off))
check("a device that is not ACTIVE: off", st.status("a50")["kind"] == "off")
again = st.handle({"msgId": "", "verb": "BROADCAST", "path": "/devices/state/changed", "payload": {}})
check("a device change asks for the list again", [r["path"] for r in again] == ["/devices/list"], again)
st.handle(devices_msg(A50))
check("safety net: the battery of each device",
      [r["path"] for r in st.battery_requests()] == ["/battery/dev00000000/state"])
check("odd messages are ignored", st.handle({"verb": "OPTIONS", "path": "/"}) == [] and st.handle("x") == [])
st.connected = False
check("connection lost: nohub", st.status("a50")["kind"] == "nohub")

# ── drawing ──────────────────────────────────────────────────────────────────

T = {"lb_off": "off", "lb_nohub": "G HUB?", "lb_missing": "?", "lb_dec": ","}.get
check("time left: whole hours from 10, one decimal below, minutes under an hour",
      LB.hours_text(21.6, T) == "22 h" and LB.hours_text(4.54, T) == "4,5 h" and LB.hours_text(0.66, T) == "40 min"
      and LB.hours_text(None, T) == "", [LB.hours_text(x, T) for x in (21.6, 4.54, 0.66)])
with_left = LB.render_key({"kind": "ok", "pct": 72, "charging": False, "hours": 17.0, "name": "A50"}, T)
no_left = LB.render_key({"kind": "ok", "pct": 72, "charging": False, "hours": None, "name": "A50"}, T)
check("the time left is drawn while it runs on battery", with_left.tobytes() != no_left.tobytes())
check("while charging no time left is drawn",
      LB.render_key({"kind": "ok", "pct": 72, "charging": True, "hours": 17.0, "name": "A50"}, T).tobytes()
      == LB.render_key({"kind": "ok", "pct": 72, "charging": True, "hours": None, "name": "A50"}, T).tobytes())
check("colours: red below 20, yellow below 50, green from 50",
      LB.colour_for(19) == LB.RED and LB.colour_for(20) == LB.YELLOW and LB.colour_for(49) == LB.YELLOW
      and LB.colour_for(50) == LB.GREEN and LB.colour_for(100) == LB.GREEN)
ok_img = LB.render_key({"kind": "ok", "pct": 72, "charging": False, "name": "A50"}, T)
check("the picture is 102 x 102 RGB", ok_img.size == (102, 102) and ok_img.mode == "RGB")
chg = LB.render_key({"kind": "ok", "pct": 72, "charging": True, "name": "A50"}, T)
check("charging draws the bolt", chg.tobytes() != ok_img.tobytes())
pics = [LB.render_key({"kind": k, "name": "A50"}, T).tobytes() for k in ("off", "missing", "nohub")]
check("the grey states differ from each other and from a reading",
      len(set(pics + [ok_img.tobytes()])) == 4)
check("the same state draws the same bytes",
      LB.render_key({"kind": "ok", "pct": 72, "charging": False, "name": "A50"}, T).tobytes() == ok_img.tobytes())
check("a full and an empty battery differ",
      LB.render_key({"kind": "ok", "pct": 100, "charging": False, "name": "A50"}, T).tobytes()
      != LB.render_key({"kind": "ok", "pct": 3, "charging": False, "name": "A50"}, T).tobytes())

# ── GHubClient ───────────────────────────────────────────────────────────────


class Gone(Exception):
    pass


class FakeConn:
    def __init__(self, script):
        self.sent, self.script, self.closed = [], list(script), False

    def send(self, text):
        self.sent.append(json.loads(text))

    def recv(self):
        if self.script:
            item = self.script.pop(0)
            if isinstance(item, Exception):
                raise item
            return json.dumps(item)
        time.sleep(0.02)
        raise LB.RecvTimeout()

    def close(self):
        self.closed = True


hello = {"msgId": "", "verb": "OPTIONS", "path": "/", "origin": "backend"}
conn = FakeConn([hello, devices_msg(A50), battery_msg("dev00000000", 88)])
changes = []
st2 = LB.GHubState()
cl = LB.GHubClient(st2, lambda: changes.append(1), connect=lambda: conn, sleep=lambda s: time.sleep(0.01))
cl.start()
t0 = time.time()
while time.time() - t0 < 2 and st2.status("a50").get("pct") != 88:
    time.sleep(0.02)
check("client: reads the hello, sends the requests, fills the state",
      st2.status("a50").get("pct") == 88 and [r["path"] for r in conn.sent][:3]
      == ["/battery/state/changed", "/devices/state/changed", "/devices/list"], conn.sent[:4])
check("client: the battery GET follows the list", any(r["path"] == "/battery/dev00000000/state" for r in conn.sent))
check("client: on_change was called", len(changes) >= 2, changes)
n = len(conn.sent)
cl.refresh()
t0 = time.time()
while time.time() - t0 < 1 and len(conn.sent) == n:
    time.sleep(0.02)
check("client: refresh asks the batteries again", conn.sent[n:] and conn.sent[n]["path"] == "/battery/dev00000000/state",
      conn.sent[n:])
t0 = time.time()
cl.stop()
check("client: stop ends the thread within a second", not cl.alive() and time.time() - t0 < 1.0 and conn.closed)

waits = []
tries = []


def no_hub():
    tries.append(1)
    raise Gone("refused")


def fake_sleep(s):
    waits.append(s)
    if len(waits) >= 5:
        cl2.stop_flag.set()


st3 = LB.GHubState()
cl2 = LB.GHubClient(st3, lambda: None, connect=no_hub, sleep=fake_sleep)
cl2.start()
t0 = time.time()
while time.time() - t0 < 2 and cl2.alive():
    time.sleep(0.02)
check("client: G HUB not there: nohub, retries after 5, 10, then 30 s", waits[:5] == [5, 10, 30, 30, 30]
      and st3.status("a50")["kind"] == "nohub", waits)

conn_a = FakeConn([hello, devices_msg(A50), battery_msg("dev00000000", 40), Gone("dropped")])
conn_b = FakeConn([hello, devices_msg(A50), battery_msg("dev00000000", 39)])
conns = [conn_a, conn_b]
seen_nohub = []
st4 = LB.GHubState()
cl3 = LB.GHubClient(st4, lambda: seen_nohub.append(st4.connected), connect=lambda: conns.pop(0),
                    sleep=lambda s: time.sleep(0.01))
cl3.start()
t0 = time.time()
while time.time() - t0 < 2 and st4.status("a50").get("pct") != 39:
    time.sleep(0.02)
cl3.stop()
check("client: a dropped connection is nohub for a moment, then back",
      st4.status("a50").get("pct") == 39 and False in seen_nohub and conn_a.closed, seen_nohub)

# ── the plugin ───────────────────────────────────────────────────────────────


class FakeClient:
    def __init__(self, state, on_change, **kw):
        self.state, self.on_change = state, on_change
        self.started = self.stopped = False
        self.refreshed = 0
        PROBES.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def alive(self):
        return self.started and not self.stopped

    def refresh(self):
        self.refreshed += 1


CONFIG = {}
PROBES = []


class Ctx:
    api_forms = 1

    def __init__(self):
        self.types, self.pushed, self.vpushed = {}, [], []
        self.strings = {}
        self.actions = [{"type": "", "action": ""}] * 12
        self.actions = list(self.actions)
        self.actions[2] = {"type": "logi_battery", "action": ""}
        self.vkeys = [{"pad": "p1", "page": 0, "key": 4, "action": ""}]
        self.dp = type("DP", (), {})()
        self.dp._images, self.dp._page_images = {}, {}

    def load_plugin_config(self, pid):
        return dict(CONFIG.get(pid, {}))

    def save_plugin_config(self, pid, data):
        CONFIG[pid] = json.loads(json.dumps(data))

    def register_translations(self, d):
        self.strings = d["en"]

    def T(self, key):
        return self.strings.get(key, key)

    def register_action_type(self, tid, label, handler, **kw):
        self.types[tid] = (label, handler, kw)

    def get_displaypad_actions(self, page=None):
        return self.actions

    def get_displaypad_current_page(self):
        return 0

    def get_displaypad(self):
        return self.dp

    def push_displaypad_image(self, i, img):
        self.pushed.append((i, img.tobytes()))

    def get_vpad_keys(self, tid):
        return list(self.vkeys) if tid == "logi_battery" else []

    def push_vpad_image(self, pad, key, img):
        self.vpushed.append((pad, key))
        return True


ctx = Ctx()
p = LB.Plugin(ctx, client_class=FakeClient, windows=True)
label, handler, kw = ctx.types["logi_battery"]
check("registered with a form", "form" in kw and label == "Logitech battery", (label, kw.keys()))
form = kw["form"]()
check("first form, no key shown: G HUB is asked in the background, the notice says so",
      form["fields"][0]["id"] == "device" and form["fields"][0]["options"] == [] and len(PROBES) == 1
      and PROBES[0].started and "Reload list" in form["notice"], form)
kw["form"]()
check("a second form while it asks starts no second probe", len(PROBES) == 1)
p.state.connected = True
p.state.handle(devices_msg(A50, MOUSE))
p.state.handle(battery_msg("dev00000000", 55))
form = kw["form"]()
opts = form["fields"][0]["options"]
check("form: the battery devices, the model as value, the long name as label",
      opts == [{"value": "a50", "label": "A50 Gaming Headset"}] and form["fields"][0].get("default") == "a50"
      and form["notice"].startswith("Tested with the A50") and form["tone"] == "", form)
check("the form asks for feedback on other devices, with where",
      "basecamp-plugins/issues" in form["notice"] and "other" in form["notice"].lower())
check("the list is kept in the config", CONFIG.get("logi_battery") == {"devices": [
    {"model": "a50", "name": "A50", "long": "A50 Gaming Headset"}]}, CONFIG)
again = Ctx()
LB.Plugin(again, client_class=FakeClient, windows=True)
f2 = again.types["logi_battery"][2]["form"]()
check("after a restart the form lists the kept devices at once",
      f2["fields"][0]["options"] == [{"value": "a50", "label": "A50 Gaming Headset"}]
      and "Reload list" not in f2["notice"], f2)
lin = Ctx()
pl = LB.Plugin(lin, client_class=FakeClient, windows=False)
lin_notice = lin.types["logi_battery"][2]["form"]()["notice"]
check("form on Linux: says Windows with G HUB only, then the tested note",
      lin_notice.startswith("Works on Windows") and "Tested with the A50" in lin_notice, lin_notice)

p.start()
check("start starts the client", p.client.started)
p.redraw()
check("the key on K3 is drawn once", [i for i, _ in ctx.pushed] == [2], [i for i, _ in ctx.pushed])
check("and the virtual pad key", ctx.vpushed == [("p1", 4)], ctx.vpushed)
frame = ctx.dp._images.get("2", "")
check("the app's key grid gets the frame: a file named like a widget frame",
      os.path.basename(frame) == "dp_logi_battery_p0_k2.png" and os.path.isfile(frame)
      and ctx.dp._page_images.get(0, {}).get("2") == frame, frame)
try:
    from core.devices.displaypad import images as dpi
    # the folder is this test's own, so only the name is asked (the app also checks the folder)
    m = dpi._DRAWN_NAME.match(os.path.basename(frame))
    check("the app takes the name for a frame, not an icon",
          m is not None and m.group(1) not in dpi.ICON_KINDS and (m.group(2), m.group(3)) == ("0", "2"), frame)
except ImportError:
    print("skip  the app's frame check (BASECAMP_APP not set)")
p.redraw()
check("an unchanged state is not pushed again", len(ctx.pushed) == 1 and len(ctx.vpushed) == 1)
p.state.handle(battery_msg("dev00000000", 54, path="/battery/state/changed"))
p.redraw()
check("a change is pushed", len(ctx.pushed) == 2 and len(ctx.vpushed) == 2)
LB.TICK_S = 0.05
p.state.handle(devices_msg(A50, dict(MOUSE, capabilities={"hasBatteryStatus": True})))
p.state.handle(battery_msg("dev00000001", 33))
p.stop()
p.start()
n = len(ctx.pushed)
ctx.actions[2] = {"type": "logi_battery", "action": json.dumps({"v": 1, "device": "g502"})}
t0 = time.time()
while time.time() - t0 < 2 and not any(i == 2 for i, _ in ctx.pushed[n:]):
    time.sleep(0.02)
check("a key switched to another device gets its picture by itself",
      any(i == 2 for i, _ in ctx.pushed[n:]), [i for i, _ in ctx.pushed[n:]])
check("a stored choice is read from the form's value",
      LB.chosen_model(json.dumps({"v": 1, "device": "a50"})) == "a50" and LB.chosen_model("") == ""
      and LB.chosen_model("junk{") == "")
check("a press asks G HUB again and does not fail", handler("") is None and p.client.refreshed == 1)
client = p.client
p.stop()
check("stop stops the client and lets it go", client.stopped and p.client is None)
with open(os.path.join(HERE, "logi_battery", "__init__.py"), encoding="utf-8") as f:
    src = f.read()
check("no em or en dash in the module", "—" not in src and "–" not in src)
check("only localhost", "ws://127.0.0.1:9010" in src and "http" not in src.replace("https://", ""))

if failures:
    print("\n%d FAILED" % len(failures))
    sys.exit(1)
print("\nall ok")
