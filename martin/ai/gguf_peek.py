"""Reads the start of a GGUF model file (its metadata) without downloading the whole thing.

A GGUF file begins with a header of "key: value" facts about the model: its architecture, name, chat
template... The self-test fetches the first few megabytes of the Qwen4 file this way, to be sure the
file is the architecture llama.cpp expects and to see how its chat template switches "thinking" off.
"""

import re
import struct

PEEK_BYTES = 24 * 1024 * 1024        # the vocabulary comes before the chat template: it can be several MB

_FIXED = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
_SIZE = {t: struct.calcsize(f) for t, f in _FIXED.items()}
STRING, ARRAY = 8, 9
KEEP_BELOW = 2_000_000               # strings longer than this are skipped, not kept (none of ours are)


class Truncated(Exception):
    """The bytes we have end in the middle of an entry."""


class _Reader:
    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, n):
        if self.at + n > len(self.data):
            raise Truncated()
        chunk = self.data[self.at:self.at + n]
        self.at += n
        return chunk

    def skip(self, n):
        if self.at + n > len(self.data):
            raise Truncated()
        self.at += n

    def unpack(self, fmt):
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]

    def string(self, keep=True):
        n = self.unpack("<Q")
        if not keep or n > KEEP_BELOW:
            self.skip(n)
            return None
        return self.take(n).decode("utf-8", "replace")


def _value(r, kind, keep=True):
    if kind in _FIXED:
        return r.unpack(_FIXED[kind])
    if kind == STRING:
        return r.string(keep)
    if kind == ARRAY:
        inner, count = r.unpack("<I"), r.unpack("<Q")
        if inner in _SIZE:
            r.skip(_SIZE[inner] * count)
        else:
            for _ in range(count):
                _value(r, inner, keep=False)
        return None                      # arrays (the vocabulary...) are not kept: they are big
    raise ValueError("unknown GGUF value type %d" % kind)


def parse(data):
    """The metadata of a GGUF file from its first bytes: {"general.architecture": "qwen4exp", ...}.
    Stops quietly where the bytes run out (what was read so far is returned, `_complete` says if all was)."""
    r = _Reader(data)
    if r.take(4) != b"GGUF":
        raise ValueError("not a GGUF file")
    version = r.unpack("<I")
    if version < 2:
        raise ValueError("GGUF version %d is too old to read" % version)
    r.unpack("<Q")                       # number of tensors
    count = r.unpack("<Q")
    found = {"_version": version}
    try:
        for _ in range(count):
            key = r.string()
            found[key] = _value(r, r.unpack("<I"))
        found["_complete"] = True
    except Truncated:
        found["_complete"] = False
    return found


def peek(url, fetch_range, size=PEEK_BYTES):
    """Metadata of the GGUF file at `url`. fetch_range(url, first, last) returns those bytes."""
    return parse(fetch_range(url, 0, size - 1))


def thinking_switch(template):
    """How the chat template turns thinking off: the names of the switches it reads."""
    return [name for name in ("enable_thinking", "reasoning_effort", "thinking", "reasoning")
            if re.search(r"\b%s\b" % name, template or "")]
