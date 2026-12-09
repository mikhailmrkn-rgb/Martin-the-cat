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


SPLIT = models.SPLIT


def pick_model_file(files, key):
    """The model file to download (for a split model, its first part): the expected name, else the whole
    (or first-part) GGUF of the model's quant. None if there is none that fits."""
    m = models.MODELS[key]
    if m["file"] in files:
        return m["file"]
    quant = models.quant_for(key).lower()
    want_split = bool(SPLIT.search(m["file"]))
    top = [f for f in files if f.lower().endswith(".gguf") and f.count("/") <= (1 if want_split else 0)
           and "mmproj" not in f.lower() and quant in f.lower()
           and (bool(re.search(r"-00001-of-\d{5}\.gguf$", f, re.I)) if want_split else not SPLIT.search(f))]
    return sorted(top, key=len)[0] if top else None


def resolve_model_urls(key, files=None):
    """URLs of the model's files, one per part, looked up in the Hugging Face repo (so a renamed file still
    works); falls back to the expected names when the repo can't be listed."""
    m = models.MODELS[key]
    files = repo_files(m["repo"]) if files is None else files
    name = pick_model_file(files, key)
    if name is None:
        if files and any(SPLIT.search(f) for f in files) and not SPLIT.search(m["file"]):
            raise IOError("%s is split into parts in its repository, which Martin can't download yet" % m["label"])
        if files:
            raise IOError("%s isn't in its repository (%s) any more" % (m["label"], m["file"]))
        name = m["file"]
    parts = models.part_names(name)
    missing = [p for p in parts if files and p not in files]
    if missing:
        raise IOError("part of %s is missing from its repository: %s" % (m["label"], missing[0]))
    return [_url(m["repo"], p) for p in parts]


def resolve_model_url(key, files=None):
    """URL of the model file (the first part, for a split model)."""
    return resolve_model_urls(key, files)[0]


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


def _fetch_all(items, grand, progress, cancel, what):
    """Downloads several files as one job with one steady progress bar. items: [(url, dest, min_bytes, magic)].
    A file that is already whole is skipped (so an interrupted download carries on where it stopped); a file
    only gets its real name when the download is complete."""
    done_before = 0
    for url, dest, least, magic in items:
        if os.path.isfile(dest) and os.path.getsize(dest) >= least:
            done_before += os.path.getsize(dest)
            continue

        def part_progress(done, total, base=done_before):
            if progress:
                progress(base + done, max(grand, base + total) if len(items) > 1 else total)
        fetch(url, dest, part_progress, cancel)
        if magic:
            with open(dest, "rb") as f:
                if f.read(len(magic)) != magic:
                    os.remove(dest)
                    raise IOError("the downloaded file isn't %s - try again" % what)
        done_before += os.path.getsize(dest)


def install_model(key, progress=None, cancel=None):
    """Downloads the model: one file, or every part of a split model. The files are saved under the names
    Martin looks for, whatever they are called in the repository."""
    if models.model_installed(key):
        return models.model_path(key)
    urls = resolve_model_urls(key)
    dests = models.part_paths(key)
    if len(urls) != len(dests):
        raise IOError("%s has %d file(s) in its repository, not the %d that Martin expects" % (
            models.MODELS[key]["label"], len(urls), len(dests)))
    _fetch_all([(u, d, 100_000_000, b"GGUF") for u, d in zip(urls, dests)],
               models.MODELS[key]["size_gb"] * 1e9, progress, cancel, "a model")
    return models.model_path(key)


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
    """The model file to download: the expected name, else a top-level GGUF of the model's quant (or q8_0, or f16)."""
    top = [f for f in files if f.lower().endswith(".gguf") and "/" not in f]
    if spec["file"] in top:
        return spec["file"]
    for key in ([spec["quant"].lower()] if spec.get("quant") else []) + ["q8_0", "f16"]:
        found = sorted((f for f in top if key in f.lower()), key=len)
        if found:
            return found[0]
    return spec["file"]


def resolve_image_url(key, files=None):
    spec = models.IMAGE_MODELS[key]
    files = repo_files(spec["repo"]) if files is None else files
    return _url(spec["repo"], pick_image_file(files, spec))


def resolve_image_urls(key, files=None):
    """[(engine option, url)] for every file of a drawing model."""
    spec = models.IMAGE_MODELS[key]
    urls = [(spec.get("option", "-m"), resolve_image_url(key, files))]
    return urls + [(option, _url(repo, name)) for option, repo, name, _ in spec.get("extras", [])]


def install_image_model(key, progress=None, cancel=None):
    dest = models.image_model_path(key)
    if models.image_model_installed(key):
        return dest
    spec = models.IMAGE_MODELS[key]
    urls = resolve_image_urls(key)
    items = [(urls[0][1], dest, 100_000_000, b"GGUF")]
    for (_, url), (_, _, name, gb) in zip(urls[1:], spec.get("extras", [])):
        items.append((url, models.image_extra_path(key, name), int(0.5 * gb * 1e9), None))
    _fetch_all(items, spec["size_gb"] * 1e9, progress, cancel, "a drawing model")
    return dest


def install_sd_runtime(variant, progress=None, cancel=None):
    if models.sd_server_exe(variant):
        return models.sd_server_exe(variant)
    _install_zip(models.sd_url(variant), models.sd_runtime_dir(variant), progress, cancel)
    exe = models.sd_server_exe(variant)
    if not exe:
        raise IOError("sd-server wasn't in the drawing engine download")
    return exe
