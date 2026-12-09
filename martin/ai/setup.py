"""One-time setup of the local AI: download the runtime and the model, then make
sure it actually starts on this PC (falling back to the plain CPU build if the
graphics-card build won't run). Used by the setup window and the self-test."""

import logging

from collections import namedtuple

from . import download, models
from .imagegen import ImageError, ImageServer, is_gpu, needs_gpu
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


Drawing = namedtuple("Drawing", "variant backend device")


def install_images(model_key=models.DEFAULT_IMAGE_MODEL, use_gpu=True, progress=None, step=None, cancel=None):
    """One-time setup of drawing: downloads the drawing engine and its model, then makes sure the
    engine starts here. Needs nothing else (not the chat brain). Returns a Drawing: the engine build
    that works ("vulkan" or "cpu"), whether it runs on the "gpu" or the "cpu", and the card's name."""
    say = step or (lambda text: None)
    spec = models.IMAGE_MODELS[model_key]
    variant = models.installed_sd_variant()
    if variant is None:
        say("Downloading the drawing engine…")
        download.install_sd_runtime("vulkan", progress, cancel)
        variant = "vulkan"
    heavy = needs_gpu(spec)
    if heavy:       # find out before a big download: it would only be wasted without a card
        devices = ImageServer(model_key, variant, use_gpu).list_devices(variant)
        if not use_gpu or (devices is not None and not any(is_gpu(d[0]) for d in devices)):
            raise ImageError("%s needs a graphics card%s. The quick painter works without one." % (
                spec["label"].split(" - ")[0], "" if use_gpu else " ('Use my graphics card' is switched off)"),
                needs_gpu=True)
    if not models.image_model_installed(model_key):
        say("Downloading %s (%.1f GB)…" % (spec["label"].split(" - ")[0], spec["size_gb"]))
        download.install_image_model(model_key, progress, cancel)
    say("Starting the painter for the first time…")
    for attempt in ((variant,) if heavy else (variant, "cpu")):
        if attempt == "cpu" and not models.sd_server_exe("cpu"):
            say("The graphics-card version didn't start. Downloading the processor version…")
            download.install_sd_runtime("cpu", progress, cancel)
        server = ImageServer(model_key, attempt, use_gpu)
        try:
            server.ensure_started()
            return Drawing(server.variant or attempt, server.backend, server.device)
        except ImageError as e:
            log.warning("drawing test start failed with %s: %s", attempt, e)
            if attempt == "cpu" or heavy:
                raise
        finally:
            server.stop()
    raise ImageError("The painter couldn't start on this PC.")
