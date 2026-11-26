from martin.focus import BREAK, FOCUS, IDLE, FocusTimer, fmt_clock, fmt_minutes


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_focus_cycle():
    c = Clock()
    t = FocusTimer(c)
    t.start_focus(25)
    assert t.phase == FOCUS and t.remaining() == 25 * 60
    c.t += 600
    assert t.remaining() == 15 * 60 and abs(t.progress() - 0.4) < 1e-9
    t.pause()
    c.t += 300
    assert t.remaining() == 15 * 60
    t.resume()
    c.t += 899
    assert t.tick() is None
    c.t += 2
    assert t.tick() == "focus_done"
    assert t.phase == IDLE and t.tick() is None


def test_stop_reports_focus_minutes():
    c = Clock()
    t = FocusTimer(c)
    t.start_focus(25)
    c.t += 90
    assert abs(t.stop() - 1.5) < 1e-9
    t.start_break(5)
    c.t += 60
    assert t.stop() == 0.0


def test_add_minutes_and_break():
    c = Clock()
    t = FocusTimer(c)
    t.start_break(5)
    t.add_minutes(2)
    assert t.phase == BREAK and t.remaining() == 7 * 60
    c.t += 7 * 60
    assert t.tick() == "break_done"


def test_formats():
    assert fmt_clock(1500) == "25:00"
    assert fmt_clock(1499.2) == "25:00"
    assert fmt_clock(59.01) == "01:00"
    assert fmt_clock(0) == "00:00"
    assert fmt_clock(3900) == "1:05:00"
    assert fmt_minutes(50) == "50 min"
    assert fmt_minutes(120) == "2 h"
    assert fmt_minutes(95) == "1 h 35 min"
