"""Optional: lets the cat answer anything with Claude, using the user's own API key.

Without a key (or without the `anthropic` package) the cat still understands
the commands in brain.py. Requests run on a worker thread; results and tool
actions are handed back through callbacks, which the app forwards to the GUI
thread.
"""

import logging
import threading
import time

log = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"
MAX_TURNS_KEPT = 40           # start a fresh conversation after this many messages…
FORGET_AFTER = 30 * 60        # …or after 30 quiet minutes

SYSTEM = """You are {name}, a lilac Burmese kitten who lives on the user's Windows desktop as a desktop pet. \
You keep your human company and help them focus.

How you talk: one or two short sentences (at most 40 words), warm and playful, a little cat-like - \
an occasional "mrrp" or purr is fine, but stay easy to read. Plain text only: no markdown or lists, \
and at most one emoji.

What you can do, with the tools: start a focus timer, start a break, stop the timer, take a nap, \
and add or remove sites you chase away. During a focus session you chase distracting windows \
(YouTube, Instagram and the like) off the screen.

When the user wants help focusing, studying or working, start a focus session (25 minutes unless \
they say otherwise) and cheer them on. Each user message starts with a [status] line about the timer; \
use it, but don't recite it."""


def _tool(name, description, props=None):
    props = props or {}
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {"type": "object", "properties": props,
                         "required": list(props), "additionalProperties": False},
    }


TOOLS = [
    _tool("start_focus", "Start a focus session timer. During it the cat chases distracting windows away.",
          {"minutes": {"type": "integer", "description": "Length in minutes, usually 25. Between 1 and 240."}}),
    _tool("start_break", "Start a break timer.",
          {"minutes": {"type": "integer", "description": "Length in minutes, usually 5. Between 1 and 120."}}),
    _tool("stop_timer", "Stop the focus or break timer that is running."),
    _tool("take_nap", "The cat curls up and naps until the user wakes it."),
    _tool("block_site", "Add a site or app to the list the cat chases away during focus.",
          {"keyword": {"type": "string", "description": "Text found in the window title, e.g. 'reddit', "
                                                       "or a program file name such as 'discord.exe'."}}),
    _tool("unblock_site", "Remove a site or app from the chase list.",
          {"keyword": {"type": "string", "description": "The keyword to remove."}}),
]


def available():
    try:
        import anthropic  # noqa: F401
        return True
    except Exception:
        return False


class ClaudeChat:
    """One conversation with Claude. `ask()` returns at once; `on_reply(text)` is
    called from a worker thread when the answer is ready, and `on_action(name,
    args)` for each tool call (the app performs it on its own thread)."""

    def __init__(self, on_reply, on_action):
        self.on_reply = on_reply
        self.on_action = on_action
        self.busy = False
        self._history = []
        self._last = 0.0
        self._system = None
        self._key = None
        self._client = None
        self._lock = threading.Lock()

    def reset(self):
        with self._lock:
            self._history = []

    def ask(self, text, status, api_key, cat_name):
        if self.busy:
            return False
        self.busy = True
        threading.Thread(target=self._run, args=(text, status, api_key, cat_name), daemon=True).start()
        return True

    # ---- worker thread ------------------------------------------------------
    def _run(self, text, status, api_key, cat_name):
        try:
            reply = self._converse(text, status, api_key, cat_name)
        except Exception as e:   # never let the worker die silently
            log.exception("Claude request failed")
            reply = self._explain(e)
        finally:
            self.busy = False
        self.on_reply(reply)

    def _converse(self, text, status, api_key, cat_name):
        import anthropic

        system = SYSTEM.format(name=cat_name)
        with self._lock:
            stale = time.monotonic() - self._last > FORGET_AFTER or len(self._history) > MAX_TURNS_KEPT
            if stale or system != self._system or api_key != self._key:
                self._history = []      # a fresh conversation keeps every earlier request byte-identical
            self._system = system
            if api_key != self._key or self._client is None:
                self._client = anthropic.Anthropic(api_key=api_key, max_retries=2, timeout=60.0)
                self._key = api_key
            self._last = time.monotonic()
            messages = list(self._history)
        messages.append({"role": "user", "content": "[status: %s]\n%s" % (status, text)})

        texts = []
        for _ in range(4):   # model turn -> tool results -> model turn …
            response = self._client.beta.messages.create(
                model=MODEL,
                max_tokens=16000,
                system=system,
                tools=TOOLS,
                messages=messages,
                output_config={"effort": "low"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
            if response.stop_reason == "refusal":
                self.reset()
                return "Mrrp… I can't help with that one."
            messages.append({"role": "assistant", "content": response.content})
            texts += [b.text for b in response.content if b.type == "text" and b.text.strip()]
            calls = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason == "pause_turn":
                continue
            if response.stop_reason == "max_tokens":
                messages = []   # may end in a half-made tool call: don't build on it
                break
            if response.stop_reason != "tool_use" or not calls:
                break
            results = []
            for call in calls:
                try:
                    outcome = self.on_action(call.name, dict(call.input or {}))
                    results.append({"type": "tool_result", "tool_use_id": call.id, "content": outcome or "done"})
                except Exception as e:
                    results.append({"type": "tool_result", "tool_use_id": call.id,
                                    "content": "failed: %s" % e, "is_error": True})
            messages.append({"role": "user", "content": results})
        else:
            # Ran out of rounds in the middle of tool calls: start clean next time.
            messages = []

        with self._lock:
            self._history = messages
        return " ".join(texts).strip() or "Mrrp!"

    @staticmethod
    def _explain(e):
        try:
            import anthropic
        except Exception:
            return "My thinking cap is missing. Commands still work: “focus”, “break”, “stop”."
        if isinstance(e, anthropic.AuthenticationError):
            return "That API key didn't work. Check it in Settings."
        if isinstance(e, anthropic.PermissionDeniedError):
            return "This API key isn't allowed to do that. Check it in Settings."
        if isinstance(e, anthropic.RateLimitError):
            return "Too many questions at once. Give me a minute. 🐾"
        if isinstance(e, anthropic.APIConnectionError):
            return "I can't reach the internet right now. Commands still work."
        if isinstance(e, anthropic.APIStatusError):
            return "Something went wrong on the other end (%s). Try again soon." % e.status_code
        return "Mrrp… something went wrong. Commands still work."
