#!/usr/bin/env python3
"""The plugins with settings keep a copy outside their folder (Snippets,
Logitech Battery; Philips Hue has its own, in test_hue_keys.py): an
application before 4.2.2 removed a plugin's folder, its config.json with it,
on every plugin update. No real configuration is touched: the context is a
stand-in with a temporary config_dir.

    BASECAMP_APP=/path/to/BaseCamp BASECAMP_TEST_RUNNER=1 python3 test_keep_settings.py
"""
import importlib.util
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.environ.get("BASECAMP_APP", os.path.expanduser("~/mountain-time-sync"))
if os.path.isdir(APP):
    sys.path.insert(0, APP)
os.environ["HOME"] = tempfile.mkdtemp(prefix="basecamp-keep-settings-")
os.environ["USERPROFILE"] = os.environ["HOME"]

failures = []


def check(name, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + "%-64s %s" % (name, str(detail)[:100]))
    if not ok:
        failures.append("%s: %s" % (name, detail))


def load(folder):
    spec = importlib.util.spec_from_file_location("plugin_" + folder, os.path.join(HERE, folder, "__init__.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class Ctx:
    """load/save_plugin_config as the application has them: config.json in the
    plugin's folder (here a dict), config_dir a temporary folder."""

    def __init__(self, with_dir=True):
        self.cfg = {}
        if with_dir:
            self.config_dir = tempfile.mkdtemp(prefix="basecamp-cfgdir-")

    def load_plugin_config(self, pid):
        return json.loads(json.dumps(self.cfg[pid])) if pid in self.cfg else {}

    def save_plugin_config(self, pid, data):
        self.cfg[pid] = json.loads(json.dumps(data))


for folder, pid, sample in (("snippets", "snippets", {"snippets": [{"name": "Mail", "text": "hello"}]}),
                            ("logi_battery", "logi_battery", {"devices": [{"model": "a50", "name": "A50",
                                                                          "long": "A50 Gaming Headset"}]})):
    mod = load(folder)
    ctx = Ctx()
    copy = os.path.join(ctx.config_dir, "plugin_data", pid + ".json")
    ctx.cfg[pid] = sample
    got = mod.load_settings(ctx, pid)
    with open(copy, encoding="utf-8") as f:
        check("%s: settings from before get their copy on the first start" % folder,
              got == sample and json.load(f) == sample)
    del ctx.cfg[pid]                                  # an update removed config.json
    got = mod.load_settings(ctx, pid)
    check("%s: after the update the settings are back, config.json too" % folder,
          got == sample and ctx.cfg.get(pid) == sample, (got, ctx.cfg))
    changed = dict(sample, extra=1)
    mod.save_settings(ctx, pid, changed)
    with open(copy, encoding="utf-8") as f:
        check("%s: a save writes config.json and the copy" % folder,
              ctx.cfg[pid] == changed and json.load(f) == changed)
    fresh = Ctx()
    check("%s: never set: nothing is made up, no copy" % folder,
          mod.load_settings(fresh, pid) == {} and not os.path.exists(os.path.join(fresh.config_dir, "plugin_data")))
    old = Ctx(with_dir=False)
    old.cfg[pid] = sample
    mod.save_settings(old, pid, sample)
    check("%s: an application without config_dir: plain config.json, no crash" % folder,
          mod.load_settings(old, pid) == sample)

# the plugins themselves go through these helpers
for folder, pid in (("snippets", "snippets"), ("logi_battery", "logi_battery")):
    with open(os.path.join(HERE, folder, "__init__.py"), encoding="utf-8") as f:
        src = f.read()
    direct = src.count("ctx.save_plugin_config(") + src.count("ctx.load_plugin_config(")
    check("%s: config only through load_settings/save_settings" % folder,
          direct == 3, direct)       # the helpers' own: load, the restore, the save

if failures:
    print("\n%d FAILED" % len(failures))
    sys.exit(1)
print("\nall ok")
