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
import tempfile
import time
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from typing import Callable

from .. import winapi
from . import office

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) MartinTheCat/1.0"
MAX_RESULT = 8000
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
RISKY_EXT = {".exe", ".bat", ".cmd", ".com", ".msi", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh",
             ".scr", ".hta", ".jar", ".reg", ".lnk", ".pif", ".cpl", ".msc"}


class ToolContext:
    """What the tools need from the app. The real app implements every method;
    the tests and the self-test use a recording fake."""
    dry_run = False            # True: tools that change things only describe what they'd do
    real_tools = ()            # ...except these, which really run (the self-test's file tools, in a temp folder)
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

    def files_folder(self):               # where new documents go
        return os.path.join(winapi.known_folder("documents") or os.path.expanduser("~"), "Martin Files")

    def backups_folder(self):             # copies of originals before Martin overwrites them
        return os.path.join(tempfile.gettempdir(), "Martin the Cat backups")

    def open_file(self, path):            # show a made or changed file to the user
        if winapi.IS_WINDOWS:
            os.startfile(path)
            return True
        return False

    def make_pdf(self, markdown, path):   # the app does this with Qt
        raise ValueError("making PDFs needs the app")

    def file_made(self, path):            # tells the app (it shows a link in the chat)
        pass

    def draw(self, prompt, shape, steps=None, seed=None):   # paints a picture here, shows it in the chat and
        raise ValueError("drawing needs the app")           # returns the saved file's path

    def show(self, kind, text):           # Martin presses the buttons and types it himself (see show.py);
        return None                       # returns what he did, or None: do it the quick way


class WithImages(str):
    """A tool result that also shows the model pictures (a list of file paths)."""

    def __new__(cls, text, images):
        obj = super().__new__(cls, text)
        obj.images = list(images)
        return obj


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
    if ctx.dry_run and t.changes and name not in ctx.real_tools:
        return "(dry run) %s(%s) would run now" % (name, json.dumps(args, ensure_ascii=False))
    try:
        out = t.run(ctx, **{k: v for k, v in args.items() if k in t.params})
    except TypeError as e:
        return "error: bad arguments (%s)" % e
    except PermissionError as e:
        return "error: %s is open in another program or protected - close it and try again" % (
            e.filename or "the file")
    except Exception as e:   # a tool failing must not break the conversation
        return "error: %s" % e
    images = getattr(out, "images", None)
    out = str(out if out is not None else "done")
    out = out if len(out) <= MAX_RESULT else out[:MAX_RESULT] + " …(cut)"
    return WithImages(out, images) if images else out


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
# what to type into Start search for the names above (when it's not the name itself)
_START_NAMES = {"calc": "calculator", "cmd": "command prompt", "explorer": "file explorer",
                "files": "file explorer", "store": "microsoft store", "alarms": "clock", "wifi": "wi-fi",
                "windows settings": "settings", "sound settings": "sound", "display settings": "display"}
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
        how = ctx.show("start", _START_NAMES.get(key, key))
        if how:
            return "Opened %s (%s)." % (name, how)
        os.startfile(_ALIASES[key])
        return "Opened %s." % name
    match = best_app(key, installed_apps())
    if match:
        how = ctx.show("start", match[0])
        if how:
            return "Opened %s (%s)." % (match[0], how)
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
    how = ctx.show("browser", re.sub(r"^https://(www\.)?|/$", "", url, flags=re.I))
    if how:
        return "Opened %s in the browser (%s)." % (url, how)
    webbrowser.open(url)
    return "Opened %s in the browser." % url


@tool("search_in_browser", "Search the web in the user's browser, so they see the results - when the user asks "
      "you to search for, google or look something up for them. (To find facts for your own answer, use "
      "web_search.)", {"query": {"type": "string", "description": "What to search for."}}, ["query"])
def _search_in_browser(ctx, query):
    q = " ".join(str(query).split())[:200]
    if not q:
        return "error: say what to search for"
    how = ctx.show("browser", q)
    if how:
        return "Searched for %r in the browser (%s)." % (q, how)
    webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(q))
    return "Opened a search for %r in the browser." % q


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


@tool("web_search", "Look up current information on the internet (news, facts, prices, how-tos, opening hours) "
      "to answer from. The user doesn't see this search; to show them one, use search_in_browser.", {"query": {"type": "string"}}, ["query"], changes=False)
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


