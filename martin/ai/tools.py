"""What Martin can do on the PC. Each tool has a JSON-schema for the model and a
Python function that does the work.

Tools that change things the user might regret (shutting down, running a
PowerShell command, opening a program file) ask the user first, every time.
`ctx` connects the tools to the app (timer, clipboard, dialogs); see
`ToolContext` for what it must provide.
"""

import ast
import datetime as _dt
import fnmatch
import html
import json
import math
import operator
import os
import platform
import re
import shutil
import socket
import subprocess
import time
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from dataclasses import dataclass
from typing import Callable

from .. import winapi

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) MartinTheCat/1.0"
MAX_RESULT = 4000
RISKY_EXT = {".exe", ".bat", ".cmd", ".com", ".msi", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh",
             ".scr", ".hta", ".jar", ".reg", ".lnk", ".pif", ".cpl", ".msc"}


class ToolContext:
    """What the tools need from the app. The real app implements every method;
    the tests and the self-test use a recording fake."""
    dry_run = False            # True: tools that change things only describe what they'd do
    allow_commands = True      # the user lets Martin run PowerShell (always with a yes/no first)

    def confirm(self, question):          # ask the user; True if they said yes
        return False

    def timer(self, action, minutes):
        return "no timer here"

    def reminder(self, minutes, message):
        return "no reminders here"

    def clipboard(self, action, text):
        return ""

    def screenshot(self, path):
        return False

    def distractions(self, action, keyword):
        return ""

    def cat(self, action):
        return ""


@dataclass
class Tool:
    name: str
    description: str
    params: dict
    required: list
    run: Callable
    on_gui: bool = False       # must run on the GUI thread (touches the app or Qt)
    changes: bool = True       # changes something (so a dry run only describes it)


TOOLS = {}


def tool(name, description, params=None, required=(), on_gui=False, changes=True):
    def deco(fn):
        TOOLS[name] = Tool(name, description, params or {}, list(required), fn, on_gui, changes)
        return fn
    return deco


def openai_schemas():
    return [{"type": "function", "function": {
        "name": t.name, "description": t.description,
        "parameters": {"type": "object", "properties": t.params, "required": t.required}}}
        for t in TOOLS.values()]


def anthropic_schemas():
    return [{"name": t.name, "description": t.description,
             "input_schema": {"type": "object", "properties": t.params, "required": t.required}}
            for t in TOOLS.values()]


def execute(name, args, ctx):
    """Runs a tool and returns its result as text for the model (never raises)."""
    t = TOOLS.get(name)
    if t is None:
        return "error: there is no tool called %r" % name
    if not isinstance(args, dict):
        return "error: arguments must be a JSON object"
    missing = [r for r in t.required if args.get(r) in (None, "")]
    if missing:
        return "error: missing " + ", ".join(missing)
    if ctx.dry_run and t.changes:
        return "(dry run) %s(%s) would run now" % (name, json.dumps(args, ensure_ascii=False))
    try:
        out = t.run(ctx, **{k: v for k, v in args.items() if k in t.params})
    except TypeError as e:
        return "error: bad arguments (%s)" % e
    except Exception as e:   # a tool failing must not break the conversation
        return "error: %s" % e
    out = str(out if out is not None else "done")
    return out if len(out) <= MAX_RESULT else out[:MAX_RESULT] + " …(cut)"


def _int(v, default=None, lo=None, hi=None):
    try:
        v = int(round(float(v)))
    except (TypeError, ValueError):
        return default
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


