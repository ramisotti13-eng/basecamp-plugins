"""Logitech Battery: the battery of a Logitech device on a key, from Logitech G HUB.

G HUB's agent answers on a websocket on this PC (ws://127.0.0.1:9010, the
subprotocol "json", no Origin header: with one it answers 403). This plugin
only asks (GET) and listens (SUBSCRIBE); it never changes anything in G HUB or
on a device, and nothing leaves the PC.

    GET /devices/list             -> payload.deviceInfos[]: id (per G HUB session),
                                     deviceModel ("a50"), displayName ("A50"),
                                     extendedDisplayName, state ("ACTIVE"),
                                     capabilities.hasBatteryStatus
    GET /battery/<id>/state       -> payload: percentage, charging, ...
    SUBSCRIBE /battery/state/changed, /devices/state/changed
                                  -> later messages on those paths

A key stores the device's model, not G HUB's id, which can change when G HUB
starts again. Windows only: G HUB does not exist on Linux.
"""
import hashlib
import json
import os
import sys
import threading
import time

from PIL import Image, ImageDraw, ImageFont

TYPE_ID = "logi_battery"
URL = "ws://127.0.0.1:9010"
POLL_S = 60          # the batteries are asked again this often, events or not
REPUSH_S = 60        # and the keys drawn again, should the pad have lost them
RETRY_S = (5, 10, 30)
TICK_S = 2.0         # a key edited on the page on gets its picture this soon

BG = (16, 16, 36)
WHITE = (224, 224, 240)
GREY = (110, 110, 140)
DARK = (40, 40, 64)
GREEN = (34, 197, 94)
YELLOW = (245, 190, 11)
RED = (239, 68, 68)
BOLT = (255, 214, 0)


class RecvTimeout(Exception):
    """Nothing came within the receive timeout (the loop's tick)."""


def chosen_model(value):
    """The model a key's value names ("" = the first battery device)."""
    try:
        data = json.loads(value) if value else {}
    except (TypeError, ValueError):
        return ""
    if isinstance(data, dict):
        return str(data.get("device") or "")
    return ""


# ── what G HUB said ─────────────────────────────────────────────────────────

def _req(verb, path):
    return {"msgId": "", "verb": verb, "path": path}


class GHubState:
    """G HUB's messages in, devices and batteries out. No I/O, so a test can
    hand it the messages G HUB sends."""

    def __init__(self):
        self.connected = False
        self.listed = False
        self._lock = threading.Lock()
        self._devices = []            # battery devices, in G HUB's order
        self._battery = {}            # id -> (pct, charging)

    def requests_on_connect(self):
        return [_req("SUBSCRIBE", "/battery/state/changed"),
                _req("SUBSCRIBE", "/devices/state/changed"),
                _req("GET", "/devices/list")]

    def battery_requests(self):
        with self._lock:
            return [_req("GET", "/battery/%s/state" % d["id"]) for d in self._devices]

    def devices(self):
        with self._lock:
            return [dict(d) for d in self._devices]

    def handle(self, msg):
        """Take one message; returns the requests it calls for."""
        if not isinstance(msg, dict):
            return []
        path = msg.get("path") or ""
        ok = (msg.get("result") or {}).get("code", "SUCCESS") == "SUCCESS"
        payload = msg.get("payload") if isinstance(msg.get("payload"), dict) else {}
        if path == "/devices/list":
            if not ok:
                return []
            devs = []
            for d in payload.get("deviceInfos") or []:
                if not isinstance(d, dict) or not (d.get("capabilities") or {}).get("hasBatteryStatus"):
                    continue
                devs.append({"id": str(d.get("id") or ""), "model": str(d.get("deviceModel") or ""),
                             "name": str(d.get("displayName") or d.get("deviceModel") or "?"),
                             "long": str(d.get("extendedDisplayName") or d.get("displayName") or "?"),
                             "active": d.get("state") == "ACTIVE"})
            with self._lock:
                self._devices = [d for d in devs if d["id"]]
                ids = {d["id"] for d in self._devices}
                self._battery = {k: v for k, v in self._battery.items() if k in ids}
                self.listed = True
            return self.battery_requests()
        if path == "/devices/state/changed":
            return [_req("GET", "/devices/list")]
        if path == "/battery/state/changed" or (path.startswith("/battery/") and path.endswith("/state")):
            dev = payload.get("deviceId") or (path.split("/")[2] if path.count("/") == 3 else "")
            if not dev:
                return []
            with self._lock:
                if not ok or "percentage" not in payload:
                    self._battery.pop(dev, None)
                else:
                    try:
                        pct = max(0, min(100, int(payload.get("percentage"))))
                    except (TypeError, ValueError):
                        return []
                    try:
                        hours = float(payload.get("mileage"))
                        hours = hours if 0 <= hours < 1000 else None
                    except (TypeError, ValueError):
                        hours = None
                    self._battery[dev] = (pct, bool(payload.get("charging")), hours)
            return []
        return []

    def status(self, model):
        """What a key for `model` shows: {"kind": "ok", "pct", "charging",
        "hours", "name"} or {"kind": "off" | "missing" | "nohub", "name"}.
        "hours" is G HUB's estimate of the time left ("mileage"), or None."""
        with self._lock:
            if not self.connected or not self.listed:
                return {"kind": "nohub", "name": ""}
            dev = None
            for d in self._devices:
                if not model or d["model"] == model:
                    dev = d
                    break
            if dev is None:
                return {"kind": "missing", "name": model.upper() if model else ""}
            bat = self._battery.get(dev["id"])
            if not dev["active"] or bat is None:
                return {"kind": "off", "name": dev["name"]}
            return {"kind": "ok", "pct": bat[0], "charging": bat[1], "hours": bat[2], "name": dev["name"]}