# A model sees chunks of letters, not letters, so it can't count them by looking: these do it exactly.
_WORD = re.compile(r"[^\W_]+(?:['’\-][^\W_]+|(?<=\d)[.,](?=\d)[^\W_]+)*", re.UNICODE)    # 3.50 and don't are one word
_SENTENCE_END = re.compile(r"(?<=[.!?…])[\"'”’)\]*_]*\s+")


@tool("count_chars", "Exactly count how many times a letter, digit or short piece of text appears in a text (never "
      "count letters yourself: use this). Gives the total, the count in each word and the positions.",
      {"text": {"type": "string", "description": "the text to look in"},
       "char": {"type": "string", "description": "the letter or short text to count"},
       "case_sensitive": {"type": "boolean", "description": "default false"}}, ["text", "char"], changes=False)
def _count_chars(ctx, text, char, case_sensitive=False):
    text, char = str(text), str(char)
    if not char:
        raise ValueError("char is empty")
    fold = (lambda x: x) if case_sensitive in (True, "true", "True") else str.casefold
    hay, needle = fold(text), fold(char)
    total, positions, at = 0, [], hay.find(needle)
    while at != -1:
        total += 1
        positions.append(at + 1)
        at = hay.find(needle, at + len(needle))
    shown = text if len(text) <= 80 else text[:77] + "..."
    out = "%r appears %d time%s in %r (%d characters)." % (char, total, "" if total == 1 else "s", shown, len(text))
    parts = [(w, fold(w).count(needle)) for w in text.split()]
    if len(parts) > 1 and total:
        out += " Per word: " + ", ".join("%s %d" % (w, n) for w, n in parts if n) + "."
    if 0 < total <= 40:
        out += " Positions: " + ", ".join(str(p) for p in positions) + "."
    return out


@tool("count_words", "Exactly count the words and sentences of a text, and the words and first letter of each "
      "sentence (never count words yourself: use this). Use it to check any text that must have an exact length or "
      "form.", {"text": {"type": "string"}}, ["text"], changes=False)
def _count_words(ctx, text):
    text = str(text)
    sentences = [x for x in _SENTENCE_END.split(text.strip()) if _WORD.search(x)]
    count = len(_WORD.findall(text))
    out = "%d word%s in %d sentence%s." % (count, "" if count == 1 else "s", len(sentences),
                                           "" if len(sentences) == 1 else "s")
    for i, sent in enumerate(sentences[:30], 1):
        n = len(_WORD.findall(sent))
        first = next((c for c in sent if c.isalpha()), "?")
        out += " Sentence %d: %d word%s, starts with %r." % (i, n, "" if n == 1 else "s", first.upper())
    return out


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


def pictures_dir():
    """Where Martin saves the pictures he paints."""
    return os.path.join(winapi.known_folder("pictures") or os.path.expanduser("~"), "Martin Pictures")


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


@tool("read_file", "Read a file to summarise it or answer questions about it: Word (docx), Excel (xlsx), "
      "PowerPoint (pptx), PDF, txt, md, csv, json, code… Pictures are shown to you.",
      {"path": {"type": "string"}}, ["path"], changes=False)
def _read_file(ctx, path):
    full = resolve_path(path)
    if not os.path.isfile(full):
        return "error: %s isn't a file" % full
    if os.path.splitext(full)[1].lower() in IMAGE_EXT:
        return _view_image(ctx, full)
    return office.read(full).strip() or "(the file is empty)"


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


# ---- documents and pictures ------------------------------------------------------------------
DOC_TYPES = ["docx", "xlsx", "pptx", "pdf", "txt", "md", "csv", "html", "json"]
_TYPE_WORDS = {"word": "docx", "doc": "docx", "document": "docx", "excel": "xlsx", "xls": "xlsx",
               "spreadsheet": "xlsx", "powerpoint": "pptx", "ppt": "pptx", "presentation": "pptx",
               "slides": "pptx", "markdown": "md", "text": "txt", "htm": "html", "web page": "html"}
CONTENT_HELP = ("docx, pdf, md, html: Markdown (# Heading, ## Subheading, - bullet, 1. numbered, **bold**, "
                "| table | rows |). pptx: one block per slide, slides separated by a line with just ---; each slide "
                "starts with '# Slide title', then '- ' points (two spaces before '- ' for a sub-point) and an "
                "optional 'Notes: …' line for speaker notes. xlsx, csv: one row per line, cells separated by commas, "
                "the first row is the headers, =SUM(B2:B9) style cells are formulas, a line '## Sheet name' starts "
                "another sheet.")