def _get(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en,ru;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


# ---- timer, reminders, Martin himself ------------------------------------------------
@tool("timer", "Control the focus (Pomodoro) timer: start a focus session or a break, pause, resume or stop it.",
      {"action": {"type": "string", "enum": ["focus", "break", "pause", "resume", "stop"]},
       "minutes": {"type": "integer", "description": "Length for focus (usually 25) or break (usually 5)."}},
      ["action"], on_gui=True)
def _timer(ctx, action, minutes=None):
    return ctx.timer(action, _int(minutes, None, 1, 240))


@tool("set_reminder", "Remind the user about something after some minutes (Martin says it and plays a chime).",
      {"minutes": {"type": "number", "description": "Minutes from now."},
       "message": {"type": "string", "description": "What to remind them about."}},
      ["minutes", "message"], on_gui=True)
def _reminder(ctx, minutes, message):
    return ctx.reminder(max(0.1, min(24 * 60.0, float(minutes))), str(message)[:200])


@tool("distractions", "Manage the sites/apps Martin chases away during focus sessions.",
      {"action": {"type": "string", "enum": ["add", "remove", "list"]},
       "keyword": {"type": "string", "description": "Text in the window title (e.g. 'reddit') or a program file "
                                                  "name like 'discord.exe'."}},
      ["action"], on_gui=True)
def _distractions(ctx, action, keyword=""):
    return ctx.distractions(action, str(keyword or "").strip()[:60])


@tool("cat", "Martin the cat's own actions: take a nap, wake up, or come over to the mouse pointer.",
      {"action": {"type": "string", "enum": ["nap", "wake", "come_here"]}}, ["action"], on_gui=True)
def _cat(ctx, action):
    return ctx.cat(action)


# ---- apps, websites, the web ---------------------------------------------------------
_ALIASES = {
    "notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe", "paint": "mspaint.exe",
    "task manager": "taskmgr.exe", "settings": "ms-settings:", "windows settings": "ms-settings:",
    "file explorer": "explorer.exe", "explorer": "explorer.exe", "files": "explorer.exe",
    "command prompt": "cmd.exe", "cmd": "cmd.exe", "terminal": "wt.exe", "powershell": "powershell.exe",
    "control panel": "control.exe", "microsoft store": "ms-windows-store:", "store": "ms-windows-store:",
    "camera": "microsoft.windows.camera:", "clock": "ms-clock:", "alarms": "ms-clock:",
    "snipping tool": "ms-screenclip:", "bluetooth": "ms-settings:bluetooth", "wifi": "ms-settings:network-wifi",
    "wi-fi": "ms-settings:network-wifi", "sound settings": "ms-settings:sound", "display settings": "ms-settings:display",
    "windows update": "ms-settings:windowsupdate",
}
_apps_cache = {"t": 0.0, "apps": []}


def installed_apps():
    """[(name, app id)] from the Start menu (desktop and Store apps), cached for 10 minutes."""
    if not winapi.IS_WINDOWS:
        return []
    if time.monotonic() - _apps_cache["t"] < 600 and _apps_cache["apps"]:
        return _apps_cache["apps"]
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
           "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | Select-Object Name,AppID | "
           "ConvertTo-Json -Compress"]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=20, creationflags=0x08000000).stdout
        data = json.loads(out.decode("utf-8", "replace") or "[]")
        if isinstance(data, dict):
            data = [data]
        apps = [(d["Name"], d["AppID"]) for d in data if d.get("Name") and d.get("AppID")]
    except Exception:
        apps = []
    _apps_cache.update(t=time.monotonic(), apps=apps)
    return apps


def best_app(name, apps):
    import difflib
    q = name.lower().strip()
    names = {a.lower(): (a, i) for a, i in apps}
    if q in names:
        return names[q]
    starts = [n for n in names if n.startswith(q)]
    if starts:
        return names[min(starts, key=len)]
    inside = [n for n in names if q in n]
    if inside:
        return names[min(inside, key=len)]
    close = difflib.get_close_matches(q, list(names), n=1, cutoff=0.6)
    return names[close[0]] if close else None


@tool("open_app", "Open (launch) an installed program or Windows app by name, e.g. 'Spotify', 'Word', 'Chrome', "
      "'Notepad', 'Settings'.", {"name": {"type": "string"}}, ["name"])
def _open_app(ctx, name):
    key = re.sub(r"\.exe$", "", name.lower().strip())
    key = re.sub(r"^(the|my)\s+|\s+app$", "", key)
    if not winapi.IS_WINDOWS:
        return "error: opening apps only works on Windows"
    if key in _ALIASES:
        os.startfile(_ALIASES[key])
        return "Opened %s." % name
    match = best_app(key, installed_apps())
    if match:
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + match[1]])
        return "Opened %s." % match[0]
    try:
        os.startfile(key)     # programs registered under App Paths (chrome, excel, …)
        return "Opened %s." % name
    except OSError:
        pass
    import difflib
    names = [a for a, _ in installed_apps()]
    near = difflib.get_close_matches(key, [n.lower() for n in names], n=8, cutoff=0.3)
    return "error: no app called %r found.%s" % (name, (" Similar: " + ", ".join(near)) if near else "")


