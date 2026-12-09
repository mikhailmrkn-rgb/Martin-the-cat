"""Drawing pictures on this PC.

Runs stable-diffusion.cpp's `sd-server` in the background (the same ggml engine as
llama.cpp, so the graphics card is used the same way: Vulkan works on NVIDIA, AMD and
Intel cards; the processor is the backup) and talks to its job API. Nothing leaves
the PC. The engine is started on the first picture, kept running between pictures so
the next ones are quick, and stopped after a few quiet minutes to give the graphics
memory back. On Windows it is put in a job object, so it can never outlive the app.
"""

import base64
import datetime as _dt
import json
import logging
import math
import os
import random
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import namedtuple

from . import models
from .server import IS_WINDOWS, _free_port, _kill_with_us

log = logging.getLogger(__name__)
PNG = b"\x89PNG\r\n\x1a\n"
START_TIMEOUT = 120
JOB_TIMEOUT = float(os.environ.get("MARTIN_JOB_TIMEOUT") or 900)   # (a first picture includes loading the model)
POLL = 0.15

Picture = namedtuple("Picture", "png seed seconds backend device")


def needs_gpu(spec):
    """The painter is too heavy for a processor. (MARTIN_PAINT_ON_CPU lets the tests paint with it anyway.)"""
    return bool(spec.get("needs_gpu")) and not os.environ.get("MARTIN_PAINT_ON_CPU")


class ImageError(Exception):
    def __init__(self, message, cancelled=False, needs_gpu=False):
        super().__init__(message)
        self.cancelled = cancelled
        self.needs_gpu = needs_gpu      # the painter wanted is too heavy for the processor and no card could be used


# ---- the progress bar ------------------------------------------------------------------------------
# The server reports stages (loading the model, preparing, sampling, decoding, encoding), but not
# all of them show up every time and with one step "sampling" jumps from 0 to 100% at once. So the
# bar runs on time (how long the last picture of this size took, which it learns) and the server's
# stage reports act as a floor and a ceiling for it: it never claims more than the server says,
# and snaps forward when the server is further along. Stages it doesn't know don't limit it.
# stage: (floor, ceiling) of the bar while that stage is the current one
SPANS = {
    # seen from the real engine: waiting, loading (in parts, each counted) and preparing
    "queued": (0.00, 0.04), "waiting": (0.00, 0.04),
    "preparing": (0.02, 0.36), "loading": (0.02, 0.18),          # (loading comes in several parts, each counted)
    # described in its docs but not seen in my measurement: modest floors, so a surprise can't make the bar jump
    "conditioning": (0.05, 0.50), "executing": (0.00, 0.97), "sampling": (0.20, 0.90),
    "tiling": (0.85, 0.97), "vae_encode": (0.85, 0.93), "vae_decode": (0.85, 0.97), "upscaling": (0.85, 0.97),
    "encoding": (0.97, 0.995),
}
LABELS = {
    "queued": "Waiting for my turn…", "waiting": "Waiting for my turn…",
    "preparing": "Waking up the painter…", "loading": "Waking up the painter…",
    "conditioning": "Reading your description…", "executing": "Painting…", "sampling": "Painting…",
    "tiling": "Adding the colours…", "vae_encode": "Adding the colours…", "vae_decode": "Adding the colours…",
    "upscaling": "Making it sharper…", "encoding": "Finishing the picture…",
}


