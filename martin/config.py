"""Settings and daily stats, kept as JSON in %APPDATA%\\Martin the Cat."""

import copy
import datetime as _dt
import json
import os
import sys

APP_NAME = "Martin the Cat"

DEFAULT_DISTRACTIONS = [
    "youtube", "instagram", "tiktok", "facebook", "reddit", "twitter", "/ x",
    "netflix", "twitch", "9gag", "pinterest", "vk.com", "вконтакте",
]

DEFAULTS = {
    "cat_name": "Martin",
    "size": 150,                 # height of the sitting cat, in screen points
    "focus_minutes": 25,
    "break_minutes": 5,
    "distraction_action": "minimize",   # "minimize" or "remind"
    "distractions": DEFAULT_DISTRACTIONS,
    "sound": True,
    "start_with_windows": False,
    "brain": "local",            # "local" (AI model on this PC) or "claude" (API key)
    "model": "qwen3.5-4b",       # which local model (see ai/models.py)
    "use_gpu": True,
    "thinking": "auto",          # how hard the local model thinks: "auto" (Martin chooses per question), or always "off", "low", "high", "xhigh"
    "llama_variant": "",         # llama.cpp build that worked here ("vulkan" or "cpu")
    "allow_commands": True,      # Martin may run PowerShell commands (always asks first)
    "api_key": "",               # Claude key, stored encrypted with Windows DPAPI (see winapi.protect)
    "stats": {},                 # "YYYY-MM-DD" -> {"focus_minutes", "sessions", "blocked"}
    "welcomed": False,
    "toy": True,                 # Martin's ball of yarn in the corner of the screen
    "show_actions": True,        # Martin opens apps and web pages by pressing the buttons and typing
    "image_model": "sd-turbo",   # which drawing model (see ai/models.py)
    "draw_variant": "",          # drawing engine build that worked here ("vulkan" or "cpu")
}


def app_dir():
    """Where settings, the log and the chime live. MARTIN_HOME overrides it (tests, self-test)."""
    override = os.environ.get("MARTIN_HOME")
    if override:
        path = override
    elif sys.platform == "win32":
        path = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP_NAME)
    else:
        path = os.path.join(os.path.expanduser("~"), ".config", "martin-the-cat")
    os.makedirs(path, exist_ok=True)
    return path


def today(now=None):
    return (now or _dt.datetime.now()).strftime("%Y-%m-%d")


class Config:
    def __init__(self, path=None):
        self.path = path or os.path.join(app_dir(), "config.json")
        self.data = copy.deepcopy(DEFAULTS)
        try:
            with open(self.path, encoding="utf-8") as f:
                stored = json.load(f)
            if isinstance(stored, dict):
                self.data.update({k: v for k, v in stored.items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass
        self._sanitize()

    def _sanitize(self):
        d = self.data
        d["size"] = int(min(320, max(80, int(d.get("size") or 150))))
        d["focus_minutes"] = int(min(240, max(1, int(d.get("focus_minutes") or 25))))
        d["break_minutes"] = int(min(120, max(1, int(d.get("break_minutes") or 5))))
        if d.get("distraction_action") not in ("minimize", "remind"):
            d["distraction_action"] = "minimize"
        if not isinstance(d.get("distractions"), list):
            d["distractions"] = list(DEFAULT_DISTRACTIONS)
        d["distractions"] = [str(x).strip().lower() for x in d["distractions"] if str(x).strip()]
        name = str(d.get("cat_name") or "").strip()
        d["cat_name"] = name[:24] or "Martin"
        if d.get("brain") not in ("local", "claude"):
            d["brain"] = "local"
        from .ai.models import MODELS, DEFAULT_MODEL
        if d.get("model") not in MODELS:
            d["model"] = DEFAULT_MODEL
        if d.get("llama_variant") not in ("", "vulkan", "cpu"):
            d["llama_variant"] = ""
        d["use_gpu"] = bool(d.get("use_gpu", True))
        if d.get("thinking") not in ("auto", "off", "low", "high", "xhigh"):
            d["thinking"] = "auto"
        d["allow_commands"] = bool(d.get("allow_commands", True))
        d["toy"] = bool(d.get("toy", True))
        d["show_actions"] = bool(d.get("show_actions", True))
        if not isinstance(d.get("stats"), dict):
            d["stats"] = {}

    def __getitem__(self, key):
        return self.data[key]

    def __setitem__(self, key, value):
        self.data[key] = value
        self._sanitize()

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    # ---- stats -------------------------------------------------------------
    def day(self, date=None):
        return self.data["stats"].setdefault(date or today(), {"focus_minutes": 0, "sessions": 0, "blocked": 0})

    def add_focus(self, minutes, finished, date=None):
        day = self.day(date)
        day["focus_minutes"] = round(day["focus_minutes"] + max(0.0, minutes), 1)
        if finished:
            day["sessions"] += 1

    def add_blocked(self, date=None):
        self.day(date)["blocked"] += 1

    def streak(self, date=None):
        """Days in a row (ending today or yesterday) with at least one finished session."""
        d = _dt.datetime.strptime(date or today(), "%Y-%m-%d").date()
        if self.data["stats"].get(d.isoformat(), {}).get("sessions", 0) == 0:
            d -= _dt.timedelta(days=1)
        n = 0
        while self.data["stats"].get(d.isoformat(), {}).get("sessions", 0) > 0:
            n += 1
            d -= _dt.timedelta(days=1)
        return n
