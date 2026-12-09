"""Downloads the AI runtime and model: resumable, with progress, cancellable."""

import json
import os
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from . import models

USER_AGENT = "MartinTheCat/1.0 (desktop assistant)"
CHUNK = 1 << 20


class Cancelled(Exception):
    pass


def _open(url, headers=None, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    return urllib.request.urlopen(req, timeout=timeout)


def fetch(url, dest, progress=None, cancel=None):
    """Downloads url to dest. A partial file (dest + '.part') is resumed.
    progress(done_bytes, total_bytes_or_0) is called as it goes."""
    part = dest + ".part"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    have = os.path.getsize(part) if os.path.exists(part) else 0
    headers = {"Range": "bytes=%d-" % have} if have else {}
    try:
        resp = _open(url, headers)
    except urllib.error.HTTPError as e:
        if e.code == 416 and have:        # the partial file is already complete
            os.replace(part, dest)
            return dest
        raise
    with resp:
        if have and resp.status != 206:    # server ignored the range: start over
            have = 0
        length = int(resp.headers.get("Content-Length") or 0)
        total = have + length if length else 0
        with open(part, "ab" if have else "wb") as f:
            done = have
            while True:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                block = resp.read(CHUNK)
                if not block:
                    break
                f.write(block)
                done += len(block)
                if progress:
                    progress(done, total)
    if total and os.path.getsize(part) < total:
        raise IOError("the download stopped early - try again")
    os.replace(part, dest)
    return dest


def repo_files(repo):
    """File names in a Hugging Face repo ([] if it can't be reached)."""
    try:
        with _open("https://huggingface.co/api/models/%s" % repo, timeout=15) as r:
            info = json.load(r)
        return [s["rfilename"] for s in info.get("siblings", [])]
    except Exception:
        return []


def repo_tree(repo):
    """[(file name, size in bytes)] of a Hugging Face repo, folders included ([] if it can't be reached)."""
    try:
        with _open("https://huggingface.co/api/models/%s/tree/main?recursive=true" % repo, timeout=30) as r:
            return [(e["path"], (e.get("lfs") or {}).get("size") or e.get("size") or 0)
                    for e in json.load(r) if e.get("type") == "file"]
    except Exception:
        return []


def _url(repo, name):
    return "https://huggingface.co/%s/resolve/main/%s" % (repo, urllib.parse.quote(name))


SPLIT = re.compile(r"-\d{5}-of-\d{5}\.gguf$", re.I)       # a model cut into parts: only one part would be fetched


def pick_model_file(files, key):
    """The model file to download: the expected name, else a whole (not split) GGUF of the model's quant.
    None if the repo only has split files."""
    m = models.MODELS[key]
    quant = models.quant_for(key).lower()
    top = [f for f in files if f.lower().endswith(".gguf") and "/" not in f and "mmproj" not in f.lower()
           and not SPLIT.search(f)]
    if m["file"] in top:
        return m["file"]
    found = sorted((f for f in top if quant in f.lower()), key=len)
    return found[0] if found else None


def resolve_model_url(key, files=None):
    """URL of the model file. Looks the exact file name up in the Hugging Face
    repo (so a renamed file still works); falls back to the expected name."""
    m = models.MODELS[key]
    files = repo_files(m["repo"]) if files is None else files
    name = pick_model_file(files, key)
    if name is None and any(SPLIT.search(f) for f in files):
        raise IOError("%s is split into parts in its repository, which Martin can't download yet" % m["label"])
    return _url(m["repo"], name or m["file"])


def pick_mmproj(files):
    """The picture reader to download: F16 if there is one, else BF16, F32, or any."""
    found = [f for f in files if "mmproj" in f.lower() and f.lower().endswith(".gguf") and "/" not in f]
    for want in ("f16", "bf16", "f32"):
        for f in sorted(found, key=len):
            if re.search(r"(^|[-_.])%s\.gguf$" % want, f.lower()):
                return f
    return sorted(found, key=len)[0] if found else None


def resolve_mmproj_url(key, files=None):
    m = models.MODELS[key]
    files = repo_files(m["repo"]) if files is None else files
    return _url(m["repo"], pick_mmproj(files) or models.MMPROJ_FILE)


def install_model(key, progress=None, cancel=None):
    dest = models.model_path(key)
    if models.model_installed(key):
        return dest
    fetch(resolve_model_url(key), dest, progress, cancel)
    with open(dest, "rb") as f:
        if f.read(4) != b"GGUF":
            os.remove(dest)
            raise IOError("the downloaded file isn't a model - try again")
    return dest


def install_mmproj(key, progress=None, cancel=None):
    dest = models.mmproj_path(key)
    if models.vision_installed(key):
        return dest
    fetch(resolve_mmproj_url(key), dest, progress, cancel)
    with open(dest, "rb") as f:
        if f.read(4) != b"GGUF":
            os.remove(dest)
            raise IOError("the downloaded file isn't a picture reader - try again")
    return dest


def _install_zip(url, target, progress, cancel):
    """Downloads a zip and unpacks it into `target` (replacing it), staying inside the folder."""
    zpath = os.path.join(models.ai_dir(), os.path.basename(urllib.parse.urlparse(url).path))
    fetch(url, zpath, progress, cancel)
    tmp = target + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(zpath) as z:
        for member in z.namelist():   # stay inside the folder
            if member.startswith(("/", "\\")) or ".." in re.split(r"[\\/]", member):
                raise IOError("unexpected file in the runtime download")
        z.extractall(tmp)
    shutil.rmtree(target, ignore_errors=True)
    os.replace(tmp, target)
    os.remove(zpath)


def install_runtime(variant, progress=None, cancel=None):
    if models.server_exe(variant):
        return models.server_exe(variant)
    _install_zip(models.LLAMA_URL.format(build=models.LLAMA_BUILD, variant=variant), models.runtime_dir(variant),
                 progress, cancel)
    exe = models.server_exe(variant)
    if not exe:
        raise IOError("llama-server wasn't in the runtime download")
    return exe


# ---- drawing ------------------------------------------------------------------------------------
def pick_image_file(files, spec):
    """The model file to download: the expected name, else a top-level q8_0 GGUF, else an f16 one."""
    top = [f for f in files if f.lower().endswith(".gguf") and "/" not in f]
    if spec["file"] in top:
        return spec["file"]
    for key in ("q8_0", "f16"):
        found = sorted((f for f in top if key in f.lower()), key=len)
        if found:
            return found[0]
    return spec["file"]


def resolve_image_url(key, files=None):
    spec = models.IMAGE_MODELS[key]
    files = repo_files(spec["repo"]) if files is None else files
    return _url(spec["repo"], pick_image_file(files, spec))


def install_image_model(key, progress=None, cancel=None):
    dest = models.image_model_path(key)
    if models.image_model_installed(key):
        return dest
    fetch(resolve_image_url(key), dest, progress, cancel)
    with open(dest, "rb") as f:
        if f.read(4) != b"GGUF":
            os.remove(dest)
            raise IOError("the downloaded file isn't a drawing model - try again")
    return dest


def install_sd_runtime(variant, progress=None, cancel=None):
    if models.sd_server_exe(variant):
        return models.sd_server_exe(variant)
    _install_zip(models.sd_url(variant), models.sd_runtime_dir(variant), progress, cancel)
    exe = models.sd_server_exe(variant)
    if not exe:
        raise IOError("sd-server wasn't in the drawing engine download")
    return exe