class Progress:
    """Turns the server's job progress into one steady number between 0 and 1 and a short label.
    `expected` is how many seconds the picture should take. The value only moves forward.

    What the real server does (measured on a Windows build machine): "waiting", then "loading" for
    each model part counted in tensors, then "preparing", and after that it says nothing until the
    picture is done, although most of the time is spent painting. So a stage report is trusted as
    a ceiling only while that stage is still counting; once it goes quiet the bar just keeps running
    on time, and the label says "Painting…"."""

    QUIET = 2.5          # seconds without a new report before the last stage no longer describes the work

    def __init__(self, expected=10.0):
        self.expected = max(1.0, float(expected))
        self.value = 0.0
        self._t0 = None
        self._mark = None
        self._changed = 0.0

    def timed(self, t):
        """Where the bar would be after t seconds: steady until the expected time, then slowly creeping."""
        if t <= self.expected:
            return 0.92 * t / self.expected
        return 0.92 + 0.07 * (1 - math.exp(-(t - self.expected) / (0.5 * self.expected)))

    def update(self, p, now):
        if self._t0 is None:
            self._t0 = now
        stage = p.get("stage") or "queued"
        completed, total = p.get("completed"), p.get("total")
        mark = (stage, p.get("detail"), p.get("pass"), completed, total)
        if mark != self._mark:
            self._mark, self._changed = mark, now
        quiet = now - self._changed > self.QUIET
        label = LABELS.get(stage) or stage.replace("_", " ").capitalize() + "…"
        v = self.timed(now - self._t0)
        span = SPANS.get(stage)
        if span is not None:
            lo, hi = span
            floor, counting = lo, stage in ("queued", "waiting")       # (nothing runs while it waits)
            if total:
                done = max(0, min(int(completed or 0), int(total)))
                floor, counting = lo + (hi - lo) * done / total, done < total
                if stage == "sampling":
                    label = "Painting… step %d of %d" % (min(done + 1, int(total)), int(total))
                elif stage in ("loading", "preparing"):
                    label = "Waking up the painter… %d%%" % round(100.0 * done / total)
            if quiet and stage in ("loading", "preparing", "conditioning", "executing"):
                label = "Painting…"          # the server has gone quiet: it's busy with the real work
            v = max(floor, min(v, hi)) if counting and not quiet else max(floor, v)
        self.value = max(self.value, min(v, 0.995))
        return self.value, label


def short_device(desc):
    """'NVIDIA GeForce RTX 3060 Laptop GPU' -> 'GeForce RTX 3060 Laptop GPU' (short enough for a label)."""
    d = re.sub(r"\((?:R|TM|tm)\)", "", desc or "")
    d = re.sub(r"^(NVIDIA|AMD|Intel)\s+", "", d.strip())
    d = re.sub(r"\s+", " ", d).strip()
    return d if len(d) <= 30 else d[:29].rstrip() + "…"


def parse_devices(text):
    """`sd-server --list-devices` prints one 'name<TAB>description' per line."""
    out = []
    for line in str(text).replace("\r", "").split("\n"):
        if "\t" in line:
            name, _, desc = line.partition("\t")
            if name.strip():
                out.append((name.strip(), desc.strip()))
    return out


def is_gpu(name):
    return not name.lower().startswith(("cpu", "rpc"))


