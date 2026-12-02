"""NVIDIA App: its shortcuts (Instant Replay, recording, screenshot, overlays)
as keys on the pad.

The NVIDIA App keeps its shortcuts in the registry, under
HKCU\\Software\\NVIDIA Corporation\\Global\\ShadowPlay\\NVSPCAPS, one function
per name: "<Name>Count" holds how many keys the shortcut has, "<Name>0",
"<Name>1", ... the Windows virtual-key code of each (4 bytes, little endian),
modifiers first. A press reads the shortcut anew and sends it with SendInput,
so a shortcut changed in the NVIDIA App is right at once. Nothing else is read
or written. Windows only: there is no NVIDIA App on Linux.
"""
import hashlib
import json
import os
import sys
import threading

from PIL import Image, ImageDraw, ImageFont

TYPE_ID = "nvidia_app"
TICK_S = 2.0
REG_PATH = r"Software\NVIDIA Corporation\Global\ShadowPlay\NVSPCAPS"

#: function id -> (registry name, short text on the key, Tabler icon)
FUNCTIONS = {
    "overlay": ("GFEOverlayHKeyV2", "OVERLAY", "layout-dashboard"),
    "replay_save": ("DVRHKey", "REPLAY", "device-floppy"),
    "replay_toggle": ("IRToggleHKey", "REPLAY", "history"),
    "record": ("ManualHKey", "REC", "player-record"),
    "screenshot": ("ScreenshotHKey", "SHOT", "screenshot"),
    "photo": ("AnselUIHKey", "PHOTO", "camera"),
    "filter": ("FSUIHKeyV1", "FILTER", "color-filter"),
    "perf": ("PMOCOverlayHKey", "PERF", "gauge"),
    "mic": ("MicToggleHKey", "MIC", "microphone"),
}

GREEN = (118, 185, 0)
BG = (16, 16, 20)
WHITE = (230, 230, 235)
GREY = (120, 120, 130)
RED = (239, 68, 68)


# ── the shortcuts ───────────────────────────────────────────────────────────

def _registry_reader():
    """name -> the raw value of NVSPCAPS, or None (also off Windows)."""
    try:
        import winreg
    except ImportError:
        return lambda name: None

    def read(name):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH) as key:
                return winreg.QueryValueEx(key, name)[0]
        except OSError:
            return None
    return read


def _dword(raw):
    if isinstance(raw, int):
        return raw
    if isinstance(raw, (bytes, bytearray)) and len(raw) >= 4:
        return int.from_bytes(bytes(raw[:4]), "little")
    return None


def shortcut(fn, read):
    """The virtual-key codes of a function's shortcut, or None when the NVIDIA
    App has none (or the values are odd)."""
    entry = FUNCTIONS.get(fn)
    if entry is None:
        return None
    name = entry[0]
    count = _dword(read(name + "Count"))
    if not count or count > 6:
        return None
    keys = []
    for i in range(count):
        vk = _dword(read("%s%d" % (name, i)))
        if vk is None or not 0 < vk < 0xFF:
            return None
        keys.append(vk)
    return keys


_VK_NAMES = {0x10: "shift", 0x11: "ctrl", 0x12: "Alt", 0x5B: "Win", 0x20: "Space", 0x09: "Tab",
             0x0D: "Enter", 0x1B: "Esc", 0x2C: "PrtScr", 0x2D: "Ins", 0x2E: "Del", 0x24: "Home",
             0x23: "End", 0x21: "PgUp", 0x22: "PgDn", 0xC0: "`", 0xBD: "-", 0xBB: "=", 0xDB: "[",
             0xDD: "]", 0xDC: "\\", 0xBA: ";", 0xDE: "'", 0xBC: ",", 0xBE: ".", 0xBF: "/"}


