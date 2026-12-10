"""Which AI model Martin runs, and where its files live.

The model runs on the user's own PC with llama.cpp's `llama-server`
(OpenAI-compatible HTTP API with tool calling). Both the runtime and the model
are downloaded once, on first use - the .exe stays small.
"""

import os
import re
import sys

# llama.cpp build used to run the model (Windows x64 zips from its GitHub releases).
# The Vulkan build uses any recent NVIDIA/AMD/Intel graphics card and falls back to
# the CPU; the plain CPU build is the backup if Vulkan won't start at all.
LLAMA_BUILD = "b13111"    # (b12969 is the first with Qwen4; Windows zips: llama-<build>-bin-win-<variant>-x64.zip)
LLAMA_URL = "https://github.com/ggml-org/llama.cpp/releases/download/{build}/llama-{build}-bin-win-{variant}-x64.zip"
LLAMA_VARIANTS = ("vulkan", "cpu")

# Qwen's recommended settings for chatting without "thinking" (much faster on a PC).
SAMPLING = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0}
# ...and for thinking (Qwen's recipe: a lower temperature keeps long reasoning from wandering).
THINK_SAMPLING = {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "min_p": 0.0}
# Qwen4 ships its own: generation_config.json says temperature 1.0, top_k 20, top_p 0.95 (the GGUF's
# general.sampling.* say the same). llama-server's own defaults differ (0.8, 40, 0.95 and min_p 0.05), so the
# model's values are sent with every request instead of being left to it. Never greedy: it loops when thinking.
QWEN4_SAMPLING = {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0.0}
CONTEXT_TOKENS = 16384    # room for a picture or a document plus the conversation (the default; see context_for)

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
        "thinking": "switch",               # its template thinks when enable_thinking is true
    },
    "qwen3.5-2b": {
        "label": "Qwen3.5 2B - lighter",
        "repo": "unsloth/Qwen3.5-2B-GGUF",
        "file": "Qwen3.5-2B-Q4_K_M.gguf",
        "size_gb": 1.3,
        "ram_gb": 4,
        "about": "For older or low-memory PCs. Faster, but makes more mistakes.",
        "mmproj_gb": 0.7,
        "thinking": "switch",               # its template thinks when enable_thinking is true
    },
    # Qwen4 35B-A3B: a mixture of experts. 35 billion parameters is the name, but the whole thing is huge
    # (about 35 GB at 4 bits, in two files that llama.cpp reads as one) and only 3 billion work on each word,
    # so it is quick for its size, but the file has to fit in memory. llama.cpp fits it to the PC by itself
    # (what doesn't fit in the graphics card's memory stays in RAM), so no -ngl is given. The file names
    # were read from the repository itself (the CI lists them): each quality has its own folder.
    "qwen4-35b-a3b": {
        "label": "Qwen4 35B-A3B - the biggest brain",
        "repo": "unsloth/Qwen4-35B-A3B-GGUF",
        "file": "UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf",     # the first of its parts
        "quant": "UD-Q4_K_M",
        "arch": "qwen4exp",                 # what llama.cpp calls it: the file must say this to be loadable
        "size_gb": 35.2,
        "ram_gb": 40,
        "about": "Far smarter than the small ones, and only 3 billion of its parameters work at a time. An "
                 "enormous download, for a PC with 40 GB of memory or more.",
        "mmproj_gb": 0.9,
        "ngl": None,                        # no -ngl: llama.cpp fits the model to the memory it finds
        "args": ["--fit-target", "2048"],   # keep 2 GB of video memory. (No --reasoning flag: Martin chooses per question)
        "load_timeout": 1200,               # reading 35 GB from a hard disk takes minutes
        "thinking": "effort",               # its template takes reasoning_effort: xhigh, high, low or off
        "context": 32768,                   # thinking needs room (its memory per token is small)
        "sampling": QWEN4_SAMPLING,
    },
    "qwen4-35b-a3b-3bit": {
        "label": "Qwen4 35B-A3B - squeezed",
        "repo": "unsloth/Qwen4-35B-A3B-GGUF",
        "file": "UD-IQ3_XXS/Qwen4-35B-A3B-UD-IQ3_XXS-00001-of-00002.gguf",
        "quant": "UD-IQ3_XXS",
        "arch": "qwen4exp",
        "size_gb": 28.7,
        "ram_gb": 32,
        "about": "The same brain squeezed to 3 bits: a bit less exact, and a PC with 32 GB of memory is enough.",
        "mmproj_gb": 0.9,
        "ngl": None,
        "args": ["--fit-target", "2048"],
        "load_timeout": 1200,
        "thinking": "effort",
        "context": 32768,
        "sampling": QWEN4_SAMPLING,
    },
    "qwen3.5-9b": {
        "label": "Qwen3.5 9B - stronger",
        "repo": "unsloth/Qwen3.5-9B-GGUF",
        "file": "Qwen3.5-9B-Q4_K_M.gguf",
        "size_gb": 5.7,
        "ram_gb": 16,
        "about": "Best answers. Needs a gaming graphics card or a fast PC with 16 GB of memory.",
        "mmproj_gb": 0.9,
        "thinking": "switch",               # its template thinks when enable_thinking is true
    },
}
for _key in ("qwen4-35b-a3b-3bit", "qwen4-35b-a3b"):       # (listed last: they are the heaviest)
    MODELS[_key] = MODELS.pop(_key)
DEFAULT_MODEL = "qwen3.5-4b"
QUANT = "Q4_K_M"
# Qwen3.5 models can see pictures: that needs the model's "mmproj" file (its eyes), a
# separate download. F16 is the usual choice; the exact name is looked up in the repo.
MMPROJ_FILE = "mmproj-F16.gguf"