@tool("open_website", "Open a web page in the default browser.",
      {"url": {"type": "string", "description": "Full address, e.g. https://youtube.com"}}, ["url"])
def _open_website(ctx, url):
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        if re.match(r"^[a-z]+:", url, re.I):
            return "error: only http(s) web addresses can be opened"
        url = "https://" + url
    webbrowser.open(url)
    return "Opened %s in the browser." % url


def _ddg(query):
    page = _get("https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query))
    out = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)'
                         r'(?:<a[^>]+class="result__snippet"[^>]*>(.*?)</a>|</div>)', page, re.S):
        href, title, _, snippet = m.groups()
        q = urllib.parse.parse_qs(urllib.parse.urlparse(html.unescape(href)).query)
        link = q.get("uddg", [html.unescape(href)])[0]
        clean = lambda s: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s or ""))).strip()
        if "duckduckgo.com/y.js" in link:   # ads
            continue
        out.append("%s - %s (%s)" % (clean(title), clean(snippet), link))
        if len(out) == 6:
            break
    return out


def _wikipedia(query):
    lang = "ru" if re.search("[а-яё]", query, re.I) else "en"
    hits = json.loads(_get("https://%s.wikipedia.org/w/api.php?action=opensearch&limit=1&format=json&search=%s"
                           % (lang, urllib.parse.quote(query))))
    if not hits or not hits[1]:
        return []
    title = hits[1][0]
    s = json.loads(_get("https://%s.wikipedia.org/api/rest_v1/page/summary/%s"
                        % (lang, urllib.parse.quote(title.replace(" ", "_")))))
    return ["%s - %s (%s)" % (s.get("title", title), s.get("extract", ""),
                              s.get("content_urls", {}).get("desktop", {}).get("page", ""))]


@tool("web_search", "Search the internet for current information (news, facts, prices, how-tos, opening hours) "
      "and get the top results to answer from.", {"query": {"type": "string"}}, ["query"], changes=False)
def _web_search(ctx, query):
    results = []
    for source in (_ddg, _wikipedia):
        try:
            results = source(query)
        except Exception:
            results = []
        if results:
            break
    if not results:
        return "No results could be read for %r (offline?)." % query
    return "Search results for %r:\n" % query + "\n".join("%d. %s" % (i + 1, r) for i, r in enumerate(results))


@tool("get_weather", "Current weather and the forecast for the next days.",
      {"location": {"type": "string", "description": "City, e.g. 'Moscow'. Leave empty for where the PC is."}},
      changes=False)
def _weather(ctx, location=""):
    data = json.loads(_get("https://wttr.in/%s?format=j1" % urllib.parse.quote(location or "")))
    cur = data["current_condition"][0]
    area = data.get("nearest_area", [{}])[0]
    place = ", ".join(x[0]["value"] for x in (area.get("areaName"), area.get("country")) if x) or location
    lines = ["%s now: %s, %s°C (feels %s°C), humidity %s%%, wind %s km/h." % (
        place, cur["weatherDesc"][0]["value"], cur["temp_C"], cur["FeelsLikeC"], cur["humidity"],
        cur["windspeedKmph"])]
    for day in data.get("weather", [])[:3]:
        noon = day["hourly"][len(day["hourly"]) // 2]
        lines.append("%s: %s, %s…%s°C, chance of rain %s%%." % (
            day["date"], noon["weatherDesc"][0]["value"], day["mintempC"], day["maxtempC"],
            noon.get("chanceofrain", "?")))
    return "\n".join(lines)


# ---- maths ---------------------------------------------------------------------------
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
        ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {n: getattr(math, n) for n in ("sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "log", "log10",
                                        "log2", "exp", "floor", "ceil", "radians", "degrees", "factorial")}
_FUNCS.update(abs=abs, round=round, min=min, max=max)
_CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau}


def safe_eval(expr):
    expr = expr.replace("^", "**").replace("×", "*").replace("÷", "/")
    if "(" not in expr:
        expr = expr.replace(",", ".")      # 2,5 * 4 (decimal comma)
    expr = re.sub(r"(\d+(?:\.\d+)?)\s*%\s*of\s*", r"\1/100*", expr)

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and abs(b) > 1000:
                raise ValueError("number too big")
            return _OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        if isinstance(n, ast.Name) and n.id in _CONSTS:
            return _CONSTS[n.id]
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS and not n.keywords:
            args = [ev(a) for a in n.args]
            if n.func.id == "factorial" and args and args[0] > 1000:
                raise ValueError("number too big")
            return _FUNCS[n.func.id](*args)
        raise ValueError("unsupported expression")
    return ev(ast.parse(expr.strip(), mode="eval"))


