import struct

import pytest

from martin.ai import gguf_peek


def _s(text):
    raw = text.encode()
    return struct.pack("<Q", len(raw)) + raw


def _kv(key, kind, payload):
    return _s(key) + struct.pack("<I", kind) + payload


def make_gguf(template="{% if enable_thinking %}<think>{% endif %}"):
    entries = [
        _kv("general.architecture", 8, _s("qwen4exp")),
        _kv("general.name", 8, _s("Qwen4 35B A3B")),
        _kv("qwen4exp.block_count", 4, struct.pack("<I", 48)),
        _kv("qwen4exp.rope.freq_base", 6, struct.pack("<f", 1e6)),
        _kv("tokenizer.ggml.tokens", 9, struct.pack("<IQ", 8, 3) + _s("a") + _s("bb") + _s("ccc")),
        _kv("tokenizer.ggml.scores", 9, struct.pack("<IQ", 6, 3) + struct.pack("<3f", 0, 1, 2)),
        _kv("tokenizer.chat_template", 8, _s(template)),
        _kv("general.file_type", 4, struct.pack("<I", 15)),
    ]
    return b"GGUF" + struct.pack("<IQQ", 3, 0, len(entries)) + b"".join(entries)


def test_reads_the_architecture_and_chat_template():
    meta = gguf_peek.parse(make_gguf())
    assert meta["general.architecture"] == "qwen4exp" and meta["general.name"] == "Qwen4 35B A3B"
    assert meta["qwen4exp.block_count"] == 48 and meta["general.file_type"] == 15
    assert "tokenizer.ggml.tokens" in meta and meta["tokenizer.ggml.tokens"] is None    # big arrays are skipped
    assert meta["_complete"] and meta["_version"] == 3
    assert gguf_peek.thinking_switch(meta["tokenizer.chat_template"]) == ["enable_thinking"]
    assert gguf_peek.thinking_switch("no switch here") == [] and gguf_peek.thinking_switch(None) == []


def test_a_cut_off_header_still_gives_what_came_before():
    data = make_gguf()
    cut = data[:data.index(b"tokenizer.chat_template") + 10]
    meta = gguf_peek.parse(cut)
    assert meta["general.architecture"] == "qwen4exp" and meta["_complete"] is False
    assert "tokenizer.chat_template" not in meta


def test_not_a_model_is_refused():
    with pytest.raises(ValueError):
        gguf_peek.parse(b"<html>Not found</html>")
    with pytest.raises(ValueError):
        gguf_peek.parse(b"GGUF" + struct.pack("<I", 1) + b"\0" * 16)


def test_peek_asks_for_the_start_of_the_file():
    seen = []

    def fetch_range(url, first, last):
        seen.append((url, first, last))
        return make_gguf()
    assert gguf_peek.peek("http://x/model.gguf", fetch_range, size=1000)["general.architecture"] == "qwen4exp"
    assert seen == [("http://x/model.gguf", 0, 999)]
