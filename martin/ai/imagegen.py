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
JOB_TIMEOUT = 900            # a first picture on a slow processor includes loading the model
POLL = 0.15

Picture = namedtuple("Picture", "png seed seconds backend device")


class ImageError(Exception):
    def __init__(self, message, cancelled=False):
        super().__init__(message)
        self.cancelled = cancelled


# ---- the progress bar ------------------------------------------------------------------------------
# A picture goes through stages. Each gets a fixed share of the bar (start, end, how long it
# roughly takes in seconds, for easing). With one step, "sampling" jumps from 0 to 100% at once, and
# most of the time goes into loading the model (the first picture), reading the prompt and
# decoding, so counting steps alone would leave the bar stuck, then jump.
SPANS = {
    "queued": (0.00, 0.02, 2.0), "waiting": (0.00, 0.02, 2.0),
    "preparing": (0.02, 0.30, 8.0),
    "conditioning": (0.30, 0.40, 2.0),
    "sampling": (0.40, 0.88, 3.0),
    "vae_encode": (0.88, 0.91, 1.5), "upscaling": (0.88, 0.95, 3.0),
    "vae_decode": (0.91, 0.97, 2.0),
    "adetailer": (0.88, 0.96, 3.0),
    "encoding": (0.97, 0.995, 1.0),
}
LABELS = {
    "queued": "Waiting for my turn…", "waiting": "Waiting for my turn…",
    "preparing": "Waking up the painter…",
    "conditioning": "Reading your description…",
    "sampling": "Painting…",
    "vae_encode": "Adding the colours…", "vae_decode": "Adding the colours…",
    "upscaling": "Making it sharper…",
    "encoding": "Finishing the picture…",
}


class Progress:
    """Turns the server's job progress into one steady number between 0 and 1 and a short label.
    It only ever moves forward (stages can repeat), and shows unknown stages by their name."""

    def __init__(self):
        self.value = 0.0
        self._key = None
        self._since = 0.0
        self._count = None

    def update(self, p, now):
        stage = p.get("stage") or "queued"
        completed, total = p.get("completed"), p.get("total")
        key = (stage, p.get("detail"), p.get("pass"))
        if key != self._key:
            self._key, self._since, self._count = key, now, completed
        elif completed != self._count:            # a step finished: the clock for the next one restarts
            self._count, self._since = completed, now
        label = LABELS.get(stage) or stage.replace("_", " ").capitalize() + "…"
        span = SPANS.get(stage)
        if span is None:
            return self.value, label
        lo, hi, tau = span
        ease = 0.9 * (1 - math.exp(-max(0.0, now - self._since) / tau))    # moves, but never reaches the end
        if total:
            done = max(0, min(int(completed or 0), int(total)))
            f = min(0.99, (done + ease) / total)
            if stage == "sampling":
                label = "Painting… step %d of %d" % (min(done + 1, int(total)), int(total))
        else:
            f = ease
        self.value = max(self.value, lo + (hi - lo) * f)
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
            for variant in variants:
                devices = self.list_devices(variant)
                gpus = [d for d in (devices or []) if is_gpu(d[0])]
                modes = [True] if (force_cpu or not self.use_gpu or (devices is not None and not gpus)) \
                    else [False, True]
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
            raise ImageError("The drawing engine couldn't start. " + (tried[-1] if tried else ""))

    def _start(self, variant, cpu):
        exe = models.sd_server_exe(variant)
        self.port = _free_port()
        cmd = [exe, "-m", models.image_model_path(self.model_key), "--model-dir", os.path.join(models.ai_dir(), "models"),
               "--listen-ip", "127.0.0.1", "--listen-port", str(self.port)]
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

    def _generate(self, prompt, width, height, steps, seed, progress, cancel):
        spec = models.IMAGE_MODELS[self.model_key]
        # SD-Turbo needs its own settings in every request (one step, no guidance): the server's
        # defaults are for ordinary models and would be slow and burn the picture.
        body = {"prompt": prompt, "width": int(width), "height": int(height), "seed": seed, "batch_count": 1,
                "sample_params": {"scheduler": spec["scheduler"], "sample_method": spec["sampler"],
                                  "sample_steps": steps, "guidance": {"txt_cfg": spec["cfg"]}},
                "output_format": "png"}
        job = self._request("POST", "/sdcpp/v1/img_gen", body)
        jid = job.get("id")
        if not jid:
            raise ImageError("the drawing engine didn't accept the job")
        bar = Progress()
        t0 = time.monotonic()
        suffix = (" · " + self.device) if self.device else ""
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
                return png
            if state == "failed":
                raise ImageError((info.get("error") or {}).get("message") or "the drawing failed")
            if state == "cancelled":
                raise ImageError("cancelled", cancelled=True)
            frac, label = bar.update(info.get("progress") or {}, time.monotonic())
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
def clean_prompt(text):
    text = re.sub(r"\s+", " ", str(text or "")).strip().strip("\"'`“”«»")
    return text[:400]


def picture_name(prompt, now=None):
    slug = re.sub(r"[^A-Za-z0-9]+", " ", prompt).strip()[:40].strip() or "picture"
    return "Martin %s - %s.png" % ((now or _dt.datetime.now()).strftime("%Y-%m-%d %H%M%S"), slug)


def size_for(shape):
    """'square' / 'wide' / 'tall' (or '768x512') -> (width, height), multiples of 64 and not too big."""
    shape = str(shape or "square").strip().lower()
    if shape in models.SHAPES:
        return models.SHAPES[shape]
    m = re.fullmatch(r"(\d{3,4})\s*[x×]\s*(\d{3,4})", shape)
    if m:
        w, h = (max(256, min(768, int(round(int(v) / 64.0)) * 64)) for v in m.groups())
        return w, h
    return models.SHAPES["wide" if shape in ("landscape", "horizontal") else "tall"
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
        """Paints and saves a picture. Returns (path, Picture). Raises ImageError."""
        prompt = clean_prompt(prompt)
        if not prompt:
            raise ImageError("say what to draw")
        if self.busy:
            raise ImageError("I'm already painting another picture")
        width, height = size_for(shape)
        self.busy = True
        self.cancel.clear()
        try:
            pic = self.server_for(settings).generate(prompt, width, height, steps, seed, progress, self.cancel, status)
        finally:
            self.busy = False
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, picture_name(prompt))
        with open(path, "wb") as f:
            f.write(pic.png)
        return path, pic

    def stop_drawing(self):
        self.cancel.set()

    def tick(self, idle_unload_minutes=5):
        if self.server is not None and not self.busy:
            self.server.stop_if_idle(idle_unload_minutes * 60)

    def shutdown(self):
        if self.server is not None:
            self.server.stop()
