"""Reading how sure the model says it is."""

import pytest

from martin.ai import confidence


@pytest.mark.parametrize("text,low", [
    ("Confidence: 1. (10), 2. (10), 3. (7), 4. (9), 5. (10), 6. (3 - couldn't find), 7. (9)", [3, 6]),
    ("Confidence:\nQ1: 10/10\nQ2: 9/10\nQ3: 7/10\nQ4: 8/10", [3]),
    ("**Confidence**\n- Answer 1: 9/10\n- Answer 2 -> 5/10", [2]),
    ("Confidence ratings: 1-4: 9, 5: 8, 6: 3", [6]),
    ("Confidence ratings: 1-4: 6, 5: 8", [1, 2, 3, 4]),
    ("Dana. Confidence: 6/10", [0]),
    ("It is 42. (9/10)", []),
    ("Paris. I am quite sure.", []),
    ("Confidence: all 8 or higher: 1: 8, 2: 9", []),
    ("", []),
])
def test_which_answers_the_model_doubts(text, low):
    assert confidence.low_ratings(text) == low


def test_only_what_comes_after_the_word_confidence_counts_as_a_rating():
    # "3. Dana" in the answers is an answer, not a rating of 3 for question 3 ... and "1: 2" in a list isn't either
    text = "1. 4 apples\n2. 9 pears\n3. Dana\nConfidence: 1: 9, 2: 9, 3: 9"
    assert confidence.low_ratings(text) == []


def test_ratings_out_of_ten_without_a_number_are_for_the_whole_answer():
    assert confidence.ratings("It's Paris. I'd say 7/10.") == {0: 7}


def test_the_limit_can_be_changed():
    assert confidence.low_ratings("Confidence: 1: 8, 2: 9", below=9) == [1]


def test_the_lowest_ratings_are_left_out_when_asked():
    # "6. (2 - I couldn't find that book)": looking again doesn't help, so it isn't one to check again
    text = "Confidence: 3: 7, 6: 2, 9: 4, 10: 3"
    assert confidence.low_ratings(text) == [3, 6, 9, 10]
    assert confidence.low_ratings(text, floor=4) == [3, 9]


@pytest.mark.parametrize("low,words", [([], "your answer"), ([0], "your answer"), ([3], "answer 3"),
                                       ([3, 8], "answers 3 and 8"), ([3, 4, 8], "answers 3, 4 and 8")])
def test_describing_the_doubted_answers(low, words):
    assert confidence.describe(low) == words
