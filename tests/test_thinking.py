"""How hard Martin lets the local model think, and what he sends so that it really does."""


import pytest

from martin.ai import agent, models, thinking
from martin.ai import server as server_mod
from tests.fake_llama import FakeLlama

QWEN4 = "qwen4-35b-a3b"


def valid_for_qwen4_template(kw):
    """The conflict checks of Qwen4's own chat template (read from the model file by the probe workflow)."""
    thinking_on, effort = kw.get("enable_thinking"), kw.get("reasoning_effort")
    if effort is not None and effort not in ("xhigh", "high", "low", "off"):
        return False
    if thinking_on is True and effort == "off":
        return False
    if thinking_on is False and effort not in (None, "off"):
        return False
    return True


@pytest.mark.parametrize("level", ["off", "low", "high", "xhigh"])
def test_qwen4_gets_a_consistent_pair(level):
    kw = thinking.template_kwargs(QWEN4, level)
    assert valid_for_qwen4_template(kw)
    if level == "off":
        assert kw == {"enable_thinking": False}
    else:
        assert kw == {"enable_thinking": True, "reasoning_effort": level}


def test_qwen35_has_a_switch_only():
    assert thinking.template_kwargs("qwen3.5-4b", "high") == {"enable_thinking": True}
    assert thinking.template_kwargs("qwen3.5-4b", "off") == {"enable_thinking": False}
    assert thinking.effective("qwen3.5-4b", "low") == "high" and thinking.effective("qwen3.5-4b", "off") == "off"
    assert thinking.effective(QWEN4, "low") == "low" and thinking.effective(QWEN4, "nonsense") == "off"


def test_a_model_without_thinking_never_thinks(monkeypatch):
    monkeypatch.setitem(models.MODELS, "plain", {"label": "x", "file": "x.gguf"})
    assert thinking.effective("plain", "high") == "off"
    assert thinking.template_kwargs("plain", "high") == {"enable_thinking": False}


def test_a_reply_can_use_up_to_half_the_models_memory():
    assert thinking.reply_tokens("off", 16384) == 4096
    assert thinking.reply_tokens("high", 16384) == 8192            # small models: half of 16k
    assert thinking.reply_tokens("high", 32768) == 16384           # Qwen4
    assert models.context_for(QWEN4) >= 32768


def test_qwen4_sampling_is_what_its_generation_config_says():
    # generation_config.json: temperature 1.0, top_k 20, top_p 0.95 - and never greedy
    s = models.sampling_for(QWEN4, "high")
    assert (s["temperature"], s["top_k"], s["top_p"]) == (1.0, 20, 0.95)
    assert models.sampling_for(QWEN4, "off") == s
    assert models.sampling_for("qwen3.5-4b", "off") == models.SAMPLING
    assert models.sampling_for("qwen3.5-4b", "high") == models.THINK_SAMPLING
    for key in models.MODELS:
        for lvl in thinking.LEVELS:
            assert models.sampling_for(key, lvl)["temperature"] > 0


def reply(text="", reasoning="", finish="stop"):
    out = []
    if reasoning:
        out.append({"reasoning_content": reasoning})
    if text:
        out.append({"content": text})
    return out + [{"_finish": finish}]


def make(fake, key="qwen3.5-4b"):
    s = server_mod.LocalServer(key, use_gpu=False)
    s.port = fake.port
    s.running = lambda: True
    s.ensure_started = lambda status=None: None
    return s


def test_the_request_carries_the_level_the_room_and_the_sampling():
    fake = FakeLlama([reply("ok", reasoning="hmm"), reply("ok")])
    try:
        s = make(fake, QWEN4)
        told = []
        s.chat([{"role": "user", "content": "hi"}], [], thinking="high", on_think=lambda: told.append(1))
        body = fake.requests[0]
        assert body["chat_template_kwargs"] == {"enable_thinking": True, "reasoning_effort": "high"}
        assert body["max_tokens"] == 16384 and body["temperature"] == 1.0 and body["top_k"] == 20
        assert told == [1] and s.reasoning_chars == 3 and s.last_call["finish"] == "stop"
        s.chat([{"role": "user", "content": "hi"}], [])                 # the default is no thinking
        body = fake.requests[1]
        assert body["chat_template_kwargs"] == {"enable_thinking": False} and body["max_tokens"] == 4096
        assert s.last_call["reasoning_chars"] == 0
    finally:
        fake.close()


def test_the_launch_has_no_flag_that_pins_thinking():
    for key, spec in models.MODELS.items():
        assert "--reasoning" not in spec.get("args", []), key
        assert "--reasoning-budget" not in spec.get("args", []), key


def run_assistant(fake, text="how many r in strawberry?", settings=None, key="qwen3.5-4b"):
    done, statuses = [], []
    a = agent.Assistant(lambda name, args: "x", lambda kind, data: (done.append(data) if kind == "done" else
                                                                       statuses.append(data) if kind == "status" else None))
    s = make(fake, key)
    a._local_server = lambda settings: s
    a.server = s
    cfg = {"brain": "local", "model": key, "cat_name": "Martin", "status": "x"}
    cfg.update(settings or {})
    a._run(text, cfg)
    return done, statuses, a


def test_thinking_that_runs_out_of_room_is_asked_again_without_thinking():
    fake = FakeLlama([reply("", reasoning="a very long thought", finish="length"), reply("The answer is 6.")])
    try:
        done, statuses, a = run_assistant(fake)
        assert done == ["The answer is 6."]
        assert [r["chat_template_kwargs"]["enable_thinking"] for r in fake.requests] == [True, False]
        assert any("too long" in s for s in statuses) and any("Thinking" in s for s in statuses)
    finally:
        fake.close()


def test_an_answer_that_was_cut_after_thinking_is_kept():
    fake = FakeLlama([reply("Part of an answer", reasoning="thought", finish="length")])
    try:
        done, _statuses, _a = run_assistant(fake)
        assert done == ["Part of an answer"] and len(fake.requests) == 1
    finally:
        fake.close()


def test_the_start_of_a_thought_is_never_shown():
    assert agent.strip_think("long thought</think>The answer.") == "The answer."       # the template opened <think>
    assert agent.strip_think("<think>x</think>Hi") == "Hi" and agent.strip_think("<think>still going") == ""
    assert agent.strip_think("plain") == "plain"
