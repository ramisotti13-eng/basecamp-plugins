"""Philips Hue -- control Hue lights from DisplayPad buttons."""
import json
import os
import re
import threading
import time
import urllib.request
import customtkinter as ctk
from PIL import Image, ImageDraw

try:
    from shared.ui_helpers import BG, BG2, BG3, FG, FG2, BLUE, GRN, RED, YLW, BORDER
except ImportError:
    BG, BG2, BG3 = "#0e0e1a", "#16162a", "#222244"
    FG, FG2 = "#e0e0e0", "#707090"
    BLUE, GRN, RED, YLW = "#0ea5e9", "#22c55e", "#dc2626", "#f5c542"
    BORDER = "#2a2a4a"

_AMBER = "#f59e0b"
_PURPLE = "#a855f7"


# ── Hue Bridge HTTP ─────────────────────────────────────────────────────────

def _hue(method, bridge_ip, api_key, path, data=None):
    """Single HTTP helper for all Hue Bridge calls.

    Returns whatever the bridge answered, or None if it did not answer at
    all. A V1 bridge says no with HTTP 200 and a list of error objects, so a
    refusal is a perfectly good answer and reaches the caller as one; use
    _hue_error() to read it (#16).
    """
    try:
        url = f"http://{bridge_ip}/api/{api_key}/{path}" if api_key else f"http://{bridge_ip}/api"
        body = json.dumps(data).encode() if data else None
        req = urllib.request.Request(url, data=body, method=method,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as resp:
            return json.loads(resp.read())
    except Exception:
        return None


# The key fonts: Noto or DejaVu on Linux, Segoe UI or Arial on Windows. Pillow's
# own small bitmap font only when none is there (it was the only one on
# Windows, where the Linux paths do not exist).
_FONT_FILES = {
    True: ("/usr/share/fonts/google-noto/NotoSans-Bold.ttf", "/usr/share/fonts/noto/NotoSans-Bold.ttf",
           "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
           r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
    False: ("/usr/share/fonts/google-noto/NotoSans-Regular.ttf", "/usr/share/fonts/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf"),
}
_font_cache = {}


def _key_font(bold, size):
    from PIL import ImageFont
    key = (bool(bold), size)
    if key not in _font_cache:
        font = None
        for path in _FONT_FILES[bool(bold)]:
            if os.path.isfile(path):
                try:
                    font = ImageFont.truetype(path, size)
                    break
                except OSError:
                    pass
        _font_cache[key] = font or ImageFont.load_default()
    return _font_cache[key]


# The pairing, kept outside the plugin's folder as well. The plugin's own
# config.json sits in its folder, and an application before 4.2.2 removed that
# folder with everything in it on each plugin update: the bridge had to be
# paired again after every update.
def _pairing_file(ctx):
    base = getattr(ctx, "config_dir", None)
    return os.path.join(base, "plugin_data", "hue_control.json") if base else None


def _read_pairing(ctx):
    path = _pairing_file(ctx)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("bridge_ip") and data.get("api_key"):
            return {"bridge_ip": str(data["bridge_ip"]), "api_key": str(data["api_key"])}
    except (OSError, TypeError, ValueError):
        pass
    return None


def _write_pairing(ctx, ip, key):
    path = _pairing_file(ctx)
    if not path or not ip or not key:
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"bridge_ip": ip, "api_key": key}, f)
        os.replace(tmp, path)
    except OSError as e:
        print(f"[hue_control] keeping the pairing: {e}", flush=True)


def _fit_lines(draw, text, font, width=94, max_lines=1):
    """`text` broken at spaces into at most `max_lines` lines that each fit
    `width` pixels; the last one ends in an ellipsis when the rest does not
    fit. Measured in pixels: a count of letters cut "Energie tanken" to
    "Energie tan..." on a key with room for both words on two lines."""
    words, lines = str(text).split(), []
    while words and len(lines) < max_lines:
        line = words.pop(0)
        while words and draw.textlength(line + " " + words[0], font=font) <= width:
            line += " " + words.pop(0)
        lines.append(line)
    if not lines:
        return [""]
    last = lines[-1]
    if words or draw.textlength(last, font=font) > width:
        while last and draw.textlength(last + "\u2026", font=font) > width:
            last = last[:-1]
        lines[-1] = last.rstrip() + "\u2026"
    return lines


def _hue_error(result):
    """What the bridge refused with, as text, or None if it did not refuse.

    The V1 API answers `[{"error": {"type": 1, "description": "unauthorized
    user"}}]` for a key it does not know, with a 200 beside it. Every caller
    here only checked whether it had a dict, so a stored key that the bridge
    had forgotten was indistinguishable from a bridge that was switched off,
    and both came out as a bare "Not connected" (#16).
    """
    if isinstance(result, list):
        for item in result:
            if isinstance(item, dict) and "error" in item:
                err = item["error"]
                if isinstance(err, dict):
                    return (err.get("description")
                            or "bridge error %s" % err.get("type", "?"))
                return str(err)
    return None


def _xy_to_rgb(x, y, bri=254):
    z = 1.0 - x - y if y > 0 else 0
    Y = bri / 254.0
    X = (Y / y) * x if y > 0 else 0
    Z = (Y / y) * z if y > 0 else 0
    r = X * 1.656492 - Y * 0.354851 - Z * 0.255038
    g = -X * 0.707196 + Y * 1.655397 + Z * 0.036152
    b = X * 0.051713 - Y * 0.121364 + Z * 1.011530
    r = 12.92 * r if r <= 0.0031308 else (1.055 * (r ** (1 / 2.4)) - 0.055)
    g = 12.92 * g if g <= 0.0031308 else (1.055 * (g ** (1 / 2.4)) - 0.055)
    b = 12.92 * b if b <= 0.0031308 else (1.055 * (b ** (1 / 2.4)) - 0.055)
    return tuple(max(0, min(255, int(c * 255))) for c in (r, g, b))


