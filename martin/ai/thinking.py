"""How hard the local model thinks.

Qwen models can think before they answer. Thinking is what makes them count, track steps and check their own work
instead of guessing, but it is slow, so Martin decides per question how much of it to use.

Levels: "off", "low", "high" (and "xhigh" for the models that have it).
- Qwen4's chat template takes the level itself ("Reasoning effort is set to high.") and refuses settings that
  contradict each other (enable_thinking=false with an effort other than off), so a level always goes in as one
  consistent pair.
- The Qwen3.5 models only have a switch: thinking on or off.
"""

import re

from . import models

LEVELS = ("off", "low", "high", "xhigh")
CHECKED = ("high", "xhigh")        # the levels a counting, ordering or format question gets: they are double-checked

# The most tokens one reply may use for thinking and answering together, and how much room is set aside for it
# when the conversation is trimmed to fit the model's memory.
REPLY_TOKENS = {"off": 4096, "low": 8192, "high": 16384, "xhigh": 24576}


def template_kwargs(model_key, level):
    """What to tell the chat template so the model thinks at this level."""
    mode = models.spec(model_key, "thinking")
    if level == "off" or mode not in ("effort", "switch"):
        return {"enable_thinking": False}
    if mode == "effort":
        return {"enable_thinking": True, "reasoning_effort": level if level in LEVELS[1:] else "high"}
    return {"enable_thinking": True}


def effective(model_key, level):
    """The level the model can really do: one without thinking is always "off"; one with only a switch is
    either "high" or "off"."""
    mode = models.spec(model_key, "thinking")
    if level not in LEVELS or mode not in ("effort", "switch"):
        return "off"
    if mode == "switch":
        return "high" if level in ("high", "xhigh") else "off"       # a switch has no "low": stay quick
    return level


def reply_tokens(level, context):
    """How many tokens a reply at this level may use: never more than half of the model's memory."""
    return min(REPLY_TOKENS.get(level, 4096), context // 2)


# ---- choosing the level for a question ------------------------------------------------------------------------
# The rule, in one sentence: think hard when the question is the kind a model gets wrong by answering off the top
# of its head - counting, putting things in order, following turns or steps, maths with real numbers, logic, an exact
# rule about the form of a text, code, or a list of several tasks - and don't think for chat and for asking Martin to
# do something on the PC (open, play, set, search, draw...), which has to stay quick.
HARD = [re.compile(p) for p in (
    # counting and amounts
    r"\bhow (many|much|long|far|fast|old)\b", r"\bcount(s|ing)?\b", r"\bwhat time (will|would|does|did|do)\b",
    r"\bhow many times\b", r"\btotal\b", r"\bin total\b",
    # exact rules about the form of a text
    r"\b(exactly|at least|at most|no more than|no fewer than|fewer than|more than)\s+\w*\s*\d*\s*(word|sentence|letter|"
    r"character|line|item|sylab)", r"\bexactly\b", r"\b\d+[- ](words?|sentences?|letters?|characters?|syllables?|lines?)\b",
    r"\b(start|begin)s? with (the )?(letter|word)\b", r"\b(do not|don'?t|never|without) (use|using|say|include)\b",
    r"\bunder \d+ words\b", r"\bin \d+ words\b",
    # putting things in order
    r"\b(taller|shorter|older|younger|heavier|lighter|faster|slower|richer|bigger|smaller|higher|lower|"
    r"larger|cheaper|more expensive) than\b", r"\b(rank|sort|arrange|order) (them|these|the|by)\b", r"\bin order\b|\border of (size|height|age)\b",
    r"\b(second|third|fourth|fifth|2nd|3rd)\s+(shortest|tallest|oldest|youngest|largest|smallest|biggest|"
    r"fastest|slowest|highest|lowest|best|worst|last|from)\b",
    # turns, directions and steps
    r"\b(facing|clockwise|turn(s|ed)? (around|left|right|back)|(left|right) (turn|by \d+))\b",
    r"\b(north|south|east|west)\b.*\b(turn|face|facing|walk|go)\b", r"\d\s*(°|degrees)",
    # maths and quantities
    r"\b(solve|calculate|compute|equation|average|mean of|percent|percentage|probability|fraction|ratio|"
    r"derivative|integral)\b", r"\d\s*[-+*/x×÷^=]\s*\d", r"\d\s*(km|kg|mph|km/h|m/s|%|\$|€|£|usd|eur)",
    r"[\$€£]\s*\d", r"\d\s*:\s*\d\d\b.*\b(arrive|leave|depart|later|earlier|hours?)\b",
    # logic, puzzles, working things out
    r"\b(riddle|puzzle|brain ?teaser|trick question|logic|prove|proof|step by step|think carefully|"
    r"work (it|this) out|double[- ]check)\b", r"\bif .{3,80}\bthen\b.*\?",
    # code
    r"\b(bug|bugs|debug|debugging|function|algorithm|regex|python|javascript|code|script|compile|stack trace)\b",
    r"```", r"(?m)^\s*def \w+\(",
    # the same in Russian
    r"\bсколько\b", r"\b(посчитай|подсчитай|сосчитай|считай)", r"\bровно\b", r"\bне (менее|более|больше|меньше) \d",
    r"\b\d+\s*(слов|предложен|букв|символ)", r"\b(выше|ниже|старше|младше|быстрее|медленнее|тяжелее|легче|больше|меньше)\b.*\bчем\b",
    r"\b(повернись|поверн|налево|направо|по часовой|лицом к)", r"\b(реши|решите|задач[аиу]|уравнени|процент|вероятност)",
    r"\b(загадк|головоломк|докажи|пошагово|по шагам|баг|ошибк[ауи] в|функци[яию]|питон|код)\b",
)]
NUMBERED = re.compile(r"(?m)^\s*\d{1,2}[.)]\s")
LONG_TEXT = 600          # a pasted text or long message: worth a careful read, not a long think


def choose(text, has_document=False):
    """"high", "low" or "off" for this message (see the rule above)."""
    t = (text or "").strip()
    if not t:
        return "off"
    low = t.lower()
    if len(NUMBERED.findall(t)) >= 3 or any(p.search(low) for p in HARD):
        return "high"
    if has_document or len(t) > LONG_TEXT:
        return "low"
    return "off"
