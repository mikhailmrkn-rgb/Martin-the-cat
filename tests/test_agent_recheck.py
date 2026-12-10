"""An answer the model itself rates under 8 out of 10 gets one more look before the user sees it."""

import json

from fake_llama import FakeLlama, text, tool_call
from martin.ai import agent
from martin.ai import server as server_mod

DRAFT = "3. Eve is the second shortest.\nConfidence: 3: 7/10"
FIXED = "3. Dana is the second shortest (1. Eve, 2. Dana, 3. Carl, 4. Ben, 5. Anna).\nConfidence: 3: 9/10"


def run(script, thinking="high", user="Who is the second shortest?", **more):
    fake = FakeLlama(script)
    done, statuses = [], []
    try:
        a = agent.Assistant(lambda name, args: "ok", lambda kind, data: (
            done.append(data) if kind == "done" else statuses.append(data) if kind == "status" else None))
        s = server_mod.LocalServer("qwen3.5-4b", use_gpu=False)
        s.port = fake.port
        s.running = lambda: True
        a._local_server = lambda settings: s
        a.server = s
        a._run(user, {"brain": "local", "model": "qwen3.5-4b", "cat_name": "Martin", "status": "x",
                      "thinking": thinking, **more})
        return done, statuses, fake.requests, a
    finally:
        fake.close()


def last_user_messages(request):
    return [m["content"] for m in request["messages"] if m["role"] == "user"]


def test_a_low_rating_makes_the_model_look_again_and_the_new_answer_is_used():
    done, statuses, requests, _ = run([text(DRAFT), text(FIXED)])
    assert done == [FIXED]
    assert len(requests) == 2
    check = last_user_messages(requests[1])[-1]
    assert "answer 3" in check and "4 to 7" in check
    assert "Checking the answers I wasn't sure about…" in statuses


def test_a_high_rating_is_not_checked_again():
    done, _, requests, _ = run([text("3. Dana.\nConfidence: 3: 9/10")])
    assert done == ["3. Dana.\nConfidence: 3: 9/10"] and len(requests) == 1


def test_no_ratings_no_second_look():
    done, _, requests, _ = run([text("Dana.")])
    assert done == ["Dana."] and len(requests) == 1


def test_it_looks_only_once_even_if_the_rating_stays_low():
    again = "3. Dana is the second shortest, I think.\nConfidence: 3: 6/10"
    done, _, requests, _ = run([text(DRAFT), text(again)])
    assert done == [again] and len(requests) == 2


def test_with_thinking_off_the_model_is_not_asked_again():
    done, _, requests, _ = run([text(DRAFT)], thinking="off")
    assert done == [DRAFT] and len(requests) == 1


def test_a_second_look_that_comes_back_nearly_empty_does_not_replace_the_answer():
    done, _, _, _ = run([text(DRAFT), text("OK.")])
    assert done == [DRAFT]


def test_the_second_look_may_use_a_tool():
    done, _, requests, _ = run([text(DRAFT), text("") + tool_call("count_words", {"text": "a b"}), text(FIXED)])
    assert done == [FIXED] and len(requests) == 3


def test_the_check_is_not_kept_in_the_conversation():
    _, _, _, a = run([text(DRAFT), text(FIXED)])
    kept = json.dumps(a._history)
    assert "Check before you finish" not in kept
    assert "Eve is the second shortest." not in kept            # the draft the model corrected
    assert a._history[-1] == {"role": "assistant", "content": FIXED}
    assert [m["role"] for m in a._history] == ["user", "assistant"]


def test_what_the_agent_reports_about_the_turn():
    _, _, _, a = run([text(DRAFT), text(FIXED)])
    assert a.last_turn == {"level": "high", "rechecked": True}
    _, _, _, b = run([text("Dana.")])
    assert b.last_turn == {"level": "high", "rechecked": False}


def test_an_answer_the_model_says_it_cannot_find_is_not_looked_at_again():
    said = "6. I couldn't find that book.\nConfidence: 6: 2/10"
    done, _, requests, _ = run([text(said)])
    assert done == [said] and len(requests) == 1


def test_no_change_keeps_the_first_answer_even_when_it_is_short():
    done, _, requests, a = run([text("Dana. Confidence: 6/10"), text("No change.")])
    assert done == ["Dana. Confidence: 6/10"] and len(requests) == 2
    assert [m["role"] for m in a._history] == ["user", "assistant"]
    assert a._history[-1]["content"] == "Dana. Confidence: 6/10"


def test_the_setting_turns_the_second_look_off():
    done, _, requests, _ = run([text(DRAFT)], recheck="off")
    assert done == [DRAFT] and len(requests) == 1
