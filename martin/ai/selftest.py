"""Tests the real local AI end to end:  python -m martin.ai.selftest [--model KEY] [--gpu]

Downloads llama.cpp, the model and its picture reader (once), starts it, and asks
it a few things. Tools run as a dry run (nothing on the PC changes; read-only ones
such as calculate or web_search really run), except the file tools, which really
make and change files in ./ai-selftest-files. Writes ai-selftest-report.txt and
exits with 1 if a must-have check failed. GitHub runs this on Windows before every
release.
"""

import argparse
import base64
import glob
import io
import json
import os
import re
import shutil
import sys
import threading
import time

from . import download, gguf_peek, imagegen, models, office, setup, tools
from .agent import Assistant

FILES = os.path.abspath("ai-selftest-files")


class RecordingContext(tools.ToolContext):
    dry_run = True
    real_tools = ("create_file", "edit_file", "generate_image")

    def __init__(self):
        self.calls = []
        self.painter = imagegen.Painter()
        self.draw_settings = {}

    def draw(self, prompt, shape, steps=None, seed=None):
        path, pic = self.painter.draw(prompt, shape, self.draw_settings, FILES, steps, seed)
        self.calls.append(("drew", {"path": path}))
        return path

    def files_folder(self):
        return FILES

    def backups_folder(self):
        return os.path.join(FILES, "backups")

    def open_file(self, path):
        return False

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