@tool("calculate", "Exactly calculate a maths expression, e.g. '23*47', '(5+3)**2', 'sqrt(2)', '15% of 80'.",
      {"expression": {"type": "string"}}, ["expression"], changes=False)
def _calculate(ctx, expression):
    v = safe_eval(str(expression))
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        v = int(v)
    elif isinstance(v, float):
        v = round(v, 10)
    return "%s = %s" % (expression, v)


# ---- files and folders -----------------------------------------------------------------
_FOLDER_WORDS = {"desktop": "desktop", "рабочий стол": "desktop", "documents": "documents", "docs": "documents",
                 "документы": "documents", "downloads": "downloads", "загрузки": "downloads",
                 "pictures": "pictures", "photos": "pictures", "изображения": "pictures", "music": "music",
                 "музыка": "music", "videos": "videos", "видео": "videos", "home": "home"}


def resolve_path(path):
    p = str(path).strip().strip('"')
    word = _FOLDER_WORDS.get(p.lower())
    if word:
        return winapi.known_folder(word) or os.path.expanduser("~")
    if p.lower() in ("notes", "martin notes"):
        return notes_dir()
    return os.path.abspath(os.path.expandvars(os.path.expanduser(p)))


def notes_dir():
    base = winapi.known_folder("documents") or os.path.expanduser("~")
    return os.path.join(base, "Martin Notes")


@tool("open_path", "Open a folder or a file with its default program. Folders can be named: desktop, documents, "
      "downloads, pictures, music, videos, notes.", {"path": {"type": "string"}}, ["path"])
def _open_path(ctx, path):
    full = resolve_path(path)
    if not os.path.exists(full):
        return "error: %s doesn't exist" % full
    if os.path.splitext(full)[1].lower() in RISKY_EXT and \
            not ctx.confirm("Martin wants to open this program file:\n\n%s\n\nOpen it?" % full):
        return "The user said no, so it wasn't opened."
    if not winapi.IS_WINDOWS:
        return "error: opening files only works on Windows"
    os.startfile(full)
    return "Opened %s." % full


_SKIP_DIRS = {"appdata", "node_modules", ".git", "$recycle.bin", "windows", "program files",
              "program files (x86)", "__pycache__", ".cache", "venv", ".venv"}


@tool("find_files", "Find files by name in the user's folders (Desktop, Documents, Downloads, Pictures, Music, "
      "Videos, or a given folder). Newest first.",
      {"name": {"type": "string", "description": "Part of the file name, or a pattern like '*.pdf'."},
       "folder": {"type": "string", "description": "Optional folder to search in."}},
      ["name"], changes=False)
def _find_files(ctx, name, folder=""):
    pattern = name.lower().strip()
    if not any(c in pattern for c in "*?"):
        pattern = "*%s*" % pattern
    roots = [resolve_path(folder)] if folder else [
        p for p in (winapi.known_folder(k) for k in ("desktop", "documents", "downloads", "pictures", "music",
                                                     "videos")) if p]
    found, seen, deadline, dirs = [], set(), time.monotonic() + 4.0, 0
    stack = [r for r in roots if r and os.path.isdir(r)]
    while stack and time.monotonic() < deadline and dirs < 30000:
        d = stack.pop()
        dirs += 1
        try:
            with os.scandir(d) as it:
                for e in it:
                    if e.name.startswith((".", "~$")):
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if e.name.lower() not in _SKIP_DIRS:
                            stack.append(e.path)
                    elif fnmatch.fnmatch(e.name.lower(), pattern) and e.path not in seen:
                        seen.add(e.path)
                        st = e.stat()
                        found.append((st.st_mtime, st.st_size, e.path))
        except OSError:
            continue
    if not found:
        return "No files matching %r found." % name
    found.sort(reverse=True)
    lines = ["%s  (%s, %s)" % (p, _size(s), _dt.datetime.fromtimestamp(t).strftime("%Y-%m-%d"))
             for t, s, p in found[:20]]
    more = " (showing 20 of %d)" % len(found) if len(found) > 20 else ""
    return "Found %d file(s)%s:\n" % (len(found), more) + "\n".join(lines)


