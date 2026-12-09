"""Which AI model Martin runs, and where its files live.

The model runs on the user's own PC with llama.cpp's `llama-server`
(OpenAI-compatible HTTP API with tool calling). Both the runtime and the model
are downloaded once, on first use - the .exe stays small.
"""

import os
import sys

# llama.cpp build used to run the model (Windows x64 zips from its GitHub releases).
# The Vulkan build uses any recent NVIDIA/AMD/Intel graphics card and falls back to
# the CPU; the plain CPU build is the backup if Vulkan won't start at all.
LLAMA_BUILD = "b13111"    # (b12969 is the first with Qwen4; Windows zips: llama-<build>-bin-win-<variant>-x64.zip)
LLAMA_URL = "https://github.com/ggml-org/llama.cpp/releases/download/{build}/llama-{build}-bin-win-{variant}-x64.zip"
LLAMA_VARIANTS = ("vulkan", "cpu")

# Qwen3.5 small models: strong tool calling for their size, many languages, Apache-2.0.
# Files are Q4_K_M GGUF quantizations; `file` is the expected name, but the exact
# name is looked up in the repo first (repos sometimes rename files).
MODELS = {
    "qwen3.5-4b": {
        "label": "Qwen3.5 4B - recommended",
        "repo": "unsloth/Qwen3.5-4B-GGUF",
        "file": "Qwen3.5-4B-Q4_K_M.gguf",
        "size_gb": 2.7,
        "ram_gb": 8,
        "about": "Smart and quick on most PCs from the last ~6 years.",
        "mmproj_gb": 0.7,
    },
    "qwen3.5-2b": {
        "label": "Qwen3.5 2B - lighter",
        "repo": "unsloth/Qwen3.5-2B-GGUF",
        "file": "Qwen3.5-2B-Q4_K_M.gguf",
        "size_gb": 1.3,
        "ram_gb": 4,
        "about": "For older or low-memory PCs. Faster, but makes more mistakes.",
        "mmproj_gb": 0.7,
    },
    # Qwen4 35B-A3B: a mixture of experts. 35 billion parameters in all, but only 3 billion work on each
    # word, so it is quick for its size, yet the whole file has to fit in memory (about 21 GB at 4 bits).
    # llama.cpp fits it to the PC by itself (the layers that don't fit in the graphics card's memory
    # stay in RAM), so no -ngl is given. The repo and file names are looked up in the repository.
    "qwen4-35b-a3b": {
        "label": "Qwen4 35B-A3B - the biggest brain",
        "repo": "unsloth/Qwen4-35B-A3B-GGUF",
        "file": "Qwen4-35B-A3B-UD-Q4_K_M.gguf",
        "quant": "Q4_K_M",
        "arch": "qwen4exp",                 # what llama.cpp calls it: the file must say this to be loadable
        "size_gb": 21.5,
        "ram_gb": 24,
        "about": "Far smarter than the small ones, and only 3 billion of its 35 billion parameters work at a "
                 "time. A huge download for a PC with 24 GB of memory or more.",
        "mmproj_gb": 0.9,
        "ngl": None,                        # no -ngl: llama.cpp fits the model to the memory it finds
        "args": ["--reasoning", "off", "--fit-target", "2048"],   # no thinking (slow); keep 2 GB of video memory
        "load_timeout": 900,                # reading 21 GB from a hard disk takes minutes
    },
    "qwen3.5-9b": {
        "label": "Qwen3.5 9B - smartest",
        "repo": "unsloth/Qwen3.5-9B-GGUF",
        "file": "Qwen3.5-9B-Q4_K_M.gguf",
        "size_gb": 5.7,
        "ram_gb": 16,
        "about": "Best answers. Needs a gaming graphics card or a fast PC with 16 GB of memory.",
        "mmproj_gb": 0.9,
    },
}
MODELS["qwen4-35b-a3b"] = MODELS.pop("qwen4-35b-a3b")      # (listed last: it's the heaviest)
DEFAULT_MODEL = "qwen3.5-4b"
QUANT = "Q4_K_M"
# Qwen3.5 models can see pictures: that needs the model's "mmproj" file (its eyes), a
# separate download. F16 is the usual choice; the exact name is looked up in the repo.
MMPROJ_FILE = "mmproj-F16.gguf"

# Qwen's recommended settings for chatting without "thinking" (much faster on a PC).
SAMPLING = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0}
CONTEXT_TOKENS = 16384    # room for a picture or a document plus the conversation


def spec(key, field, default=None):
    return MODELS[key].get(field, default)


def sampling_for(key):
    return spec(key, "sampling") or SAMPLING


def quant_for(key):
    return spec(key, "quant", QUANT)


def ai_dir():
    """%LOCALAPPDATA%\\Martin the Cat\\ai (big files: not in the roaming profile)."""
    override = os.environ.get("MARTIN_AI_DIR")
    if override:
        path = override
    elif sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        path = os.path.join(base, "Martin the Cat", "ai")
    else:
        path = os.path.join(os.path.expanduser("~"), ".cache", "martin-the-cat", "ai")
    os.makedirs(path, exist_ok=True)
    return path


