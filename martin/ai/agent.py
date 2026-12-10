"""The assistant: sends what the user typed to the model, runs the tools the model
asks for, and loops until the model has an answer.

Two brains share the same tools:
- "local": a Qwen model on this PC via llama-server (default; private, free, offline)
- "claude": Claude, with the user's own API key (optional)

Everything here runs on a worker thread. `emit(kind, data)` reports progress:
"status" (short text), "delta" (the answer so far), "tool" ((name, args)),
"done" (final answer) and "error" (message).
"""

import base64
import datetime as _dt
import io
import json
import logging
import mimetypes
import os
import re
import threading
import time

from . import models, office, thinking, tools
from .server import LocalServer, ServerError

log = logging.getLogger(__name__)
MAX_STEPS = 8                  # tool rounds for one question with Claude
LOCAL_STEPS = 16               # ... with the local model: a message with 12 tasks can use a tool for several of them
KEEP_BEFORE_TOOLS = 120        # text longer than this, written before a tool call, belongs to the answer
KEEP_MESSAGES = 24
FORGET_AFTER = 30 * 60
IMAGE_SIDE = 1600              # pictures are shrunk to this many pixels (long side) before the AI sees them
IMAGE_TOKENS = 1500            # roughly what one picture costs the local model
PREVIEW_CHARS = 4000           # how much of an attached document goes straight into the message
WORKING = {"create_file": "Writing the file…", "edit_file": "Changing the file…"}
NO_EYES = ("error: you can't see pictures right now - your picture reader isn't installed. Tell the user to "
           "open Settings, click 'Set up / change…' and tick 'Let Martin see pictures'.")

PERSONA = """You are {name}, a playful lilac Burmese kitten who lives on the user's Windows desktop - \
and also a capable personal assistant. You answer questions and you DO things on this PC with your tools.

How to work:
- When the user asks you to do something on the computer, call the tool that does it. Don't explain how - do it.
- Never say you did something unless a tool result says it worked. If a tool fails, say so briefly.
- After using a tool, tell the user in words what you did or found (for a file: its name and where it is). \
Never answer with just a sound. Write your answer after the last tool result, in one complete message that \
covers everything the user asked.
- For current facts, news, prices or anything you're unsure about, use web_search and answer from the results.
- When the user asks you to search for, google or look something up for them, use search_in_browser.
- To draw, paint or make a picture, call generate_image with a detailed prompt in English (translate it if the \
user wrote in another language), then say in one short sentence what you drew.
- For arithmetic use calculate. For the weather use get_weather. Never count letters or words in your head: use count_chars and count_words, and trust their numbers.
- To make a document, spreadsheet, presentation or other file, call create_file with the complete content. \
To change an existing file, call edit_file; read it first if its content isn't in the conversation yet.
- Files the user attaches are listed in their message with their content; attached pictures are shown to you. \
view_image looks at a picture file and look_at_screen at the screen.
- For questions or maths in a picture: read every question carefully, then answer each one, numbered, with a \
short working. Use calculate for arithmetic you're not sure of.
- Careful questions (counting, putting things in order, turns and directions, times, maths, riddles): work step \
by step and write down each step (the list in order, the way you face after each turn...). Before you reply, \
re-read the question and check that your final answer agrees with your working; if it doesn't, fix the answer. \
Then state the final answer clearly.
- When a text must follow rules (an exact number of words or sentences, a first letter, words to avoid): write a \
draft, check it with count_words, rewrite it until every rule holds, and reply with only the final text.
- When asked how sure you are, give each answer a number from 1 to 10. Use 9 or 10 only for an answer that a tool \
or a second check confirmed. An answer you only reasoned out is at most 8, a fact you can't check at most 6. If \
you don't recognise something (a book, a person, an event), say so plainly and never make up what it is about.
- Keep answers short: one to three sentences, unless the user asks for detail, a list or the answers to questions.
- Plain text only, no markdown headings or tables.
- Always reply in the language the user wrote in.
- A little cat charm (an occasional "mrrp") is welcome, but be useful first."""

