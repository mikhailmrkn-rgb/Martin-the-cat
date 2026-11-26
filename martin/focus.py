"""The focus (Pomodoro) timer. Plain Python so it can be tested without a screen."""

import time

IDLE, FOCUS, BREAK = "idle", "focus", "break"


class FocusTimer:
    """Counts down a focus session or a break.

    `tick()` returns "focus_done" / "break_done" once when a phase ends. The
    clock is injectable so the tests can fast-forward time.
    """

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.phase = IDLE
        self.length = 0.0          # seconds in the current phase
        self.paused = False
        self._ends = 0.0           # clock time the phase ends (while running)
        self._left_when_paused = 0.0
        self._started = 0.0

    # ---- control -----------------------------------------------------------
    def start(self, phase, minutes):
        self.phase = phase
        self.length = max(1.0, float(minutes) * 60.0)
        self.paused = False
        self._started = self.clock()
        self._ends = self._started + self.length

    def start_focus(self, minutes):
        self.start(FOCUS, minutes)

    def start_break(self, minutes):
        self.start(BREAK, minutes)

    def stop(self):
        """Stops the timer. Returns the minutes of focus done so far (0 for a break)."""
        done = self.elapsed() / 60.0 if self.phase == FOCUS else 0.0
        self.phase, self.paused, self.length = IDLE, False, 0.0
        return done

    def pause(self):
        if self.phase != IDLE and not self.paused:
            self._left_when_paused = self.remaining()
            self.paused = True

    def resume(self):
        if self.phase != IDLE and self.paused:
            self._ends = self.clock() + self._left_when_paused
            self.paused = False

    def add_minutes(self, minutes):
        if self.phase == IDLE:
            return
        extra = minutes * 60.0
        self.length += extra
        if self.paused:
            self._left_when_paused += extra
        else:
            self._ends += extra

    # ---- reading -----------------------------------------------------------
    @property
    def running(self):
        return self.phase != IDLE

    def remaining(self):
        if self.phase == IDLE:
            return 0.0
        if self.paused:
            return self._left_when_paused
        return max(0.0, self._ends - self.clock())

    def elapsed(self):
        return max(0.0, self.length - self.remaining())

    def progress(self):
        return 0.0 if self.length <= 0 else min(1.0, self.elapsed() / self.length)

    def tick(self):
        if self.phase != IDLE and not self.paused and self.remaining() <= 0:
            done = self.phase + "_done"
            self.phase, self.length = IDLE, 0.0
            return done
        return None


def fmt_clock(seconds):
    """1499.2 -> '24:59' (rounds up, like a kitchen timer); an hour or more -> '1:05:00'."""
    s = int(seconds + 0.999)
    h, rest = divmod(s, 3600)
    m, s = divmod(rest, 60)
    return "%d:%02d:%02d" % (h, m, s) if h else "%02d:%02d" % (m, s)


def fmt_minutes(minutes):
    minutes = int(round(minutes))
    if minutes < 60:
        return "%d min" % minutes
    h, m = divmod(minutes, 60)
    return "%d h %d min" % (h, m) if m else "%d h" % h