def _size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" if unit == "B" else "%.1f %s") % (n, unit)
        n /= 1024.0


@tool("read_file", "Read the text of a file (txt, md, csv, code, json, docx …) to summarise or answer questions.",
      {"path": {"type": "string"}}, ["path"], changes=False)
def _read_file(ctx, path):
    full = resolve_path(path)
    if not os.path.isfile(full):
        return "error: %s isn't a file" % full
    ext = os.path.splitext(full)[1].lower()
    if ext == ".docx":
        with zipfile.ZipFile(full) as z:
            xml = z.read("word/document.xml").decode("utf-8", "replace")
        text = re.sub(r"<w:p[ >].*?</w:p>", lambda m: re.sub(r"<[^>]+>", "", m.group(0)) + "\n", xml, flags=re.S)
        text = html.unescape(re.sub(r"<[^>]+>", "", text))
    else:
        with open(full, "rb") as f:
            raw = f.read(200_000)
        if b"\x00" in raw[:4000]:
            return "error: that's not a text file"
        for enc in ("utf-8-sig", "cp1251", "latin-1"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
    text = text.strip()
    return text[:3500] + ("\n…(the rest is cut)" if len(text) > 3500 else "")


@tool("write_note", "Save a note or any text the user wants to keep as a .txt file in Documents\\Martin Notes.",
      {"title": {"type": "string"}, "text": {"type": "string"}}, ["title", "text"])
def _write_note(ctx, title, text):
    folder = notes_dir()
    os.makedirs(folder, exist_ok=True)
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(title)).strip()[:60] or "Note"
    path = os.path.join(folder, safe + ".txt")
    if os.path.exists(path):
        path = os.path.join(folder, "%s %s.txt" % (safe, _dt.datetime.now().strftime("%Y-%m-%d %H%M%S")))
    with open(path, "w", encoding="utf-8") as f:
        f.write(str(text))
    return "Saved the note to %s." % path


# ---- clipboard, screen, system -------------------------------------------------------------
@tool("clipboard", "Read what's on the clipboard, or put text on it.",
      {"action": {"type": "string", "enum": ["read", "write"]}, "text": {"type": "string"}},
      ["action"], on_gui=True)
def _clipboard(ctx, action, text=""):
    if action == "write":
        ctx.clipboard("write", str(text))
        return "Copied to the clipboard."
    got = ctx.clipboard("read", "")
    return ("Clipboard: " + got[:3000]) if got else "The clipboard has no text."


@tool("take_screenshot", "Take a screenshot of the screen and save it in Pictures\\Screenshots.", on_gui=True)
def _screenshot(ctx):
    folder = os.path.join(winapi.known_folder("pictures") or os.path.expanduser("~"), "Screenshots")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "Martin %s.png" % _dt.datetime.now().strftime("%Y-%m-%d %H%M%S"))
    return "Saved the screenshot to %s." % path if ctx.screenshot(path) else "error: couldn't take a screenshot"


@tool("system_info", "Facts about this PC: battery, memory, disk space, uptime, Windows version, date and time.",
      changes=False)
def _system_info(ctx):
    lines = ["Now: %s" % _dt.datetime.now().strftime("%A %d %B %Y, %H:%M"),
             "Computer: %s, %s" % (socket.gethostname(), platform.platform())]
    pct, plugged = winapi.power_status()
    if pct is not None:
        lines.append("Battery: %d%%, %s" % (pct, "charging/plugged in" if plugged else "on battery"))
    used, total = winapi.memory_status()
    if total:
        lines.append("Memory: %.1f of %.1f GB used" % (used, total))
    for drive in (["C:\\", "D:\\", "E:\\"] if winapi.IS_WINDOWS else ["/"]):
        try:
            du = shutil.disk_usage(drive)
            lines.append("Disk %s %.0f GB free of %.0f GB" % (drive, du.free / 1e9, du.total / 1e9))
        except OSError:
            pass
    up = winapi.uptime_hours()
    if up is not None:
        lines.append("On for %.1f hours" % up)
    lines.append("CPU cores: %d" % (os.cpu_count() or 0))
    return "\n".join(lines)


