import random

import pytest

from martin import brain


@pytest.mark.parametrize("text,action,minutes", [
    ("can you help me focus", "focus", None),
    ("help me focus for 45 minutes", "focus", 45),
    ("focus 50", "focus", 50),
    ("pomodoro", "focus", None),
    ("I need to study for an hour", "focus", 60),
    ("let's work 1.5 hours", "focus", 90),
    ("half an hour of deep work", "focus", 30),
    ("помоги сосредоточиться 40 минут", "focus", 40),
    ("take a break", "break", None),
    ("break 10", "break", 10),
    ("stop", "stop", None),
    ("cancel the timer", "stop", None),
    ("pause", "pause", None),
    ("resume", "resume", None),
    ("how long is left?", "status", None),
    ("stats", "stats", None),
    ("go to sleep", "sleep", None),
    ("wake up!", "wake", None),
    ("come here", "come", None),
    ("what can you do", "help", None),
    ("thanks!", "thanks", None),
    ("hi", "hello", None),
    ("good kitty", "pet", None),
    ("what's blocked?", "list", None),
])
def test_parse(text, action, minutes):
    intent = brain.parse(text)
    assert intent is not None and intent.action == action
    assert intent.minutes == minutes


def test_parse_targets():
    assert brain.parse("block reddit").target == "reddit"
    assert brain.parse("please unblock YouTube.").target == "YouTube"
    assert brain.parse("your name is mochi").target == "Mochi"
    assert brain.parse("block discord.exe").target == "discord.exe"


def test_unknown_and_empty():
    assert brain.parse("what is the meaning of life") is None
    assert brain.parse("") is None
    assert brain.parse("   ") is None


def test_every_line_formats():
    rng = random.Random(1)
    for key, lines in brain.LINES.items():
        for _ in range(len(lines) * 3):
            out = brain.say(key, rng, m=25, left="10:00", sites="YouTube", t="reddit", name="Kitty",
                            site="YouTube", why="offline")
            assert "{" not in out, (key, out)


def test_find_distraction():
    kws = ["youtube", "instagram", "/ x", "discord.exe"]
    assert brain.find_distraction("Cats - YouTube - Google Chrome", "chrome.exe", kws) == "youtube"
    assert brain.find_distraction("Home / X — Mozilla Firefox", "firefox.exe", kws) == "/ x"
    assert brain.find_distraction("General - Discord", "discord.exe", kws) == "discord.exe"
    assert brain.find_distraction("Essay.docx - Word", "winword.exe", kws) is None
    assert brain.find_distraction("", "", kws) is None
    assert brain.pretty_site("youtube") == "YouTube"
    assert brain.pretty_site("discord.exe") == "Discord"
