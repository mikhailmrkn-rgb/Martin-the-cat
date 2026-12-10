"""Step 5: a hard question's answer is checked once more, without tools, before it is shown."""
import pytest

from fake_llama import FakeLlama, text, tool_call
from martin.ai import agent
from martin.ai import server as server_mod

COUNT = 'How many times does the letter "r" appear in "strawberry raspberry"? Count carefully.'


def run(script, user=COUNT, thinking="high", model="qwen3.5-4b"):
    fake = FakeLlama(script)
    done, status, deltas = [], [], []

    def emit(kind, data):
        if kind == "done":
            done.append(data)
        elif kind == "status":
            status.append(data)
        elif kind == "delta":
            deltas.append(data)
    try:
        a = agent.Assistant(lambda name, args: "ok", emit)
        s = server_mod.LocalServer(model, use_gpu=False)
        s.port = fake.port
        s.running = lambda: True
        a._local_server = lambda settings: s
        a.server = s
        a._run(user, {"brain": "local", "model": model, "cat_name": "Martin", "status": "x", "thinking": thinking})
        return done, status, fake.requests, a
    finally:
        fake.close()


def test_a_wrong_draft_is_replaced_by_the_checked_answer():
    done, status, requests, a = run([text("There are 5 r's in total."), text("There are 6 r's in total.")])
    assert done == ["There are 6 r's in total."]
    assert "Double-checking my answer…" in status
    assert len(requests) == 2
    check = requests[1]
    assert "tools" not in check                                         # the check has no tools
    sent = check["messages"][-1]["content"]
    assert COUNT in sent and "There are 5 r's in total." in sent         # it sees the question and the draft
    assert a._history[-1]["content"] == "There are 6 r's in total."      # what the user saw is what is remembered


def test_a_right_draft_comes_back_unchanged():
    done, _, requests, _ = run([text("There are 6 r's."), text("There are 6 r's.")])
    assert done == ["There are 6 r's."] and len(requests) == 2


def test_what_the_tools_returned_goes_to_the_checker_as_exact():
    done, _, requests, _ = run([tool_call("count_chars", {"text": "strawberry raspberry", "char": "r"}),
                                text("There are 6 r's."), text("There are 6 r's.")])
    assert done == ["There are 6 r's."]
    sent = requests[-1]["messages"][-1]["content"]
    assert "What the tools returned" in sent and "count_chars" in sent


@pytest.mark.parametrize("level", ["off", "low"])
def test_an_easy_question_is_not_checked(level):
    done, status, requests, _ = run([text("Hi! mrrp")], user="Hi Martin!", thinking=level)
    assert done == ["Hi! mrrp"] and len(requests) == 1
    assert not any("Double" in s for s in status)


def test_a_check_that_runs_out_of_room_keeps_the_draft():
    done, _, _, _ = run([text("There are 6 r's."), text("I will first count") + [{"_finish": "length"}]])
    assert done == ["There are 6 r's."]


def test_an_empty_or_much_shorter_check_keeps_the_draft():
    draft = "1. The pen costs $0.20 (the notebook is $2.20).\n2. Six r's: three in each word, counted letter by letter.\n" * 3
    draft = draft.strip()
    done, _, _, _ = run([text(draft), text("Correct.")])
    assert done == [draft]
    done, _, _, _ = run([text("There are 6 r's."), text("")])
    assert done == ["There are 6 r's."]


def test_a_failing_check_keeps_the_draft():
    done = []
    fake = FakeLlama([text("There are 6 r's.")])
    try:
        a = agent.Assistant(lambda n, args: "ok", lambda kind, data: done.append(data) if kind == "done" else None)
        s = server_mod.LocalServer("qwen3.5-4b", use_gpu=False)
        s.port = fake.port
        s.running = lambda: True
        calls = {"n": 0}
        real = s.chat

        def chat(*args, **kw):
            calls["n"] += 1
            if calls["n"] == 2:
                raise server_mod.ServerError("boom")
            return real(*args, **kw)
        s.chat = chat
        a._local_server = lambda settings: s
        a.server = s
        a._run(COUNT, {"brain": "local", "model": "qwen3.5-4b", "cat_name": "Martin", "status": "x", "thinking": "high"})
    finally:
        fake.close()
    assert done == ["There are 6 r's."]


def test_the_check_asks_for_honest_confidence_and_keeps_the_format():
    assert "9 or 10 only" in agent.VERIFY and "same format" in agent.VERIFY and "do not trust" in agent.VERIFY


def test_an_answer_that_was_cut_off_or_rushed_is_not_checked():
    done, _, requests, _ = run([text("Part of an answer") + [{"_finish": "length"}]])
    assert done == ["Part of an answer"] and len(requests) == 1                      # cut off: nothing to check
    done, _, requests, _ = run([[{"reasoning_content": "thinking..."}, {"_finish": "length"}], text("It is 6.")])
    assert done == ["It is 6."] and len(requests) == 2                                # asked again quickly, then shown