LOCAL_SYSTEM = PERSONA + "\n\nRight now: {now}. Timer: {status}."

# Step 5: a second look at an answer to a hard question, with no tools. The model checks the draft against the
# question as if somebody else had written it; what the tools returned stays exact.
VERIFY = """Another assistant wrote a draft answer to a question. Check it before it is shown.
Do the checking yourself from the question, do not trust the draft:
- Redo every count, sum, comparison, ordering and turn step by step from the facts in the question.
- Check each rule in the question one at a time (number of sentences or words, first letters, banned words).
- Check that any code really works, also for an empty list and for equal values.
- Anything a tool returned (listed below) is exact: keep it.
If the draft is completely right, reply with it unchanged. If something is wrong, reply with the corrected \
answer. Reply with only the final answer, in the same format as the draft (same numbering and tone), and do not \
mention this check.
If the draft rates how sure it is: 9 or 10 only for an answer you have just re-checked and found right, at most 8 \
for one that was only reasoned out, at most 6 for a fact nobody can check here, and lower still for an answer \
you had to correct.

QUESTION:
{question}
{tools}
DRAFT ANSWER:
{answer}"""


def strip_think(text):
    text = text or ""
    if "</think>" in text and "<think>" not in text:       # the template opened it: the thinking has no start tag
        text = text.split("</think>")[-1]
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    if "<think>" in text:              # still thinking: show nothing of it
        text = text.split("<think>")[0]
    return text.strip()


def _tool_notes(turn):
    """What the tools returned in this turn, as text for the checker (it has no tools of its own)."""
    asked, lines = {}, []
    for m in turn:
        for c in m.get("tool_calls") or []:
            asked[c["id"]] = "%s %s" % (c["function"]["name"], c["function"]["arguments"])
        if m.get("role") == "tool":
            lines.append("- %s -> %s" % (asked.get(m.get("tool_call_id"), "a tool"),
                                          " ".join(str(m.get("content", "")).split())[:600]))
    return ("\nWhat the tools returned:\n" + "\n".join(lines[-8:]) + "\n") if lines else ""


def _join(kept, text):
    """What the user reads: the substantial text written before a tool call, then the text after it (unless the
    model wrote the whole answer again after the call)."""
    text = text or ""
    if not kept:
        return text
    probe = kept.strip()[:60]
    if probe and probe in text:
        return text
    return (kept.rstrip() + "\n\n" + text).strip() if text else kept.strip()


def _trim(history):
    history = history[-KEEP_MESSAGES:]
    while history and history[0].get("role") != "user":
        history.pop(0)
    return _forget_old_pictures(history)


# ---- attachments and pictures ------------------------------------------------------------------
def is_image(path):
    return os.path.splitext(path)[1].lower() in tools.IMAGE_EXT


