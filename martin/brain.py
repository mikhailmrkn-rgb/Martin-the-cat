"""What the cat understands without any AI: commands typed into "Ask anything…",
canned cat replies, and which windows count as distractions."""

import random
import re
from dataclasses import dataclass
from typing import Optional


@dataclass
class Intent:
    action: str
    minutes: Optional[float] = None
    target: Optional[str] = None


_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10, "fifteen": 15,
              "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "ninety": 90}


def parse_minutes(text):
    t = text.lower()
    if re.search(r"\bhalf an? hour\b|полчаса", t):
        return 30.0
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(h|hr|hrs|hour|hours|ч|час|часа|часов)\b", t)
    if m:
        return float(m.group(1).replace(",", ".")) * 60
    if re.search(r"\ban hour\b|\bone hour\b|\bчас\b", t):
        return 60.0
    m = re.search(r"(\d{1,3})\s*(m|min|mins|minute|minutes|мин|минут|минуты|минуту)?\b", t)
    if m:
        return float(m.group(1))
    m = re.search(r"\b(" + "|".join(_NUM_WORDS) + r")\s*(min|mins|minute|minutes)\b", t)
    if m:
        return float(_NUM_WORDS[m.group(1)])
    return None


# Order matters: the first rule that matches wins.
_RULES = [
    ("rename", r"\b(your name is|i'?ll call you|i will call you|call yourself|rename you to)\s+(.+)$|тебя зовут\s+(.+)$"),
    ("unblock", r"\b(unblock|allow|unban|whitelist)\s+(.+)$|разблокируй\s+(.+)$"),
    ("block", r"\b(block|ban|blacklist)\s+(.+)$|заблокируй\s+(.+)$"),
    ("list", r"what('?s| is| are) blocked|blocked (sites|list)|block ?list|что заблокировано"),
    ("stop", r"^\s*(stop|cancel|end|quit)\b|\b(stop|cancel|end)\s+(the\s+|my\s+|this\s+)?(timer|focus|session|pomodoro|break)"
             r"|\bстоп\b|останови|отмени|хватит"),
    ("pause", r"\bpause\b|пауза|поставь на паузу"),
    ("resume", r"\b(resume|unpause|continue)\b|продолж"),
    ("status", r"how (much|long)|time left|\bremaining\b|\bstatus\b|сколько (осталось|времени)"),
    ("stats", r"\b(stats|statistics|how did i do|my progress|today'?s progress|streak)\b|статистик|сколько я"),
    ("break", r"\b(break|rest|relax|breather)\b|перерыв|отдохн|отдых"),
    ("focus", r"\b(focus|pomodoro|concentrat\w*|stud(y|ying)|work(ing)?|productive|deep work|timer|homework|"
              r"lock in|locked in)\b|фокус|сосредоточ|концентр|работ|учит|учёб|учеб|помидор|таймер"),
    ("sleep", r"\b(sleep|nap|go to bed|bedtime|snooze)\b|спать|поспи|усни"),
    ("wake", r"\b(wake up|wakey|get up)\b|просыпайся|проснись"),
    ("come", r"\b(come here|come over|over here|come back)\b|иди сюда|ко мне"),
    ("help", r"\b(help|what can you do|commands|how do (you|i) use)\b|помощь|что ты умеешь"),
    ("thanks", r"\b(thanks|thank you|thx|ty)\b|спасибо"),
    ("hello", r"^\s*(hi|hello|hey|hiya|yo|good (morning|evening|afternoon))\b|привет|здравствуй"),
    ("pet", r"\b(good (cat|kitty|girl|boy|kitten)|love you|cute|pet|pat|cuddle|scritch|purr)\b|люблю|милая|милый|котик"),
]
_COMPILED = [(name, re.compile(rx, re.IGNORECASE)) for name, rx in _RULES]


def parse(text):
    """Turns what the user typed into an Intent, or None if it isn't a command."""
    text = (text or "").strip()
    if not text:
        return None
    for name, rx in _COMPILED:
        m = rx.search(text)
        if not m:
            continue
        if name in ("rename", "block", "unblock"):
            target = next((g for g in reversed(m.groups()) if g), "").strip(" .!?\"'«»")
            if name == "rename":
                target = target.split()[0] if target else ""
                target = target[:1].upper() + target[1:]
            if not target:
                continue
            return Intent(name, target=target)
        if name in ("focus", "break"):
            return Intent(name, minutes=parse_minutes(text))
        return Intent(name)
    return None