# ---- the engine ----------------------------------------------------------------------------------------
class ImageServer:
    def __init__(self, model_key=models.DEFAULT_IMAGE_MODEL, variant=None, use_gpu=True):
        self.model_key = model_key
        self.variant = variant
        self.use_gpu = use_gpu
        self.proc = None
        self.port = None
        self.job = None
        self.backend = ""          # "gpu" or "cpu": what it runs on now
        self.device = ""           # the graphics card in use ("" on the processor)
        self.devices = None        # [(name, description)] found by the engine
        self._devices = {}         # variant -> the list found (asking the engine takes a second or two)
        self.history = {}          # (width, height, steps, backend) -> seconds the last warm picture took
        self.trace = []            # the last job's progress reports: (seconds, stage, detail, completed, total)
        self.pictures = 0          # pictures this engine process has painted (the first one loads the model)
        self.last_used = time.monotonic()
        self.lock = threading.RLock()
        self.log_path = os.path.join(models.ai_dir(), "image-server.log")

    @property
    def url(self):
        return "http://127.0.0.1:%d" % self.port

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    # ---- start / stop ------------------------------------------------------------------------------
    def list_devices(self, variant):
        if variant not in self._devices:
            self._devices[variant] = self._ask_devices(variant)
        return self._devices[variant]

    def _ask_devices(self, variant):
        exe = models.sd_server_exe(variant)
        try:
            r = subprocess.run([exe, "--list-devices"], capture_output=True, timeout=45, cwd=os.path.dirname(exe),
                               creationflags=0x08000000 if IS_WINDOWS else 0)
            found = parse_devices((r.stdout or b"").decode("utf-8", "replace") + "\n" +
                                  (r.stderr or b"").decode("utf-8", "replace"))
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("couldn't list the drawing devices: %s", e)
            return None
        log.info("drawing devices: %s", found)
        return found

    def _variants(self):
        found = [v for v in models.SD_VARIANTS if models.sd_server_exe(v)]
        if self.variant in found:
            found.remove(self.variant)
            found.insert(0, self.variant)
        return found

    def ensure_started(self, status=None, force_cpu=False):
        """Starts the engine if needed (on the graphics card when there is one, else the processor)."""
        with self.lock:
            self.last_used = time.monotonic()
            if self.running() and not (force_cpu and self.backend != "cpu"):
                return
            self.stop()
            if not models.image_model_installed(self.model_key):
                raise ImageError("The drawing model isn't downloaded yet.")
            variants = self._variants()
            if not variants:
                raise ImageError("The drawing engine isn't downloaded yet.")
            tried = []
            heavy = needs_gpu(models.IMAGE_MODELS[self.model_key])
            for variant in variants:
                devices = self.list_devices(variant)
                gpus = [d for d in (devices or []) if is_gpu(d[0])]
                cpu_only = force_cpu or not self.use_gpu or (devices is not None and not gpus)
                if heavy and cpu_only:       # (too slow on a processor: a quarter of an hour a picture)
                    tried.append("%s: no graphics card to use" % variant)
                    continue
                modes = [True] if cpu_only else ([False] if heavy else [False, True])
                for cpu in modes:
                    try:
                        if status:
                            status("Waking up the painter…")
                        self._start(variant, cpu)
                        self.variant, self.devices = variant, devices
                        self.backend = "cpu" if cpu else "gpu"
                        self.device = short_device(gpus[0][1] or gpus[0][0]) if (gpus and not cpu) else ""
                        log.info("drawing engine ready (%s, %s)", variant, self.device or "processor")
                        return
                    except ImageError as e:
                        tried.append("%s/%s: %s" % (variant, "cpu" if cpu else "gpu", e))
                        log.warning("sd-server failed to start (%s)", tried[-1])
                        self.stop()
            if heavy:
                raise ImageError("This painter needs a graphics card, and I couldn't use one here (%s)." %
                                 (tried[-1] if tried else "none found"), needs_gpu=True)
            raise ImageError("The drawing engine couldn't start. " + (tried[-1] if tried else ""))

    def _start(self, variant, cpu):
        exe = models.sd_server_exe(variant)
        self.port = _free_port()
        cmd = [exe]
        for option, path in models.image_components(self.model_key):      # the painter, and its other files
            cmd += [option, path]
        cmd += ["--model-dir", os.path.join(models.ai_dir(), "models"),
                "--listen-ip", "127.0.0.1", "--listen-port", str(self.port)]
        cmd += list(models.IMAGE_MODELS[self.model_key].get("args", []))
        if cpu:
            cmd += ["--backend", "cpu"]
        logf = open(self.log_path, "w", encoding="utf-8", errors="replace")
        flags = 0x08000000 if IS_WINDOWS else 0    # CREATE_NO_WINDOW
        self.proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     cwd=os.path.dirname(exe), creationflags=flags)
        logf.close()
        self.job = _kill_with_us(self.proc)
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise ImageError("it stopped (%s)" % self._log_tail())
            try:
                with urllib.request.urlopen(self.url + "/sdcpp/v1/capabilities", timeout=2) as r:
                    if r.status == 200:
                        return
            except (urllib.error.URLError, OSError, ValueError):
                pass
            time.sleep(0.4)
        raise ImageError("it took too long to start (%s)" % self._log_tail())

    def _log_tail(self, n=3):
        try:
            with open(self.log_path, encoding="utf-8", errors="replace") as f:
                lines = [ln.strip() for ln in f if ln.strip()]
            return " | ".join(lines[-n:])[-400:]
        except OSError:
            return "no log"

    def stop(self):
        with self.lock:
            if self.proc is not None:
                try:
                    self.proc.terminate()
                    self.proc.wait(5)
                except Exception:
                    try:
                        self.proc.kill()
                    except Exception:
                        pass
            self.proc = None
            if self.job and IS_WINDOWS:
                import ctypes
                ctypes.windll.kernel32.CloseHandle(self.job)
            self.job = None
            self.backend = self.device = ""
            self.pictures = 0

    def stop_if_idle(self, idle_seconds):
        if self.running() and time.monotonic() - self.last_used > idle_seconds:
            log.info("unloading the drawing engine after %.0f idle minutes", idle_seconds / 60)
            self.stop()

    # ---- drawing ------------------------------------------------------------------------------------
    def generate(self, prompt, width, height, steps=None, seed=None, progress=None, cancel=None, status=None):
        """Paints one picture. progress(fraction, label) is called as it goes. Returns a Picture.
        If the graphics card can't do it, it's tried again on the processor."""
        spec = models.IMAGE_MODELS[self.model_key]
        steps = max(1, min(int(steps or spec["steps"]), spec["max_steps"]))
        seed = random.randrange(2 ** 31) if seed in (None, -1) else int(seed)
        t0 = time.monotonic()
        self.ensure_started(status)
        try:
            png = self._generate(prompt, width, height, steps, seed, progress, cancel)
        except ImageError as e:
            if e.cancelled or self.backend != "gpu" or (cancel is not None and cancel.is_set()):
                raise
            log.warning("drawing on the graphics card failed (%s): trying the processor", e)
            if status:
                status("The graphics card couldn't do it - trying the processor…")
            self.ensure_started(status, force_cpu=True)
            png = self._generate(prompt, width, height, steps, seed, progress, cancel)
        self.last_used = time.monotonic()
        if progress:
            progress(1.0, "Done!")
        return Picture(png, seed, time.monotonic() - t0, self.backend, self.device)

    def _request(self, method, path, body=None, timeout=30):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise ImageError("the drawing engine refused the request (%s): %s" % (e.code, detail))
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise ImageError("the drawing engine stopped answering (%s)" % (self._log_tail() or e))

    def expected_seconds(self, width, height, steps):
        """How long the bar should plan for: what the last picture of this size took on this engine, else a
        guess (graphics card or processor, the first picture also loads the model)."""
        known = self.history.get((width, height, steps, self.backend))
        if known:
            return known
        spec = models.IMAGE_MODELS[self.model_key]
        if spec.get("seconds"):             # measured for this model's own default picture
            gpu_warm, gpu_cold, cpu_warm, cpu_cold = spec["seconds"]
            warm, cold = (gpu_warm, gpu_cold) if self.backend == "gpu" else (cpu_warm, cpu_cold)
            ref_w, ref_h = spec["shapes"]["square"]
            return (warm if self.pictures else cold) * (width * height / float(ref_w * ref_h)) * (steps / float(spec["steps"]))
        warm, cold = (2.5, 7.0) if self.backend == "gpu" else (25.0, 40.0)
        return (warm if self.pictures else cold) * (width * height / 262144.0) * (0.6 + 0.4 * steps)

    def _generate(self, prompt, width, height, steps, seed, progress, cancel):
        spec = models.IMAGE_MODELS[self.model_key]
        # Every model needs its own settings in every request (SD-Turbo: one step and no guidance): the server's
        # defaults are for ordinary models and would be slow and burn the picture.
        params = {"sample_method": spec["sampler"], "sample_steps": steps, "guidance": {"txt_cfg": spec["cfg"]}}
        if spec.get("scheduler"):
            params["scheduler"] = spec["scheduler"]
        body = {"prompt": prompt, "width": int(width), "height": int(height), "seed": seed, "batch_count": 1,
                "sample_params": params, "output_format": "png"}
        if spec.get("vae_tiling"):          # decoding a big picture in tiles needs far less video memory
            body["vae_tiling_params"] = {"enabled": True}
        job = self._request("POST", "/sdcpp/v1/img_gen", body)
        jid = job.get("id")
        if not jid:
            raise ImageError("the drawing engine didn't accept the job")
        bar = Progress(self.expected_seconds(width, height, steps))
        t0 = time.monotonic()
        suffix = (" · " + self.device) if self.device else ""
        self.trace = []                      # what the server reported, for finding out how it behaves
        while True:
            if cancel is not None and cancel.is_set():
                self._try_cancel(jid)
                raise ImageError("cancelled", cancelled=True)
            info = self._request("GET", "/sdcpp/v1/jobs/%s" % jid)
            state = info.get("status")
            if state == "completed":
                images = (info.get("result") or {}).get("images") or []
                png = base64.b64decode(images[0]["b64_json"]) if images else b""
                if not png.startswith(PNG):
                    raise ImageError("the drawing engine returned no picture")
                if self.pictures:            # (the first picture also loaded the model: not typical)
                    self.history[(width, height, steps, self.backend)] = time.monotonic() - t0
                self.pictures += 1
                return png
            if state == "failed":
                raise ImageError((info.get("error") or {}).get("message") or "the drawing failed")
            if state == "cancelled":
                raise ImageError("cancelled", cancelled=True)
            reported = info.get("progress") or {}
            mark = (reported.get("stage"), reported.get("detail"), reported.get("completed"), reported.get("total"))
            if not self.trace or self.trace[-1][1:] != mark:
                self.trace.append((round(time.monotonic() - t0, 1),) + mark)
            frac, label = bar.update(reported, time.monotonic())
            if progress:
                progress(frac, label + suffix)
            if time.monotonic() - t0 > JOB_TIMEOUT:
                self._try_cancel(jid)
                raise ImageError("the picture took too long")
            time.sleep(POLL)

    def _try_cancel(self, jid):
        try:
            self._request("POST", "/sdcpp/v1/jobs/%s/cancel" % jid, {}, timeout=5)
        except ImageError:
            pass


