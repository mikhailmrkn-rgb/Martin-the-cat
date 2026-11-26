"""One-time setup of the local AI: download the runtime and the model, then make
sure it actually starts on this PC (falling back to the plain CPU build if the
graphics-card build won't run). Used by the setup window and the self-test."""

import logging

from . import download, models
from .server import LocalServer, ServerError

log = logging.getLogger(__name__)


def install(model_key, use_gpu=True, progress=None, step=None, cancel=None, vision=True):
    """Returns the runtime variant that works ("vulkan" or "cpu"). With vision, the
    model's picture reader is downloaded too (so Martin can look at pictures)."""
    say = step or (lambda text: None)
    m = models.MODELS[model_key]
    variant = models.installed_variant()
    if variant is None:
        say("Downloading the AI engine (llama.cpp)…")
        download.install_runtime("vulkan", progress, cancel)
        variant = "vulkan"
    if not models.model_installed(model_key):
        say("Downloading %s (%.1f GB)…" % (m["label"].split(" - ")[0], m["size_gb"]))
        download.install_model(model_key, progress, cancel)
    if vision and not models.vision_installed(model_key):
        say("Downloading Martin's eyes, so he can see pictures (%.1f GB)…" % m["mmproj_gb"])
        try:
            download.install_mmproj(model_key, progress, cancel)
        except download.Cancelled:
            raise
        except Exception as e:      # pictures are a bonus: the rest still works without them
            log.warning("couldn't download the picture reader: %s", e)
            say("Couldn't download the picture part (%s) - carrying on without it." % e)
    say("Starting the AI for the first time…")
    for attempt in (variant, "cpu"):
        if attempt == "cpu" and not models.server_exe("cpu"):
            say("The graphics-card version didn't start. Downloading the CPU version…")
            download.install_runtime("cpu", progress, cancel)
        server = LocalServer(model_key, use_gpu, attempt)
        try:
            server.ensure_started()
            return server.variant or attempt
        except ServerError as e:
            log.warning("AI test start failed with %s: %s", attempt, e)
            if attempt == "cpu":
                raise
        finally:
            server.stop()
    raise ServerError("The AI couldn't start on this PC.")