# ── the connection ──────────────────────────────────────────────────────────

class _Ws:
    """websocket-client's connection with a receive timeout as RecvTimeout."""

    def __init__(self):
        import websocket
        self._mod = websocket
        self._ws = websocket.create_connection(URL, subprotocols=["json"], suppress_origin=True, timeout=5)
        self._ws.settimeout(1)

    def send(self, text):
        self._ws.send(text)

    def recv(self):
        try:
            return self._ws.recv()
        except self._mod.WebSocketTimeoutException:
            raise RecvTimeout()

    def close(self):
        try:
            self._ws.close()
        except Exception:
            pass


class GHubClient:
    """One thread: connect, ask, listen; on a failure "G HUB?" and again
    after 5, 10, then every 30 s. `on_change()` after every change."""

    def __init__(self, state, on_change, connect=None, sleep=None):
        self.state = state
        self.on_change = on_change
        self._connect = connect or _Ws
        self.stop_flag = threading.Event()
        self._sleep = sleep or self.stop_flag.wait
        self._refresh = threading.Event()
        self._thread = None
        self._conn = None

    def start(self):
        if self.alive():
            return
        self.stop_flag.clear()
        self._thread = threading.Thread(target=self._run, name="logi-battery", daemon=True)
        self._thread.start()

    def stop(self):
        self.stop_flag.set()
        conn = self._conn
        if conn is not None:
            conn.close()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(1.0)

    def alive(self):
        return self._thread is not None and self._thread.is_alive()

    def refresh(self):
        self._refresh.set()

    def _changed(self):
        try:
            self.on_change()
        except Exception as e:
            print("[logi_battery] drawing failed: %s" % e, flush=True)

    def _run(self):
        fails = 0
        while not self.stop_flag.is_set():
            try:
                conn = self._connect()
            except Exception as e:
                if fails == 0:
                    print("[logi_battery] G HUB not reachable: %s" % e, flush=True)
                self.state.connected = False
                self._changed()
                self._sleep(RETRY_S[min(fails, len(RETRY_S) - 1)])
                fails += 1
                continue
            fails = 0
            self._conn = conn
            try:
                self._serve(conn)
            except Exception as e:
                if not self.stop_flag.is_set():
                    print("[logi_battery] G HUB connection ended: %s" % e, flush=True)
            finally:
                self._conn = None
                conn.close()
            if self.stop_flag.is_set():
                break
            self.state.connected = False
            self._changed()
            self._sleep(RETRY_S[0])

    def _send(self, conn, requests):
        for r in requests:
            conn.send(json.dumps(r))

    def _serve(self, conn):
        self.state.connected = True
        self._send(conn, self.state.requests_on_connect())
        self._changed()
        polled = time.monotonic()
        while not self.stop_flag.is_set():
            if self._refresh.is_set() or time.monotonic() - polled > POLL_S:
                self._refresh.clear()
                polled = time.monotonic()
                self._send(conn, self.state.battery_requests())
            try:
                raw = conn.recv()
            except RecvTimeout:
                continue
            try:
                msg = json.loads(raw)
            except (TypeError, ValueError):
                continue
            self._send(conn, self.state.handle(msg))
            self._changed()