# ---- what the app uses ---------------------------------------------------------------------------------
def clean_prompt(text, limit=400):
    text = re.sub(r"\s+", " ", str(text or "")).strip().strip("\"'`“”«»")
    return text[:limit]


def picture_name(prompt, now=None):
    slug = re.sub(r"[^A-Za-z0-9]+", " ", prompt).strip()[:40].strip() or "picture"
    return "Martin %s - %s.png" % ((now or _dt.datetime.now()).strftime("%Y-%m-%d %H%M%S"), slug)


def size_for(shape, key=models.DEFAULT_IMAGE_MODEL):
    """'square' / 'wide' / 'tall' (or '768x512') -> (width, height), in steps the model likes and not too big."""
    spec = models.IMAGE_MODELS[key]
    shapes, side, step = spec["shapes"], spec["max_side"], spec["multiple"]
    shape = str(shape or "square").strip().lower()
    if shape in shapes:
        return shapes[shape]
    m = re.fullmatch(r"(\d{3,4})\s*[x×]\s*(\d{3,4})", shape)
    if m:
        w, h = (max(256, min(side, int(round(int(v) / float(step))) * step)) for v in m.groups())
        return w, h
    return shapes["wide" if shape in ("landscape", "horizontal") else "tall"
                  if shape in ("portrait", "vertical") else "square"]


