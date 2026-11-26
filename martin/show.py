"""Martin doing things on the PC the way a person would, for everyone to watch.

Instead of opening an app or a web page instantly, Martin walks to the Start
button, pounces on it, and types the app's name into Start search, or jumps up
to the browser's address bar and types the address or the search there. While he
types, a little keyboard pops up and a paw comes up from the bottom of the screen
to press the keys (see keyboard.py).

A show is a script (a generator) that runs one small step every frame on the GUI
thread. Everything it touches goes through `env` (the app; the tests use a fake),
so this file is plain Python. If something goes wrong (the Start menu doesn't
open, you click somewhere else while Martin types, you pick Martin up), the show
stops and the caller does the job the quick way instead.
"""

import logging

log = logging.getLogger(__name__)

VK_RETURN, VK_ESCAPE, VK_CONTROL = 0x0D, 0x1B, 0x11


class Fallback(Exception):
    """The show can't finish: do it the quick way."""


def typing_pace(text):
    """Seconds per key: about 7 keys a second, quicker for long text (it never takes much over 6 s)."""
    return max(0.05, min(0.14, 6.0 / max(1, len(text))))


class Show:
    def __init__(self, env, sim):
        self.env, self.sim = env, sim
        self.gen = None
        self.clock = 0.0
        self.gaze = None              # where Martin looks while he works (the keyboard)
        self.on_done = None
        self.kind = None
        self.typed = ""               # what the paw has typed so far (the self-test watches it)

    @property
    def active(self):
        return self.gen is not None

    # ---- starting and stopping -----------------------------------------------------------
    def start(self, kind, text, on_done, start_button=None):
        """kind: "start" (open an app through the Start menu) or "browser" (type an address or a
        search into the browser). on_done(result, reason) is called once: result is a short
        description of what Martin did, or None if the caller should do it the quick way."""
        if self.active:
            return False
        self.kind, self.on_done, self.typed = kind, on_done, ""
        self.start_button = start_button
        self.gen = self._start_app(text) if kind == "start" else self._browser(text)
        self.sim.playing = True
        self.sim.run = False
        if self.sim.state == "peek":           # come out from behind the taskbar first
            self.sim.peek = None
            self.sim._enter("idle", "sit")
        elif self.sim.state == "sleep":
            self.sim.wake()
        return True

    def cancel(self, reason):
        if self.active:
            self._finish(None, reason)

    def _finish(self, result, reason=""):
        gen, self.gen = self.gen, None
        if gen is not None:
            gen.close()
        self.gaze = None
        self.sim.playing = False
        self.sim.run = False
        try:
            self.env.keyboard.hide_board()
        except Exception:
            log.exception("hiding the keyboard failed")
        done, self.on_done = self.on_done, None
        if result is None:
            log.info("show %s stopped: %s", self.kind, reason)
        if done:
            done(result, reason)

    def update(self, dt):
        if self.gen is None:
            return
        self.clock += dt
        if self.sim.state == "drag":
            self._finish(None, "Martin was picked up")
            return
        try:
            next(self.gen)
        except StopIteration as e:
            self._finish(e.value or "done")
        except Fallback as e:
            self._finish(None, str(e))
        except Exception as e:
            log.exception("show failed")
            self._finish(None, "error: %s" % e)

    # ---- little building blocks (each is a generator: `yield` waits one frame) ---------------
    def _wait(self, seconds):
        end = self.clock + seconds
        while self.clock < end:
            yield

    def _until(self, ok, timeout):
        end = self.clock + timeout
        while not ok():
            if self.clock >= end:
                return False
            yield
        return True

    def _walk_to(self, x, platform, timeout=12.0):
        """Walks (or jumps) to x on platform and sits there."""
        sim = self.sim
        if platform is None:
            return False
        x = sim._clamp_on(platform, x)
        yield from self._until(lambda: sim.state in ("idle", "walk", "sleep", "swat"), 3.0)
        sim.run = abs(sim.x - x) > 6 * sim.size or (sim.platform is not None and not sim.platform.same(platform))
        sim.go_to(x, platform, then=[("pose", "sit", 60.0)])

        def there():
            return (sim.state == "idle" and sim.platform is not None and sim.platform.same(platform)
                    and abs(sim.x - x) < 0.3 * sim.size)
        ok = yield from self._until(there, timeout)
        sim.run = False
        return ok

    def _press(self, point, action, up=False):
        """Martin pounces on a button below him (up=False) or jumps up to one above him and
        presses it: a pawprint stamps the spot and `action` runs at that moment."""
        sim = self.sim
        yield from self._until(lambda: sim.state == "idle", 2.0)
        sim.facing = 1 if point[0] >= sim.x else -1
        apex = point[1] + 0.2 * sim.size if up else sim.y - 0.35 * sim.size
        if sim.hop(apex) and sim.jump:
            yield from self._wait(sim.jump["crouch"] + sim.jump["T"] * (0.5 if up else 0.97))
        self.env.stamp(point[0], point[1])
        action()
        yield from self._until(lambda: sim.state == "idle", 2.0)

    def _type(self, text, focus_ok, near_x, avoid=None, enter_after=0.4):
        """The keyboard pops up, the paw types `text` key by key (each key is really typed into the
        focused window), then presses Enter. Stops if the focus moves somewhere else."""
        kb = self.env.keyboard
        kb.show_board(text, near_x, avoid)
        self.gaze = kb.board_center()
        yield from self._wait(0.35)
        pace = typing_pace(text)
        for ch in text:
            if not focus_ok() and not (yield from self._until(focus_ok, 0.5)):   # (a blink while Windows
                raise Fallback("something else got the keyboard focus while Martin was typing")   # switches)
            yield from self._wait(kb.aim(ch, pace * 0.65))
            kb.press(ch)
            self.env.type_text(ch)
            self.typed += ch
            yield from self._wait(pace * 0.35)
            kb.release()
        yield from self._wait(enter_after)
        if not focus_ok() and not (yield from self._until(focus_ok, 0.5)):
            raise Fallback("something else got the keyboard focus before Enter")
        yield from self._wait(kb.aim("\n", 0.12))
        kb.press("\n")
        self.env.send_key(VK_RETURN)
        yield from self._wait(0.12)
        kb.release()
        yield from self._wait(0.35)
        kb.hide_board()
        self.gaze = None

    # ---- the scripts --------------------------------------------------------------------------
    def _start_app(self, text):
        """Opens an app: Start button -> type its name -> Enter."""
        env = self.env
        if not env.start_open():
            rect = self.start_button
            if rect is not None:
                cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
                yield from self._walk_to(cx, env.floor_at(cx))
                yield from self._press((cx, cy), env.press_start, up=False)
            else:
                env.press_start()
            if not (yield from self._until(env.start_open, 3.0)):
                raise Fallback("the Start menu didn't open (focus: %s)" % env.describe_focus())
        yield from self._wait(0.45)                  # Start search gets ready
        log.info("Start is open, typing %r (focus: %s)", text, env.describe_focus())
        yield from self._type(text, env.start_open, self.sim.x, avoid=env.focus_rect(), enter_after=0.9)
        log.info("pressed Enter in Start search (focus: %s)", env.describe_focus())
        if not (yield from self._until(lambda: not env.start_open(), 5.0)):
            env.send_key(VK_ESCAPE)
            raise Fallback("Start search didn't open it (focus: %s)" % env.describe_focus())
        log.info("Start search opened it (focus: %s)", env.describe_focus())
        return "Martin pressed the Start button and typed “%s”" % text

    def _browser(self, text):
        """Types an address or a search into the browser: a new tab in the open browser, or the
        browser opened from the Start menu first."""
        env = self.env
        found = env.browsers()
        fresh = not found
        if fresh:
            name = env.default_browser()
            if not name:
                raise Fallback("no browser found")
            yield from self._start_app(name)
            if not (yield from self._until(lambda: bool(env.browsers()), 15.0)):
                raise Fallback("the browser didn't open")
            yield from self._wait(1.5)               # let the new window settle
            found = env.browsers()
        hwnd, rect, process, title = found[0]
        env.focus(hwnd)
        if not (yield from self._until(lambda: env.focused(hwnd), 2.5)):
            raise Fallback("the browser didn't come to the front")
        left, top, right, bottom = rect
        bar = (left + (right - left) * 0.32, top + 50)          # about where the address bar is
        yield from self._walk_to(bar[0], env.window_platform(hwnd, bar[0]) or env.floor_at(bar[0]))
        if not env.focused(hwnd):
            env.focus(hwnd)
            yield from self._until(lambda: env.focused(hwnd), 1.5)
        # in a browser that was already open Martin opens a new tab (so your page stays);
        # a browser that just opened already shows an empty page, so he just uses its address bar
        key = ord("L") if fresh else ord("T")
        yield from self._press(bar, lambda: env.send_key(key, VK_CONTROL), up=True)
        yield from self._wait(0.4)
        in_browser = lambda: env.focused_process() == process      # noqa: E731
        if not in_browser():
            raise Fallback("the browser lost the focus")
        yield from self._type(text, in_browser, self.sim.x, enter_after=0.3)
        return "Martin jumped up to %s's address bar and typed “%s”" % (env.browser_name(process), text)
