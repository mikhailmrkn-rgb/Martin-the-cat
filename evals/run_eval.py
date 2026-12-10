"""Runs the test against Martin's real assistant (the same code the app uses) and grades it.

    python -m evals.run_eval                      # the model chosen in Martin's settings
    python -m evals.run_eval --model qwen4-35b-a3b --runs 3

It sends the 12-task test as ONE message in a fresh conversation, each variant question as its own fresh
conversation, and checks that casual chat stays quick (no thinking). Exit code 0 only if every run scored 20/20
and every variant passed.

The model must already be installed (Martin: Settings -> AI -> Set up...). Tools run for real when they only compute
(count, calculate...) and merely describe what they would do otherwise, so the test never touches the PC; the web
search is answered with "no results" so the test also works offline. The Python function written for task 7 is run
in a separate process with a time limit.
"""

import argparse
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evals import graders, questions                  # noqa: E402

ROUTER_CHECK = "Hi Martin! Say hello in one short sentence."


class Reply:
    def __init__(self, answer="", seconds=0.0, tools=(), think_chars=0, error=None, info=None, calls=()):
        self.answer, self.seconds, self.tools = answer, seconds, list(tools)
        self.think_chars, self.error, self.info = think_chars, error, info or {}
        self.calls = list(calls)             # [(tool name, arguments)] in the order they were made


class AssistantAsker:
    """Asks Martin's assistant one question in a fresh conversation."""

    def __init__(self, settings):
        from martin.ai import tools
        from martin.ai.agent import Assistant
        self.tools_mod = tools
        self.settings = settings
        self.ctx = tools.ToolContext()
        self.ctx.dry_run = True               # tools that would change something only say what they would do
        self.assistant = Assistant(self._execute, self._emit)
        self._done = threading.Event()
        self._answer, self._error, self._calls = "", None, []
        self._args = []

    def _execute(self, name, args):
        self._calls.append(name)
        self._args.append((name, args))
        if name == "web_search":
            return "No results found."
        return self.tools_mod.execute(name, args, self.ctx)

    def _emit(self, kind, data):
        if kind == "done":
            self._answer = data
            self._done.set()
        elif kind == "error":
            self._error = data
            self._done.set()

    def _think_chars(self):
        server = self.assistant.server
        return getattr(server, "reasoning_chars", 0) if server is not None else 0

    def ask(self, text, timeout):
        self.assistant.reset()
        for _ in range(100):                   # the previous question may still be finishing
            if not self.assistant.busy:
                break
            time.sleep(0.1)
        self._done.clear()
        self._answer, self._error, self._calls, self._args = "", None, [], []
        before = self._think_chars()
        t0 = time.monotonic()
        if not self.assistant.ask(text, self.settings):
            return Reply(error="the assistant is busy")
        if not self._done.wait(timeout):
            self.assistant.stop_generating()
            self._error = "no answer within %d s" % timeout
        info = dict(getattr(self.assistant, "last_turn", None) or {})
        return Reply(self._answer, time.monotonic() - t0, self._calls, self._think_chars() - before,
                     self._error, info, self._args)

    def close(self):
        self.assistant.shutdown()


# ---- one run ------------------------------------------------------------------------------------------------
def show_reply(r, say, label):
    """The whole reply and what led to it, for reading a failed run."""
    say("    --- %s: %.0f s, thinking %d chars, level %s%s ---" % (
        label, r.seconds, r.think_chars, r.info.get("level", "?"), ", looked again" if r.info.get("rechecked") else ""))
    for name, args in r.calls:
        say("    tool %s %s" % (name, json.dumps(args, ensure_ascii=False)[:300]))
    for line in (r.answer or "(no answer)").splitlines() or [""]:
        say("    | " + line)
    say("    --- end ---")


def run_once(asker, timeout, only=("main", "variants", "router"), say=print, show=False):
    out = {}
    if "main" in only:
        r = asker.ask(questions.MAIN_TEST, timeout)
        g = graders.grade_main(r.answer) if not r.error else graders.grade_main("")
        out["main"] = {"total": g["total"], "scores": {str(k): list(v) for k, v in g["scores"].items()},
                       "ratings": g["ratings"], "wrong_but_sure": g["wrong_but_sure"],
                       "wrong_counts": g["wrong_counts"], "reply": r.answer,
                       "seconds": r.seconds, "tools": r.tools, "think_chars": r.think_chars, "error": r.error,
                       "info": r.info}
        say("  main test: %d/%d  (%.0f s, thinking %d chars, tools: %s)" % (
            g["total"], graders.TOTAL, r.seconds, r.think_chars, ", ".join(r.tools) or "none"))
        if r.error:
            say("    ERROR: %s" % r.error)
        if show:
            show_reply(r, say, "main test reply")
        for n, (pts, mx, note) in g["scores"].items():
            if pts < mx:
                say("    FAILED  Q%-2d %d/%d  (%s)" % (n, pts, mx, note))
        for n in g["wrong_but_sure"]:
            say("    WARNING Q%d is wrong or incomplete but was rated %d/10" % (n, g["ratings"][n]))
        for problem in g["wrong_counts"]:
            say("    WARNING %s (a count it stated without checking)" % problem)
    if "variants" in only:
        out["variants"] = []
        for vid, question, expected, kind in questions.VARIANTS:
            r = asker.ask(question, timeout)
            ok, note = graders.grade_variant(vid, kind, expected, r.answer) if not r.error else (False, r.error)
            out["variants"].append({"id": vid, "passed": ok, "note": note, "reply": r.answer, "seconds": r.seconds,
                                    "tools": r.tools, "think_chars": r.think_chars, "error": r.error})
            say("  %s: %s  (%.0f s; tools: %s)  expected %s" % (vid, "PASS" if ok else "FAIL", r.seconds,
                                                              ", ".join(r.tools) or "none", expected))
            if show:
                show_reply(r, say, vid + " reply")
            elif not ok:
                say("      answer: %s" % " ".join((r.answer or "").split())[:200])
    if "router" in only:
        r = asker.ask(ROUTER_CHECK, timeout)
        ok = not r.error and bool(r.answer.strip()) and r.think_chars == 0
        out["router"] = {"passed": ok, "reply": r.answer, "seconds": r.seconds, "think_chars": r.think_chars,
                         "error": r.error}
        say("  casual chat: %s  (%.0f s, thinking %d chars; it should not think)" % (
            "PASS" if ok else "FAIL", r.seconds, r.think_chars))
        if show:
            show_reply(r, say, "casual reply")
    return out