class Painter:
    """Keeps the drawing engine alive between pictures and saves what it paints."""

    def __init__(self):
        self.server = None
        self.busy = False
        self.cancel = threading.Event()
        self._lock = threading.Lock()

    @staticmethod
    def ready(settings):
        return models.image_ready(settings.get("image_model", models.DEFAULT_IMAGE_MODEL), settings.get("draw_variant"))

    def server_for(self, settings):
        key = settings.get("image_model") or models.DEFAULT_IMAGE_MODEL
        gpu = settings.get("use_gpu", True)
        with self._lock:
            s = self.server
            if s is None or s.model_key != key or s.use_gpu != gpu:
                if s is not None:
                    s.stop()
                self.server = s = ImageServer(key, settings.get("draw_variant"), gpu)
            return s

    def draw(self, prompt, shape, settings, folder, steps=None, seed=None, progress=None, status=None):
        """Paints and saves a picture. Returns (path, Picture). Raises ImageError. A painter that needs a graphics
        card hands over to the quick one when there is none (or the card can't do it)."""
        key = settings.get("image_model") or models.DEFAULT_IMAGE_MODEL
        prompt = clean_prompt(prompt, models.IMAGE_MODELS[key].get("prompt_chars", 400))
        if not prompt:
            raise ImageError("say what to draw")
        if self.busy:
            raise ImageError("I'm already painting another picture")
        self.busy = True
        self.cancel.clear()
        try:
            try:
                pic = self._paint(key, prompt, shape, settings, steps, seed, progress, status)
            except ImageError as e:
                fallback = models.IMAGE_MODELS[key].get("fallback")
                if not e.needs_gpu or self.cancel.is_set():
                    raise
                if not (fallback and models.image_model_installed(fallback)):
                    raise ImageError("%s Choose the quick painter in Settings > Drawing." % e, needs_gpu=True)
                log.warning("%s: using %s instead", e, fallback)
                if status:
                    status("My better painter needs a graphics card - using the quick one…")
                prompt = clean_prompt(prompt, models.IMAGE_MODELS[fallback].get("prompt_chars", 400))
                pic = self._paint(fallback, prompt, shape, settings, None, seed, progress, status)
        finally:
            self.busy = False
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, picture_name(prompt))
        with open(path, "wb") as f:
            f.write(pic.png)
        return path, pic

    def _paint(self, key, prompt, shape, settings, steps, seed, progress, status):
        width, height = size_for(shape, key)
        server = self.server_for(dict(settings, image_model=key))
        return server.generate(prompt, width, height, steps, seed, progress, self.cancel, status)

    def stop_drawing(self):
        self.cancel.set()

    def tick(self, idle_unload_minutes=5):
        if self.server is not None and not self.busy:
            self.server.stop_if_idle(idle_unload_minutes * 60)

    def shutdown(self):
        if self.server is not None:
            self.server.stop()
