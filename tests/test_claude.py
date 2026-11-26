import sys
import threading
import types
from types import SimpleNamespace as NS

import pytest

from martin import claude


class FakeMessages:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def create(self, **kw):
        self.calls.append({**kw, "messages": list(kw["messages"])})   # the SDK sends a snapshot
        return self.script.pop(0)


@pytest.fixture
def fake_anthropic(monkeypatch):
    mod = types.ModuleType("anthropic")
    holder = {}

    class Anthropic:
        def __init__(self, **kw):
            self.beta = NS(messages=holder["messages"])

    mod.Anthropic = Anthropic
    for name in ("AuthenticationError", "PermissionDeniedError", "RateLimitError", "APIConnectionError",
                 "APIStatusError"):
        setattr(mod, name, type(name, (Exception,), {}))
    monkeypatch.setitem(sys.modules, "anthropic", mod)
    return holder


def ask(chat, text):
    done = threading.Event()
    out = {}
    chat.on_reply = lambda r: (out.setdefault("reply", r), done.set())
    assert chat.ask(text, "no timer running", "sk-ant-x", "Kitty")
    assert done.wait(5)
    return out["reply"]


def test_tool_call_round_trip(fake_anthropic):
    tool = NS(type="tool_use", id="tu_1", name="start_focus", input={"minutes": 30})
    fake_anthropic["messages"] = msgs = FakeMessages([
        NS(stop_reason="tool_use", content=[NS(type="text", text="On it!"), tool]),
        NS(stop_reason="end_turn", content=[NS(type="text", text="30 minutes. Go!")]),
    ])
    actions = []
    chat = claude.ClaudeChat(on_reply=None, on_action=lambda n, a: actions.append((n, a)) or "started")
    reply = ask(chat, "I need to write my essay")
    assert actions == [("start_focus", {"minutes": 30})]
    assert reply == "On it! 30 minutes. Go!"
    first = msgs.calls[0]
    assert first["model"] == claude.MODEL and first["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in first["betas"]
    assert first["messages"][-1]["content"].startswith("[status: no timer running]")
    second = msgs.calls[1]["messages"]
    assert second[-1]["content"][0] == {"type": "tool_result", "tool_use_id": "tu_1", "content": "started"}
    # the next question builds on the same (append-only) history
    msgs.script.append(NS(stop_reason="end_turn", content=[NS(type="text", text="Purr.")]))
    assert ask(chat, "thanks") == "Purr."
    third = msgs.calls[2]["messages"]
    assert third[:len(second)] == second and len(third) == len(second) + 2


def test_refusal_resets(fake_anthropic):
    fake_anthropic["messages"] = FakeMessages([NS(stop_reason="refusal", content=[])])
    chat = claude.ClaudeChat(on_reply=None, on_action=lambda n, a: "ok")
    assert "can't help" in ask(chat, "something odd")
    assert chat._history == []


def test_errors_become_cat_lines(fake_anthropic):
    mod = sys.modules["anthropic"]

    class Boom:
        def create(self, **kw):
            raise mod.AuthenticationError("bad key")
    fake_anthropic["messages"] = Boom()
    chat = claude.ClaudeChat(on_reply=None, on_action=lambda n, a: "ok")
    assert "API key" in ask(chat, "hello there")


def test_tool_schemas_are_strict():
    for t in claude.TOOLS:
        s = t["input_schema"]
        assert t["strict"] is True and s["additionalProperties"] is False
        assert sorted(s["required"]) == sorted(s["properties"])