_MEDIA = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2, "mute": 0xAD,
          "volume_up": 0xAF, "volume_down": 0xAE}


@tool("media", "Music/video and volume keys: play_pause, next, previous, stop, mute, volume_up, volume_down, "
      "or set_volume to a percent.",
      {"action": {"type": "string", "enum": ["play_pause", "next", "previous", "stop", "mute", "volume_up",
                                             "volume_down", "set_volume"]},
       "percent": {"type": "integer", "description": "For set_volume: 0-100."}}, ["action"])
def _media(ctx, action, percent=None):
    if action not in _MEDIA and action != "set_volume":
        return "error: unknown media action"
    if not winapi.IS_WINDOWS:
        return "error: only works on Windows"
    if action == "set_volume":
        pct = _int(percent, 50, 0, 100)
        for _ in range(50):
            winapi.press_keys(0xAE)
        for _ in range(pct // 2):
            winapi.press_keys(0xAF)
        return "Volume set to about %d%%." % pct
    steps = 5 if action in ("volume_up", "volume_down") else 1
    for _ in range(steps):
        winapi.press_keys(_MEDIA[action])
    return "Pressed %s." % action.replace("_", " ")


@tool("window", "Do something with an open window: list them, focus, minimize, maximize, restore or close one, "
      "or show_desktop (minimize everything).",
      {"action": {"type": "string", "enum": ["list", "focus", "minimize", "maximize", "restore", "close",
                                             "show_desktop"]},
       "target": {"type": "string", "description": "Part of the window title or program name, e.g. 'chrome'."}},
      ["action"])
def _window(ctx, action, target=""):
    if not winapi.IS_WINDOWS:
        return "error: only works on Windows"
    if action == "show_desktop":
        winapi.press_keys(0x5B, 0x44)   # Win+D
        return "Showing the desktop."
    wins = winapi.list_windows(exclude_pid=os.getpid())
    if action == "list":
        return "Open windows:\n" + "\n".join("- %s (%s)" % (w.title, w.process) for w in wins[:30]) \
            if wins else "No open windows."
    t = (target or "").lower().strip()
    if not t:
        return "error: say which window"
    match = next((w for w in wins if t in w.title.lower()), None) or \
        next((w for w in wins if t in w.process.lower()), None)
    if match is None:
        return "error: no open window matches %r" % target
    winapi.window_command(match.hwnd, action)
    return "%s: %s." % (action.capitalize(), match.title)


@tool("computer", "Lock the PC, or put it to sleep, restart or shut it down (those three ask the user first).",
      {"action": {"type": "string", "enum": ["lock", "sleep", "restart", "shutdown"]}}, ["action"])
def _computer(ctx, action):
    if not winapi.IS_WINDOWS:
        return "error: only works on Windows"
    if action == "lock":
        winapi.lock_workstation()
        return "Locked."
    if action not in ("sleep", "restart", "shutdown"):
        return "error: unknown action"
    if not ctx.confirm("Martin wants to %s the computer. Unsaved work may be lost.\n\nGo ahead?" % action):
        return "The user said no."
    if action == "sleep":
        import ctypes
        ctypes.WinDLL("powrprof").SetSuspendState(False, False, False)
    else:
        subprocess.Popen(["shutdown", "/r" if action == "restart" else "/s", "/t", "10"],
                         creationflags=0x08000000)
    return "OK, %s in a few seconds." % action


@tool("run_powershell", "Run a PowerShell command on this PC for anything the other tools can't do (rename or move "
      "files, change a setting, query something). The user sees the command and must approve it.",
      {"command": {"type": "string"}}, ["command"])
def _powershell(ctx, command):
    if not ctx.allow_commands:
        return "error: running commands is turned off in Martin's Settings"
    if not winapi.IS_WINDOWS:
        return "error: only works on Windows"
    if not ctx.confirm("Martin wants to run this PowerShell command:\n\n%s\n\nRun it?" % command):
        return "The user said no, so nothing was run."
    full = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + command
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-Command", full], capture_output=True, timeout=90, creationflags=0x08000000)
    except subprocess.TimeoutExpired:
        return "error: the command took longer than 90 seconds and was stopped"
    out = (r.stdout + r.stderr).decode("utf-8", "replace").strip()
    return "Exit code %d.%s" % (r.returncode, ("\n" + out[:3000]) if out else " No output.")