# ---- what the cat says ------------------------------------------------------
LINES = {
    "focus": ["{m} minutes of focus. I'll guard the screen. 🐾", "Okay! {m} minutes. No YouTube on my watch.",
              "Focus mode on - {m} min. I'll nap right here."],
    "break": ["Break time! {m} minutes. Stretch like a cat.", "{m}-minute break. Drink some water, human.",
              "Paws up - {m} minutes off."],
    "stop": ["Timer stopped.", "Okay, stopped. Mrrp."],
    "stop_idle": ["There's no timer running. Want to focus? Just say “focus”."],
    "pause": ["Paused. I'll wait.", "Pausing… don't wander off."],
    "resume": ["Back to it!", "Unpaused. Let's go."],
    "status_focus": ["{left} left. You've got this.", "{left} to go. Keep going!"],
    "status_break": ["{left} of break left."],
    "status_idle": ["No timer running. Say “focus” when you're ready."],
    "sleep": ["Zzz… wake me if you need me.", "Nap time. Mrrrp…"],
    "wake": ["I'm up! I'm up.", "*stretches* Morning."],
    "come": ["Coming!", "Mrrp? On my way."],
    "thanks": ["Anytime. 🐾", "Purr."],
    "hello": ["Mrrp! Hi there.", "Hello, human. Ready to focus?", "Hi! Pet me later, work now."],
    "pet": ["Prrrrrr… ♥", "*headbutts your cursor*", "Purrrr. Okay, back to work."],
    "help": ["Try: “help me focus”, “focus 50”, “break”, “pause”, “stop”, “how long left”, "
             "“block reddit”, “stats”, or “nap”."],
    "list": ["I chase away: {sites}."],
    "block": ["Got it - I'll chase “{t}” away during focus.", "“{t}” is now on my list. 😼"],
    "unblock": ["Okay, “{t}” is allowed now.", "Fine, “{t}” can stay."],
    "unblock_missing": ["“{t}” wasn't on my list."],
    "rename": ["{t}? I love it. Mrrp!", "From now on I'm {t}."],
    "unknown": ["Mrrp? I'm just a cat. Try “focus 25”, “break” or “stop”.",
                "*tilts head* Say “help” to see what I can do.",
                "I only speak cat and focus. Try “help me focus”."],
    "busy": ["Hold on, I'm still thinking…"],
    "focus_done": ["Done! {m} minutes of real focus. 🎉 Break time.", "You did it! Stretch break now. 🎉"],
    "break_done": ["Break's over. Ready for another round? Say “focus”.", "Back to work? I'll keep watch."],
    "welcome": ["Hi! I'm {name}. Click me to talk - I can open apps, find files, search the web, set reminders "
                "and keep you focused. 🐾"],
    "chase": ["Hey! {site}? 😾", "Nope. Not {site}.", "{site}?! During focus?"],
    "chased": ["Back to work!", "There. Focus. 🐾", "That's better."],
    "remind": ["You're focusing, remember? 😾", "{site} can wait. Focus!"],
    "fled": ["Good human.", "Thank you. Back to work."],
    "ai_down": ["My thinking cap is off ({why}). Commands still work: “focus”, “break”, “stop”."],
}


def say(key, rng=random, **kw):
    line = rng.choice(LINES[key])
    try:
        return line.format(**kw)
    except (KeyError, IndexError):
        return line


# ---- distractions -----------------------------------------------------------
def find_distraction(title, process, keywords):
    """The keyword that makes this window a distraction, or None.

    A keyword ending in ".exe" matches the program's file name; anything else
    is looked for in the window title (browsers put the page title there).
    """
    title = (title or "").lower()
    process = (process or "").lower()
    for kw in keywords:
        kw = kw.strip().lower()
        if not kw:
            continue
        if kw.endswith(".exe"):
            if process == kw:
                return kw
        elif kw in title:
            return kw
    return None


_PRETTY = {"youtube": "YouTube", "instagram": "Instagram", "tiktok": "TikTok", "facebook": "Facebook",
           "reddit": "Reddit", "twitter": "Twitter", "/ x": "X", "netflix": "Netflix", "twitch": "Twitch",
           "9gag": "9GAG", "pinterest": "Pinterest", "vk.com": "VK", "вконтакте": "VK"}


def pretty_site(keyword):
    if keyword in _PRETTY:
        return _PRETTY[keyword]
    if keyword.endswith(".exe"):
        keyword = keyword[:-4]
    return keyword[:1].upper() + keyword[1:]