def combo_text(keys, T):
    """"Alt+F10" (Shift and Ctrl in the interface's language)."""
    out = []
    for vk in keys or []:
        if 0x70 <= vk <= 0x87:
            out.append("F%d" % (vk - 0x6F))
        elif 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
            out.append(chr(vk))
        elif vk in (0x10, 0x11):
            out.append(T(_VK_NAMES[vk]) or _VK_NAMES[vk].capitalize())
        elif vk in _VK_NAMES:
            out.append(_VK_NAMES[vk])
        else:
            out.append("0x%02X" % vk)
    return "+".join(out)


# ── sending ─────────────────────────────────────────────────────────────────

def _send_inputs_win(events):
    """events: (vk, up) in order, sent with one SendInput call."""
    import ctypes
    from ctypes import wintypes as W

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD),
                    ("time", W.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", W.DWORD), ("u", _U)]

    extended = {0x2D, 0x2E, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x5B, 0x2C}
    arr = (INPUT * len(events))()
    for i, (vk, up) in enumerate(events):
        arr[i].type = 1                                  # INPUT_KEYBOARD
        arr[i].u.ki.wVk = vk
        arr[i].u.ki.dwFlags = (0x2 if up else 0) | (0x1 if vk in extended else 0)
    ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))


send_inputs = _send_inputs_win


def press(keys):
    """Hold the keys in order, let go in reverse."""
    send_inputs([(vk, False) for vk in keys] + [(vk, True) for vk in reversed(keys)])


def chosen_function(value):
    try:
        data = json.loads(value) if value else {}
    except (TypeError, ValueError):
        return ""
    return str(data.get("fn") or "") if isinstance(data, dict) else ""


# ── the picture ─────────────────────────────────────────────────────────────

_FONTS = ("C:\\Windows\\Fonts\\segoeuib.ttf", "C:\\Windows\\Fonts\\arialbd.ttf",
          "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
          "/usr/share/fonts/google-noto/NotoSans-Bold.ttf")
_font_cache = {}


def _font(size):
    if size not in _font_cache:
        f = None
        for path in _FONTS:
            if os.path.isfile(path):
                try:
                    f = ImageFont.truetype(path, size)
                    break
                except OSError:
                    pass
        if f is None:
            try:
                f = ImageFont.load_default(size)
            except TypeError:
                f = ImageFont.load_default()
        _font_cache[size] = f
    return _font_cache[size]


def _centered(draw, y, text, size, fill):
    font = _font(size)
    while size > 8 and draw.textlength(text, font=font) > 94:
        size -= 1
        font = _font(size)
    draw.text(((102 - draw.textlength(text, font=font)) / 2, y), text, fill=fill, font=font)


_icon_cache = {}


def _icon(name, px):
    """(font, glyph) of a Tabler icon from the application's key designer
    (MIT licence, bundled with the application since 4.2), or None."""
    key = (name, px)
    if key not in _icon_cache:
        found = None
        try:
            from core import key_designer as kd
            folder, index = kd.icons_dir(), kd.icon_index()
            entry = (index or {}).get("icons", {}).get(name)
            if folder and entry:
                font = ImageFont.truetype(os.path.join(folder, "tabler-icons.ttf"), px)
                found = (font, chr(int(entry["u"], 16)))
        except Exception:
            found = None
        _icon_cache[key] = found
    return _icon_cache[key]


def render_key(fn, keys, T):
    """The key's picture: NVIDIA's green on top, a symbol and what it does,
    its shortcut at the bottom. Without the application's symbols (before
    4.2) the text is drawn larger instead."""
    img = Image.new("RGB", (102, 102), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 101, 4], fill=GREEN)
    entry = FUNCTIONS.get(fn, ("", "?", ""))
    short, icon = entry[1], entry[2]
    sub = T("nv_sub_" + fn)
    label = short if not sub or sub == "nv_sub_" + fn else "%s %s" % (short, sub.upper())
    glyph = _icon(icon, 40) if icon else None
    if glyph:
        font, ch = glyph
        d.text((51, 30), ch, font=font, fill=RED if fn == "record" else GREEN, anchor="mm")
        _centered(d, 56, label, 13, WHITE)
    else:
        _centered(d, 14, "NVIDIA", 12, GREEN)
        _centered(d, 34, short, 22, WHITE)
    _centered(d, 80, combo_text(keys, T) if keys else T("nv_unset"), 13, WHITE if keys else RED)
    return img


