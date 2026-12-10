"""Runs llama.cpp's llama-server in the background and talks to it.

The server is started on first use, bound to 127.0.0.1 on a free port, and
stopped again after a while without questions (so the model's memory is given
back). On Windows it is put in a job object, so it can never outlive the app.
"""

import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from . import download, models, thinking as thinking_mod

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"


class ServerError(Exception):
    pass


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _kill_with_us(proc):
    """Windows: the server dies with Martin, even if Martin crashes."""
    if not IS_WINDOWS:
        return None
    import ctypes
    import ctypes.wintypes as wt
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]

    class IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32.CreateJobObjectW.restype = wt.HANDLE
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = EXTENDED()
    info.Basic.LimitFlags = 0x2000   # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    k32.SetInformationJobObject(wt.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
    k32.AssignProcessToJobObject(wt.HANDLE(job), wt.HANDLE(int(proc._handle)))
    return job   # keep the handle: closing it (or exiting) kills the server


class LocalServer:
    def __init__(self, model_key, use_gpu=True, variant=None):
        self.model_key = model_key
        self.use_gpu = use_gpu
        self.variant = variant
        self.proc = None
        self.port = None
        self.job = None
        self.last_used = time.monotonic()
        self.lock = threading.RLock()
        self.log_path = os.path.join(models.ai_dir(), "server.log")
        self.vision = False           # True once it runs with the picture reader
        self.reasoning_chars = 0      # all the "thinking" text the model has streamed so far
        self.last_call = {}           # how the last chat() ended: {"level", "reasoning_chars", "finish"}
        self.had_eyes = False

    @property
    def url(self):
        return "http://127.0.0.1:%d" % self.port

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    # ---- start / stop -------------------------------------------------------------
    def ensure_started(self, status=None):
        """Starts the server if needed and waits until the model is loaded."""
        with self.lock:
            self.last_used = time.monotonic()
            if self.running():
                return
            if not models.model_installed(self.model_key):
                raise ServerError("The AI model isn't downloaded yet.")
            fetched = False
            if not self._variants():
                self._fetch_engine(status, self._old_variant())
                fetched = True
            tried, attempted = [], set()
            eyes = [True, False] if models.vision_installed(self.model_key) else [False]
            self.had_eyes = eyes[0]      # the picture reader was there when it started
            for round_ in (1, 2):
                for variant in self._variants():
                    for gpu in ([True, False] if self.use_gpu else [False]):
                        for vision in eyes:   # if it won't start with the picture reader, start without it
                            if (variant, gpu, vision) in attempted:
                                continue
                            attempted.add((variant, gpu, vision))
                            try:
                                if status:
                                    status("Waking up my brain…")
                                self._start(variant, gpu, vision)
                                self.variant, self.vision = variant, vision
                                self._remove_old_engines()
                                return
                            except ServerError as e:
                                tried.append("%s/%s%s: %s" % (variant, "gpu" if gpu else "cpu",
                                                              "+vision" if vision else "", e))
                                log.warning("llama-server failed to start (%s)", tried[-1])
                                self.stop()
                # the engine we just fetched is the graphics-card one and won't run here: try the plain one
                if round_ == 1 and fetched and not models.server_exe("cpu"):
                    self._fetch_engine(status, "cpu")
                else:
                    break
            raise ServerError("The AI couldn't start. " + (tried[-1] if tried else "Runtime missing."))

    @staticmethod
    def _old_variant():
        """The kind of engine an earlier build of Martin had here ("vulkan" or "cpu"), if any."""
        for d in models.old_runtimes():
            for v in models.LLAMA_VARIANTS:
                if os.path.basename(d).endswith("-" + v):
                    return v
        return None

    def _fetch_engine(self, status=None, variant=None):
        """The engine is named after its build, so an update that moves to a newer build finds the model
        but not the engine: fetch it now (about 40 MB), without asking the user to set anything up again."""
        variant = variant or (self.variant if self.variant in models.LLAMA_VARIANTS else "vulkan")
        if status:
            status("Updating my brain's engine…")
        log.info("fetching the %s engine (%s)", variant, models.LLAMA_BUILD)
        try:
            download.install_runtime(variant)
        except Exception as e:
            raise ServerError("I couldn't update my brain's engine (%s). Check the internet connection." % e)

    @staticmethod
    def _remove_old_engines():
        for d in models.old_runtimes():
            log.info("removing the old engine %s", d)
            shutil.rmtree(d, ignore_errors=True)

    def _variants(self):
        found = [v for v in models.LLAMA_VARIANTS if models.server_exe(v)]
        if self.variant in found:
            found.remove(self.variant)
            found.insert(0, self.variant)
        return found

    def _start(self, variant, gpu, vision=False):
        exe = models.server_exe(variant)
        self.port = _free_port()
        cmd = [exe, "-m", models.model_path(self.model_key), "--jinja",
               "-c", str(models.context_for(self.model_key)), "--host", "127.0.0.1", "--port", str(self.port)]
        layers = models.spec(self.model_key, "ngl", 99)     # None: let llama.cpp fit the model to the memory
        if not gpu:
            cmd += ["-ngl", "0"]
        elif layers is not None:
            cmd += ["-ngl", str(layers)]
        cmd += list(models.spec(self.model_key, "args", []))
        if vision:
            cmd += ["--mmproj", models.mmproj_path(self.model_key)]
            if not gpu:
                cmd.append("--no-mmproj-offload")
        logf = open(self.log_path, "w", encoding="utf-8", errors="replace")
        flags = 0x08000000 if IS_WINDOWS else 0    # CREATE_NO_WINDOW
        self.proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     cwd=os.path.dirname(exe), creationflags=flags)
        logf.close()
        self.job = _kill_with_us(self.proc)
        deadline = time.monotonic() + models.spec(self.model_key, "load_timeout", 240)
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise ServerError("it stopped (%s)" % self._log_tail())
            try:
                with urllib.request.urlopen(self.url + "/health", timeout=2) as r:
                    if r.status == 200:
                        log.info("llama-server ready on port %d (%s, %s)", self.port, variant,
                                 "gpu" if gpu else "cpu")
                        return
            except (urllib.error.URLError, OSError, ValueError):
                pass
            time.sleep(0.5)
        raise ServerError("it took too long to load (%s)" % self._log_tail())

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

    def stop_if_idle(self, idle_seconds):
        if self.running() and time.monotonic() - self.last_used > idle_seconds:
            log.info("unloading the model after %.0f idle minutes", idle_seconds / 60)
            self.stop()

    # ---- chatting ------------------------------------------------------------------
    def chat(self, messages, tools, on_text=None, sampling=None, max_tokens=None, cancel=None, on_call=None,
             thinking="off", on_think=None):
        """One streamed chat completion. Returns (text, tool_calls) where tool_calls
        is a list of {"id", "name", "arguments"(str)}. on_call(name) is told as soon as
        the model starts writing a tool call (writing a whole document takes a while).
        `thinking` is how hard the model thinks first (see thinking.py); on_think() is told when it starts.
        How the call ended is left in self.last_call: finish == "length" means the reply hit max_tokens."""
        self.last_used = time.monotonic()
        level = thinking_mod.effective(self.model_key, thinking)
        if max_tokens is None:
            max_tokens = thinking_mod.reply_tokens(level, models.context_for(self.model_key))
        body = {"messages": messages, "stream": True, "max_tokens": max_tokens,
                "chat_template_kwargs": thinking_mod.template_kwargs(self.model_key, level)}
        body.update(sampling or models.sampling_for(self.model_key, level))
        finish, thought_here = None, 0
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        req = urllib.request.Request(self.url + "/v1/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        text, calls = "", {}
        try:
            resp = urllib.request.urlopen(req, timeout=300)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise ServerError("the AI refused the request (%s): %s" % (e.code, detail))
        with resp:
            for raw in resp:
                if cancel is not None and cancel.is_set():
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                if "error" in chunk:
                    raise ServerError(str(chunk["error"])[:300])
                for choice in chunk.get("choices", []):
                    delta = choice.get("delta") or {}
                    thought = delta.get("reasoning_content")
                    if thought:
                        if not thought_here and on_think:
                            on_think()
                        thought_here += len(thought)
                        self.reasoning_chars += len(thought)
                    finish = choice.get("finish_reason") or finish
                    piece = delta.get("content")
                    if piece:
                        text += piece
                        if on_text:
                            on_text(text)
                    for tc in delta.get("tool_calls") or []:
                        slot = calls.setdefault(tc.get("index", len(calls)), {"id": "", "name": "", "arguments": ""})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += fn["name"]
                            if on_call:
                                on_call(slot["name"])
                        if fn.get("arguments"):
                            slot["arguments"] += fn["arguments"]
        self.last_used = time.monotonic()
        self.last_call = {"level": level, "reasoning_chars": thought_here, "finish": finish}
        out = []
        for i, c in sorted(calls.items()):
            out.append({"id": c["id"] or "call_%d_%d" % (int(time.time() * 1000), i),
                        "name": c["name"].strip(), "arguments": c["arguments"] or "{}"})
        return text, out
