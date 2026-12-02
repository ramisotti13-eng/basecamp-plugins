#!/usr/bin/env python3
"""NVIDIA App (plugin 1.0.0): the shortcuts read from the registry as the NVIDIA
App keeps them, their names, the key form, the keys sent on a press, the key
picture. No registry, no keyboard: both are stand-ins.

    BASECAMP_APP=/path/to/BaseCamp BASECAMP_TEST_RUNNER=1 python3 test_nvidia_app.py
"""
import importlib.util
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.environ.get("BASECAMP_APP", os.path.expanduser("~/mountain-time-sync"))
if os.path.isdir(APP):
    sys.path.insert(0, APP)
os.environ["HOME"] = tempfile.mkdtemp(prefix="basecamp-nvidia-app-")
os.environ["USERPROFILE"] = os.environ["HOME"]
os.environ["XDG_CONFIG_HOME"] = os.path.join(os.environ["HOME"], ".config")

failures = []


def check(name, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + "%-64s %s" % (name, str(detail)[:100]))
    if not ok:
        failures.append("%s: %s" % (name, detail))


spec = importlib.util.spec_from_file_location("plugin_nvidia_app", os.path.join(HERE, "nvidia_app", "__init__.py"))
NV = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = NV
spec.loader.exec_module(NV)
# frames go to a folder of this test, never the application's own
FRAMES = tempfile.mkdtemp(prefix="basecamp-frames-")
NV._frame_dir = lambda: FRAMES


def dword(n):
    return n.to_bytes(4, "little")


# The values as the NVIDIA App wrote them on a PC (HKCU\...\ShadowPlay\NVSPCAPS).
REG = {
    "DVRHKeyCount": dword(2), "DVRHKey0": dword(0x12), "DVRHKey1": dword(0x79),               # Alt+F10
    "IRToggleHKeyCount": dword(3), "IRToggleHKey0": dword(0x12), "IRToggleHKey1": dword(0x10),
    "IRToggleHKey2": dword(0x79),                                                              # Alt+Shift+F10
    "ManualHKeyCount": dword(2), "ManualHKey0": dword(0x12), "ManualHKey1": dword(0x78),     # Alt+F9
    "ScreenshotHKeyCount": dword(2), "ScreenshotHKey0": dword(0x12), "ScreenshotHKey1": dword(0x70),
    "AnselUIHKeyCount": dword(2), "AnselUIHKey0": dword(0x12), "AnselUIHKey1": dword(0x71),
    "FSUIHKeyV1Count": dword(2), "FSUIHKeyV10": dword(0x12), "FSUIHKeyV11": dword(0x72),
    "GFEOverlayHKeyV2Count": dword(2), "GFEOverlayHKeyV20": dword(0x12), "GFEOverlayHKeyV21": dword(0x5A),
    "PMOCOverlayHKeyCount": dword(2), "PMOCOverlayHKey0": dword(0x12), "PMOCOverlayHKey1": dword(0x52),
    "MicToggleHKeyCount": dword(3), "MicToggleHKey0": dword(0x11), "MicToggleHKey1": dword(0x12),
    "MicToggleHKey2": dword(0x4D),                                                             # Ctrl+Alt+M
}


def reader(values):
    return lambda name: values.get(name)


# ── the shortcuts ────────────────────────────────────────────────────────────

read = reader(REG)
check("save replay: Alt+F10", NV.shortcut("replay_save", read) == [0x12, 0x79], NV.shortcut("replay_save", read))
check("three keys: Alt+Shift+F10", NV.shortcut("replay_toggle", read) == [0x12, 0x10, 0x79])
check("a V2 name (the overlay): Alt+Z", NV.shortcut("overlay", read) == [0x12, 0x5A])
check("every function of the plugin is read", all(NV.shortcut(f, read) for f in NV.FUNCTIONS),
      [f for f in NV.FUNCTIONS if not NV.shortcut(f, read)])
none = dict(REG, ManualHKeyCount=dword(0))
check("a function without a shortcut: None", NV.shortcut("record", reader(none)) is None)
check("no registry key at all: None", NV.shortcut("record", reader({})) is None)
odd = dict(REG, ManualHKeyCount=dword(9))
check("a count with missing parts: None", NV.shortcut("record", reader(odd)) is None)
check("an unknown function: None", NV.shortcut("nope", read) is None)
check("a key code that is no key (0 or above 0xFE): None",
      NV.shortcut("record", reader(dict(REG, ManualHKey1=dword(0)))) is None
      and NV.shortcut("record", reader(dict(REG, ManualHKey1=dword(0x1FF)))) is None)

names = {"shift": "Umschalt", "ctrl": "Strg"}.get
check("names: Alt+F10, Strg+Alt+M, Alt+Umschalt+F10",
      NV.combo_text([0x12, 0x79], names) == "Alt+F10" and NV.combo_text([0x11, 0x12, 0x4D], names) == "Strg+Alt+M"
      and NV.combo_text([0x12, 0x10, 0x79], names) == "Alt+Umschalt+F10",
      [NV.combo_text(c, names) for c in ([0x12, 0x79], [0x11, 0x12, 0x4D], [0x12, 0x10, 0x79])])
check("names: a digit, the backquote, an unknown code",
      NV.combo_text([0x12, 0x31], names) == "Alt+1" and NV.combo_text([0xC0], names) == "`"
      and NV.combo_text([0x12, 0xE5], names) == "Alt+0xE5")