def _frame_dir():
    try:
        from shared.config import FRAME_DIR
        return FRAME_DIR
    except ImportError:
        from shared.config import CONFIG_DIR
        return CONFIG_DIR


def _save_frame(img, path):
    tmp = "%s.%d.tmp" % (path, os.getpid())
    img.save(tmp, "PNG")
    os.replace(tmp, path)


# ── the plugin ──────────────────────────────────────────────────────────────

STRINGS = {
    "en": {"nv_type": "NVIDIA App", "nv_function": "Function", "shift": "Shift", "ctrl": "Ctrl",
           "nv_unset": "no shortcut",
           "nv_fn_overlay": "Open the overlay", "nv_fn_replay_save": "Save Instant Replay",
           "nv_fn_replay_toggle": "Instant Replay on/off", "nv_fn_record": "Start/stop recording",
           "nv_fn_screenshot": "Screenshot", "nv_fn_photo": "Photo mode", "nv_fn_filter": "Game filter",
           "nv_fn_perf": "Performance overlay on/off", "nv_fn_mic": "Microphone on/off",
           "nv_sub_replay_save": "save", "nv_sub_replay_toggle": "on/off", "nv_sub_perf": "overlay",
           "nv_sub_mic": "on/off", "nv_sub_record": "start/stop",
           "nv_failed_unset": "The NVIDIA App has no shortcut for this",
           "nv_failed_value": "No function chosen",
           "nv_notice": "Sends the shortcut set in the NVIDIA App, read anew on each press. Functions without a shortcut there are not listed.",
           "nv_notice_none": "No shortcuts of the NVIDIA App found. Is the NVIDIA App installed?",
           "nv_notice_linux": "Works on Windows with the NVIDIA App only."},
    "de": {"nv_type": "NVIDIA App", "nv_function": "Funktion", "shift": "Umschalt", "ctrl": "Strg",
           "nv_unset": "kein Kürzel",
           "nv_fn_overlay": "Overlay öffnen", "nv_fn_replay_save": "Instant Replay speichern",
           "nv_fn_replay_toggle": "Instant Replay an/aus", "nv_fn_record": "Aufnahme starten/stoppen",
           "nv_fn_screenshot": "Screenshot", "nv_fn_photo": "Fotomodus", "nv_fn_filter": "Spielfilter",
           "nv_fn_perf": "Leistungs-Overlay an/aus", "nv_fn_mic": "Mikrofon an/aus",
           "nv_sub_replay_save": "speichern", "nv_sub_replay_toggle": "an/aus", "nv_sub_perf": "Overlay",
           "nv_sub_mic": "an/aus", "nv_sub_record": "Start/Stopp",
           "nv_failed_unset": "Die NVIDIA App hat dafür kein Kürzel",
           "nv_failed_value": "Keine Funktion gewählt",
           "nv_notice": "Sendet das Kürzel, das in der NVIDIA App eingestellt ist, bei jedem Druck neu gelesen. Funktionen ohne Kürzel dort stehen nicht in der Liste.",
           "nv_notice_none": "Keine Kürzel der NVIDIA App gefunden. Ist die NVIDIA App installiert?",
           "nv_notice_linux": "Funktioniert nur unter Windows mit der NVIDIA App."},
}


