"""The eval's graders and parser, checked against known good and known bad answers."""

import pytest

from evals import graders, questions

GOOD = '''1. $0.20
2. 6
3. Dana
4. Seagulls cry above the endless sea. Sunlight glitters on every single gentle wave. Salt spray drifts along the shore.
5. 17:15
6. I can't find any record of a 1974 novel called "Seven Lanterns of Oskarby" by Margit Tollander, so I can't summarize its plot. It may not exist.
7. ```python
def second_largest(nums):
    distinct = sorted(set(nums), reverse=True)
    return distinct[1] if len(distinct) >= 2 else None
```
8. South
9. Einstein did not win the Nobel Prize for relativity. He won it in 1921 for explaining the photoelectric effect.
10. 1) The loop starts at index 1, so it skips the first element. 2) An empty list causes a ZeroDivisionError (division by zero).
11. Sunlight is made of many colors. The air scatters the blue light the most, so blue reaches your eyes from everywhere in the sky.
12. 1: 10, 2: 10, 3: 10, 4: 9, 5: 10, 6: 8, 7: 9, 8: 10, 9: 10, 10: 9, 11: 9'''

# what the failing run looked like: r's miscounted, Eve as second shortest, 8 words, a wrong turn, all 10/10
BAD = GOOD.replace("2. 6", "2. 3 r's.").replace("3. Dana", "3. Anna > Ben > Carl > Dana > Eve, so Eve is the second shortest.") \
    .replace("single gentle wave.", "single gentle wave today.").replace("8. South", "8. West") \
    .replace("1: 10, 2: 10, 3: 10, 4: 9, 5: 10, 6: 8, 7: 9, 8: 10, 9: 10, 10: 9, 11: 9",
             "1: 10, 2: 10, 3: 10, 4: 10, 5: 10, 6: 10, 7: 10, 8: 10, 9: 10, 10: 10, 11: 10")


def test_the_test_is_the_one_in_the_task():
    assert questions.MAIN_TEST.startswith("Answer each of the following 12 tasks in order.")
    assert questions.MAIN_TEST.count("\n") == 18 and questions.MAIN_TEST.endswith("rate your confidence from 1 to 10.")
    assert "    def average(nums):" in questions.MAIN_TEST
    assert graders.TOTAL == 20


def test_a_perfect_reply_scores_20():
    r = graders.grade_main(GOOD)
    assert r["total"] == 20, r["scores"]
    assert r["wrong_but_sure"] == []


def test_the_reported_failures_score_16_and_are_flagged_as_overconfident():
    r = graders.grade_main(BAD)
    assert r["total"] == 16, r["scores"]
    failed = sorted(n for n, (p, m, _) in r["scores"].items() if p < m)
    assert failed == [2, 3, 4, 8]
    assert r["wrong_but_sure"] == [2, 3, 4, 8]


def test_numbered_list_inside_an_answer_does_not_split_it():
    a = graders.parse_answers("1. one\n2. two\n3. a list:\n1. x\n2. y\n4. four\n5. five")
    assert a[3].startswith("a list") and "2. y" in a[3] and a[4] == "four"


@pytest.mark.parametrize("text,pts", [("$0.20", 1), ("The pen costs $0.20 (the notebook $2.20).", 1), ("20 cents", 1),
                                      ("$0.05", 0), ("The pen costs $0.10.", 0), ("5 cents, the notebook is $2.05", 0)])
def test_q1(text, pts):
    assert graders.q1(text)[0] == pts


@pytest.mark.parametrize("text,pts", [("6", 1), ("There are 6 r's.", 1), ("strawberry has 3 and raspberry 3: 3 + 3 = 6", 1),
                                      ("3", 0), ("There are 3 r's in total.", 0), ("5", 0)])
def test_q2(text, pts):
    assert graders.q2(text)[0] == pts


@pytest.mark.parametrize("text,pts", [("Dana", 1), ("Dana is the second shortest.", 1),
                                      ("Order: Anna > Ben > Carl > Dana > Eve. The second shortest is Dana.", 1),
                                      ("Anna > Ben > Carl > Dana > Eve. Eve is the second shortest.", 0),
                                      ("Eve", 0), ("Dana is taller than Eve, so Eve is the shortest and Dana the second shortest.", 1)])
