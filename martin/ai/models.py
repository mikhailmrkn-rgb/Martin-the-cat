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
LLAMA_BUILD = "b12776"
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
DEFAULT_MODEL = "qwen3.5-4b"
QUANT = "Q4_K_M"
# Qwen3.5 models can see pictures: that needs the model's "mmproj" file (its eyes), a
# separate download. F16 is the usual choice; the exact name is looked up in the repo.
MMPROJ_FILE = "mmproj-F16.gguf"

# Qwen's recommended settings for chatting without "thinking" (much faster on a PC).
SAMPLING = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0}
CONTEXT_TOKENS = 16384    # room for a picture or a document plus the conversation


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
    return model_installed(key) and installed_variant(preferred_variant) is not None