def summarize(runs, say=print):
    """Prints the summary and returns True if everything passed in every run."""
    mains = [r["main"] for r in runs if "main" in r]
    variants = [v for r in runs for v in r.get("variants", [])]
    times = [m["seconds"] for m in mains] + [v["seconds"] for v in variants]
    ok = True
    say("")
    say("=== Summary over %d run(s) ===" % len(runs))
    if mains:
        scores = [m["total"] for m in mains]
        say("main test scores: %s  (out of %d)" % (", ".join(str(s) for s in scores), graders.TOTAL))
        ok = ok and all(s == graders.TOTAL for s in scores)
        failed = sorted({n for m in mains for n, (p, mx, _) in ((int(k), v) for k, v in m["scores"].items()) if p < mx})
        say("questions that failed in at least one run: %s" % (", ".join("Q%d" % n for n in failed) or "none"))
        sure = sorted({n for m in mains for n in m["wrong_but_sure"]})
        say("wrong answers rated 9-10 in at least one run: %s" % (", ".join("Q%d" % n for n in sure) or "none"))
        say("main test time: %s" % ", ".join("%.0f s" % m["seconds"] for m in mains))
    if variants:
        passed = sum(1 for v in variants if v["passed"])
        say("variants passed: %d of %d%s" % (passed, len(variants), "" if passed == len(variants) else
                                             "  (failed: %s)" % ", ".join(sorted({v["id"] for v in variants if not v["passed"]}))))
        ok = ok and passed == len(variants)
    routers = [r["router"] for r in runs if "router" in r]
    if routers:
        say("casual chat stayed quick (no thinking): %d of %d" % (sum(1 for r in routers if r["passed"]), len(routers)))
        ok = ok and all(r["passed"] for r in routers)
    if times:
        say("average response time: %.0f s per question" % (sum(times) / len(times)))
    say("RESULT: %s" % ("PASS" if ok else "NOT YET"))
    return ok


def settings_from_args(args):
    from martin import config
    from martin.ai import models
    saved = config.Config()
    key = args.model or saved.data.get("model") or models.DEFAULT_MODEL
    if key not in models.MODELS:
        sys.exit("Unknown model %r. Choose one of: %s" % (key, ", ".join(models.MODELS)))
    settings = {"brain": "local", "model": key, "use_gpu": not args.cpu,
                "variant": saved.data.get("llama_variant") or None, "api_key": "", "cat_name": "Martin",
                "status": "not running"}
    if args.thinking:
        settings["thinking"] = args.thinking
    if args.recheck:
        settings["recheck"] = args.recheck
    return settings


def main(argv=None, asker=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", help="model key (default: the one chosen in Martin's settings)")
    ap.add_argument("--runs", type=int, default=1, help="how many times to repeat everything (3 for a release check)")
    ap.add_argument("--only", default="main,variants,router", help="comma list of: main, variants, router")
    ap.add_argument("--cpu", action="store_true", help="don't use the graphics card")
    ap.add_argument("--timeout", type=int, default=7200, help="seconds to wait for one answer")
    ap.add_argument("--thinking", choices=["auto", "off", "low", "high", "xhigh"],
                    help="force a thinking level instead of letting Martin choose")
    ap.add_argument("--recheck", choices=["on", "off"],
                    help="off: don't look again at answers the model rated 4 to 7 out of 10 (to measure its effect)")
    ap.add_argument("--json", help="write every answer and score to this file")
    ap.add_argument("--show", action="store_true", help="print every reply in full, with the tools it used")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    only = tuple(x.strip() for x in args.only.split(",") if x.strip())
    own = asker is None
    if own:
        from martin.ai import models
        settings = settings_from_args(args)
        if not models.model_installed(settings["model"]):
            sys.exit("The model %r isn't downloaded yet. Open Martin's Settings -> AI -> Set up... first." % settings["model"])
        print("Model: %s (%s)" % (settings["model"], models.spec(settings["model"], "label", "")), flush=True)
        asker = AssistantAsker(settings)
    runs = []
    try:
        for i in range(1, args.runs + 1):
            print("--- run %d of %d ---" % (i, args.runs), flush=True)
            runs.append(run_once(asker, args.timeout, only, say=lambda s: print(s, flush=True), show=args.show))
    finally:
        if own:
            asker.close()
    ok = summarize(runs)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"model": getattr(asker, "settings", {}).get("model"), "runs": runs}, f, indent=1, ensure_ascii=False)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