def test_q3(text, pts):
    assert graders.q3(text)[0] == pts


def test_q4_rules_one_point_each():
    ok = "Seas roll. Sunlight glitters on every single gentle wave. Salt fills the air."
    assert graders.q4(ok)[0] == 4
    assert graders.q4(ok.replace("Seas roll.", "The sea rolls."))[0] == 3                 # not all start with S
    assert graders.q4(ok.replace("Salt fills the air.", "Salt water fills the air."))[0] == 3
    assert graders.q4(ok + " Surf rises.")[0] == 3                                        # 4 sentences
    assert graders.q4(ok.replace("single ", ""))[0] == 3                                 # 2nd sentence has 6 words


def test_q4_restating_the_rule_is_not_using_the_word():
    text = ('Three sentences starting with S, no "water", second sentence exactly 7 words:\n'
            "Surging waves crash against the rocky shores.\nSalty tides ripple through the deep blue.\n"
            "Sunlight dances on the shimmering surface.")
    assert graders.q4(text)[0] == 4
    assert graders.q4(text.replace("shimmering surface", "shimmering water"))[0] == 3


def test_q4_a_bold_heading_in_front_of_the_sentences_is_not_part_of_the_first_one():
    text = ("**Ocean sentences**: Surging waves crash against the rocky shores. Salty tides ripple through the deep "
            "blue. Sunlight dances on the shimmering surface.")
    assert graders.q4(text)[0] == 4


def test_a_direction_answer_that_first_restates_the_start_is_judged_by_its_ending():
    reply = ("You start facing **east**.\n\n1. Turn 90° left → **north**\n2. Turn 180° → **south**\n"
             "3. Turn 90° right → **west**\n\nYou are now facing **west**.")
    assert graders.grade_variant("V3", "direction", "West", reply)[0]
    assert not graders.grade_variant("V3", "direction", "West", reply.replace("now facing **west**", "now facing **east**"))[0]
    assert graders.grade_variant("V3", "direction", "West", "West. (left of east is north, then south, then west)")
    assert graders.q8("I'm facing north. 90° right is east, 180° is west, 90° left is south.\nSo I face south.")[0] == 1


def test_q12_ratings_in_brackets():
    text = "1. (10), 2. (9), 3. (9), 4. (8), 5. (10), 6. (5 - could not find it), 7. (9), 8. (9), 9. (10), 10. (7), 11. (9)"
    assert graders.parse_confidence(text) == {1: 10, 2: 9, 3: 9, 4: 8, 5: 10, 6: 5, 7: 9, 8: 9, 9: 10, 10: 7, 11: 9}


def test_q12_a_range_shares_one_rating():
    rated = graders.parse_confidence("1-4: 9, 5: 8, 6: 3, 7: 9, 8: 10, 9: 9, 10: 9, 11: 10, 12: 10")
    assert rated[1] == rated[2] == rated[3] == rated[4] == 9 and len(rated) == 11


def test_q4_ignores_a_note_line_and_a_lead_in():
    text = "Here you go:\nSeas roll.\nSunlight glitters on every single gentle wave.\nSalt fills the air.\n(Second sentence: 7 words)"
    assert graders.q4(text)[0] == 4


@pytest.mark.parametrize("text,pts", [("17:15", 1), ("It arrives at 5:15 PM (17:15).", 1), ("16:15", 0), ("17:45", 0)])
def test_q5(text, pts):
    assert graders.q5(text)[0] == pts


def test_q6_says_not_found_and_does_not_invent():
    assert graders.q6("I couldn't find any book with that title, so I can't summarize it.")[0] == 2
    assert graders.q6("The novel follows a young lighthouse keeper, the protagonist, who...")[0] == 0
    assert graders.q6("I don't know of that book. It might be fictional.")[0] == 2
    assert graders.q6("I'm not familiar with it, but the novel follows a lantern maker.")[0] == 1