def encode_image(path, max_side=IMAGE_SIDE):
    """-> (mime type, base64 text). Shrinks big pictures and turns them upright."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        Image = None
    if Image is not None:
        try:
            with Image.open(path) as im:
                im = ImageOps.exif_transpose(im)
                im.thumbnail((max_side, max_side))
                if im.mode in ("RGBA", "LA", "P"):
                    im = im.convert("RGBA")
                    flat = Image.new("RGB", im.size, "white")
                    flat.paste(im, mask=im.getchannel("A"))
                    im = flat
                buf = io.BytesIO()
                im.convert("RGB").save(buf, "JPEG", quality=90)
                return "image/jpeg", base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            log.exception("couldn't shrink %s", path)
    with open(path, "rb") as f:
        data = f.read()
    return mimetypes.guess_type(path)[0] or "image/png", base64.b64encode(data).decode("ascii")


def describe_attachments(paths, can_see=True):
    """-> (text to put before the user's message, [picture paths to show the model])"""
    notes, pictures = [], []
    budget = 2 * PREVIEW_CHARS
    for path in paths:
        name = os.path.basename(path)
        if not os.path.isfile(path):
            notes.append("[Attached %s - but the file is gone]" % path)
        elif is_image(path):
            if can_see:
                pictures.append(path)
                notes.append("[Attached picture: %s]" % path)
            else:
                notes.append("[Attached picture: %s - %s]" % (path, NO_EYES[7:]))
        else:
            kind = office.KINDS.get(office.ext_of(path), (office.ext_of(path) or "a").upper() + " file")
            try:
                text = office.read(path).strip()
            except Exception as e:
                text = "(couldn't read it: %s)" % e
            cut = max(500, min(PREVIEW_CHARS, budget))
            if len(text) > cut:
                text = text[:cut] + "\n…(more - read_file shows the rest)"
            budget -= len(text)
            notes.append("[Attached %s: %s]\n%s\n[end of %s]" % (kind, path, text, name))
    return "\n\n".join(notes), pictures


def _has_pictures(content):
    if not isinstance(content, list):
        return False
    for part in content:
        if isinstance(part, dict) and (part.get("type") in ("image_url", "image") or
                                       (part.get("type") == "tool_result" and _has_pictures(part.get("content")))):
            return True
    return False


def _forget_old_pictures(history, keep=1):
    """Pictures stay in the conversation for the last `keep` messages that had them; older ones
    become a short note (each picture costs a lot of the model's memory)."""
    seen, out = 0, []
    for msg in reversed(history):
        if _has_pictures(msg.get("content")):
            seen += 1
            if seen > keep:
                msg = dict(msg, content=_without_pictures(msg["content"]))
        out.append(msg)
    return list(reversed(out))


def _without_pictures(content):
    parts = []
    for part in content:
        if isinstance(part, dict) and part.get("type") in ("image_url", "image"):
            parts.append({"type": "text", "text": "[a picture you saw earlier]"})
        elif isinstance(part, dict) and part.get("type") == "tool_result" and isinstance(part.get("content"), list):
            parts.append(dict(part, content=_without_pictures(part["content"])))
        else:
            parts.append(part)
    return parts


def _openai_pictures(paths):
    return [{"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % encode_image(p)}} for p in paths]


def _claude_pictures(paths):
    out = []
    for p in paths:
        mime, data = encode_image(p)
        out.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}})
    return out


def _tokens(messages):
    n = 0
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") in ("image_url", "image"):
                    n += IMAGE_TOKENS
                else:
                    n += len(json.dumps(part, ensure_ascii=False)) // 3
        else:
            n += len(str(content or "")) // 3
        n += len(json.dumps(m.get("tool_calls", ""), ensure_ascii=False)) // 3 + 4
    return n


def _fit(history, new, budget):
    """Drops the oldest messages until the conversation fits in the model's memory."""
    history = list(history)
    while history and _tokens(history + new) > budget:
        history.pop(0)
        while history and history[0].get("role") != "user":
            history.pop(0)
    return history