def _as_text(content, kind):
    """The model sometimes sends rows or slides as JSON lists: turn them into the text format."""
    if isinstance(content, str):
        return content
    if kind == "json":
        return json.dumps(content, ensure_ascii=False, indent=2)
    if isinstance(content, dict):
        content = [content]
    if isinstance(content, list):
        if kind in ("xlsx", "csv"):
            def cell(c):
                c = "" if c is None else str(c)
                return '"%s"' % c.replace('"', '""') if ("," in c and not c.startswith("=")) else c
            return "\n".join(",".join(cell(c) for c in r) if isinstance(r, (list, tuple)) else
                             ",".join(cell(v) for v in r.values()) if isinstance(r, dict) else str(r)
                             for r in content)
        sep = "\n---\n" if kind == "pptx" else "\n"
        return sep.join(str(x) if not isinstance(x, dict) else "\n".join(str(v) for v in x.values())
                        for x in content)
    return str(content)


@tool("create_file", "Make a new file and open it for the user: a Word document (docx), Excel spreadsheet (xlsx), "
      "PowerPoint presentation (pptx), PDF, or a txt/md/csv/html/json file. It's saved in Documents\\Martin Files "
      "unless you give a folder. Write the complete, finished content (no placeholders). How to write content - "
      + CONTENT_HELP,
      {"file_type": {"type": "string", "enum": DOC_TYPES},
       "name": {"type": "string", "description": "File name without the extension, e.g. 'Shopping list'."},
       "content": {"type": "string", "description": "Everything that goes in the file, written as described above."},
       "folder": {"type": "string", "description": "Optional: desktop, documents, downloads, or a full folder path."},
       "open": {"type": "boolean", "description": "Open it when it's made (default true)."}},
      ["file_type", "name", "content"])
def _create_file(ctx, file_type, name, content, folder="", open=True):
    kind = str(file_type).lower().strip().lstrip(".")
    kind = _TYPE_WORDS.get(kind, kind)
    if kind not in DOC_TYPES:
        return "error: Martin can make %s files, not .%s" % (", ".join(DOC_TYPES), kind)
    base = resolve_path(folder) if folder else ctx.files_folder()
    os.makedirs(base, exist_ok=True)
    stem = office.safe_name(re.sub(r"\.(%s)$" % "|".join(DOC_TYPES), "", str(name).strip(), flags=re.I))
    path = office.unique_path(os.path.join(base, stem + "." + kind))
    what = office.create(path, kind, _as_text(content, kind), pdf_writer=ctx.make_pdf)
    ctx.file_made(path)
    opened = open not in (False, "false", "False", 0) and ctx.open_file(path)
    return "Made %s (%s)%s." % (path, what, " and opened it" if opened else "")


def _pairs(replace):
    """replace as [{"find", "replace"}], {"old": "new"} or [["old", "new"]] -> [{"find", "replace"}]"""
    if isinstance(replace, dict):
        replace = [replace] if "find" in replace else [{"find": k, "replace": v} for k, v in replace.items()]
    out = []
    for r in replace or []:
        if isinstance(r, dict) and r.get("find"):
            out.append({"find": str(r["find"]), "replace": str(r.get("replace", r.get("with", "")))})
        elif isinstance(r, (list, tuple)) and len(r) == 2 and r[0]:
            out.append({"find": str(r[0]), "replace": str(r[1])})
    return out


@tool("edit_file", "Change an existing Word (docx), Excel (xlsx), PowerPoint (pptx) or text file, for example one "
      "the user attached. Read it first. The changed file is saved as a copy named '<name> (edited)' and opened; "
      "the original stays as it was unless overwrite is true (only when the user asks to change the original - a "
      "backup is kept). Give one or more of: replace, append, delete, cells, new_content.",
      {"path": {"type": "string"},
       "replace": {"type": "array", "description": "Text to find and what to put there instead (keeps formatting).",
                   "items": {"type": "object", "properties": {"find": {"type": "string"},
                                                               "replace": {"type": "string"}},
                             "required": ["find", "replace"]}},
       "append": {"type": "string", "description": "Content to add at the end, written like create_file's "
                                                   "content: Markdown paragraphs, slides, or CSV rows."},
       "delete": {"type": "array", "items": {"type": "string"},
                  "description": "Remove the paragraphs, lines or spreadsheet rows containing this text, or the "
                                 "slides with this title or number."},
       "cells": {"type": "object", "description": "Excel only: cells to set, e.g. {\"B2\": \"42\", "
                                                  "\"Sheet2!C5\": \"=SUM(C2:C4)\"}."},
       "new_content": {"type": "string", "description": "Replace everything in the file with this (written like "
                                                        "create_file's content)."},
       "overwrite": {"type": "boolean"},
       "open": {"type": "boolean", "description": "Open it after the change (default true)."}},
      ["path"])