def model_path(key):
    return os.path.join(ai_dir(), "models", MODELS[key]["file"])


def mmproj_path(key):
    """The model's picture reader. Every repo calls it the same, so it's saved under the model's key."""
    return os.path.join(ai_dir(), "models", "%s-%s" % (key, MMPROJ_FILE))


def vision_installed(key):
    path = mmproj_path(key)
    if not os.path.isfile(path) or os.path.getsize(path) < 10_000_000:
        return False
    with open(path, "rb") as f:
        return f.read(4) == b"GGUF"


def runtime_dir(variant):
    return os.path.join(ai_dir(), "llama-%s-%s" % (LLAMA_BUILD, variant))


def server_exe(variant):
    """Path of llama-server(.exe) inside an unpacked runtime, or None."""
    root = runtime_dir(variant)
    if not os.path.isdir(root):
        return None
    for dirpath, _, files in os.walk(root):
        for name in files:
            if name.lower() in ("llama-server.exe", "llama-server"):
                return os.path.join(dirpath, name)
    return None


def model_installed(key):
    path = model_path(key)
    if not os.path.isfile(path) or os.path.getsize(path) < 100_000_000:
        return False
    with open(path, "rb") as f:
        return f.read(4) == b"GGUF"


def installed_variant(preferred=None):
    order = [preferred] if preferred in LLAMA_VARIANTS else []
    order += [v for v in LLAMA_VARIANTS if v not in order]
    for v in order:
        if server_exe(v):
            return v
    return None


def ready(key, preferred_variant=None):
    """The brain can be used: its model is here. If the engine (named after its build) is missing, for
    instance after an update moved to a newer build, it is downloaded when the brain wakes up."""
    return model_installed(key)


def old_runtimes():
    """Folders of engines from earlier builds (they are deleted once the current one works)."""
    root = ai_dir()
    current = {os.path.basename(runtime_dir(v)) for v in LLAMA_VARIANTS}
    try:
        return [os.path.join(root, d) for d in os.listdir(root)
                if d.startswith("llama-b") and d not in current and os.path.isdir(os.path.join(root, d))]
    except OSError:
        return []


# ---- drawing -------------------------------------------------------------------------------------
# Pictures are made on this PC too: stable-diffusion.cpp's `sd-server` (the same ggml engine as
# llama.cpp, so the same graphics-card support: Vulkan runs on NVIDIA, AMD and Intel cards) with
# SD-Turbo, a small model that paints a picture in one to four steps. The Windows zips are
# built with every CPU backend inside, so the Vulkan one also runs on the processor
# (`--backend cpu`).
SD_BUILD = "master-1213-4e1f8e1"          # release tag; the zips are named after its commit hash
SD_URL = ("https://github.com/leejet/stable-diffusion.cpp/releases/download/{build}/"
          "sd-master-{short}-bin-win-{variant}-x64.zip")
SD_VARIANTS = ("vulkan", "cpu")

IMAGE_MODELS = {
    "sd-turbo": {
        "label": "SD-Turbo - fast pictures",
        "repo": "Green-Sky/SD-Turbo-GGUF",
        "file": "sd_turbo-f16-q8_0.gguf",
        "size_gb": 2.0,
        "about": "Paints a 512 px picture in a second or two on a graphics card. English descriptions only.",
        "steps": 1,                      # SD-Turbo is made for 1 step; more adds time for little gain
        "max_steps": 4,
        "cfg": 1.0,                      # higher guidance burns its pictures
        "sampler": "euler",
        "scheduler": "discrete",
    },
}
DEFAULT_IMAGE_MODEL = "sd-turbo"
SHAPES = {"square": (512, 512), "wide": (768, 512), "tall": (512, 768)}   # multiples of 64, near 512 px


def sd_runtime_dir(variant):
    return os.path.join(ai_dir(), "sd-%s-%s" % (SD_BUILD, variant))


def sd_url(variant):
    return SD_URL.format(build=SD_BUILD, short=SD_BUILD.rsplit("-", 1)[-1], variant=variant)


def sd_server_exe(variant):
    """Path of sd-server(.exe) inside an unpacked drawing engine, or None."""
    root = sd_runtime_dir(variant)
    if not os.path.isdir(root):
        return None
    for dirpath, _, files in os.walk(root):
        for name in files:
            if name.lower() in ("sd-server.exe", "sd-server"):
                return os.path.join(dirpath, name)
    return None


def image_model_path(key):
    return os.path.join(ai_dir(), "models", IMAGE_MODELS[key]["file"])


def image_model_installed(key):
    path = image_model_path(key)
    if not os.path.isfile(path) or os.path.getsize(path) < 100_000_000:
        return False
    with open(path, "rb") as f:
        return f.read(4) == b"GGUF"


def installed_sd_variant(preferred=None):
    order = [preferred] if preferred in SD_VARIANTS else []
    order += [v for v in SD_VARIANTS if v not in order]
    for v in order:
        if sd_server_exe(v):
            return v
    return None


def image_ready(key=DEFAULT_IMAGE_MODEL, preferred_variant=None):
    return image_model_installed(key) and installed_sd_variant(preferred_variant) is not None