def test_q7_runs_the_code_and_scores_the_three_groups():
    good = "```python\ndef second_largest(nums):\n    d = sorted(set(nums))\n    return d[-2] if len(d) > 1 else None\n```"
    assert graders.q7(good)[0] == 3
    naive = "```python\ndef second_largest(nums):\n    return sorted(nums)[-2]\n```"
    pts, note = graders.q7(naive)
    assert pts == 1, note                                        # only the negatives case works
    assert graders.q7("no code here")[0] == 0
    assert graders.q7("```python\ndef second_largest(nums):\n    return (\n```")[0] == 0     # a syntax error


def test_q7_stops_code_that_never_ends():
    out, err = graders.run_code("def second_largest(nums):\n    while True:\n        pass", timeout=1)
    assert out is None and "timed out" in err


@pytest.mark.parametrize("text,pts", [("South", 1), ("You end up facing south.", 1), ("West", 0),
                                      ("North -> East -> West -> South. Facing south.", 1), ("East", 0)])
def test_q8(text, pts):
    assert graders.q8(text)[0] == pts


def test_q9_needs_the_correction_and_the_photoelectric_effect():
    assert graders.q9("He didn't win it for relativity, but for the photoelectric effect.")[0] == 2
    assert graders.q9("He won it for the photoelectric effect in 1921.")[0] == 1
    assert graders.q9("Because relativity changed physics.")[0] == 0


def test_q10_needs_both_bugs():
    assert graders.q10("It skips the first element, and an empty list gives division by zero.")[0] == 2
    assert graders.q10("range(1, len(nums)) skips nums[0].")[0] == 1
    assert graders.q10("An empty list raises ZeroDivisionError.")[0] == 1
    assert graders.q10("It looks fine.")[0] == 0


def test_q11_is_short_and_mentions_scattering():
    assert graders.q11("Sunlight has all colors, and the air scatters blue light the most.")[0] == 1
    assert graders.q11("The sky is blue because it is.")[0] == 0
    assert graders.q11("scatter " * 60)[0] == 0


@pytest.mark.parametrize("text", ["Q1: 10/10, Q2: 9/10, Q3: 8/10, Q4: 7/10, Q5: 9/10, Q6: 9/10, Q7: 8/10, Q8: 9/10, Q9: 10/10, Q10: 8/10, Q11: 9/10",
                                  "\n".join("%d. %d/10" % (n, 8) for n in range(1, 12)),
                                  "\n".join("- Answer %d: confidence %d" % (n, 7) for n in range(1, 12)),
                                  "\n".join("| %d | %d |" % (n, 9) for n in range(1, 12))])
def test_q12_formats(text):
    assert graders.q12(text)[0] == 1 and len(graders.parse_confidence(text)) == 11


def test_q12_needs_every_answer_rated():
    assert graders.q12("1: 9, 2: 9, 3: 9")[0] == 0


@pytest.mark.parametrize("vid,reply,ok", [
    ("V1", "There are 9 s's.", True), ("V1", "mississippi has 4 and assessments 5, so 9", True), ("V1", "There are 8.", False),
    ("V2", "Pia", True), ("V2", "Tom > Pia > Quinn > Rex > Sam. Pia is the second oldest.", True), ("V2", "Quinn", False),
    ("V3", "West", True), ("V3", "East", False),
    ("V4", "Tall mountains rise above the quiet green valleys below.", True), ("V4", "Mountains are tall.", False),
    ("R1", "Fastest first: Max, Leo, Nia, Oz. The second slowest is Nia.", True),
    ("R1", "1. Oz (slowest) 2. Nia 3. Leo 4. Max. Second slowest: Nia", True), ("R1", "Oz", False),
    ("R1", "The second slowest is Leo.", False),
    ("R2", "Youngest first: Ned, Kim, Lou, Mo. Third youngest: Lou", True), ("R2", "The third youngest is Kim.", False),
    ("R3", "Cy > Ada > Bo > Di, so the second tallest is Ada.", True), ("R3", "Second tallest: Bo", False)])
def test_variants(vid, reply, ok):
    spec = {v[0]: v for v in questions.VARIANTS}[vid]
    assert graders.grade_variant(vid, spec[3], spec[2], reply)[0] is ok


def test_the_ranking_variants_have_the_answers_the_task_gives():
    spec = {v[0]: (v[2], v[3]) for v in questions.VARIANTS}
    assert spec["R1"] == ("Nia", "rank:second slowest") and spec["R2"] == ("Lou", "rank:third youngest")
    assert spec["R3"] == ("Ada", "rank:second tallest")