def maths_picture():
    """A picture of two sums, like a photo of homework."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("arial.ttf", 52)
    except OSError:
        font = ImageFont.load_default(size=52)
    img = Image.new("RGB", (900, 320), "white")
    d = ImageDraw.Draw(img)
    d.text((40, 50), "1)  17 + 25 = ?", fill="black", font=font)
    d.text((40, 170), "2)  9 × 8 = ?", fill="black", font=font)
    path = os.path.join(FILES, "homework.png")
    img.save(path)
    return [path]


def price_list():
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in (["Item", "Price"], ["milk", 1.2], ["eggs", 3], ["cheese", 5]):
        ws.append(row)
    path = os.path.join(FILES, "Prices.xlsx")
    wb.save(path)
    return [path]


def new_files(ext):
    return [p for p in glob.glob(os.path.join(FILES, "*." + ext))]


def made_word_list(answer, calls):
    for path in new_files("docx"):
        text = office.read(path).lower()
        if all(w in text for w in ("milk", "eggs", "bread")):
            return True
    return False


def edited_prices(answer, calls):
    import openpyxl
    for path in new_files("xlsx"):
        if "(edited)" not in path:
            continue
        rows = {str(r[0]).strip().lower(): r[1] for r in openpyxl.load_workbook(path).active.iter_rows(values_only=True)
                if r and r[0] is not None}
        if str(rows.get("eggs")) in ("4", "4.0") and "bread" in rows:
            return True
    return False


def made_slides(answer, calls):
    from pptx import Presentation
    return any(len(Presentation(p).slides) >= 3 for p in new_files("pptx"))


def drew_picture(answer, calls):
    """The chat brain turned a Russian request into an English drawing prompt and the engine drew it."""
    asked = [a for n, a in calls if n == "generate_image"]
    prompt = str(asked[-1].get("prompt", "")) if asked else ""     # the last try: the tool sends Russian back
    return bool(asked) and any(n == "drew" for n, _ in calls) and bool(re.search("[a-z]{3}", prompt)) and \
        not re.search("[а-яё]", prompt, re.I)


def answered_both(answer, calls):
    a = answer.replace(" ", "")
    return "42" in a and "72" in a


CASES = [  # (prompt, attachments() -> paths or None, check(answer, calls) -> bool, required[, settings to change])
    ("Open notepad please", None, lambda a, c: any(n == "open_app" and "notepad" in str(x.get("name", "")).lower()
                                                   for n, x in c), True),
    ("What is 23 times 47?", None, lambda a, c: "1081" in a.replace(",", "").replace(" ", ""), True),
    ("Start a 10 minute focus session", None, lambda a, c: any(
        n == "timer" and x.get("action") == "focus" and str(x.get("minutes")) == "10" for n, x in c), False),
    ("Привет! Как тебя зовут?", None, lambda a, c: bool(re.search("[а-яё]", a, re.I)) and "martin" in a.lower()
     or "мартин" in a.lower(), False),
    ("What's on my clipboard?", None, lambda a, c: any(n == "clipboard" for n, x in c), False),
    ("What's the weather like in London today?", None, lambda a, c: any(n == "get_weather" for n, x in c), False),
    ("Answer the questions in this picture.", maths_picture, answered_both, True),
    ("Make a Word document called Shopping list with milk, eggs and bread.", None, made_word_list, True),
    ("In this spreadsheet, change the price of eggs to 4 and add bread for 2.5.", price_list, edited_prices, False),
    ("Make a PowerPoint presentation with 3 slides about why cats are great pets.", None, made_slides, False),
    ("Нарисуй мне картинку: рыжий кот в шляпе", None, drew_picture, False),
    # The thinking path with the real engine: Martin chooses to think hard about a counting question (and so
    # double-checks the answer). Only reported: on a processor with a small model it can take several minutes.
    ('How many times does the letter "s" appear in "mississippi assessments"?', None,
     lambda a, c: "9" in a or "nine" in a.lower(), False, {"thinking": "auto", "sampling": None}),
]


def check_drawing(check, args, ctx):
    """The real drawing engine: download, start, paint one picture, check it's a real picture."""
    t0 = time.monotonic()
    try:
        drawing = setup.install_images(models.DEFAULT_IMAGE_MODEL, args.gpu, step=lambda t: print(t, flush=True),
                                      progress=lambda d, t: None)
        check("drawing engine installed and starts", True,
              detail="%s build on the %s%s, %.0fs" % (drawing.variant, drawing.backend,
                                                      (" (%s)" % drawing.device) if drawing.device else "",
                                                      time.monotonic() - t0))
    except Exception as e:
        check("drawing engine installed and starts", False, detail=str(e))
        return None
    painter = ctx.painter
    settings = {"image_model": models.DEFAULT_IMAGE_MODEL, "draw_variant": drawing.variant, "use_gpu": args.gpu}
    marks = []
    try:
        t = time.monotonic()
        path, pic = painter.draw("a red apple on a wooden table, studio photo", "square", settings, FILES, steps=1,
                                 seed=7, progress=lambda f, label: marks.append((f, label)))
        first = time.monotonic() - t
    except Exception as e:
        check("draws a picture", False, detail=str(e))
        painter.shutdown()
        return drawing
    try:
        from PIL import Image, ImageStat
        with Image.open(path) as im:
            size, flat = im.size, max(ImageStat.Stat(im.convert("RGB")).stddev)
            thumb = im.convert("RGB").resize((256, 256))
        buf = io.BytesIO()
        thumb.save(buf, "JPEG", quality=55)
        print("SHOT drawing|%s" % base64.b64encode(buf.getvalue()).decode("ascii"), flush=True)
        ok = size == (512, 512) and flat > 12
        detail = "%.1fs on the %s, size %s, contrast %.0f" % (first, pic.backend, size, flat)
    except Exception as e:
        ok, detail = False, repr(e)
    check("draws a real 512x512 picture", ok, detail=detail)
    fractions = [f for f, _ in marks if f < 1.0]
    half = len(fractions) // 2
    steady = len(fractions) >= 5 and fractions == sorted(fractions) and 0 <= min(fractions) and \
        max(fractions) < 1.0 and fractions[-1] - fractions[half] > 0.05      # still moving in the second half
    # how the bar moved while it painted: every 10th update
    path_of_bar = ["%.2f" % f for f in fractions[::max(1, len(fractions) // 12)]]
    check("progress bar is steady", steady, required=False,
          detail="%d updates: %s; labels: %s" % (len(marks), " ".join(path_of_bar),
                                                 sorted({label.split(" · ")[0] for _, label in marks})))
    trace = painter.server.trace if painter.server is not None else []
    print("what the engine reported (seconds, stage, detail, done, total):", trace[:60], flush=True)
    check("the engine reports its stages", len(trace) >= 2, required=False,
          detail="%d changes; stages: %s" % (len(trace), sorted({str(t[1]) for t in trace})))
    try:   # the engine is warm now: the next picture of the same size shows how quick it is
        t = time.monotonic()
        marks2 = []
        painter.draw("a small blue boat on a calm sea", "square", settings, FILES, steps=1, seed=8,
                     progress=lambda f, label: marks2.append(f))
        second = time.monotonic() - t
        check("the next picture is quicker", second < first, required=False,
              detail="%.1fs (the first took %.1fs, with loading); the bar planned for %.0fs" % (
                  second, first, painter.server.history.get((512, 512, 1, painter.server.backend), 0)))
    except Exception as e:
        check("the next picture is quicker", False, required=False, detail=str(e))
    return drawing


def _range(url, first, last):
    with download._open(url, {"Range": "bytes=%d-%d" % (first, last)}, timeout=120) as r:
        return r.read()


def check_header(check, key, url, size_gb):
    """The model file is what llama.cpp expects (its architecture) and its chat template can switch thinking
    off. Reads only the first megabytes of the file."""
    want = models.spec(key, "arch")
    try:
        meta = gguf_peek.peek(url, _range)
    except Exception as e:
        check("%s: the model file's header can be read" % key, False, True, str(e))
        return
    arch = meta.get("general.architecture")
    check("%s: the model is a '%s' (what llama.cpp expects)" % (key, want), arch == want, True,
          "architecture=%r name=%r version=%s%s" % (arch, meta.get("general.name"), meta.get("_version"),
                                                    "" if meta.get("_complete") else " (header cut short)"))
    template = meta.get("tokenizer.chat_template") or ""
    print("  chat template of %s: %d characters; reads %s" % (key, len(template), gguf_peek.thinking_switch(template)))
    for line in template.splitlines():
        if any(w in line for w in ("enable_thinking", "reasoning_effort", "<think>", "</think>")):
            print("    | " + line.strip()[:200])
    check("%s: the chat template has a thinking switch" % key, bool(gguf_peek.thinking_switch(template)), False,
          "template switches: %s" % (gguf_peek.thinking_switch(template) or "none found"))
    expect = models.spec(key, "size_gb")
    if expect and size_gb:
        check("%s: the file size matches what the dialog says" % key, abs(size_gb - expect) <= 0.15 * expect, False,
              "%.1f GB real, %.1f GB in the list" % (size_gb, expect))


PAINT_PROMPT = ('A photo of a wooden table with exactly three red apples and one blue cup. Next to them is a small '
                'chalkboard sign that says "FRESH". A gray cat sits on the left side of the table.')


def check_paint(check, key, prompt, shape, steps):
    """Installs one drawing model and paints one real picture with it (on the processor: slow, but it shows
    whether the engine takes the model's files and what the picture is like)."""
    t0 = time.monotonic()
    shutil.rmtree(FILES, ignore_errors=True)
    os.makedirs(FILES)
    try:
        drawing = setup.install_images(key, False, step=lambda t: print(t, flush=True),
                                      progress=lambda d, t: None)
        check("%s: installed and starts" % key, True, detail="%s build on the %s, %.0fs" % (
            drawing.variant, drawing.backend, time.monotonic() - t0))
    except Exception as e:
        check("%s: installed and starts" % key, False, detail=str(e))
        return
    painter = imagegen.Painter()
    marks = []
    try:
        t = time.monotonic()
        path, pic = painter.draw(prompt, shape, {"image_model": key, "draw_variant": drawing.variant, "use_gpu": False},
                                 FILES, steps=steps, seed=3, progress=lambda f, label: marks.append((f, label)))
        took = time.monotonic() - t
    except Exception as e:
        check("%s: paints a picture" % key, False, detail=str(e))
        print("engine log:", painter.server._log_tail(12) if painter.server else "-", flush=True)
        painter.shutdown()
        return
    try:
        from PIL import Image, ImageStat
        with Image.open(path) as im:
            size, flat = im.size, max(ImageStat.Stat(im.convert("RGB")).stddev)
            thumb = im.convert("RGB")
        buf = io.BytesIO()
        thumb.save(buf, "JPEG", quality=80)
        print("SHOT paint-%s|%s" % (key, base64.b64encode(buf.getvalue()).decode("ascii")), flush=True)
        ok, detail = flat > 12, "%.0fs on the %s, size %s, contrast %.0f, bar updates %d" % (
            took, pic.backend, size, flat, len(marks))
    except Exception as e:
        ok, detail = False, repr(e)
    print("what the engine reported:", painter.server.trace[:40], flush=True)
    check("%s: paints a real picture" % key, ok, detail=detail)
    painter.shutdown()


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
    ap.add_argument("--paint", choices=sorted(models.IMAGE_MODELS), help="only paint one picture with this drawing model")
    ap.add_argument("--prompt", default=PAINT_PROMPT)
    ap.add_argument("--shape", default="512x512")
    ap.add_argument("--steps", type=int, default=0)
    ap.add_argument("--cases", type=int, default=0, help="run only the first N questions (0: all)")
    args = ap.parse_args(argv)
    lines, failed = [], []

    def check(name, ok, required=True, detail=""):
        lines.append("%-5s %s%s" % ("PASS" if ok else ("FAIL" if required else "WARN"), name,
                                     ("  [%s]" % detail) if detail else ""))
        print(lines[-1], flush=True)
        if required and not ok:
            failed.append(name)

    if args.paint:
        check_paint(check, args.paint, args.prompt, args.shape, args.steps or None)
        return finish(lines, failed)
    for key in sorted(models.MODELS):
        files = download.repo_files(models.MODELS[key]["repo"])
        if models.spec(key, "arch") and key == "qwen4-35b-a3b":       # the new, unproven model: show what the repo has
            print("  files of %s:" % models.MODELS[key]["repo"])
            for name, size in download.repo_tree(models.MODELS[key]["repo"]):
                if name.lower().endswith(".gguf") and "Q4_K_M" in name:
                    print("    %9.2f GB  %s" % (size / 1e9, name))
        for what, resolve in (("model", download.resolve_model_urls),
                              ("picture reader", lambda k, f: [download.resolve_mmproj_url(k, f)])):
            urls, total, ok = [], 0, True
            try:
                urls = resolve(key, files)
                for url in urls:                         # every part of a split model must be there
                    with download._open(url, {"Range": "bytes=0-3"}, timeout=30) as r:
                        ok = ok and r.read(4) == b"GGUF"
                        size = (r.headers.get("Content-Range") or "/0").rsplit("/", 1)[-1]
                    total += int(size) if size.isdigit() else 0
                detail = "%s%s (%.2f GB)" % (urls[0], " + %d more part(s)" % (len(urls) - 1) if len(urls) > 1 else "",
                                             total / 1e9)
            except Exception as e:
                ok, detail = False, "%s (%s) files in the repo: %s" % (urls[0] if urls else "?", e,
                                                                       [f for f in files if "Q4_K_M" in f][:8] or files[:8]
                                                                       or "the repo couldn't be listed")
            check("%s %s can be downloaded" % (what, key), ok,
                  key == models.DEFAULT_MODEL or bool(models.spec(key, "arch")), detail)
            if what == "model" and ok and models.spec(key, "arch"):
                check_header(check, key, urls[0], total / 1e9)
    for what, url in (("drawing engine", models.sd_url("vulkan")), ("drawing engine (processor)", models.sd_url("cpu"))):
        try:
            with download._open(url, {"Range": "bytes=0-3"}, timeout=30) as r:
                ok = r.read(4) == b"PK\x03\x04"
                size = (r.headers.get("Content-Range") or "/0").rsplit("/", 1)[-1]
            detail = "%s (%.2f GB)" % (url, int(size) / 1e9 if size.isdigit() else 0)
        except Exception as e:
            ok, detail = False, "%s (%s)" % (url, e)
        check("%s can be downloaded" % what, ok, True, detail)
    for key, spec in models.IMAGE_MODELS.items():       # every file of every drawing model
        files = download.repo_files(spec["repo"])
        try:
            urls = download.resolve_image_urls(key, files)
        except Exception as e:
            check("drawing model %s can be downloaded" % key, False, True, str(e))
            continue
        total, ok, notes = 0, True, []
        for (option, url), magic in zip(urls, [b"GGUF"] + [None] * (len(urls) - 1)):
            try:
                with download._open(url, {"Range": "bytes=0-3"}, timeout=30) as r:
                    ok = ok and (magic is None or r.read(4) == magic)
                    size = (r.headers.get("Content-Range") or "/0").rsplit("/", 1)[-1]
                total += int(size) if size.isdigit() else 0
                notes.append("%s %s" % (option, url.rsplit("/", 1)[-1]))
            except Exception as e:
                ok = False
                notes.append("%s %s (%s) files in the repo: %s" % (option, url, e, files[:10]))
        check("drawing model %s can be downloaded" % key, ok, True, "%s; %.2f GB in all (the list says %.1f)" % (
            ", ".join(notes), total / 1e9, spec["size_gb"]))
        check("drawing model %s: the size matches what the dialog says" % key,
              abs(total / 1e9 - spec["size_gb"]) <= 0.15 * spec["size_gb"], False, "%.2f GB real" % (total / 1e9))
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
    check("picture reader downloaded", models.vision_installed(args.model))
    shutil.rmtree(FILES, ignore_errors=True)
    os.makedirs(FILES)
    ctx = RecordingContext()
    drawing = None if args.cases else check_drawing(check, args, ctx)     # (a short run is only about the chat)
    if drawing is not None:
        ctx.draw_settings = {"image_model": models.DEFAULT_IMAGE_MODEL, "draw_variant": drawing.variant,
                             "use_gpu": args.gpu}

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
                "cat_name": "Martin", "status": "not running", "sampling": {"temperature": 0.0, "top_k": 1},
                # (thinking is off so these checks of the tools stay quick and exact; greedy decoding can make a
                # thinking model go round in circles. The last case turns it on.)
                "thinking": "off"}
    try:
        for prompt, attach, ok_fn, required, *extra in (CASES[:args.cases] if args.cases else CASES):
            assistant.reset()
            ctx.calls.clear()
            done.clear()
            t = time.monotonic()
            try:
                files = attach() if attach else []
            except Exception as e:
                check(prompt, False, required, "couldn't make the attachment: %s" % e)
                continue
            assistant.ask(prompt, dict(settings, **(extra[0] if extra else {})), files)
            if not done.wait(900):
                check(prompt, False, required, "no answer in 15 minutes")
                continue
            if assistant.server is not None and not assistant.server.vision and attach is maths_picture:
                check("the AI started with its picture reader", False, detail=assistant.server._log_tail(4))
            answer = result.get("text", "")
            calls = list(ctx.calls)
            try:
                ok = result.get("kind") == "done" and bool(ok_fn(answer, calls))
            except Exception as e:
                ok, answer = False, "%s [check failed: %s]" % (answer, e)
            check(prompt, ok, required, "%.0fs; tools=%s; answer=%r" % (
                time.monotonic() - t, json.dumps(calls, ensure_ascii=False)[:300], answer[:240]))
    finally:
        assistant.shutdown()
        ctx.painter.shutdown()
    return finish(lines, failed)


def finish(lines, failed):
    lines += ["", "RESULT: %s" % ("FAILED: " + ", ".join(failed) if failed else "OK")]
    with open("ai-selftest-report.txt", "w", encoding="utf-8") as f:
        f.write("Martin AI self-test\n\n" + "\n".join(lines) + "\n")
    print(lines[-1], flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