# ── the picture ─────────────────────────────────────────────────────────────

_FONTS = ("C:\\Windows\\Fonts\\segoeuib.ttf", "C:\\Windows\\Fonts\\arialbd.ttf",
          "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
          "/usr/share/fonts/google-noto/NotoSans-Bold.ttf",
          "/usr/share/fonts/noto/NotoSans-Bold.ttf")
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


def colour_for(pct):
    if pct < 20:
        return RED
    if pct < 50:
        return YELLOW
    return GREEN


def _centered(draw, y, text, size, fill):
    font = _font(size)
    while size > 8 and draw.textlength(text, font=font) > 94:
        size -= 1
        font = _font(size)
    draw.text(((102 - draw.textlength(text, font=font)) / 2, y), text, fill=fill, font=font)


def hours_text(hours, T):
    """The time left as the key says it: "22 h", "4,5 h" / "4.5 h", "40 min"."""
    if hours is None:
        return ""
    if hours < 1:
        return "%d min" % max(1, int(round(hours * 60)))
    if hours < 10:
        return ("%.1f h" % hours).replace(".", T("lb_dec") or ".")
    return "%d h" % int(round(hours))


def render_key(status, T):
    """The key's picture (102 x 102) for a status of GHubState.status()."""
    img = Image.new("RGB", (102, 102), BG)
    d = ImageDraw.Draw(img)
    kind = status.get("kind")
    ok = kind == "ok"
    pct = status.get("pct", 0) if ok else 0
    col = colour_for(pct) if ok else GREY
    # the battery: body 20..78 x 14..44, the pole on the right
    d.rounded_rectangle([20, 14, 78, 44], radius=5, outline=col, width=3)
    d.rectangle([79, 23, 83, 35], fill=col)
    if ok and pct > 0:
        w = max(2, int(round(52 * pct / 100)))
        d.rounded_rectangle([24, 18, 24 + w, 40], radius=2, fill=col)
    if ok and status.get("charging"):
        bolt = [(53, 15), (41, 31), (49, 31), (45, 43), (60, 26), (51, 26), (56, 15)]
        d.polygon(bolt, fill=BOLT, outline=BG)
    if ok:
        _centered(d, 50, "%d %%" % pct, 24, WHITE)
    else:
        text = {"off": T("lb_off"), "missing": T("lb_missing")}.get(kind, T("lb_nohub"))
        _centered(d, 52, text, 20, GREY)
    line = status.get("name") or ""
    if ok and not status.get("charging"):
        left = hours_text(status.get("hours"), T)
        if left:
            line = "%s · %s" % (line, left) if line else left
    if line:
        _centered(d, 80, line, 14, WHITE if ok else GREY)
    return img


# ── the frame file, for the app's own key preview ───────────────────────────

def _frame_dir():
    """Where widget frames go (memory where the system has it). The app
    shows a key's frame in its key grid when the file is there and named
    dp_<plugin>_p<page>_k<key>.png; it never stores it as the key's icon."""
    try:
        from shared.config import FRAME_DIR
        return FRAME_DIR
    except ImportError:
        from shared.config import CONFIG_DIR
        return CONFIG_DIR


def _save_frame(img, path):
    """Written beside the target and moved into place: the app may read it
    while it is written."""
    tmp = "%s.%d.tmp" % (path, os.getpid())
    img.save(tmp, "PNG")
    os.replace(tmp, path)


# A copy of the settings outside the plugin's folder. The plugin's config.json
# sits in that folder, and an application before 4.2.2 removed the folder with
# everything in it on each plugin update: the settings were gone after every
# update. load_settings() takes the copy back when config.json is missing.
def _kept_path(ctx, pid):
    base = getattr(ctx, "config_dir", None)
    return os.path.join(base, "plugin_data", pid + ".json") if base else None


