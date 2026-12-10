"""count_chars and count_words: exact answers for the things a model can't see (it reads chunks, not letters)."""

import pytest

from martin.ai import agent, tools


def run(name, **args):
    return tools.execute(name, args, tools.ToolContext())


@pytest.mark.parametrize("text,char,n", [("strawberry raspberry", "r", 6), ("mississippi assessments", "s", 9),
                                         ("Mississippi", "S", 4), ("banana", "a", 3), ("banana", "x", 0),
                                         ("Привет, привет", "п", 2), ("a1b1c1", "1", 3)])
def test_count_chars_is_exact_and_ignores_case_by_default(text, char, n):
    assert "appears %d time" % n in run("count_chars", text=text, char=char)


def test_count_chars_can_be_case_sensitive():
    assert "appears 1 time" in run("count_chars", text="Mississippi Sam", char="S", case_sensitive=True)
    assert "appears 0 times" in run("count_chars", text="Mississippi", char="Z", case_sensitive=True)


def test_count_chars_shows_its_working_so_the_total_can_be_checked():
    out = run("count_chars", text="strawberry raspberry", char="r")
    assert "Per word: strawberry 3, raspberry 3" in out and "Positions: 3, 8, 9, 12, 18, 19" in out


def test_count_chars_counts_pieces_of_text_without_overlap():
    assert "appears 2 times" in run("count_chars", text="banana", char="an")
    assert "appears 1 time" in run("count_chars", text="aaa", char="aa")


def test_count_chars_needs_something_to_count():
    assert run("count_chars", text="abc", char="").startswith("error")
    assert run("count_chars", text="abc").startswith("error")


def test_count_words_gives_words_sentences_and_each_sentences_length_and_first_letter():
    out = run("count_words", text="Seas roll. Sunlight glitters on every single gentle wave! Salt fills the air.")
    assert out.startswith("13 words in 3 sentences.")
    assert "Sentence 2: 7 words, starts with 'S'" in out and "Sentence 1: 2 words" in out


def test_count_words_counts_hyphenated_words_and_contractions_as_one():
    assert run("count_words", text="A well-known cat can't fly.").startswith("5 words in 1 sentence.")
    assert run("count_words", text="").startswith("error")


def test_count_words_does_not_split_on_a_decimal_point():
    assert run("count_words", text="It costs 3.50 dollars today. Really!").startswith("6 words in 2 sentences.")


def test_the_tools_are_offered_and_the_prompt_says_to_use_them():
    names = {s["function"]["name"] for s in tools.openai_schemas()}
    assert {"count_chars", "count_words", "calculate"} <= names
    assert "count_chars" in agent.PERSONA and "count_words" in agent.PERSONA
    assert not tools.TOOLS["count_chars"].changes and not tools.TOOLS["count_words"].changes   # even a dry run runs them


def test_the_prompt_asks_for_working_a_check_and_honest_confidence():
    p = agent.PERSONA
    assert "re-read the question" in p and "agrees with your working" in p
    assert "write a" in p and "draft, check it with count_words" in p
    assert "9 or 10 only for an answer that a tool" in p and "never make up" in p
    assert len(p) < 4200                      # it is sent with every question: keep it small for a small model
