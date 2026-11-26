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


def resolve_model_url(key):
    """URL of the model file. Looks the exact file name up in the Hugging Face
    repo (so a renamed file still works); falls back to the expected name."""
    m = models.MODELS[key]
    name = m["file"]
    try:
        with _open("https://huggingface.co/api/models/%s" % m["repo"], timeout=15) as r:
            info = json.load(r)
        files = [s["rfilename"] for s in info.get("siblings", [])]
        wanted = [f for f in files if f.endswith(".gguf") and models.QUANT.lower() in f.lower()
                  and "mmproj" not in f.lower() and "/" not in f]
        if name not in files and wanted:
            name = sorted(wanted, key=len)[0]
    except Exception:
        pass
    return "https://huggingface.co/%s/resolve/main/%s" % (m["repo"], urllib.parse.quote(name))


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


def install_runtime(variant, progress=None, cancel=None):
    if models.server_exe(variant):
        return models.server_exe(variant)
    url = models.LLAMA_URL.format(build=models.LLAMA_BUILD, variant=variant)
    zpath = os.path.join(models.ai_dir(), os.path.basename(urllib.parse.urlparse(url).path))
    fetch(url, zpath, progress, cancel)
    target = models.runtime_dir(variant)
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
    exe = models.server_exe(variant)
    if not exe:
        raise IOError("llama-server wasn't in the runtime download")
    return exe