def load_settings(ctx, pid):
    data = ctx.load_plugin_config(pid) or {}
    path = _kept_path(ctx, pid)
    if not path:
        return data
    try:
        with open(path, encoding="utf-8") as f:
            kept = json.load(f)
    except (OSError, TypeError, ValueError):
        kept = None
    if data:
        if kept != data:                # settings from before this version: copy them now
            _write_copy(path, pid, data)
        return data
    if isinstance(kept, dict) and kept:
        try:
            ctx.save_plugin_config(pid, kept)       # config.json again, as before the update
        except Exception:
            pass
        return kept
    return data


def save_settings(ctx, pid, data):
    ctx.save_plugin_config(pid, data)
    path = _kept_path(ctx, pid)
    if path:
        _write_copy(path, pid, data)


def _write_copy(path, pid, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
    except OSError as e:
        print("[%s] keeping the settings: %s" % (pid, e), flush=True)


# ── the plugin ──────────────────────────────────────────────────────────────

STRINGS = {
    "en": {"lb_dec": ".", "lb_type": "Logitech battery", "lb_device": "Device", "lb_off": "off", "lb_nohub": "G HUB?",
           "lb_missing": "?",
           "lb_notice_nohub": "Needs Logitech G HUB running on this PC. The list shows the devices G HUB reported last.",
           "lb_notice_linux": "Works on Windows with Logitech G HUB only.",
           "lb_notice_asking": "Asking G HUB for its devices: press \"Reload list\" in a moment.",
           "lb_notice_tested": "Tested with the A50 headset so far. Other Logitech devices should work the same way: tell us how yours does at github.com/ramisotti13-eng/basecamp-plugins/issues."},
    "de": {"lb_dec": ",", "lb_type": "Logitech-Akku", "lb_device": "Gerät", "lb_off": "aus", "lb_nohub": "G HUB?",
           "lb_missing": "?",
           "lb_notice_nohub": "Braucht das laufende Logitech G HUB auf diesem PC. Die Liste zeigt die Geräte, die G HUB zuletzt gemeldet hat.",
           "lb_notice_linux": "Funktioniert nur unter Windows mit Logitech G HUB.",
           "lb_notice_asking": "Frage G HUB nach seinen Geräten: gleich auf \"Liste neu laden\" drücken.",
           "lb_notice_tested": "Bisher nur mit dem A50-Headset getestet. Andere Logitech-Geräte sollten genauso gehen: sag gern, wie es mit deinem klappt, unter github.com/ramisotti13-eng/basecamp-plugins/issues."},
}


class Plugin:
    def __init__(self, ctx, client_class=None, windows=None):
        self.ctx = ctx
        self.windows = sys.platform.startswith("win") if windows is None else windows
        self._client_class = client_class or GHubClient
        self.state = GHubState()
        self.client = None
        self._lock = threading.Lock()
        self._dp = {}                 # key index -> md5 of what was pushed
        self._vp = {}                 # (pad, page, key) -> md5
        self._pushed_at = 0.0
        self._stop = threading.Event()
        self._known = []              # the last device list, for the form (kept in the config)
        self._probe = None            # a short connection that fills the form's list
        self._probed_at = -1e9
        self._hub_ok = None           # did the last background ask reach G HUB
        try:
            cfg = load_settings(ctx, TYPE_ID) or {}
            self._known = [d for d in cfg.get("devices") or []
                           if isinstance(d, dict) and d.get("model") and d.get("long")]
        except Exception:
            pass
        ctx.register_translations(STRINGS)
        if getattr(ctx, "api_forms", 0) >= 1:
            ctx.register_action_type(TYPE_ID, ctx.T("lb_type"), self._press, form=self._form)
        else:
            ctx.register_action_type(TYPE_ID, ctx.T("lb_type"), self._press)

    # the key form: answers from memory
    def _form(self):
        T = self.ctx.T
        self._remember()
        devs = self.state.devices() or self._known
        notice, tone = "", ""
        if not self.windows:
            notice, tone = T("lb_notice_linux"), "warn"
        elif self.client is None:
            # No key of this type is shown, so the service does not run: ask
            # G HUB in the background for the list (at most every 30 s).
            if not self.state.listed or time.monotonic() - self._probed_at > 30:
                self._start_probe()
            if not devs:
                notice = T("lb_notice_asking")
            elif self._hub_ok is False:
                notice, tone = T("lb_notice_nohub"), "warn"
        elif not self.state.connected:
            notice, tone = T("lb_notice_nohub"), "warn"
        # what this plugin was tried with, after anything more urgent
        notice = (notice + " " if notice else "") + T("lb_notice_tested")
        field = {"id": "device", "kind": "select", "label": T("lb_device"),
                 "options": [{"value": d["model"], "label": d["long"]} for d in devs]}
        if devs:
            field["default"] = devs[0]["model"]
        return {"v": 1, "fields": [field], "notice": notice, "tone": tone}

    def _remember(self):
        """Keep the device list for the form, in the config too."""
        devs = [{"model": d["model"], "name": d["name"], "long": d["long"]} for d in self.state.devices()]
        if devs and devs != self._known:
            self._known = devs
            try:
                save_settings(self.ctx, TYPE_ID, {"devices": devs})
            except Exception:
                pass

    def _start_probe(self):
        if self._probe is not None and self._probe.alive():
            return
        probe = self._client_class(self.state, self._remember)
        self._probe = probe
        self._probed_at = time.monotonic()
        probe.start()

        def end():
            for _ in range(100):
                if self.state.listed:
                    break
                time.sleep(0.1)
            self._remember()
            self._hub_ok = bool(self.state.connected)
            probe.stop()
            if self.client is None:
                self.state.connected = False    # the list stays, for the form
        threading.Thread(target=end, name="logi-battery-probe", daemon=True).start()

    def _changed(self):
        self._remember()
        self.redraw()

    def _press(self, value):
        if self.client is not None:
            self.client.refresh()
        return None

    def start(self):
        with self._lock:
            self._dp.clear()          # a page just entered shows none of our pictures yet
            self._vp.clear()
        if self.windows and self.client is None:
            self.client = self._client_class(self.state, self._changed)
            self.client.start()
        self._stop.set()
        stop = threading.Event()
        self._stop = stop
        self.redraw()
        threading.Thread(target=self._tick, args=(stop,), name="logi-battery-draw", daemon=True).start()

    def stop(self):
        self._stop.set()
        client, self.client = self.client, None
        if client is not None:
            client.stop()

    def _tick(self, stop):
        """A key edited on the page that is on (another function, another
        device) gets its new picture within 2 s; unchanged keys are not sent."""
        while not stop.wait(TICK_S):
            try:
                self.redraw()
            except Exception as e:
                print("[%s] redraw: %s" % (TYPE_ID, e), flush=True)

    def _show_in_app(self, page, i, img):
        """The frame as a file the app's key grid shows (as Hue and System
        Monitor do); a failure only costs the preview, never the pad."""
        try:
            path = os.path.join(_frame_dir(), "dp_logi_battery_p%d_k%d.png" % (page, i))
            _save_frame(img, path)
            dp = self.ctx.get_displaypad()
            if dp is not None:
                dp._images[str(i)] = path
                if hasattr(dp, "_page_images"):
                    dp._page_images.setdefault(page, {})[str(i)] = path
        except Exception as e:
            print("[logi_battery] preview: %s" % e, flush=True)

    def redraw(self):
        """Push the keys whose picture changed (all of them once a minute)."""
        with self._lock:
            if time.monotonic() - self._pushed_at > REPUSH_S:
                self._dp.clear()
                self._vp.clear()
                self._pushed_at = time.monotonic()
            T = self.ctx.T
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
                img = render_key(self.state.status(chosen_model(act.get("action", ""))), T)
                h = hashlib.md5(img.tobytes()).hexdigest()
                if self._dp.get(i) == h:
                    continue
                self._dp[i] = h
                self._show_in_app(page, i, img)
                try:
                    self.ctx.push_displaypad_image(i, img)
                except Exception as e:
                    print("[logi_battery] DisplayPad: %s" % e, flush=True)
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
                img = render_key(self.state.status(chosen_model(k.get("action", ""))), T)
                h = hashlib.md5(img.tobytes()).hexdigest()
                if self._vp.get(mark) == h:
                    continue
                try:
                    if push(k["pad"], k["key"], img):
                        self._vp[mark] = h
                except Exception as e:
                    print("[logi_battery] virtual pad: %s" % e, flush=True)