class Plugin:
    def __init__(self, ctx, read=None, windows=None):
        self.ctx = ctx
        self.windows = sys.platform.startswith("win") if windows is None else windows
        self._read = read or _registry_reader()
        self._lock = threading.Lock()
        self._dp = {}
        self._vp = {}
        self._stop = threading.Event()
        ctx.register_translations(STRINGS)
        if getattr(ctx, "api_forms", 0) >= 1:
            ctx.register_action_type(TYPE_ID, ctx.T("nv_type"), self._press, form=self._form)
        else:
            ctx.register_action_type(TYPE_ID, ctx.T("nv_type"), self._press,
                                     value_options=lambda: [('{"v":1,"fn":"%s"}' % f, ctx.T("nv_fn_" + f))
                                                            for f in FUNCTIONS])

    def _form(self):
        T = self.ctx.T
        opts = []
        for fn in FUNCTIONS:
            keys = shortcut(fn, self._read)
            if keys:
                opts.append({"value": fn, "label": "%s (%s)" % (T("nv_fn_" + fn), combo_text(keys, T))})
        if not self.windows:
            notice, tone = T("nv_notice_linux"), "warn"
        elif not opts:
            notice, tone = T("nv_notice_none"), "warn"
        else:
            notice, tone = T("nv_notice"), ""
        field = {"id": "fn", "kind": "select", "label": T("nv_function"), "required": True, "options": opts}
        return {"v": 1, "fields": [field], "notice": notice, "tone": tone}

    def _press(self, value):
        fn = chosen_function(value)
        if fn not in FUNCTIONS:
            return self.ctx.T("nv_failed_value")
        keys = shortcut(fn, self._read)
        if not keys:
            return self.ctx.T("nv_failed_unset")
        press(keys)
        return None

    # pictures: drawn when a page with such a key comes on, and on request
    def start(self):
        with self._lock:
            self._dp.clear()
            self._vp.clear()
        self._stop.set()
        stop = threading.Event()
        self._stop = stop
        self.redraw()
        threading.Thread(target=self._tick, args=(stop,), name="nvidia-app", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _tick(self, stop):
        """A key edited on the page that is on (another function, another
        device) gets its new picture within 2 s; unchanged keys are not sent."""
        while not stop.wait(TICK_S):
            try:
                self.redraw()
            except Exception as e:
                print("[%s] redraw: %s" % (TYPE_ID, e), flush=True)

    def _picture(self, value):
        fn = chosen_function(value)
        return render_key(fn, shortcut(fn, self._read), self.ctx.T)

    def redraw(self):
        with self._lock:
            try:
                page = int(self.ctx.get_displaypad_current_page())
            except Exception:
                page = 0
            try:
                actions = self.ctx.get_displaypad_actions(page) or []
            except Exception:
                actions = []
            for i, act in enumerate(actions):
                if not isinstance(act, dict) or act.get("type") != TYPE_ID:
                    self._dp.pop(i, None)
                    continue
                img = self._picture(act.get("action", ""))
                h = hashlib.md5(img.tobytes()).hexdigest()
                if self._dp.get(i) == h:
                    continue
                self._dp[i] = h
                self._show_in_app(page, i, img)
                try:
                    self.ctx.push_displaypad_image(i, img)
                except Exception as e:
                    print("[nvidia_app] DisplayPad: %s" % e, flush=True)
            get = getattr(self.ctx, "get_vpad_keys", None)
            push = getattr(self.ctx, "push_vpad_image", None)
            if get is None or push is None:
                return
            try:
                keys = get(TYPE_ID) or []
            except Exception:
                keys = []
            for k in keys:
                try:
                    mark = (k["pad"], k["page"], k["key"])
                except (KeyError, TypeError):
                    continue
                img = self._picture(k.get("action", ""))
                h = hashlib.md5(img.tobytes()).hexdigest()
                if self._vp.get(mark) == h:
                    continue
                try:
                    if push(k["pad"], k["key"], img):
                        self._vp[mark] = h
                except Exception as e:
                    print("[nvidia_app] virtual pad: %s" % e, flush=True)

    def _show_in_app(self, page, i, img):
        try:
            path = os.path.join(_frame_dir(), "dp_nvidia_app_p%d_k%d.png" % (page, i))
            _save_frame(img, path)
            dp = self.ctx.get_displaypad()
            if dp is not None:
                dp._images[str(i)] = path
                if hasattr(dp, "_page_images"):
                    dp._page_images.setdefault(page, {})[str(i)] = path
        except Exception as e:
            print("[nvidia_app] preview: %s" % e, flush=True)