def _edit_file(ctx, path, replace=None, append="", delete=None, cells=None, new_content=None, overwrite=False,
               open=True):
    full = resolve_path(path)
    if not os.path.isfile(full):
        return "error: %s isn't a file" % full
    kind = office.ext_of(full)
    if kind == "pdf":
        return ("error: PDFs can't be changed directly. Read it, then make a new file with create_file "
                "(file_type pdf or docx) that has the changes.")
    if isinstance(delete, str):
        delete = [delete]
    if cells is not None and not isinstance(cells, dict):
        return "error: cells must be an object like {\"B2\": \"42\"}"
    changes = {"replace": _pairs(replace), "append": _as_text(append or "", kind),
               "delete": [str(d) for d in (delete or [])], "cells": cells or None,
               "new_content": _as_text(new_content, kind) if new_content not in (None, "") else None}
    if not any(changes.values()):
        return "error: say what to change (replace, append, delete, cells or new_content)"
    # Martin's own "(edited)" copy is simply changed again, not copied once more
    mine = re.search(r" \(edited\)( \(\d+\))?$", os.path.splitext(full)[0]) is not None
    out, done = office.edit(full, changes, overwrite=overwrite in (True, "true", 1) or mine,
                            backup_dir=None if mine else ctx.backups_folder())
    ctx.file_made(out)
    opened = open not in (False, "false", "False", 0) and ctx.open_file(out)
    return "Saved %s: %s%s." % (out, "; ".join(done), ". Opened it" if opened else "")


@tool("view_image", "Look at a picture file (photo, screenshot, scan): describe it, read the text in it, or solve "
      "the maths or questions in it.", {"path": {"type": "string"}}, ["path"], changes=False)
def _view_image(ctx, path):
    full = resolve_path(path)
    if not os.path.isfile(full):
        return "error: %s isn't a file" % full
    if os.path.splitext(full)[1].lower() not in IMAGE_EXT:
        return "error: that's not a picture - use read_file"
    return WithImages("Here is the picture %s." % os.path.basename(full), [full])


@tool("generate_image", "Draw a picture from a description, on this PC's graphics card. Use it when the user asks "
      "you to draw, paint, imagine, generate or make a picture, image, illustration, wallpaper or logo. ALWAYS "
      "write the prompt in English, even if the user wrote another language. Describe the whole picture in two to "
      "four plain sentences and keep EVERY detail asked for: how many of each thing, colours, where things are, "
      "and any words to show, in quotes exactly as given. Never drop or change what they asked for; add only "
      "style and light if none was given. E.g. 'A photo of a wooden table with exactly three red apples and a blue "
      "cup. A small chalkboard sign saying \"FRESH\" stands beside them. A gray cat sits on the left. Soft window "
      "light.' The picture appears in the chat.",
      {"prompt": {"type": "string", "description": "The full description, in English, with every detail given."},
       "shape": {"type": "string", "enum": ["square", "wide", "tall"],
                 "description": "square (default), wide (landscape) or tall (portrait)."}},
      ["prompt"])
def _generate_image(ctx, prompt, shape="square"):
    letters = [c for c in str(prompt) if c.isalpha()]
    if letters and sum(1 for c in letters if ord(c) < 128) < 0.75 * len(letters):
        # the small chat models often forget to translate: tell them, and they try again
        return ("error: the painter only understands English. Translate the description into English and call "
                "generate_image again.")
    path = ctx.draw(str(prompt), shape)
    return "Drew the picture and saved it as %s. It is shown in the chat." % path


@tool("look_at_screen", "Look at what's on the screen right now, to read it, describe it or help with it.",
      on_gui=True, changes=False)
def _look_at_screen(ctx):
    path = os.path.join(tempfile.gettempdir(), "martin-screen-%d.png" % (time.time() * 1000))
    if not ctx.screenshot(path):
        return "error: couldn't see the screen"
    return WithImages("Here is the screen right now.", [path])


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

