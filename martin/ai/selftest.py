"""Tests the real local AI end to end:  python -m martin.ai.selftest [--model KEY] [--gpu]

Downloads llama.cpp and the model (once), starts it, and asks it a few things.
Tools run as a dry run (nothing on the PC changes; read-only ones such as
calculate or web_search really run). Writes ai-selftest-report.txt and exits
with 1 if a must-have check failed. GitHub runs this on Windows before every
release.
"""

import argparse
import json
import re
import sys
import threading
import time

from . import download, models, setup, tools
from .agent import Assistant


class RecordingContext(tools.ToolContext):
    dry_run = True

    def __init__(self):
        self.calls = []

    def confirm(self, question):
        return False

    def timer(self, action, minutes):
        return "Timer: %s %s min started." % (action, minutes)

    def reminder(self, minutes, message):
        return "Reminder set."

    def clipboard(self, action, text):
        return "hello from the clipboard"

    def distractions(self, action, keyword):
        return "ok"

    def cat(self, action):
        return "ok"


CASES = [  # (prompt, check(answer, calls) -> bool, required)
    ("Open notepad please", lambda a, c: any(n == "open_app" and "notepad" in str(x.get("name", "")).lower()
                                             for n, x in c), True),
    ("What is 23 times 47?", lambda a, c: "1081" in a.replace(",", "").replace(" ", ""), True),
    ("Start a 10 minute focus session", lambda a, c: any(n == "timer" and x.get("action") == "focus"
                                                         and str(x.get("minutes")) == "10" for n, x in c), False),
    ("Привет! Как тебя зовут?", lambda a, c: bool(re.search("[а-яё]", a, re.I)) and "martin" in a.lower()
     or "мартин" in a.lower(), False),
    ("What's on my clipboard?", lambda a, c: any(n == "clipboard" for n, x in c), False),
    ("What's the weather like in London today?", lambda a, c: any(n == "get_weather" for n, x in c), False),
]


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):   # Windows consoles default to cp1252: keep Cyrillic printable
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=models.DEFAULT_MODEL, choices=sorted(models.MODELS))
    ap.add_argument("--gpu", action="store_true")
    ap.add_argument("--check-models", action="store_true", help="only check that every model can be found")
    args = ap.parse_args(argv)
    lines, failed = [], []

    def check(name, ok, required=True, detail=""):
        lines.append("%-5s %s%s" % ("PASS" if ok else ("FAIL" if required else "WARN"), name,
                                     ("  [%s]" % detail) if detail else ""))
        print(lines[-1], flush=True)
        if required and not ok:
            failed.append(name)

    for key in sorted(models.MODELS):
        url = download.resolve_model_url(key)
        try:
            with download._open(url, {"Range": "bytes=0-3"}, timeout=30) as r:
                ok = r.read(4) == b"GGUF"
        except Exception as e:
            ok, url = False, "%s (%s)" % (url, e)
        check("model %s can be downloaded" % key, ok, key == models.DEFAULT_MODEL, url)
    if args.check_models:
        return finish(lines, failed)

    t0 = time.monotonic()
    last = [0.0]

    def progress(done, total):
        if time.monotonic() - last[0] > 10:
            last[0] = time.monotonic()
            print("  … %.0f MB%s" % (done / 1e6, (" of %.0f MB" % (total / 1e6)) if total else ""), flush=True)
    try:
        variant = setup.install(args.model, args.gpu, progress, step=lambda t: print(t, flush=True))
        check("AI installed and starts", True, detail="%s build, %.0fs" % (variant, time.monotonic() - t0))
    except Exception as e:
        check("AI installed and starts", False, detail=str(e))
        return finish(lines, failed)

    ctx = RecordingContext()

    def executor(name, a):
        ctx.calls.append((name, a))
        return tools.execute(name, a, ctx)
    done = threading.Event()
    result = {}

    def emit(kind, data):
        if kind in ("done", "error"):
            result["kind"], result["text"] = kind, data
            done.set()
    assistant = Assistant(executor, emit)
    settings = {"brain": "local", "model": args.model, "use_gpu": args.gpu, "variant": variant,
                "cat_name": "Martin", "status": "not running", "sampling": {"temperature": 0.0, "top_k": 1}}
    try:
        for prompt, ok_fn, required in CASES:
            assistant.reset()
            ctx.calls.clear()
            done.clear()
            t = time.monotonic()
            assistant.ask(prompt, settings)
            if not done.wait(600):
                check(prompt, False, required, "no answer in 10 minutes")
                continue
            answer = result.get("text", "")
            calls = list(ctx.calls)
            ok = result.get("kind") == "done" and bool(ok_fn(answer, calls))
            check(prompt, ok, required, "%.0fs; tools=%s; answer=%r" % (
                time.monotonic() - t, json.dumps(calls, ensure_ascii=False)[:200], answer[:160]))
    finally:
        assistant.shutdown()
    return finish(lines, failed)


def finish(lines, failed):
    lines += ["", "RESULT: %s" % ("FAILED: " + ", ".join(failed) if failed else "OK")]
    with open("ai-selftest-report.txt", "w", encoding="utf-8") as f:
        f.write("Martin AI self-test\n\n" + "\n".join(lines) + "\n")
    print(lines[-1], flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
