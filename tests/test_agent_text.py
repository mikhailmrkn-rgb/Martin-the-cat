"""The text the user reads when the model writes something before it calls a tool."""

import json

from fake_llama import FakeLlama, text, tool_call
from martin.ai import agent
from martin.ai import server as server_mod

LONG = ("1. The pen costs $0.20.\n2. There are 6 r's.\n3. Dana.\n4. Seas roll. Sunlight glitters on every single "
        "gentle wave. Salt fills the air.\n5. 17:15")


def run(script, user="Answer these."):
    fake = FakeLlama(script)
    done, deltas = [], []
    try:
        a = agent.Assistant(lambda name, args: "No results found.", lambda kind, data: (
            done.append(data) if kind == "done" else deltas.append(data) if kind == "delta" else None))
        s = server_mod.LocalServer("qwen3.5-4b", use_gpu=False)
        s.port = fake.port
        s.running = lambda: True
        a._local_server = lambda settings: s
        a.server = s
        a._run(user, {"brain": "local", "model": "qwen3.5-4b", "cat_name": "Martin", "status": "x", "thinking": "off"})
        return done, deltas
    finally:
        fake.close()


def test_answers_written_before_a_tool_call_are_not_lost():
    done, deltas = run([text(LONG) + tool_call("web_search", {"query": "that book"}),
                        text("6. I couldn't find that book, so I can't summarize it.")])
    assert done == [LONG + "\n\n6. I couldn't find that book, so I can't summarize it."]
    assert deltas[-1] == done[0]                     # the bubble the user watches ends up with all of it


def test_a_short_lead_in_before_a_tool_call_is_dropped():
    done, _ = run([text("Let me look.") + tool_call("web_search", {"query": "x"}), text("It is sunny in Paris.")])
    assert done == ["It is sunny in Paris."]


def test_a_short_numbered_answer_before_a_tool_call_is_kept():
    # the model answers the tasks it can, then calls a tool for the next one and carries on from the number
    done, _ = run([text("1. $0.20\n2. Let me count.") + tool_call("count_chars", {"text": "x", "char": "r"}),
                   text("2. 6 r's\n3. Dana")])
    assert done == ["1. $0.20\n\n2. 6 r's\n3. Dana"]          # (task 2 is replaced by what came after the tool)


def test_a_placeholder_for_a_task_is_replaced_when_the_model_writes_that_task_again():
    first = "1. $0.20\n2. 6\n3. Dana\n4. I need to search for this.\n5. 17:15"
    done, _ = run([text(first) + tool_call("web_search", {"query": "x"}),
                   text("4. I couldn't find it, so I can't summarize it.\n5. 17:15")])
    assert done == ["1. $0.20\n2. 6\n3. Dana\n\n4. I couldn't find it, so I can't summarize it.\n5. 17:15"]


def test_an_answer_that_is_written_again_after_the_tool_is_not_doubled():
    done, _ = run([text(LONG) + tool_call("web_search", {"query": "x"}), text(LONG + "\n6. Not found.")])
    assert done == [LONG + "\n6. Not found."]


def test_text_before_two_tool_calls_is_all_kept():
    a = "First part of the answer, written before looking anything up, long enough to keep: " + "x" * 60
    b = "Second part of the answer, written between two lookups, also long enough to keep: " + "y" * 60
    done, _ = run([text(a) + tool_call("web_search", {"query": "1"}), text(b) + tool_call("web_search", {"query": "2"}, call_id="c2"),
                   text("Done.")])
    assert done == [a + "\n\n" + b + "\n\nDone."]


def test_the_prompt_says_to_answer_after_the_last_tool_result():
    assert "after the last tool result" in agent.PERSONA


def test_a_model_that_says_nothing_after_its_tools_is_asked_for_the_answer():
    done, _ = run([text("1. $0.20") + tool_call("count_chars", {"text": "x", "char": "r"}), [],
                   text("1. $0.20\n2. 6 r's\n3. Dana")])
    assert done == ["1. $0.20\n2. 6 r's\n3. Dana"]        # (what it wrote the first time is not shown twice)


def test_bold_numbers_count_as_numbered_answers():
    done, _ = run([text("**1. Pen:** $0.20\n**2. Letters:** let me count.") + tool_call("count_chars", {"text": "x", "char": "r"}),
                   text("**2. Letters:** 6\n**3. Dana**")])
    assert done == ["**1. Pen:** $0.20\n\n**2. Letters:** 6\n**3. Dana**"]


XML = ("I'll search for it.\n\n<tool_call>\n<function=web_search>\n<parameter=query>\nSeven Lanterns of Oskarby\n"
       "</parameter>\n</function>\n</tool_call>")


def test_a_tool_call_written_out_as_text_is_run_and_never_shown():
    ran = []
    fake = FakeLlama([text(XML), text("I couldn't find that book.")])
    done = []
    try:
        a = agent.Assistant(lambda name, args: ran.append((name, args)) or "No results found.",
                            lambda kind, data: done.append(data) if kind == "done" else None)
        s = server_mod.LocalServer("qwen3.5-4b", use_gpu=False)
        s.port = fake.port
        s.running = lambda: True
        a._local_server = lambda settings: s
        a.server = s
        a._run("Summarize that book.", {"brain": "local", "model": "qwen3.5-4b", "cat_name": "Martin",
                                          "status": "x", "thinking": "off"})
    finally:
        fake.close()
    assert ran == [("web_search", {"query": "Seven Lanterns of Oskarby"})]
    assert done == ["I couldn't find that book."] and "<" not in done[0]


def test_the_values_of_a_text_tool_call_get_the_types_the_tool_asks_for():
    clean, calls = agent.text_tool_calls('<tool_call><function=timer><parameter=action>focus</parameter>'
                                          '<parameter=minutes>10</parameter></function></tool_call>')
    assert clean == "" and json.loads(calls[0]["arguments"]) == {"action": "focus", "minutes": 10}
    clean, calls = agent.text_tool_calls('<tool_call><function=count_chars><parameter=text>123</parameter>'
                                          '<parameter=char>2</parameter></function></tool_call>')
    assert json.loads(calls[0]["arguments"]) == {"text": "123", "char": "2"}          # strings stay strings
    assert agent.text_tool_calls("plain answer") == ("plain answer", [])


def test_a_last_word_that_tries_another_tool_shows_only_the_text():
    done, _ = run([text("1. $0.20") + tool_call("count_chars", {"text": "x", "char": "r"}), [],
                   text("1. $0.20\n2. 6 r's\n\n" + XML)])
    assert done == ["1. $0.20\n2. 6 r's\n\nI'll search for it."]       # the call itself is never shown
    assert "<" not in done[0]