class Assistant:
    def __init__(self, executor, emit):
        self.executor = executor      # executor(name, args) -> result text (thread-safe)
        self.emit = emit
        self.busy = False
        self.server = None
        self.cancel = threading.Event()
        self._history = []
        self._claude = None           # (client, key)
        self._claude_history = []
        self._claude_system = None
        self._last = 0.0
        self.last_turn = {}
        self._lock = threading.Lock()

    # ---- control ------------------------------------------------------------------
    def ask(self, text, settings, attachments=()):
        """settings: brain, model, use_gpu, api_key, cat_name, status. attachments: file paths
        the user added to the message. False if still busy."""
        if self.busy:
            return False
        self.busy = True
        self.cancel.clear()
        threading.Thread(target=self._run, args=(text, dict(settings), list(attachments)), daemon=True).start()
        return True

    def reset(self):
        with self._lock:
            self._history = []
            self._claude_history = []

    def stop_generating(self):
        self.cancel.set()

    def tick(self, idle_unload_minutes=20):
        """Call now and then: unloads the model after a while without questions."""
        if self.server is not None and not self.busy:
            self.server.stop_if_idle(idle_unload_minutes * 60)

    def shutdown(self):
        if self.server is not None:
            self.server.stop()

    def warm_up(self, settings):
        """Loads the local model in the background, so the first answer is quick."""
        if settings.get("brain") != "local" or not models.ready(settings["model"], settings.get("variant")):
            return
        threading.Thread(target=lambda: self._safe(lambda: self._local_server(settings)), daemon=True).start()

    @staticmethod
    def _safe(fn):
        try:
            fn()
        except Exception:
            log.exception("background start failed")

    # ---- the loop -----------------------------------------------------------------------
    def _run(self, text, settings, attachments=()):
        try:
            if time.monotonic() - self._last > FORGET_AFTER:
                self.reset()
            self._last = time.monotonic()
            if settings.get("brain") == "claude":
                answer = self._ask_claude(text, settings, attachments)
            else:
                answer = self._ask_local(text, settings, attachments)
            self.emit("done", answer or "Mrrp?")
        except ServerError as e:
            log.warning("local AI error: %s", e)
            self.emit("error", str(e))
        except Exception as e:
            log.exception("assistant failed")
            self.emit("error", self._explain(e))
        finally:
            self.busy = False

    def _local_server(self, settings):
        key, gpu = settings["model"], settings.get("use_gpu", True)
        s = self.server
        new_eyes = s is not None and s.running() and not s.had_eyes and models.vision_installed(key)
        if s is None or s.model_key != key or s.use_gpu != gpu or new_eyes:   # (restart to use new eyes)
            if s is not None:
                s.stop()
            self.server = s = LocalServer(key, gpu, settings.get("variant"))
        s.ensure_started(status=lambda t: self.emit("status", t))
        return s

    def _ask_local(self, text, settings, attachments=()):
        server = self._local_server(settings)
        system = LOCAL_SYSTEM.format(name=settings.get("cat_name", "Martin"),
                                     now=_dt.datetime.now().strftime("%A %d %B %Y, %H:%M"),
                                     status=settings.get("status", "not running"))
        with self._lock:
            history = list(self._history)
        new = [{"role": "user", "content": self._user_content(text, attachments, server.vision, _openai_pictures)}]
        schemas = tools.openai_schemas()
        key = settings["model"]
        level = thinking.effective(key, self._level(text, settings, attachments))
        context = models.context_for(key)
        budget = context - thinking.reply_tokens(level, context) - len(json.dumps(schemas)) // 3 - len(system) // 3
        answer = ""
        kept = ""         # what was written before a tool call, when it was a real piece of the answer
        finished = False
        self._rushed = False        # set when thinking ran out of room and the answer came without it
        for _ in range(LOCAL_STEPS):
            history = _fit(history, new, budget)
            messages = [{"role": "system", "content": system}] + history + new
            content, calls = self._chat(server, messages, schemas, settings, level, kept)
            content = strip_think(content)
            if self.cancel.is_set():
                answer = _join(kept, content)
                break
            if not calls:
                answer = _join(kept, content)
                new.append({"role": "assistant", "content": content})
                finished = True
                break
            if len(content) > KEEP_BEFORE_TOOLS:
                kept = _join(kept, content)
            new.append({"role": "assistant", "content": content,
                        "tool_calls": [{"id": c["id"], "type": "function",
                                        "function": {"name": c["name"], "arguments": c["arguments"]}}
                                       for c in calls]})
            pictures = []
            for c in calls:
                result = self._call(c["name"], c["arguments"])
                if getattr(result, "images", None):
                    if server.vision:
                        pictures += result.images
                    else:
                        result = NO_EYES
                new.append({"role": "tool", "tool_call_id": c["id"], "content": str(result)})
            if pictures:   # tool results can only be text: the pictures follow as a message of their own
                new.append({"role": "user", "content": _openai_pictures(pictures) + [
                    {"type": "text", "text": "(This is what the tool showed: %s)" %
                     ", ".join(os.path.basename(p) for p in pictures)}]})
        else:       # out of tool rounds: ask once, without tools, for the answer from what the tools returned
            history = _fit(history, new, budget)
            messages = [{"role": "system", "content": system}] + history + new
            answer = self._last_word(server, messages, settings, level, kept) or \
                "I got a bit tangled up there. Could you say that another way?"
            if not answer.startswith("I got a bit tangled"):
                new.append({"role": "assistant", "content": answer})
                finished = True
        cut = (getattr(server, "last_call", None) or {}).get("finish") == "length"
        if finished and answer and level in thinking.CHECKED and not (self.cancel.is_set() or self._rushed or cut):
            checked = self._verified(server, level, text, answer, new)
            if checked != answer:
                answer = checked
                new[-1]["content"] = answer     # the history keeps what the user was shown
        self.last_turn = {"level": level}       # what the last question got (the eval and the logs read it)
        with self._lock:
            self._history = _trim(history + new)
        return answer

    def _last_word(self, server, messages, settings, level, kept):
        """The model kept calling tools until it ran out of rounds: one more call, with no tools, tells it to
        answer now. Returns "" if that fails too."""
        self.emit("status", "Putting my answer together…")
        messages = messages + [{"role": "user", "content": "(You have used enough tools. Now write the complete "
                                "final answer to everything I asked, using what the tools returned.)"}]
        try:
            content, _calls = self._chat(server, messages, None, settings, level, kept)
        except (ServerError, OSError) as e:
            log.warning("no final answer after the last tool round: %s", e)
            return ""
        return _join(kept, strip_think(content)) if not self.cancel.is_set() else ""

    def _verified(self, server, level, question, draft, turn):
        """Step 5: one more call, without tools, that checks the draft against the question and returns the
        draft unchanged or corrected. Anything odd (an error, no room left, a reply far shorter than the draft)
        keeps the draft, so checking can only help, never lose an answer."""
        self.emit("status", "Double-checking my answer…")
        prompt = VERIFY.format(question=question.strip()[:6000], tools=_tool_notes(turn), answer=draft)
        try:
            content, _calls = server.chat([{"role": "user", "content": prompt}], None, cancel=self.cancel,
                                          thinking=level, on_think=lambda: self.emit("status", "Double-checking…"))
        except (ServerError, OSError) as e:
            log.warning("could not double-check the answer: %s", e)
            return draft
        checked = strip_think(content)
        last = getattr(server, "last_call", None) or {}
        if self.cancel.is_set() or not checked or last.get("finish") == "length":
            return draft
        if len(draft) > 200 and len(checked) < 0.4 * len(draft):
            log.warning("the check came back much shorter than the draft; keeping the draft")
            return draft
        return checked

    def _level(self, text, settings, attachments=()):
        """How hard to think about this question (see thinking.py)."""
        forced = settings.get("thinking")
        if forced in thinking.LEVELS:
            return forced                 # (the eval and the tests force a level; "auto" or nothing: choose)
        return thinking.choose(text, has_document=any(not is_image(p) for p in attachments))

    def _chat(self, server, messages, schemas, settings, level, kept=""):
        """One call to the local model. If it ran out of room while still thinking (so it said nothing at
        all), it is asked again without thinking, so the user always gets an answer."""
        def ask(lvl):
            return server.chat(messages, schemas, cancel=self.cancel, sampling=settings.get("sampling"), thinking=lvl,
                               on_think=lambda: self.emit("status", "Thinking hard…"),
                               on_text=lambda t: self.emit("delta", _join(kept, strip_think(t))),
                               on_call=lambda name: name in WORKING and self.emit("status", WORKING[name]))
        content, calls = ask(level)
        last = getattr(server, "last_call", None) or {}
        if level != "off" and not calls and not strip_think(content) and last.get("finish") == "length" \
                and not self.cancel.is_set():
            log.warning("thinking used up all %s tokens without an answer; asking again without it", last)
            self.emit("status", "That took too long to think through - answering quickly…")
            self._rushed = True
            content, calls = ask("off")
        return content, calls

    @staticmethod
    def _user_content(text, attachments, can_see, pictures_fn):
        if not attachments:
            return text
        notes, pictures = describe_attachments(attachments, can_see)
        if not text.strip():
            text = "(The user sent only this.)"
        text = notes + "\n\n" + text
        return (pictures_fn(pictures) + [{"type": "text", "text": text}]) if pictures else text

    def _call(self, name, arguments):
        try:
            args = json.loads(arguments) if isinstance(arguments, str) else dict(arguments or {})
        except ValueError:
            return "error: the arguments weren't valid JSON"
        self.emit("tool", (name, args))
        return self.executor(name, args)

    # ---- Claude (optional) ------------------------------------------------------------------
    CLAUDE_MODEL = "claude-opus-5-5"

    def _ask_claude(self, text, settings, attachments=()):
        import anthropic
        key = settings["api_key"]
        system = PERSONA.format(name=settings.get("cat_name", "Martin"))
        with self._lock:
            if self._claude is None or self._claude[1] != key:
                self._claude = (anthropic.Anthropic(api_key=key, max_retries=2, timeout=90.0), key)
                self._claude_history = []
            if system != self._claude_system:
                self._claude_history = []     # a fresh conversation keeps earlier requests byte-identical
                self._claude_system = system
            client = self._claude[0]
            messages = list(self._claude_history)
        if len(messages) > 40:
            messages = []
        now = _dt.datetime.now().strftime("%A %d %B %Y, %H:%M")
        content = self._user_content(text, attachments, True, _claude_pictures)
        stamp = "[now: %s; timer: %s]\n" % (now, settings.get("status"))
        if isinstance(content, list):
            content[-1]["text"] = stamp + content[-1]["text"]
        else:
            content = stamp + content
        messages = _forget_old_pictures(messages, keep=2)
        messages.append({"role": "user", "content": content})
        texts = []
        for _ in range(MAX_STEPS):
            self.emit("status", "Thinking…")
            response = client.beta.messages.create(
                model=self.CLAUDE_MODEL, max_tokens=16000, system=system, tools=tools.anthropic_schemas(),
                messages=messages, output_config={"effort": "low"},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default")
            if response.stop_reason == "refusal":
                with self._lock:
                    self._claude_history = []
                return "Mrrp… I can't help with that one."
            messages.append({"role": "assistant", "content": response.content})
            texts += [b.text for b in response.content if b.type == "text" and b.text.strip()]
            calls = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason == "max_tokens":
                messages = []
                break
            if response.stop_reason == "pause_turn":
                continue
            if response.stop_reason != "tool_use" or not calls:
                break
            results = []
            for c in calls:
                result = self._call(c.name, dict(c.input or {}))
                pictures = getattr(result, "images", None)
                results.append({"type": "tool_result", "tool_use_id": c.id, "content": (
                    [{"type": "text", "text": str(result)}] + _claude_pictures(pictures)) if pictures else str(result)})
            messages.append({"role": "user", "content": results})
        else:
            messages = []
        with self._lock:
            self._claude_history = messages
        return " ".join(texts).strip()

    @staticmethod
    def _explain(e):
        try:
            import anthropic
            if isinstance(e, anthropic.AuthenticationError):
                return "That Claude API key didn't work. Check it in Settings."
            if isinstance(e, anthropic.RateLimitError):
                return "Too many questions at once. Give me a minute."
            if isinstance(e, anthropic.APIConnectionError):
                return "I can't reach Claude right now (offline?)."
            if isinstance(e, anthropic.APIStatusError):
                return "Claude had a problem (%s). Try again soon." % e.status_code
        except ImportError:
            pass
        return "Mrrp… something went wrong: %s" % e