# ── sending ──────────────────────────────────────────────────────────────────

sent = []
NV.send_inputs = lambda events: sent.extend(events)
NV.press([0x11, 0x12, 0x4D])
check("a press: the keys down in order, up in reverse",
      sent == [(0x11, False), (0x12, False), (0x4D, False), (0x4D, True), (0x12, True), (0x11, True)], sent)

# ── the plugin ───────────────────────────────────────────────────────────────


class Ctx:
    api_forms = 1

    def __init__(self):
        self.types, self.pushed, self.vpushed, self.strings = {}, [], [], {}
        self.actions = [{"type": "", "action": ""} for _ in range(12)]
        self.actions[0] = {"type": "nvidia_app", "action": '{"v":1,"fn":"replay_save"}'}
        self.actions[5] = {"type": "nvidia_app", "action": '{"v":1,"fn":"record"}'}
        self.vkeys = [{"pad": "p1", "page": 0, "key": 2, "action": '{"v":1,"fn":"screenshot"}'}]
        self.dp = type("DP", (), {})()
        self.dp._images, self.dp._page_images = {}, {}

    def register_translations(self, d):
        self.strings = d["de"]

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
        self.pushed.append((i, img.size))

    def get_vpad_keys(self, tid):
        return list(self.vkeys) if tid == "nvidia_app" else []

    def push_vpad_image(self, pad, key, img):
        self.vpushed.append((pad, key))
        return True


ctx = Ctx()
values = dict(REG)
p = NV.Plugin(ctx, read=lambda name: values.get(name), windows=True)
label, handler, kw = ctx.types["nvidia_app"]
check("registered with a form", label == "NVIDIA App" and "form" in kw, (label, list(kw)))
form = kw["form"]()
opts = form["fields"][0]["options"]
check("form: the functions with a shortcut, the shortcut in the label",
      [o["value"] for o in opts] == list(NV.FUNCTIONS)
      and opts[1]["label"] == "Instant Replay speichern (Alt+F10)", opts[:2])
values["ManualHKeyCount"] = dword(0)
opts = kw["form"]()["fields"][0]["options"]
check("form: a function without a shortcut is not offered", "record" not in [o["value"] for o in opts])
values["ManualHKeyCount"] = dword(2)

sent.clear()
check("press: the shortcut is sent", handler('{"v":1,"fn":"replay_save"}') is None
      and sent == [(0x12, False), (0x79, False), (0x79, True), (0x12, True)], sent)
values["DVRHKey1"] = dword(0x7A)
sent.clear()
handler('{"v":1,"fn":"replay_save"}')
check("press: a shortcut changed in the NVIDIA App is read anew (Alt+F11)", (0x7A, False) in sent, sent)
values["ManualHKeyCount"] = dword(0)
sent.clear()
r = handler('{"v":1,"fn":"record"}')
check("press: no shortcut set: the key fails with a reason, nothing is sent",
      isinstance(r, str) and r and not sent, (r, sent))
values["ManualHKeyCount"] = dword(2)
check("press: an odd value fails, nothing is sent", isinstance(handler("junk{"), str) and not sent)

p.start()
check("start draws the DisplayPad keys K1 and K6", sorted(i for i, _ in ctx.pushed) == [0, 5]
      and all(s == (102, 102) for _, s in ctx.pushed), ctx.pushed)
check("and the virtual pad key", ctx.vpushed == [("p1", 2)], ctx.vpushed)
check("the app's key grid gets the frames",
      os.path.basename(ctx.dp._images.get("0", "")) == "dp_nvidia_app_p0_k0.png"
      and os.path.isfile(ctx.dp._images["0"]))
p.redraw()
check("an unchanged picture is not pushed again", len(ctx.pushed) == 2 and len(ctx.vpushed) == 1)
NV.TICK_S = 0.05
p.start()
n = len(ctx.pushed)
ctx.actions[0] = {"type": "nvidia_app", "action": '{"v":1,"fn":"mic"}'}
import time as _t
t0 = _t.time()
while _t.time() - t0 < 2 and len(ctx.pushed) == n:
    _t.sleep(0.02)
_t.sleep(0.2)
check("a key edited to another function gets its new picture by itself",
      [i for i, _ in ctx.pushed[n:]] == [0], ctx.pushed[n:])
p.stop()
n = len(ctx.pushed)
ctx.actions[0] = {"type": "nvidia_app", "action": '{"v":1,"fn":"photo"}'}
_t.sleep(0.3)
check("after stop nothing is drawn any more", len(ctx.pushed) == n)
a = NV.render_key("record", [0x12, 0x78], ctx.T)
b = NV.render_key("record", None, ctx.T)
check("the picture: 102 x 102, a missing shortcut looks different", a.size == (102, 102) and a.tobytes() != b.tobytes())

lin = Ctx()
NV.Plugin(lin, read=lambda name: None, windows=False)
check("on Linux the form says Windows only", "Windows" in lin.types["nvidia_app"][2]["form"]()["notice"])
with open(os.path.join(HERE, "nvidia_app", "__init__.py"), encoding="utf-8") as f:
    src = f.read()
check("no em or en dash in the module", "—" not in src and "–" not in src)

if failures:
    print("\n%d FAILED" % len(failures))
    sys.exit(1)
print("\nall ok")