def spec(key, field, default=None):
    return MODELS[key].get(field, default)


def sampling_for(key, level="off"):
    """The sampling settings for a model. Thinking (any level but "off") has its own recipe."""
    return spec(key, "sampling") or (SAMPLING if level == "off" else THINK_SAMPLING)


def context_for(key):
    return spec(key, "context", CONTEXT_TOKENS)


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


SPLIT = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.I)      # a model cut into parts: ...-00001-of-00002.gguf


def part_names(key_or_file):
    """Names (in the repository) of every file of a model: one, or all the parts of a split model.
    llama.cpp opens the first part and finds the others beside it by their names."""
    name = MODELS[key_or_file]["file"] if key_or_file in MODELS else key_or_file
    m = SPLIT.search(name)
    if not m:
        return [name]
    n = int(m.group(2))
    return ["%s-%05d-of-%05d.gguf" % (name[:m.start()], i, n) for i in range(1, n + 1)]


def _local(name):
    return os.path.join(ai_dir(), "models", *name.split("/"))


def model_path(key):
    """The file to give llama-server: the model, or the first part of it."""
    return _local(MODELS[key]["file"])


def part_paths(key):
    return [_local(n) for n in part_names(key)]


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
    """Every part is here (a part only gets its name when it has been downloaded whole)."""
    for path in part_paths(key):
        if not os.path.isfile(path) or os.path.getsize(path) < 100_000_000:
            return False
        with open(path, "rb") as f:
            if f.read(4) != b"GGUF":
                return False
    return True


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
        "shapes": {"square": (512, 512), "wide": (768, 512), "tall": (512, 768)},   # multiples of 64
        "max_side": 768,
        "multiple": 64,
        "prompt_chars": 400,             # its text reader only takes about 77 words anyway
    },
    # Z-Image Turbo: a 6 billion parameter painter that reads long descriptions with a real language model
    # (Qwen3 4B), so it keeps to counts, colours, places and the words it is told to write. Nine steps. It is
    # three files: the painter itself, the language model that reads the description, and the colour decoder.
    "z-image-turbo": {
        "label": "Z-Image Turbo - sharp, detailed pictures",
        "repo": "leejet/Z-Image-Turbo-GGUF",
        "file": "z_image_turbo-Q4_K.gguf",
        "quant": "Q4_K",
        "option": "--diffusion-model",       # how the engine is told about the main file
        "extras": [                          # (engine option, repo, file in the repo, size in GB)
            ("--llm", "unsloth/Qwen3-4B-Instruct-2507-GGUF", "Qwen3-4B-Instruct-2507-Q4_K_M.gguf", 2.5),
            ("--vae", "Comfy-Org/z_image_turbo", "split_files/vae/ae.safetensors", 0.34),
        ],
        "size_gb": 6.7,
        "about": "Follows your description closely: how many things, their colours, where they stand, even words "
                 "on a sign. Paints 1024 px pictures. It needs a graphics card (how quick it is depends on the "
                 "card); without one it is far too slow.",
        "steps": 9,
        "max_steps": 16,
        "cfg": 1.0,
        "sampler": "euler",
        "scheduler": None,                   # the engine's own choice for this model
        "args": ["--offload-to-cpu"],        # keep the weights in RAM and move them over as needed: 6 GB cards work
        "vae_tiling": True,
        "shapes": {"square": (1024, 1024), "wide": (1280, 768), "tall": (768, 1280)},
        "max_side": 1536,
        "multiple": 16,
        "prompt_chars": 1500,
        "needs_gpu": True,                   # on a processor one picture takes a quarter of an hour
        "fallback": "sd-turbo",
        # seconds for one default-size picture, a guess the bar corrects after the first one: graphics card
        # (warm, first), processor (warm, first; measured: a 512 px picture took 8 minutes on a 4-core CI machine)
        "seconds": (25.0, 60.0, 1900.0, 2000.0),
    },
}
DEFAULT_IMAGE_MODEL = "sd-turbo"
SHAPES = IMAGE_MODELS[DEFAULT_IMAGE_MODEL]["shapes"]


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


def image_extra_path(key, repo_file):
    """Where a drawing model's other file (its text reader, its colour decoder) is kept."""
    return os.path.join(ai_dir(), "models", "%s-%s" % (key, repo_file.rsplit("/", 1)[-1]))


def image_components(key):
    """[(engine option, local path)] of every file the drawing engine is started with."""
    spec = IMAGE_MODELS[key]
    return [(spec.get("option", "-m"), image_model_path(key))] + \
           [(option, image_extra_path(key, name)) for option, _, name, _ in spec.get("extras", [])]


def image_model_installed(key):
    path = image_model_path(key)
    if not os.path.isfile(path) or os.path.getsize(path) < 100_000_000:
        return False
    with open(path, "rb") as f:
        if f.read(4) != b"GGUF":
            return False
    for _, repo, name, gb in IMAGE_MODELS[key].get("extras", []):     # (a file only gets its name when whole)
        extra = image_extra_path(key, name)
        if not os.path.isfile(extra) or os.path.getsize(extra) < 0.5 * gb * 1e9:
            return False
    return True


def installed_sd_variant(preferred=None):
    order = [preferred] if preferred in SD_VARIANTS else []
    order += [v for v in SD_VARIANTS if v not in order]
    for v in order:
        if sd_server_exe(v):
            return v
    return None


def image_ready(key=DEFAULT_IMAGE_MODEL, preferred_variant=None):
    return image_model_installed(key) and installed_sd_variant(preferred_variant) is not None