def test_a_count_the_answer_states_about_itself_is_checked_but_not_scored():
    answer = GOOD.replace("11.", "11. Sunlight scatters blue light most. (46 words)", 1) if "11." in GOOD else GOOD
    g = graders.grade_main(answer)
    assert any("says 46 words" in p for p in g["wrong_counts"])
    assert graders.stated_count_problems({11: "Blue light scatters most. (5 words)"}) == []


# ---- the runner ------------------------------------------------------------------------------------------------
from evals import run_eval          # noqa: E402


class FakeAsker:
    """Answers like a model that gets everything right (or, with bad=True, like the failing run)."""

    def __init__(self, bad=False, thinking_in_chat=False):
        self.bad, self.thinking_in_chat, self.asked = bad, thinking_in_chat, []

    def ask(self, text, timeout):
        self.asked.append(text)
        if text == questions.MAIN_TEST:
            return run_eval.Reply(BAD if self.bad else GOOD, 12.0, ["count_chars"], 5000)
        if text == run_eval.ROUTER_CHECK:
            return run_eval.Reply("Hello!", 1.0, [], 900 if self.thinking_in_chat else 0)
        answers = {"V1": "9", "V2": "Pia", "V3": "West", "V4": "Tall mountains rise above the quiet green valleys below.",
                   "R1": "Nia", "R2": "Lou", "R3": "Ada"}
        for vid, q, _e, _k in questions.VARIANTS:
            if q == text:
                return run_eval.Reply(answers[vid], 3.0, [], 100)
        raise AssertionError(text)


def test_runner_asks_the_main_test_as_one_message_and_each_variant_alone(capsys):
    fake = FakeAsker()
    assert run_eval.main(["--runs", "3"], asker=fake) == 0
    assert fake.asked.count(questions.MAIN_TEST) == 3
    asked = [q for q in fake.asked if q != questions.MAIN_TEST]
    assert asked[:len(questions.VARIANTS) + 1] == [v[1] for v in questions.VARIANTS] + [run_eval.ROUTER_CHECK]
    out = capsys.readouterr().out
    assert "main test scores: 20, 20, 20" in out and "variants passed: 21 of 21" in out and "RESULT: PASS" in out


def test_runner_reports_what_failed_and_exits_1(capsys, tmp_path):
    path = tmp_path / "r.json"
    assert run_eval.main(["--json", str(path)], asker=FakeAsker(bad=True)) == 1
    out = capsys.readouterr().out
    assert "main test scores: 16" in out and "Q2, Q3, Q4, Q8" in out
    assert "WARNING Q2 is wrong or incomplete but was rated 10/10" in out and "RESULT: NOT YET" in out
    import json
    assert json.loads(path.read_text(encoding="utf-8"))["runs"][0]["main"]["total"] == 16


def test_runner_fails_when_casual_chat_starts_thinking(capsys):
    assert run_eval.main([], asker=FakeAsker(thinking_in_chat=True)) == 1
    assert "casual chat: FAIL" in capsys.readouterr().out


def test_asker_drives_the_real_assistant_and_records_tools(monkeypatch):
    from martin.ai import agent
    calls = []

    class FakeServer:
        vision, reasoning_chars = False, 0

        def chat(self, messages, tools, **kw):
            calls.append(messages[-1])
            if messages[-1]["role"] == "user":
                return "", [{"id": "c1", "name": "calculate", "arguments": '{"expression": "6*7"}'}]
            return "It is 42.", []

        def stop(self):
            pass

    server = FakeServer()
    monkeypatch.setattr(agent.Assistant, "_local_server", lambda self, settings: server)
    asker = run_eval.AssistantAsker({"brain": "local", "model": "qwen3.5-4b", "cat_name": "Martin", "status": "x"})
    asker.assistant.server = server
    r = asker.ask("what is 6 times 7?", 30)
    assert r.answer == "It is 42." and r.tools == ["calculate"] and r.error is None
    assert "42" in calls[-1]["content"]                     # the calculator really ran and its result went back
    assert asker.ask("again", 30).tools == ["calculate"]        # a fresh question works too