def _ct_to_rgb(ct):
    kelvin = max(1000, min(10000, 1000000 // ct)) if ct else 4000
    t = kelvin / 100.0
    if t <= 66:
        r = 255
        g = max(0, min(255, int(99.47 * pow(t, 0.3901) - 161.12))) if t > 1 else 0
        b = 0 if t <= 19 else max(0, min(255, int(138.52 * pow(t - 10, 0.50) - 305.04)))
    else:
        r = max(0, min(255, int(329.70 * pow(t - 60, -0.1332))))
        g = max(0, min(255, int(288.12 * pow(t - 60, -0.0755))))
        b = 255
    return (r, g, b)


def _light_rgb(state):
    if not state.get("on", False):
        return (40, 40, 40)
    bri = state.get("bri", 254)
    cm = state.get("colormode", "ct")
    if cm == "xy" and "xy" in state:
        return _xy_to_rgb(state["xy"][0], state["xy"][1], bri)
    if cm == "ct" and "ct" in state:
        rgb = _ct_to_rgb(state["ct"])
        f = bri / 254.0
        return (int(rgb[0] * f), int(rgb[1] * f), int(rgb[2] * f))
    f = bri / 254.0
    return (int(255 * f), int(200 * f), int(120 * f))


# ── Plugin ───────────────────────────────────────────────────────────────────


def _current_page(ctx):
    """The page that is on the pad right now, 0 if it cannot be asked.

    The frame files are named after it: two pages can put the same widget on
    the same physical key with different settings, and a name keyed on the key
    index alone meant both wrote to one file, so whichever rendered last
    decided what the other page showed (#88).
    """
    try:
        return int(ctx.get_displaypad_current_page())
    except Exception:
        return 0


def _frame_dir():
    """Where the frames go: in memory from BaseCamp 3.2.3 on, so that a key
    redrawn every second does not write to the disk every second (#105). An
    older application has no FRAME_DIR and gets them in its config directory,
    which is where it looks for them."""
    try:
        from shared.config import FRAME_DIR
        return FRAME_DIR
    except ImportError:
        from shared.config import CONFIG_DIR
        return CONFIG_DIR


def _save_frame(img, path):
    """Write the frame beside its destination and move it into place.

    The upload worker reads these files while we write them, and a PIL save
    straight onto the destination is not atomic: a reader that catches it half
    written gets "cannot identify image file" (#89).
    """
    import os as _os
    tmp = "%s.%d.tmp" % (path, _os.getpid())
    # The format has to be named: PIL takes it from the file extension, and
    # the extension here is .tmp.
    img.save(tmp, "PNG")
    _os.replace(tmp, path)

class Plugin:
    panel_id = "hue_control"
    panel_label = "Philips Hue"

    def __init__(self, ctx):
        self.ctx = ctx
        self._stop = threading.Event()
        self._lock = threading.Lock()

        cfg = ctx.load_plugin_config("hue_control")
        self._bridge_ip = cfg.get("bridge_ip", "")
        self._api_key = cfg.get("api_key", "")
        if self._bridge_ip and self._api_key:
            if _read_pairing(ctx) != {"bridge_ip": self._bridge_ip, "api_key": self._api_key}:
                _write_pairing(ctx, self._bridge_ip, self._api_key)
        else:
            kept = _read_pairing(ctx)
            if kept:                    # an update took the config: the bridge stays paired
                self._bridge_ip, self._api_key = kept["bridge_ip"], kept["api_key"]
                cfg = dict(cfg) if isinstance(cfg, dict) else {}
                cfg.update(kept)
                try:
                    ctx.save_plugin_config("hue_control", cfg)
                except Exception:
                    pass

        self._lights = {}
        self._groups = {}
        self._scenes = {}
        snap = cfg.get("catalog")
        # What the bridge last told us (names and ids, no state), so a key can
        # be edited with the bridge off.
        self._snapshot = snap if isinstance(snap, dict) and isinstance(snap.get("targets"), list) else None
        self._snapshot_saved = json.dumps(self._snapshot, sort_keys=True) if self._snapshot else ""
        self._snapshot_ts = 0.0
        self._last_fetch_ts = 0.0
        self._logged = set()
        self._dim_lock = threading.Lock()
        self._dim_state = {}
        self._connected = False
        self._last_error = ""   # why not, for the status line (#16)
        self._win = None  # HueWindow instance
        self._fetching = False
        self._waiters = []      # run on the interface thread after a fetch
        self._pair_state = ""   # "", "pairing", "paired", "failed" (page)
        self._ip_draft = None   # the bridge IP typed on the page, not paired yet
        self._page_kicked = False

        ctx.register_translations({
            "en": {
                "hue_title":       "Philips Hue",
                "hue_open":        "Open Hue Control",
                "hue_bridge_ip":   "Bridge IP",
                "hue_pair":        "Pair",
                "hue_pairing":     "Press bridge button...",
                "hue_paired":      "Paired!",
                "hue_pair_fail":   "Pairing failed",
                "hue_connected":   "Connected",
                "hue_disconnected": "Not connected",
                "hue_no_bridge":   "Enter Bridge IP and pair first",
                "hue_connecting":  "Asking the bridge...",
                "hue_lights":      "Lights",
                "hue_groups":      "Groups",
                "hue_scenes":      "Scenes",
                "hue_on":          "ON",
                "hue_off":         "OFF",
                "hue_all_on":      "All On",
                "hue_all_off":     "All Off",
                "hue_retry":       "Try again",
                "hue_retrying":    "Trying...",
                "hue_toggle":      "Hue: Toggle Light",
                "hue_scene":       "Hue: Activate Scene",
                "hue_bri":         "Hue: Brightness",
                "hue_brightness":  "Brightness",
                "hue_power":       "On",
                "hue_action":      "Hue",
                "hue_all_lights":  "All lights",
                "hue_f_target":    "Light or room",
                "hue_f_action":    "Action",
                "hue_f_level":     "Brightness (percent)",
                "hue_f_color":     "Colour",
                "hue_f_scene":     "Scene",
                "hue_op_toggle":   "Toggle",
                "hue_op_on":       "Switch on",
                "hue_op_off":      "Switch off",
                "hue_op_brighter": "Brighter (10 percent, for repeat while held)",
                "hue_op_darker":   "Darker (10 percent, for repeat while held)",
                "hue_op_bri":      "Brightness",
                "hue_op_color":    "Colour",
                "hue_op_scene":    "Scene",
                "hue_op_scene_toggle": "Scene on/off",
                "hue_group_rooms": "Rooms",
                "hue_group_lights": "Lights",
                "hue_notice_stale": "The bridge is not reachable; showing the last known lights.",
                "hue_notice_unpaired": "No bridge paired yet: pair it in Settings > Plugins > Philips Hue.",
                "hue_err_no_bridge": "No bridge paired",
                "hue_err_no_answer": "The bridge did not answer",
                "hue_err_not_found": "Light, room or scene not found on the bridge",
                "hue_err_bad_value": "Unreadable Hue key",
            },
            "de": {
                "hue_title":       "Philips Hue",
                "hue_open":        "Hue Steuerung öffnen",
                "hue_bridge_ip":   "Bridge IP",
                "hue_pair":        "Koppeln",
                "hue_pairing":     "Bridge-Taste drücken...",
                "hue_paired":      "Gekoppelt!",
                "hue_pair_fail":   "Kopplung fehlgeschlagen",
                "hue_connected":   "Verbunden",
                "hue_disconnected": "Nicht verbunden",
                "hue_no_bridge":   "Bridge-IP eingeben und koppeln",
                "hue_connecting":  "Frage die Bridge...",
                "hue_lights":      "Lampen",
                "hue_groups":      "Gruppen",
                "hue_scenes":      "Szenen",
                "hue_on":          "AN",
                "hue_off":         "AUS",
                "hue_all_on":      "Alles an",
                "hue_all_off":     "Alles aus",
                "hue_retry":       "Erneut versuchen",
                "hue_retrying":    "Versuche...",
                "hue_toggle":      "Hue: Licht umschalten",
                "hue_scene":       "Hue: Szene aktivieren",
                "hue_bri":         "Hue: Helligkeit",
                "hue_brightness":  "Helligkeit",
                "hue_power":       "An",
                "hue_action":      "Hue",
                "hue_all_lights":  "Alle Lampen",
                "hue_f_target":    "Lampe oder Raum",
                "hue_f_action":    "Aktion",
                "hue_f_level":     "Helligkeit (Prozent)",
                "hue_f_color":     "Farbe",
                "hue_f_scene":     "Szene",
                "hue_op_toggle":   "Umschalten",
                "hue_op_on":       "Einschalten",
                "hue_op_off":      "Ausschalten",
                "hue_op_brighter": "Heller (10 Prozent, für Wiederholen beim Halten)",
                "hue_op_darker":   "Dunkler (10 Prozent, für Wiederholen beim Halten)",
                "hue_op_bri":      "Helligkeit",
                "hue_op_color":    "Farbe",
                "hue_op_scene":    "Szene",
                "hue_op_scene_toggle": "Szene an/aus",
                "hue_group_rooms": "Räume",
                "hue_group_lights": "Lampen",
                "hue_notice_stale": "Die Bridge ist nicht erreichbar; es werden die zuletzt bekannten Lampen gezeigt.",
                "hue_notice_unpaired": "Noch keine Bridge gekoppelt: koppele sie unter Einstellungen > Plugins > Philips Hue.",
                "hue_err_no_bridge": "Keine Bridge gekoppelt",
                "hue_err_no_answer": "Die Bridge antwortet nicht",
                "hue_err_not_found": "Lampe, Raum oder Szene nicht auf der Bridge gefunden",
                "hue_err_bad_value": "Hue-Taste nicht lesbar",
            }
        })

        self._register_actions(ctx)

    def _register_actions(self, ctx):
        """The new "hue" type with its picking form on an application that
        has value forms (ctx.api_forms), the three old types beside it. On
        a new application the old ones are legacy (kept out of the menu,
        still running); on an older one they are all there is, each with a
        flat dropdown."""
        level = getattr(ctx, "api_forms", 0)
        forms = isinstance(level, int) and level >= 1
        old = (("hue_toggle", self._action_toggle, self._flat_toggle),
               ("hue_scene", self._action_scene, self._flat_scene),
               ("hue_bri", self._action_bri, self._flat_bri))
        for tid, handler, flat in old:
            try:
                if forms:
                    ctx.register_action_type(tid, ctx.T(tid), handler, value_options=flat, legacy=True)
                else:
                    ctx.register_action_type(tid, ctx.T(tid), handler, value_options=flat)
            except TypeError:
                ctx.register_action_type(tid, ctx.T(tid), handler)
        if forms:
            try:
                ctx.register_action_type("hue", ctx.T("hue_action"), self._action_hue, form=self._value_form)
            except TypeError:
                pass

    # ── Panel (minimal — just a launcher) ────────────────────────────────────

    def create_panel(self, parent):
        frame = ctk.CTkFrame(parent, fg_color=BG, corner_radius=0)

        hdr = ctk.CTkFrame(frame, fg_color="transparent")
        hdr.pack(fill="x", padx=16, pady=(14, 4))
        ctk.CTkLabel(hdr, text=self.ctx.T("hue_title"),
                     font=("Helvetica", 14, "bold"), text_color=FG).pack(side="left")
        self._panel_status = ctk.CTkLabel(hdr, text="", font=("Helvetica", 10), text_color=FG2)
        self._panel_status.pack(side="right")

        # Bridge IP row
        cfg_frame = ctk.CTkFrame(frame, fg_color=BG2, corner_radius=6)
        cfg_frame.pack(fill="x", padx=16, pady=(8, 4))
        row = ctk.CTkFrame(cfg_frame, fg_color="transparent")
        row.pack(fill="x", padx=10, pady=8)
        ctk.CTkLabel(row, text=self.ctx.T("hue_bridge_ip"),
                     font=("Helvetica", 10), text_color=FG2).pack(side="left")
        self._ip_entry = ctk.CTkEntry(row, width=160, height=28, fg_color=BG3,
                                       border_color=BORDER, text_color=FG, font=("Helvetica", 11))
        self._ip_entry.pack(side="left", padx=(8, 8))
        if self._bridge_ip:
            self._ip_entry.insert(0, self._bridge_ip)
        self._pair_btn = ctk.CTkButton(
            row, text=self.ctx.T("hue_pair"), font=("Helvetica", 10, "bold"),
            fg_color=BLUE, hover_color="#0284c7", text_color=FG,
            height=28, width=80, corner_radius=4, command=self._start_pairing)
        self._pair_btn.pack(side="left")
        self._pair_lbl = ctk.CTkLabel(row, text="", font=("Helvetica", 10), text_color=FG2)
        self._pair_lbl.pack(side="left", padx=(10, 0))

        # Open button
        ctk.CTkButton(
            frame, text=self.ctx.T("hue_open"),
            font=("Helvetica", 12, "bold"),
            fg_color=BLUE, hover_color="#0284c7", text_color=FG,
            height=36, width=200, corner_radius=6,
            command=self._open_window
        ).pack(padx=16, pady=(20, 8))

        self._update_panel_status()
        self.refresh_async()
        return frame

    def _update_panel_status(self):
        if not hasattr(self, "_panel_status"):
            return
        if self._connected:
            n = len(self._lights)
            self._panel_status.configure(
                text=f"\u2022 {self.ctx.T('hue_connected')}  ({n} lights)", text_color=GRN)
        elif self._fetching and not self._last_error:
            self._panel_status.configure(
                text=f"\u2022 {self.ctx.T('hue_connecting')}", text_color=FG2)
        else:
            why = getattr(self, "_last_error", "")
            text = f"\u2022 {self.ctx.T('hue_disconnected')}"
            if why:
                text += f": {why}"
            self._panel_status.configure(text=text, text_color=RED)

    # ── Hue Control Window ───────────────────────────────────────────────────

    def _open_window(self):
        self.refresh_async()
        if self._win and self._win.winfo_exists():
            self._win.focus()
            return
        self._win = HueWindow(self)

    # ── Pairing ──────────────────────────────────────────────────────────────

    def _start_pairing(self):
        ip = self._ip_entry.get().strip()
        if not ip:
            return
        self._bridge_ip = ip
        self._pair_lbl.configure(text=self.ctx.T("hue_pairing"), text_color=YLW)
        self._pair_btn.configure(state="disabled")
        self._pair_state = "pairing"
        threading.Thread(target=self._pair_loop, args=(ip,), daemon=True).start()

    def _pair_loop(self, ip):
        for _ in range(30):
            if self._stop.is_set():
                return
            result = _hue("POST", ip, None, "", {"devicetype": "basecamp_linux#hue"})
            if result and isinstance(result, list) and len(result) > 0:
                if "success" in result[0]:
                    self._api_key = result[0]["success"]["username"]
                    self.ctx.save_plugin_config("hue_control", {
                        "bridge_ip": self._bridge_ip, "api_key": self._api_key})
                    _write_pairing(self.ctx, self._bridge_ip, self._api_key)
                    self._snapshot, self._snapshot_saved = None, ""   # another bridge, another list
                    self.ctx.schedule(0, lambda: self._on_paired(True))
                    return
            self._stop.wait(1)
        self.ctx.schedule(0, lambda: self._on_paired(False))

    def _on_paired(self, ok):
        self._pair_state = "paired" if ok else "failed"
        # The panel may never have been built (pairing started on the page).
        if getattr(self, "_pair_btn", None) is not None:
            self._pair_btn.configure(state="normal")
            self._pair_lbl.configure(
                text=self.ctx.T("hue_paired") if ok else self.ctx.T("hue_pair_fail"),
                text_color=GRN if ok else RED)
        self._refresh_page()
        if ok:
            # Nothing asked the bridge after pairing, so a window opened
            # before it went on saying there was no bridge (#16).
            self.refresh_async()

    def refresh_async(self, on_done=None):
        """Ask the bridge for its lights, groups and scenes, off the
        interface thread. `on_done` runs on the interface thread afterwards.

        The service polls the bridge, but it only runs while a Hue key is on
        the page the pad shows. Everything else that shows the bridge's state
        (this panel, the control window, the dropdowns in the Button Actions
        window) found nothing on any other page and said to pair a bridge
        that was paired, until a page with a Hue key came up and filled it
        all in (#16). They ask for it themselves now.

        Returns whether a bridge is configured to ask.
        """
        if not (self._bridge_ip and self._api_key):
            return False
        if on_done is not None:
            with self._lock:
                self._waiters.append(on_done)
        if self._fetching:
            return True             # the answer on its way serves this too
        self._fetching = True
        self._update_panel_status()

        def run():
            try:
                self._fetch(include_scenes=True)
            finally:
                self._fetching = False
        threading.Thread(target=run, daemon=True).start()
        return True

    # ── State fetching ───────────────────────────────────────────────────────

    def _fetch(self, include_scenes=False):
        """Fetch state from bridge. Called from background thread."""
        if not self._bridge_ip or not self._api_key:
            return
        lights = _hue("GET", self._bridge_ip, self._api_key, "lights")
        groups = _hue("GET", self._bridge_ip, self._api_key, "groups")
        self._last_fetch_ts = time.time()
        with self._lock:
            if isinstance(lights, dict):
                self._lights = lights
                self._connected = True
                self._last_error = ""
                if isinstance(groups, dict):
                    # Entertainment groups are set up by the sync software and
                    # do not appear in the Hue app, so a second group holding
                    # the same lights showed up here with no way to tell what
                    # it was or where it came from (#16).
                    self._groups = {
                        k: v for k, v in groups.items()
                        if isinstance(v, dict)
                        and v.get("type") != "Entertainment"}
            else:
                self._connected = False
                # Why, so the screen can say more than "not connected": a key
                # the bridge has forgotten and a bridge that is switched off
                # used to look exactly the same from here (#16).
                self._last_error = (_hue_error(lights)
                                    or f"no answer from {self._bridge_ip}")
        if not self._connected:
            # Out through the same door as a good fetch. The status line and
            # the window are only ever refreshed from there, so returning
            # straight from the branch above is what kept the reason off the
            # screen it was gathered for.
            self.ctx.schedule(0, self._on_fetched)
            return
        # Scenes change rarely, so the poll leaves them out, but never having
        # had them is a different matter: a first fetch that did not ask for
        # them (All On, say) left the window without scenes for good (#16).
        if include_scenes or not self._scenes:
            scenes = _hue("GET", self._bridge_ip, self._api_key, "scenes")
            if isinstance(scenes, dict):
                with self._lock:
                    self._scenes = {
                        k: v for k, v in scenes.items()
                        if v.get("type") in ("GroupScene", "LightScene")
                        and not v.get("recycle", False)}
        self._save_snapshot()
        self.ctx.schedule(0, self._on_fetched)

    def _on_fetched(self):
        self._update_panel_status()
        self._refresh_page()
        if self._win and self._win.winfo_exists():
            self._win.refresh()
        self._update_displaypad()
        with self._lock:
            waiters, self._waiters = self._waiters, []
        for cb in waiters:
            try:
                cb()
            except Exception as e:
                print(f"[hue_control] after fetch: {e}", flush=True)

    # ── Page (BaseCamp 4.0 window, no toolkit) ───────────────────────────────

    def _refresh_page(self):
        """Ask the window to draw the page again; older applications have no
        such call."""
        try:
            self.ctx.refresh_page("hue_control")
        except Exception:
            pass

    def _bg(self, fn):
        """Run `fn` off the calling thread, then refresh the page."""
        def run():
            try:
                fn()
            except Exception as e:
                print(f"[hue_control] page action: {e}", flush=True)
            self._refresh_page()
        threading.Thread(target=run, daemon=True).start()

    @staticmethod
    def _to_pct(bri, on):
        if not on:
            return 0
        return max(1, min(100, int(round(int(bri) * 100 / 254))))

    def page(self):
        """The page: cached state only, never the network."""
        T = self.ctx.T
        have_bridge = bool(self._bridge_ip and self._api_key)
        if have_bridge and not self._connected and not self._fetching \
                and not self._last_error and not self._page_kicked:
            # First time the page is asked: fill the cache in the background;
            # _on_fetched refreshes the page when the answer is in.
            self._page_kicked = True
            self.refresh_async()

        with self._lock:
            lights = dict(self._lights)
            groups = dict(self._groups)
            scenes = dict(self._scenes)
            connected = self._connected
            why = self._last_error

        blocks = []
        if connected:
            blocks.append({"type": "status", "tone": "ok",
                           "text": f"{T('hue_connected')}  ({len(lights)} {T('hue_lights').lower()})"})
        elif self._fetching and not why:
            blocks.append({"type": "status", "tone": "info", "text": T("hue_connecting")})
        elif not have_bridge:
            blocks.append({"type": "status", "tone": "warn", "text": T("hue_no_bridge")})
        else:
            text = T("hue_disconnected") + (f": {why}" if why else "")
            blocks.append({"type": "status", "tone": "err", "text": text})

        ip = self._ip_draft if self._ip_draft is not None else self._bridge_ip
        pairing = self._pair_state == "pairing"
        blocks.append({"type": "row", "blocks": [
            {"type": "field", "key": "ip", "label": T("hue_bridge_ip"),
             "value": ip or "", "placeholder": "192.168.x.x"},
            {"type": "button", "key": "pair", "label": T("hue_pair"),
             "style": "primary", "disabled": pairing},
        ]})
        if self._pair_state:
            tone, msg = {"pairing": ("info", "hue_pairing"),
                         "paired": ("ok", "hue_paired"),
                         "failed": ("err", "hue_pair_fail")}[self._pair_state]
            blocks.append({"type": "text", "tone": tone, "text": T(msg)})

        if not connected:
            if have_bridge:
                blocks.append({"type": "button", "key": "retry",
                               "label": T("hue_retry"), "disabled": self._fetching})
            return blocks

        blocks.append({"type": "row", "blocks": [
            {"type": "button", "key": "all_on", "label": T("hue_all_on")},
            {"type": "button", "key": "all_off", "label": T("hue_all_off"),
             "style": "danger"},
        ]})

        def by_name(d):
            return sorted(d, key=lambda k: d[k].get("name", ""))

        used = set()
        if groups:
            blocks.append({"type": "heading", "text": T("hue_groups")})
        for gid in by_name(groups):
            g = groups[gid]
            action = g.get("action", {}) or {}
            is_on = bool(g.get("state", {}).get("any_on", False))
            inner = [
                {"type": "toggle", "key": f"group:{gid}:on",
                 "label": T("hue_power"), "value": is_on},
                {"type": "slider", "key": f"group:{gid}:bri",
                 "label": T("hue_brightness"), "min": 0, "max": 100, "unit": "%",
                 "value": self._to_pct(action.get("bri", 254), is_on)},
            ]
            mine = [sid for sid in by_name(scenes) if scenes[sid].get("group") == gid]
            used.update(mine)
            if mine:
                inner.append({"type": "row", "blocks": [
                    {"type": "button", "key": f"scene:{sid}",
                     "label": scenes[sid].get("name", f"Scene {sid}")}
                    for sid in mine]})
            blocks.append({"type": "section",
                           "title": g.get("name", f"Group {gid}"), "blocks": inner})

        rest = [sid for sid in by_name(scenes) if sid not in used]
        if rest:
            blocks.append({"type": "section", "title": T("hue_scenes"), "blocks": [
                {"type": "row", "blocks": [
                    {"type": "button", "key": f"scene:{sid}",
                     "label": scenes[sid].get("name", f"Scene {sid}")}
                    for sid in rest]}]})

        if lights:
            blocks.append({"type": "heading", "text": T("hue_lights")})
        for lid in by_name(lights):
            st = lights[lid].get("state", {}) or {}
            is_on = bool(st.get("on", False))
            blocks.append({"type": "section",
                           "title": lights[lid].get("name", f"Light {lid}"),
                           "blocks": [
                {"type": "toggle", "key": f"light:{lid}:on",
                 "label": T("hue_power"), "value": is_on},
                {"type": "slider", "key": f"light:{lid}:bri",
                 "label": T("hue_brightness"), "min": 0, "max": 100, "unit": "%",
                 "value": self._to_pct(st.get("bri", 254), is_on)},
            ]})
        return blocks

    def on_page(self, key, value):
        """A control on the page changed. Bridge calls run in the
        background; the page is refreshed when they are done."""
        T = self.ctx.T
        if key == "ip":
            self._ip_draft = str(value or "").strip()
            return None
        if key == "pair":
            if self._pair_state == "pairing":
                return T("hue_pairing")
            ip = (self._ip_draft if self._ip_draft is not None else self._bridge_ip) or ""
            ip = ip.strip()
            if not ip:
                return T("hue_no_bridge")
            self._bridge_ip = ip
            self._ip_draft = None
            self._pair_state = "pairing"
            threading.Thread(target=self._pair_loop, args=(ip,), daemon=True).start()
            return T("hue_pairing")
        if not (self._bridge_ip and self._api_key):
            return T("hue_no_bridge")
        if key == "retry":
            self._bg(lambda: self._fetch(include_scenes=True))
            return None
        if key in ("all_on", "all_off"):
            on = key == "all_on"
            with self._lock:
                for g in self._groups.values():
                    g.setdefault("state", {})["any_on"] = on
                for l in self._lights.values():
                    l.setdefault("state", {})["on"] = on

            def send():
                _hue("PUT", self._bridge_ip, self._api_key, "groups/0/action", {"on": on})
                self._fetch()
            self._bg(send)
            return None
        parts = key.split(":")
        if len(parts) == 2 and parts[0] == "scene":
            sid = parts[1]
            gid = self._scenes.get(sid, {}).get("group", "")
            self._bg(lambda: self._action_scene(f"{gid}:{sid}"))
            return None
        if len(parts) == 3 and parts[0] in ("group", "light"):
            kind, oid, what = parts
            table = self._groups if kind == "group" else self._lights
            if oid not in table:
                return None
            path = f"groups/{oid}/action" if kind == "group" else f"lights/{oid}/state"
            if what == "on":
                on = bool(value)
                with self._lock:
                    if kind == "group":
                        table[oid].setdefault("state", {})["any_on"] = on
                    else:
                        table[oid].setdefault("state", {})["on"] = on

                def send():
                    _hue("PUT", self._bridge_ip, self._api_key, path, {"on": on})
                    self._fetch()
                self._bg(send)
            elif what == "bri":
                try:
                    pct = max(0, min(100, int(value)))
                except (TypeError, ValueError):
                    return None
                bri = max(1, min(254, int(pct * 254 / 100)))
                with self._lock:
                    if kind == "group":
                        table[oid].setdefault("state", {})["any_on"] = pct > 0
                        table[oid].setdefault("action", {})["bri"] = bri
                    else:
                        table[oid].setdefault("state", {})["on"] = pct > 0
                        table[oid].setdefault("state", {})["bri"] = bri
                self._bg(lambda: self._action_bri(f"{kind}:{oid}:{pct}"))
        return None

    # ── Catalogue: what the bridge knows, for the key form ───────────────────

    @staticmethod
    def _light_caps(info):
        state = info.get("state", {}) if isinstance(info, dict) else {}
        caps = ["onoff"]
        if "bri" in state:
            caps.append("dim")
        kind = str(info.get("type", ""))
        # "Color temperature light" is a white-ambiance lamp: it has no colour
        if ("olor" in kind and "emperature" not in kind) or "xy" in state:
            caps.append("color")
        return caps

    def _catalog(self):
        """Rooms, lights and scenes as the key form lists them, from the cache
        (or the saved snapshot while the cache is empty). Never the network.

        {"stale": bool, "targets": [{"value", "label", "group", "caps"}],
         "scenes": {"group:ID": [{"value", "label"}]}}; caps are "onoff",
        "dim", "color", "scene"."""
        with self._lock:
            lights = dict(self._lights)
            groups = dict(self._groups)
            scenes = dict(self._scenes)
            connected = self._connected
        if not lights and not groups:
            snap = self._snapshot or {}
            targets = [dict(t) for t in snap.get("targets", []) if isinstance(t, dict)]
            scn = snap.get("scenes") if isinstance(snap.get("scenes"), dict) else {}
            return {"stale": not connected, "targets": self._with_all(targets, None),
                    "scenes": {k: [dict(x) for x in v] for k, v in scn.items() if isinstance(v, list)}}
        light_caps = {lid: self._light_caps(info) for lid, info in lights.items()}
        by_group = {}
        for sid, sc in scenes.items():
            gid = str(sc.get("group", ""))
            if gid:
                by_group.setdefault("group:" + gid, []).append({"value": sid, "label": str(sc.get("name", sid))})
        for lst in by_group.values():
            lst.sort(key=lambda x: x["label"].casefold())
        rooms = []
        for gid, g in groups.items():
            caps = {"onoff"}
            for lid in g.get("lights", []) or []:
                caps.update(light_caps.get(str(lid), []))
            if by_group.get("group:" + gid):
                caps.add("scene")
            rooms.append({"value": "group:" + gid, "label": str(g.get("name", "Group " + gid)),
                          "group": "rooms", "caps": self._caps_list(caps)})
        rooms.sort(key=lambda t: t["label"].casefold())
        room_of = {}
        for gid, g in sorted(groups.items(), key=lambda e: str(e[1].get("name", "")).casefold()):
            if g.get("type") == "Room":
                for lid in g.get("lights", []) or []:
                    room_of.setdefault(str(lid), str(g.get("name", "")))
        items = []
        for lid, info in lights.items():
            name = str(info.get("name", "Light " + lid))
            room = room_of.get(lid)
            items.append([lid, "%s (%s)" % (name, room) if room else name])
        items.sort(key=lambda e: e[1].casefold())
        seen = {}
        for e in items:
            seen[e[1]] = seen.get(e[1], 0) + 1
        out_lights = []
        for lid, label in items:
            if seen[label] > 1:
                label = "%s #%s" % (label, lid)
            out_lights.append({"value": "light:" + lid, "label": label, "group": "lights",
                               "caps": self._caps_list(light_caps[lid])})
        all_caps = set()
        for c in light_caps.values():
            all_caps.update(c)
        return {"stale": not connected, "targets": self._with_all(rooms + out_lights, all_caps),
                "scenes": by_group}

    @staticmethod
    def _caps_list(caps):
        return [c for c in ("onoff", "dim", "color", "scene") if c in caps]

    def _with_all(self, targets, all_caps):
        """The entry "All lights" (group 0) first among the rooms."""
        targets = [t for t in targets if t.get("value") != "group:0"]
        if all_caps is None:
            lights = [t for t in targets if str(t.get("value", "")).startswith("light:")]
            all_caps = {"onoff"}
            for t in lights:
                all_caps.update(t.get("caps", []))
        entry = {"value": "group:0", "label": self.ctx.T("hue_all_lights"), "group": "rooms",
                 "caps": self._caps_list(set(all_caps) - {"scene"} | {"onoff"})}
        return [entry] + targets

    def _save_snapshot(self, force=False):
        """After a good fetch: keep names, ids and capabilities (no state, no
        key) in the plugin's config, when they changed, at most once a minute."""
        try:
            cat = self._catalog()
            if cat["stale"] and not force:
                return
            data = {"targets": [t for t in cat["targets"] if t.get("value") != "group:0"],
                    "scenes": cat["scenes"]}
            text = json.dumps(data, sort_keys=True)
            if text == self._snapshot_saved:
                return
            now = time.time()
            if not force and now - self._snapshot_ts < 60:
                return
            cfg = self.ctx.load_plugin_config("hue_control")
            cfg = dict(cfg) if isinstance(cfg, dict) else {}
            cfg["catalog"] = data
            self.ctx.save_plugin_config("hue_control", cfg)
            self._snapshot, self._snapshot_saved, self._snapshot_ts = data, text, now
        except Exception as e:
            print(f"[hue_control] snapshot: {e}", flush=True)

    def _value_form(self):
        """The form of the "hue" key action (BaseCamp's plugin value forms):
        built from the catalogue, in the user's language. Answers from memory;
        asks the bridge in the background when the list is old."""
        T = self.ctx.T
        paired = bool(self._bridge_ip and self._api_key)
        if paired and not self._fetching and time.time() - self._last_fetch_ts > 30:
            self.refresh_async()
        cat = self._catalog()
        targets = cat["targets"]

        def having(cap):
            return [t["value"] for t in targets if cap in t.get("caps", [])]

        def op(value, cap=None):
            o = {"value": value, "label": T("hue_op_" + value)}
            if cap:
                o["when"] = {"target": having(cap)}
            return o
        ops = [op("toggle"), op("on"), op("off")]
        for value, cap in (("brighter", "dim"), ("darker", "dim"), ("bri", "dim"), ("color", "color"), ("scene", "scene"),
                           ("scene_toggle", "scene")):
            if having(cap):
                ops.append(op(value, cap))
        scene_opts = []
        for key, lst in cat["scenes"].items():
            for sc in lst:
                scene_opts.append({"value": sc["value"], "label": sc["label"], "when": {"target": [key]}})
        notice, tone = "", ""
        if not paired:
            notice = T("hue_notice_unpaired")
        elif cat["stale"] and self._last_fetch_ts:
            # Only once the bridge was asked: right after the start nobody has
            # asked yet, and the form said "not reachable" for a bridge that
            # answered a second later.
            notice, tone = T("hue_notice_stale"), "warn"
        return {"v": 1, "fields": [
            {"id": "target", "kind": "select", "label": T("hue_f_target"), "required": True,
             "options": [{"value": t["value"], "label": t["label"],
                          "group": T("hue_group_rooms") if t.get("group") == "rooms" else T("hue_group_lights")}
                         for t in targets]},
            {"id": "op", "kind": "select", "label": T("hue_f_action"), "options": ops},
            {"id": "level", "kind": "range", "label": T("hue_f_level"), "min": 1, "max": 100,
             "default": 50, "show_when": {"op": ["bri"]}},
            {"id": "color", "kind": "color", "label": T("hue_f_color"), "default": "#FFFFFF",
             "show_when": {"op": ["color"]}},
            {"id": "scene", "kind": "select", "label": T("hue_f_scene"), "show_when": {"op": ["scene", "scene_toggle"]},
             "options": scene_opts}],
            "notice": notice, "tone": tone}

    MAX_FLAT = 1000      # the application's limit for one list (core/plugin_forms.MAX_OPTIONS)

    def _flat_targets(self):
        return [(t["label"], t["value"]) for t in self._catalog()["targets"]]

    def _flat_toggle(self):
        """Flat list for the old "toggle" type (older applications)."""
        return self._flat_targets()

    def _flat_scene(self):
        cat = self._catalog()
        names = {t["value"]: t["label"] for t in cat["targets"]}
        out = []
        for key, lst in sorted(cat["scenes"].items(), key=lambda e: names.get(e[0], "").casefold()):
            for sc in lst:
                out.append(("%s: %s" % (names.get(key, key), sc["label"]), "%s:%s" % (key.split(":", 1)[1], sc["value"])))
        return out[:self.MAX_FLAT]

    def _flat_bri(self):
        out = []
        for t in self._catalog()["targets"]:
            if "dim" not in t.get("caps", []):
                continue
            for pct in (0, 25, 50, 75, 100):
                out.append(("%s: %d %%" % (t["label"], pct), "%s:%d" % (t["value"], pct)))
        return out[:self.MAX_FLAT]

    # ── The "hue" key action ─────────────────────────────────────────────────

    @staticmethod
    def _base_name(label):
        """A light's own name from its catalogue label ("Desk (Office)", "Desk #3")."""
        label = re.sub(r" #\d+$", "", str(label or ""))
        return re.sub(r" \([^()]*\)$", "", label)

    def _log_once(self, text):
        if text not in self._logged:
            self._logged.add(text)
            print(f"[hue_control] {text}", flush=True)

    def _resolve(self, data):
        """(kind, id) of the key's target, or None. The id is used when it is
        there and still has the name the key was made with; else a unique
        lamp or room of that name is used; never another lamp that took over
        an id."""
        target = str(data.get("target", ""))
        kind, _, oid = target.partition(":")
        if kind not in ("light", "group") or not oid:
            return None
        if kind == "group" and oid == "0":
            return ("group", "0")
        label = str((data.get("labels") or {}).get("target", ""))
        with self._lock:
            pool = dict(self._lights if kind == "light" else self._groups)
        if not pool:
            return None
        raw = {i: str(v.get("name", "")) for i, v in pool.items()}
        if kind == "light":
            # what the form listed it as: "Desk (Office)", "Desk (Office) #3", or just "Desk"
            listed = {t["value"].split(":", 1)[1]: t["label"] for t in self._catalog()["targets"]
                      if t["value"].startswith("light:")}
            names = {i: {raw[i], listed.get(i, raw[i])} for i in raw}
        else:
            names = {i: {raw[i]} for i in raw}
        if oid in names and (not label or label in names[oid]):
            return (kind, oid)
        if not label:
            return None
        # a name is compared whole first, so a light called "Lamp (1)" is itself;
        # only when nothing has that exact name is a trailing room suffix cut off
        hits = [i for i, n in names.items() if label in n]
        if not hits and kind == "light":
            base = self._base_name(label)
            hits = [i for i, n in raw.items() if n == base]
        return (kind, hits[0]) if len(hits) == 1 else None

    def _resolve_scene(self, data, gid):
        sid = str(data.get("scene", ""))
        label = str((data.get("labels") or {}).get("scene", ""))
        with self._lock:
            scenes = {k: v for k, v in self._scenes.items() if str(v.get("group", gid)) == str(gid)}
        if sid in scenes and (not label or scenes[sid].get("name") == label):
            return sid
        if not label:
            return None
        hits = [k for k, v in scenes.items() if v.get("name") == label]
        return hits[0] if len(hits) == 1 else None

    @staticmethod
    def _hex_to_xy(color):
        """#RRGGBB to the bridge's CIE xy (wide gamut matrix, white point for black)."""
        try:
            c = str(color).lstrip("#")
            r, g, b = (int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
        except Exception:
            return [0.3227, 0.329]

        def lin(v):
            return ((v + 0.055) / 1.055) ** 2.4 if v > 0.04045 else v / 12.92
        r, g, b = lin(r), lin(g), lin(b)
        X = r * 0.664511 + g * 0.154324 + b * 0.162028
        Y = r * 0.283881 + g * 0.668433 + b * 0.047685
        Z = r * 0.000088 + g * 0.072310 + b * 0.986039
        total = X + Y + Z
        if total <= 0:
            return [0.3227, 0.329]
        return [round(X / total, 4), round(Y / total, 4)]

    def _put(self, kind, oid, data):
        """One PUT to a light or a group; None when it went through, else why."""
        path = f"lights/{oid}/state" if kind == "light" else f"groups/{oid}/action"
        res = _hue("PUT", self._bridge_ip, self._api_key, path, data)
        if res is None:
            return self.ctx.T("hue_err_no_answer")
        return _hue_error(res)

    def _state_of(self, kind, oid):
        """(on, bri) from the cache."""
        with self._lock:
            if kind == "light":
                st = self._lights.get(oid, {}).get("state", {})
                return bool(st.get("on", False)), int(st.get("bri", 254) or 254)
            if oid == "0":
                lights = [l.get("state", {}) for l in self._lights.values()]
                on = [s for s in lights if s.get("on")]
                return bool(on), int((on[0].get("bri", 254) if on else 254) or 254)
            g = self._groups.get(oid, {})
            return bool(g.get("state", {}).get("any_on", False)), int(g.get("action", {}).get("bri", 254) or 254)

    def _remember(self, kind, oid, **state):
        """Keep the cache in step after a dimming press (a held key repeats
        faster than the bridge is asked)."""
        with self._lock:
            if kind == "light":
                self._lights.get(oid, {}).setdefault("state", {}).update(state)
            elif oid == "0":
                for l in self._lights.values():
                    l.setdefault("state", {}).update(state)
            elif oid in self._groups:
                g = self._groups[oid]
                g.setdefault("action", {}).update({k: v for k, v in state.items() if k == "bri"})
                if "on" in state:
                    g.setdefault("state", {})["any_on"] = state["on"]

    STEP = 25     # 10 percent of the bridge's 1..254

    def _action_hue(self, value):
        """The key "Hue". Returns None, or a short reason the key failed (the
        application flashes the key red for a string)."""
        T = self.ctx.T
        try:
            data = json.loads(value)
        except Exception:
            data = None
        if not isinstance(data, dict) or data.get("v") != 1:
            self._log_once("unreadable key value")
            return T("hue_err_bad_value")
        op = data.get("op")
        if op not in ("toggle", "on", "off", "brighter", "darker", "bri", "color", "scene", "scene_toggle"):
            self._log_once("unknown action %r" % (op,))
            return T("hue_err_bad_value")
        if not self._bridge_ip or not self._api_key:
            return T("hue_err_no_bridge")
        try:
            return self._run_hue(data, op)
        except Exception as e:
            print(f"[hue_control] key action: {e}", flush=True)
            return T("hue_err_bad_value")

    def _run_hue(self, data, op):
        T = self.ctx.T
        found = self._resolve(data)
        if found is None:
            self._log_once("not found on the bridge: %s" % ((data.get("labels") or {}).get("target") or data.get("target")))
            return T("hue_err_not_found")
        kind, oid = found
        err = None
        if op in ("scene", "scene_toggle"):
            if kind != "group":
                return T("hue_err_not_found")
            sid = self._resolve_scene(data, oid)
            if sid is None:
                self._log_once("scene not found on the bridge: %s" % ((data.get("labels") or {}).get("scene") or data.get("scene")))
                return T("hue_err_not_found")
            # "Scene on/off": a press while a light of the room is on switches the room off, else sets
            # the scene. A plain scene key only ever switched on, so a second press seemed to do nothing.
            if op == "scene_toggle" and self._state_of("group", oid)[0]:
                err = self._put("group", oid, {"on": False})
            else:
                err = self._put("group", oid, {"scene": sid})
        elif op == "toggle":
            on, _ = self._state_of(kind, oid)
            err = self._put(kind, oid, {"on": not on})
        elif op in ("on", "off"):
            err = self._put(kind, oid, {"on": op == "on"})
        elif op == "bri":
            try:
                pct = int(data.get("level"))
            except (TypeError, ValueError):
                return T("hue_err_bad_value")
            pct = max(1, min(100, pct))
            err = self._put(kind, oid, {"bri": max(1, min(254, int(pct * 254 / 100))), "on": True})
        elif op == "color":
            err = self._put(kind, oid, {"on": True, "xy": self._hex_to_xy(data.get("color"))})
        else:
            return self._dim(kind, oid, op == "brighter")
        self._fetch()
        return err

    DIM_GAP = {"light": 0.1, "group": 1.0}     # seconds between two dimming PUTs to one target

    def _dim(self, kind, oid, up):
        """Brighter or darker by 10 percent. Meant for repeat while held, so
        presses are coalesced per target: at most one PUT in flight, the steps
        that arrive meanwhile are added up into one, and two PUTs are at least
        DIM_GAP apart (100 ms for a light, 1 s for a room). The press that finds
        the target idle is sent at once and its failure is returned; the others
        return None. It never switches a light off; "brighter" on a light that
        is off switches it on at the lowest step, "darker" on one that is off
        does nothing."""
        step = self.STEP if up else -self.STEP
        key = (kind, oid)
        with self._dim_lock:
            st = self._dim_state.setdefault(key, {"pending": 0, "busy": False, "last": 0.0})
            st["pending"] += step
            if st["busy"]:
                return None
            wait = st["last"] + self.DIM_GAP.get(kind, 1.0) - time.time()
            st["busy"] = True
            if wait <= 0:
                delta, st["pending"] = st["pending"], 0
                inline = True
            else:
                inline = False
        if inline:
            err = self._send_dim(kind, oid, delta)
            self._dim_finish(key)
            return err
        threading.Thread(target=self._dim_worker, args=(key, wait), daemon=True).start()
        return None

    def _dim_finish(self, key):
        """After a send: more steps came in meanwhile, so a worker takes them."""
        with self._dim_lock:
            st = self._dim_state[key]
            st["last"] = time.time()
            if st["pending"] == 0:
                st["busy"] = False
                return
        threading.Thread(target=self._dim_worker, args=(key, self.DIM_GAP.get(key[0], 1.0)), daemon=True).start()

    def _dim_worker(self, key, wait):
        time.sleep(max(0.0, wait))
        with self._dim_lock:
            st = self._dim_state[key]
            delta, st["pending"] = st["pending"], 0
        try:
            err = self._send_dim(key[0], key[1], delta) if delta else None
            if err:
                print(f"[hue_control] dimming: {err}", flush=True)
        finally:
            self._dim_finish(key)

    def _send_dim(self, kind, oid, delta):
        on, bri = self._state_of(kind, oid)
        if not on:
            if delta <= 0:
                return None
            err = self._put(kind, oid, {"on": True, "bri": self.STEP})
            self._remember(kind, oid, on=True, bri=self.STEP)
            return err
        new = max(1, min(254, bri + delta))
        if new == bri:
            return None
        if new == bri + delta:
            err = self._put(kind, oid, {"bri_inc": delta})
        else:
            err = self._put(kind, oid, {"bri": new})
        self._remember(kind, oid, bri=new)
        return err

    # ── Action handlers ──────────────────────────────────────────────────────

    def _action_toggle(self, value):
        if not self._bridge_ip or not self._api_key:
            return
        parts = value.split(":", 1)
        if len(parts) != 2:
            return
        kind, oid = parts
        if kind == "light":
            on = self._lights.get(oid, {}).get("state", {}).get("on", False)
            _hue("PUT", self._bridge_ip, self._api_key, f"lights/{oid}/state", {"on": not on})
        elif kind == "group":
            on = self._groups.get(oid, {}).get("state", {}).get("any_on", False)
            _hue("PUT", self._bridge_ip, self._api_key, f"groups/{oid}/action", {"on": not on})
        self._fetch()

    def _action_scene(self, value):
        if not self._bridge_ip or not self._api_key:
            return
        parts = value.split(":", 1)
        if len(parts) != 2:
            return
        gid, sid = parts
        _hue("PUT", self._bridge_ip, self._api_key, f"groups/{gid}/action", {"scene": sid})
        self._fetch()

    def _action_bri(self, value):
        """Set brightness. value: 'light:ID:PERCENT' or 'group:ID:PERCENT'."""
        if not self._bridge_ip or not self._api_key:
            return
        parts = value.split(":")
        if len(parts) != 3:
            return
        kind, oid, pct_s = parts
        try:
            pct = int(pct_s)
        except ValueError:
            return
        bri = max(1, min(254, int(pct * 254 / 100)))
        data = {"bri": bri, "on": True} if pct > 0 else {"on": False}
        if kind == "light":
            _hue("PUT", self._bridge_ip, self._api_key, f"lights/{oid}/state", data)
        elif kind == "group":
            _hue("PUT", self._bridge_ip, self._api_key, f"groups/{oid}/action", data)
        self._fetch()

    # ── DisplayPad rendering ─────────────────────────────────────────────────

    def _current_actions(self):
        """The 12 button actions of the page that is actually on the pad.

        This plugin was left out of the #82 round. Asking without a page
        answers with Main, so a Hue key on a sub-page was never found while
        Main's key kept being painted, onto whatever sat at that index on the
        page actually being looked at.
        """
        try:
            return self.ctx.get_displaypad_actions()
        except Exception:
            pass
        try:
            from shared.config import _load_displaypad_actions
            return _load_displaypad_actions()
        except Exception:
            return []

    def _image_for(self, atype, aval):
        """The picture of a Hue key (any of the four types), or None."""
        if not aval:
            return None
        if atype == "hue_toggle":
            return self._render_btn(aval)
        if atype == "hue_scene":
            return self._render_scene_btn(aval)
        if atype == "hue_bri":
            return self._render_bri_btn(aval)
        if atype != "hue":
            return None
        try:
            data = json.loads(aval)
        except Exception:
            return None
        if not isinstance(data, dict) or data.get("v") != 1:
            return None
        found = self._resolve(data)
        if found is None:
            return None
        kind, oid = found
        op = data.get("op")
        if op in ("toggle", "on", "off", "brighter", "darker"):
            return self._render_btn(f"{kind}:{oid}")
        if op == "bri":
            try:
                return self._render_bri_btn(f"{kind}:{oid}:{max(1, min(100, int(data.get('level'))))}")
            except (TypeError, ValueError):
                return None
        if op == "color":
            return self._render_btn(f"{kind}:{oid}", tint=self._tint(data.get("color")))
        if op in ("scene", "scene_toggle") and kind == "group":
            sid = self._resolve_scene(data, oid)
            return self._render_scene_btn(f"{oid}:{sid}") if sid else None
        return None

    @staticmethod
    def _tint(color):
        try:
            c = str(color).lstrip("#")
            return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
        except Exception:
            return (255, 255, 255)

    def _update_displaypad(self):
        """Render Hue button images, save to disk, and register with DisplayPad.
        Only pushes when the image content actually changed (avoids USB conflicts).
        """
        try:
            self._update_vpads()
        except Exception as e:
            print(f"[hue_control] virtual pads: {e}", flush=True)
        import os, hashlib
        try:
            FRAME_DIR = _frame_dir()
        except ImportError:
            return
        actions = self._current_actions()
        dp = self.ctx.get_displaypad()
        for i, act in enumerate(actions):
            atype, aval = act.get("type", ""), act.get("action", "")
            img = self._image_for(atype, aval)

            if not img:
                continue

            # Check if image actually changed (avoid redundant USB uploads)
            raw = img.tobytes()
            h = hashlib.md5(raw).hexdigest()
            if not hasattr(self, "_dp_hashes"):
                self._dp_hashes = {}
            if self._dp_hashes.get(i) == h:
                continue
            self._dp_hashes[i] = h

            # Save rendered image to disk so DisplayPad's normal upload uses it
            page = _current_page(self.ctx)
            img_path = os.path.join(FRAME_DIR, f"dp_hue_p{page}_k{i}.png")
            _save_frame(img, img_path)

            # Register in DisplayPad's _images dict so full uploads include it
            if dp:
                dp._images[str(i)] = img_path
                if hasattr(dp, "_page_images"):
                    dp._page_images.setdefault(page, {})[str(i)] = img_path

            # Push to device
            self.ctx.push_displaypad_image(i, img)

    def _update_vpads(self):
        """The same pictures on the keys of virtual pads that carry a Hue
        action on the page they show (BaseCamp 4.0 and later). A picture is
        pushed when it changed, and again after 20 s so a page that came back
        gets it; the application sends at most 5 a second per key."""
        get = getattr(self.ctx, "get_vpad_keys", None)
        push = getattr(self.ctx, "push_vpad_image", None)
        if get is None or push is None:
            return
        import hashlib
        if not hasattr(self, "_vp_hashes"):
            self._vp_hashes = {}
        now = time.time()
        for atype in ("hue", "hue_toggle", "hue_scene", "hue_bri"):
            try:
                keys = get(atype) or []
            except Exception:
                continue
            for k in keys:
                try:
                    mark = (k["pad"], k["page"], k["key"])
                    img = self._image_for(atype, k.get("action", ""))
                    if img is None:
                        continue
                    h = hashlib.md5(img.tobytes()).hexdigest()
                    last = self._vp_hashes.get(mark)
                    if last and last[0] == h and now - last[1] < 20:
                        continue
                    if push(k["pad"], k["key"], img):
                        self._vp_hashes[mark] = (h, now)
                except Exception as e:
                    print(f"[hue_control] virtual pad key: {e}", flush=True)

    def _render_btn(self, value, tint=None):
        parts = value.split(":", 1)
        if len(parts) != 2:
            return None
        kind, oid = parts
        if kind == "group" and oid == "0":
            name = self.ctx.T("hue_all_lights")
            with self._lock:
                states = [l.get("state", {}) for l in self._lights.values()]
            on = [s for s in states if s.get("on")]
            is_on = bool(on)
            rgb = _light_rgb(on[0]) if on else (40, 40, 40)
        elif kind == "light":
            info = self._lights.get(oid, {})
            name, state = info.get("name", f"L{oid}"), info.get("state", {})
            is_on, rgb = state.get("on", False), _light_rgb(state)
        elif kind == "group":
            info = self._groups.get(oid, {})
            name = info.get("name", f"G{oid}")
            is_on = info.get("state", {}).get("any_on", False)
            rgb = _light_rgb(info.get("action", {})) if is_on else (40, 40, 40)
        else:
            return None
        if tint is not None:
            rgb = tint          # a colour key shows the colour it sets
        img = Image.new("RGB", (102, 102), (16, 16, 36))
        draw = ImageDraw.Draw(img)
        draw.ellipse([31, 18, 71, 58], fill=rgb if (is_on or tint is not None) else (40, 40, 40),
                      outline=(80, 80, 80) if not is_on else None)
        fsm = _key_font(True, 11)
        fxs = _key_font(False, 9)
        st = "ON" if is_on else "OFF"
        tw = draw.textlength(st, font=fsm)
        draw.text(((102 - tw) / 2, 64), st, fill=(34, 197, 94) if is_on else (90, 90, 136), font=fsm)
        name = _fit_lines(draw, name, fxs)[0]
        tw = draw.textlength(name, font=fxs)
        draw.text(((102 - tw) / 2, 82), name, fill=(200, 200, 220), font=fxs)
        return img

    def _render_scene_btn(self, value):
        parts = value.split(":", 1)
        if len(parts) != 2:
            return None
        gid, sid = parts
        name = self._scenes.get(sid, {}).get("name", "Scene")
        img = Image.new("RGB", (102, 102), (16, 16, 36))
        draw = ImageDraw.Draw(img)
        fsm = _key_font(True, 11)
        fxs = _key_font(False, 9)
        lines = _fit_lines(draw, name, fsm, max_lines=2)
        y = 40 if len(lines) == 1 else 32
        for line in lines:
            tw = draw.textlength(line, font=fsm)
            draw.text(((102 - tw) / 2, y), line, fill=(200, 200, 220), font=fsm)
            y += 15
        gname = self._groups.get(gid, {}).get("name", "")
        if gname:
            gname = _fit_lines(draw, gname, fxs)[0]
            tw = draw.textlength(gname, font=fxs)
            draw.text(((102 - tw) / 2, max(60, y + 5)), gname, fill=(90, 90, 136), font=fxs)
        return img

    def _render_bri_btn(self, value):
        """Render a 102x102 brightness button. value: 'kind:ID:PERCENT'."""
        parts = value.split(":")
        if len(parts) != 3:
            return None
        kind, oid, pct_s = parts
        try:
            pct = int(pct_s)
        except ValueError:
            return None
        if kind == "light":
            name = self._lights.get(oid, {}).get("name", f"Light {oid}")
        elif kind == "group":
            name = self._groups.get(oid, {}).get("name", f"Group {oid}")
        else:
            return None
        img = Image.new("RGB", (102, 102), (16, 16, 36))
        draw = ImageDraw.Draw(img)
        # Brightness bar
        bar_w = int(80 * pct / 100)
        bar_color = (245, 158, 11)  # amber
        draw.rounded_rectangle([11, 28, 91, 48], radius=4, fill=(30, 30, 50))
        if bar_w > 0:
            draw.rounded_rectangle([11, 28, 11 + bar_w, 48], radius=4, fill=bar_color)
        fsm = _key_font(True, 14)
        fxs = _key_font(False, 9)
        # Percentage text
        pct_text = f"{pct}%"
        tw = draw.textlength(pct_text, font=fsm)
        draw.text(((102 - tw) / 2, 54), pct_text, fill=bar_color, font=fsm)
        # Name
        name = _fit_lines(draw, name, fxs)[0]
        tw = draw.textlength(name, font=fxs)
        draw.text(((102 - tw) / 2, 78), name, fill=(200, 200, 220), font=fxs)
        return img

    # ── Service ──────────────────────────────────────────────────────────────

    def start(self):
        """Begin polling the bridge.

        Each thread carries its own stop. Clearing one shared event let a
        predecessor that had not reached its next check carry on beside the
        new thread, and a key edit now brings the page's services in line
        straight away, so a stop closely followed by a start is ordinary.
        """
        self._stop.set()                # any predecessor ends here
        stop = threading.Event()
        self._stop = stop
        if self._bridge_ip and self._api_key:
            threading.Thread(target=self._poll_loop, args=(stop,),
                             daemon=True).start()

    def stop(self):
        self._stop.set()

    def _poll_loop(self, stop):
        self._fetch(include_scenes=True)
        while not stop.is_set():
            stop.wait(3)
            if not stop.is_set():
                self._fetch()


# ── Separate Hue Control Window ──────────────────────────────────────────────

class HueWindow(ctk.CTkToplevel):
    """Standalone window for Hue light control. No flicker, direct widget updates."""

    def __init__(self, plugin):
        super().__init__()
        self.p = plugin
        self.title("Philips Hue")
        self.geometry("420x600")
        self.configure(fg_color=BG)
        self.resizable(True, True)
        self.minsize(350, 300)

        self._group_rows = {}   # gid -> widgets
        self._light_rows = {}   # lid -> widgets
        self._bri_lock = set()  # keys currently being adjusted

        # Header
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.pack(fill="x", padx=12, pady=(10, 4))
        ctk.CTkLabel(hdr, text="Philips Hue", font=("Helvetica", 14, "bold"),
                     text_color=FG).pack(side="left")
        self._status = ctk.CTkLabel(hdr, text="", font=("Helvetica", 10), text_color=FG2)
        self._status.pack(side="right")

        # Scrollable area
        self._scroll = ctk.CTkScrollableFrame(self, fg_color=BG, corner_radius=0)
        self._scroll.pack(fill="both", expand=True, padx=8, pady=4)

        # Cap scroll speed (prevent jumping top/bottom)
        _c = self._scroll._parent_canvas
        _orig_yview = _c.yview
        def _capped_yview(*args):
            if args and args[0] == "scroll":
                n    = max(-2, min(2, int(args[1])))
                what = args[2] if len(args) > 2 else "units"
                return _orig_yview("scroll", n, what)
            return _orig_yview(*args)
        _c.yview = _capped_yview

        # All On / All Off. Only off was offered, which is half a switch (#16).
        row_all = ctk.CTkFrame(self, fg_color="transparent")
        row_all.pack(padx=12, pady=(4, 10), anchor="w")
        ctk.CTkButton(
            row_all, text=plugin.ctx.T("hue_all_on"),
            font=("Helvetica", 11, "bold"),
            fg_color=GRN, hover_color="#15803d", text_color=FG,
            height=32, width=120, corner_radius=4,
            command=lambda: self._all(True)
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            row_all, text=plugin.ctx.T("hue_all_off"),
            font=("Helvetica", 11, "bold"),
            fg_color=RED, hover_color="#b91c1c", text_color=FG,
            height=32, width=120, corner_radius=4,
            command=lambda: self._all(False)
        ).pack(side="left")

        self._build_all()

    def _build_all(self):
        """Full build of all rows."""
        for w in self._scroll.winfo_children():
            w.destroy()
        self._group_rows.clear()
        self._light_rows.clear()

        p = self.p
        self._built_connected = p._connected
        self._built_error = getattr(p, "_last_error", "")
        self._built_scenes = set(p._scenes)
        if not p._connected:
            why = self._built_error
            if not why:
                # Paired and not asked yet is not the same as not paired.
                why = (p.ctx.T("hue_connecting") if p._api_key and p._fetching
                       else p.ctx.T("hue_no_bridge"))
            ctk.CTkLabel(self._scroll,
                         text=why,
                         font=("Helvetica", 11), text_color=FG2).pack(pady=(30, 6))
            # A window that only says "not connected" leaves nothing to do
            # but close it and guess (#16). The bridge's own reason is above,
            # and this tries again without a trip back to the settings.
            retry = ctk.CTkButton(self._scroll, text=p.ctx.T("hue_retry"),
                                  font=("Helvetica", 11), height=30, width=140,
                                  corner_radius=4)
            retry.configure(command=lambda b=retry: self._retry(b))
            retry.pack(pady=(0, 20))
            self._status.configure(text=p.ctx.T("hue_disconnected"), text_color=RED)
            return

        n = len(p._lights)
        self._status.configure(text=f"\u2022 {n} lights", text_color=GRN)

        # Groups
        if p._groups:
            ctk.CTkLabel(self._scroll, text=p.ctx.T("hue_groups"),
                         font=("Helvetica", 11, "bold"), text_color=FG2
                         ).pack(fill="x", pady=(8, 4), anchor="w")
            for gid in sorted(p._groups, key=lambda g: p._groups[g].get("name", "")):
                self._build_group(gid)

        # Lights
        if p._lights:
            ctk.CTkLabel(self._scroll, text=p.ctx.T("hue_lights"),
                         font=("Helvetica", 11, "bold"), text_color=FG2
                         ).pack(fill="x", pady=(12, 4), anchor="w")
            for lid in sorted(p._lights, key=lambda l: p._lights[l].get("name", "")):
                self._build_light(lid)

        # Scenes
        if p._scenes:
            ctk.CTkLabel(self._scroll, text=p.ctx.T("hue_scenes"),
                         font=("Helvetica", 11, "bold"), text_color=FG2
                         ).pack(fill="x", pady=(12, 4), anchor="w")
            for sid in sorted(p._scenes, key=lambda s: p._scenes[s].get("name", "")):
                self._build_scene(sid)

    def _build_group(self, gid):
        p = self.p
        ginfo = p._groups[gid]
        name = ginfo.get("name", f"Group {gid}")
        action = ginfo.get("action", {})
        is_on = ginfo.get("state", {}).get("any_on", False)

        row = ctk.CTkFrame(self._scroll, fg_color=BG3, corner_radius=4)
        row.pack(fill="x", pady=2)

        rgb = _light_rgb(action) if is_on else (40, 40, 40)
        dot = ctk.CTkLabel(row, text="\u2B24", font=("Helvetica", 14),
                           text_color=f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}", width=24)
        dot.pack(side="left", padx=(8, 4), pady=4)

        ctk.CTkLabel(row, text=name, font=("Helvetica", 11), text_color=FG, anchor="w"
                     ).pack(side="left", fill="x", expand=True, padx=4, pady=4)

        bri = action.get("bri", 254) if is_on else 0
        slider = ctk.CTkSlider(row, from_=0, to=254, width=100, height=16,
                               fg_color=BG2, progress_color=_AMBER,
                               button_color=FG, button_hover_color=FG2)
        slider.set(bri)
        slider.pack(side="right", padx=(4, 8), pady=4)

        sc = GRN if is_on else FG2
        btn = ctk.CTkButton(row, text="ON" if is_on else "OFF",
                            font=("Helvetica", 9, "bold"), fg_color=sc,
                            hover_color="#16a34a" if is_on else BORDER,
                            text_color=FG, height=22, width=44, corner_radius=4)
        btn.pack(side="right", padx=4, pady=4)

        # Bind commands after creation (avoids closure issues)
        btn.configure(command=lambda: self._toggle_group(gid))
        slider.configure(command=lambda v, g=gid: self._slider_group(g, int(v)))

        self._group_rows[gid] = {"dot": dot, "btn": btn, "slider": slider, "on": is_on}

    def _build_light(self, lid):
        p = self.p
        linfo = p._lights[lid]
        name = linfo.get("name", f"Light {lid}")
        state = linfo.get("state", {})
        is_on = state.get("on", False)

        row = ctk.CTkFrame(self._scroll, fg_color=BG3, corner_radius=4)
        row.pack(fill="x", pady=2)

        rgb = _light_rgb(state)
        dot = ctk.CTkLabel(row, text="\u2B24", font=("Helvetica", 12),
                           text_color=f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}", width=20)
        dot.pack(side="left", padx=(8, 4), pady=4)

        ctk.CTkLabel(row, text=name, font=("Helvetica", 10), text_color=FG, anchor="w"
                     ).pack(side="left", fill="x", expand=True, padx=4, pady=4)

        bri = state.get("bri", 254) if is_on else 0
        slider = ctk.CTkSlider(row, from_=0, to=254, width=80, height=14,
                               fg_color=BG2, progress_color=_AMBER,
                               button_color=FG, button_hover_color=FG2)
        slider.set(bri)
        slider.pack(side="right", padx=(4, 8), pady=4)

        sc = GRN if is_on else FG2
        btn = ctk.CTkButton(row, text="ON" if is_on else "OFF",
                            font=("Helvetica", 9, "bold"), fg_color=sc,
                            hover_color="#16a34a" if is_on else BORDER,
                            text_color=FG, height=22, width=44, corner_radius=4)
        btn.pack(side="right", padx=4, pady=4)

        btn.configure(command=lambda: self._toggle_light(lid))
        slider.configure(command=lambda v, l=lid: self._slider_light(l, int(v)))

        self._light_rows[lid] = {"dot": dot, "btn": btn, "slider": slider, "on": is_on}

    def _build_scene(self, sid):
        p = self.p
        sinfo = p._scenes[sid]
        name = sinfo.get("name", f"Scene {sid}")
        group = sinfo.get("group", "")
        gname = p._groups.get(group, {}).get("name", "")

        row = ctk.CTkFrame(self._scroll, fg_color=BG3, corner_radius=4)
        row.pack(fill="x", pady=2)

        ctk.CTkLabel(row, text="\u2728", font=("Helvetica", 10), width=20
                     ).pack(side="left", padx=(8, 4), pady=4)
        lbl = f"{name}  ({gname})" if gname else name
        ctk.CTkLabel(row, text=lbl, font=("Helvetica", 10), text_color=FG, anchor="w"
                     ).pack(side="left", fill="x", expand=True, padx=4, pady=4)
        ctk.CTkButton(row, text="\u25B6", font=("Helvetica", 9, "bold"),
                      fg_color=_PURPLE, hover_color="#7c3aed", text_color=FG,
                      height=22, width=36, corner_radius=4,
                      command=lambda g=group, s=sid: self._scene(g, s)
                      ).pack(side="right", padx=(4, 8), pady=4)

    # ── Refresh from poll (in-place updates) ─────────────────────────────────

    def refresh(self):
        """Called from plugin._on_fetched on GUI thread."""
        p = self.p

        # Structure changed? Full rebuild. So does the connection coming or
        # going, and so does the reason changing while it is gone: the reason
        # and the retry button are built by _build_all, and while that view is
        # up both row sets are empty and match a bridge that has answered
        # nothing, so comparing them alone never noticed (#16).
        #
        # Those two and not "while disconnected", which looks equivalent and
        # is not: this runs off a three second poll, so it would tear down and
        # rebuild the reason and its button on every tick, and a button that
        # is destroyed and rebuilt under the pointer is not one you can press.
        if (getattr(self, "_built_connected", None) != p._connected
                or getattr(self, "_built_error", None) != getattr(p, "_last_error", "")
                or set(self._group_rows) != set(p._groups)
                or set(self._light_rows) != set(p._lights)
                or getattr(self, "_built_scenes", None) != set(p._scenes)):
            self._build_all()
            return

        # Update groups in-place
        for gid, w in self._group_rows.items():
            ginfo = p._groups.get(gid, {})
            action = ginfo.get("action", {})
            is_on = ginfo.get("state", {}).get("any_on", False)
            rgb = _light_rgb(action) if is_on else (40, 40, 40)
            w["dot"].configure(text_color=f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}")

            if w["on"] != is_on:
                sc = GRN if is_on else FG2
                w["btn"].configure(text="ON" if is_on else "OFF", fg_color=sc,
                                   hover_color="#16a34a" if is_on else BORDER)
                w["on"] = is_on

            if f"group:{gid}" not in self._bri_lock:
                bri = action.get("bri", 254) if is_on else 0
                w["slider"].set(bri)

        # Update lights in-place
        for lid, w in self._light_rows.items():
            state = p._lights.get(lid, {}).get("state", {})
            is_on = state.get("on", False)
            rgb = _light_rgb(state)
            w["dot"].configure(text_color=f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}")

            if w["on"] != is_on:
                sc = GRN if is_on else FG2
                w["btn"].configure(text="ON" if is_on else "OFF", fg_color=sc,
                                   hover_color="#16a34a" if is_on else BORDER)
                w["on"] = is_on

            if f"light:{lid}" not in self._bri_lock:
                bri = state.get("bri", 254) if is_on else 0
                w["slider"].set(bri)

    # ── Controls ─────────────────────────────────────────────────────────────

    def _toggle_light(self, lid):
        p = self.p
        w = self._light_rows.get(lid)
        if not w:
            return
        new_on = not w["on"]
        # Optimistic UI
        sc = GRN if new_on else FG2
        w["btn"].configure(text="ON" if new_on else "OFF", fg_color=sc,
                           hover_color="#16a34a" if new_on else BORDER)
        w["on"] = new_on
        def _do():
            _hue("PUT", p._bridge_ip, p._api_key, f"lights/{lid}/state", {"on": new_on})
        threading.Thread(target=_do, daemon=True).start()

    def _toggle_group(self, gid):
        p = self.p
        w = self._group_rows.get(gid)
        if not w:
            return
        new_on = not w["on"]
        sc = GRN if new_on else FG2
        w["btn"].configure(text="ON" if new_on else "OFF", fg_color=sc,
                           hover_color="#16a34a" if new_on else BORDER)
        w["on"] = new_on
        def _do():
            _hue("PUT", p._bridge_ip, p._api_key, f"groups/{gid}/action", {"on": new_on})
        threading.Thread(target=_do, daemon=True).start()

    def _slider_light(self, lid, bri):
        """Directly send brightness — no debounce, Hue bridge handles it."""
        key = f"light:{lid}"
        self._bri_lock.add(key)
        p = self.p
        data = {"bri": bri, "on": True} if bri > 0 else {"on": False}
        threading.Thread(target=lambda: _hue("PUT", p._bridge_ip, p._api_key,
                                              f"lights/{lid}/state", data),
                         daemon=True).start()
        # Unlock after 3s so poll can update again
        self.after(3000, lambda: self._bri_lock.discard(key))

    def _slider_group(self, gid, bri):
        key = f"group:{gid}"
        self._bri_lock.add(key)
        p = self.p
        data = {"bri": bri, "on": True} if bri > 0 else {"on": False}
        threading.Thread(target=lambda: _hue("PUT", p._bridge_ip, p._api_key,
                                              f"groups/{gid}/action", data),
                         daemon=True).start()
        self.after(3000, lambda: self._bri_lock.discard(key))

    def _scene(self, gid, sid):
        p = self.p
        threading.Thread(target=lambda: _hue("PUT", p._bridge_ip, p._api_key,
                                              f"groups/{gid}/action", {"scene": sid}),
                         daemon=True).start()

    def _retry(self, button=None):
        """Ask the bridge again, from the window that said it did not answer.

        The button says so itself. A rebuild is what would otherwise be the
        only sign anything happened, and there is no rebuild when the answer
        is the same refusal as before.
        """
        p = self.p
        if button is not None:
            button.configure(state="disabled", text=p.ctx.T("hue_retrying"))

        def done():
            try:
                if button is not None and button.winfo_exists():
                    button.configure(state="normal", text=p.ctx.T("hue_retry"))
            except Exception:
                pass

        def run():
            p._fetch(include_scenes=True)
            p.ctx.schedule(0, done)

        threading.Thread(target=run, daemon=True).start()

    def _all(self, on):
        """Every light at once. Shown straight away, then confirmed.

        The screen used to be set and left that way whatever the bridge did
        with the request, so a command that never arrived left every row
        reading OFF.
        """
        label, colour = ("ON", GRN) if on else ("OFF", FG2)
        hover = "#16a34a" if on else BORDER
        for w in list(self._group_rows.values()) + list(self._light_rows.values()):
            w["btn"].configure(text=label, fg_color=colour, hover_color=hover)
            w["dot"].configure(text_color=colour if on else "#282828")
            w["on"] = on
        p = self.p

        def send():
            _hue("PUT", p._bridge_ip, p._api_key, "groups/0/action", {"on": on})
            p._fetch()      # whatever really happened is what the rows show

        threading.Thread(target=send, daemon=True).start()
