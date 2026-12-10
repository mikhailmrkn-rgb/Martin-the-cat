"""How hard the local model thinks.

Qwen models can think before they answer. Thinking is what makes them count, track steps and check their own work
instead of guessing, but it is slow, so Martin decides per question how much of it to use.

Levels: "off", "low", "high" (and "xhigh" for the models that have it).
- Qwen4's chat template takes the level itself ("Reasoning effort is set to high.") and refuses settings that
  contradict each other (enable_thinking=false with an effort other than off), so a level always goes in as one
  consistent pair.
- The Qwen3.5 models only have a switch: thinking on or off.
"""

from . import models

LEVELS = ("off", "low", "high", "xhigh")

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
    """The level the model can really do: one without thinking is always "off"; one with only a switch has no
    "low" or "xhigh"."""
    mode = models.spec(model_key, "thinking")
    if level not in LEVELS or mode not in ("effort", "switch"):
        return "off"
    if mode == "switch" and level != "off":
        return "high"
    return level


def reply_tokens(level, context):
    """How many tokens a reply at this level may use: never more than half of the model's memory."""
    return min(REPLY_TOKENS.get(level, 4096), context // 2)
