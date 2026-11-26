"""Runs the real app headless (Qt offscreen) on a pretend desktop with a fake Windows layer."""
import pytest

pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("MARTIN_HOME", str(tmp_path))
    from PySide6.QtWidgets import QApplication
    from martin import app as appmod
    from martin import winapi
    from martin.sim import Area

    desk = {"windows": [(101, "Cats compilation - YouTube - Google Chrome", (820, 240, 1450, 700)),
                        (102, "Essay.docx - Word", (180, 140, 900, 780))], "fg": None, "minimized": []}

    def info(h, t, r):
        return winapi.WinInfo(h, t, "chrome.exe", r, 4242)
    monkeypatch.setattr(winapi, "list_windows", lambda exclude_pid=None: [info(*w) for w in desk["windows"]])
    monkeypatch.setattr(winapi, "foreground_window",
                        lambda: next((info(*w) for w in desk["windows"] if w[0] == desk["fg"]), None))

    def minimize(h):
        desk["minimized"].append(h)
        desk["windows"] = [w for w in desk["windows"] if w[0] != h]
        desk["fg"] = 102
        return True
    monkeypatch.setattr(winapi, "minimize", minimize)
    monkeypatch.setattr(appmod.MartinTheCatApp, "_screens_areas", lambda self: [Area(0, 0, 1600, 852)])
    qapp = QApplication.instance() or QApplication([])
    a = appmod.MartinTheCatApp(qapp)
    for t in (a.frame_timer, a.world_timer, a.slow_timer):
        t.stop()
    a.desk = desk
    a.qapp_ = qapp
    yield a
    for w in (a.cat, a.chat, a.clock, a.bubble):
        w.hide()
    a.tray.hide()


def step(a, seconds, fps=30):
    for _ in range(int(seconds * fps)):
        a._refresh_world()
        a.sim.update(1 / fps, a.platforms)
        a.cat.sync()
    a.qapp_.processEvents()


def test_focus_chase_and_stats(app):
    a = app
    step(a, 2)
    assert a.sim.platform is not None
    a.open_chat()
    assert any(p.kind == "chat" for p in a.platforms)
    step(a, 2)
    assert a.sim.platform.kind == "chat"
    a.chat.edit.setText("can you help me focus for 40 min")
    a.chat._send()
    assert a.timer.phase == "focus" and 39 * 60 < a.timer.remaining() <= 40 * 60
    assert a.clock.isVisible()
    a.chat.close_box()
    step(a, 3)
    assert a.sim.platform.kind == "floor"
    a.desk["fg"] = 101                 # the user opens YouTube…
    a._watch_distractions()
    assert a.chasing == 101
    step(a, 4)
    assert a.desk["minimized"] == [101]
    assert a.config.day()["blocked"] == 1
    a._watch_distractions()            # Word is in front now: nothing to chase
    assert a.chasing is None or a.swatted
    a.stop_timer()
    assert not a.clock.isVisible() and a.config.day()["focus_minutes"] >= 0


def test_commands_and_rendering(app):
    a = app
    step(a, 1)
    for text, check in [("block reddit", lambda: "reddit" in a.config["distractions"]),
                        ("unblock reddit", lambda: "reddit" not in a.config["distractions"]),
                        ("break 3", lambda: a.timer.phase == "break"),
                        ("pause", lambda: a.timer.paused),
                        ("stop", lambda: not a.timer.running),
                        ("your name is Mochi", lambda: a.config["cat_name"] == "Mochi"),
                        ("nap", lambda: a.sim.state == "sleep"),
                        ("wake up", lambda: a.sim.state != "sleep")]:
        a.on_message(text)
        if text == "nap":
            step(a, 3)       # mid-jump, the nap starts once the cat has landed
        assert check(), text
        assert a.bubble.text
    a.on_message("what is the airspeed of a swallow")   # no AI set up yet: offers the setup
    assert "brain" in a.bubble.text
    for w in (a.cat, a.chat, a.clock, a.bubble):
        img = w.grab().toImage()
        assert img.width() > 10 and img.height() > 10
    img = a.cat.grab().toImage()
    assert any(img.pixelColor(x, y).alpha() > 200 for x in range(0, img.width(), 4) for y in range(0, img.height(), 4))
    assert img.pixelColor(0, 0).alpha() == 0     # the window's corners are see-through


def test_ai_answers_stream_into_the_chat(app):
    a = app
    step(a, 1)
    a.open_chat()
    a.chat.add_user("weather?")
    a.chat.start_answer()
    a._ai_event("tool", ("get_weather", {"location": "Moscow"}))
    a._ai_event("delta", "Snow tomor")
    a._flush_answer()
    assert a.chat.entries[-1] == ("martin", "Snow tomor")
    a._ai_event("done", "Snow tomorrow, -3°C. Wear a scarf! https://wttr.in/Moscow")
    assert a.chat.entries[-2][0] == "tool" and a.chat.entries[-1][1].startswith("Snow tomorrow")
    assert "<a " in a.chat.log.toHtml()
    a.chat.close_box()
    a._ai_event("done", "Reminder: tea!")      # chat closed: Martin says it
    assert a.bubble.text == "Reminder: tea!"


def test_tool_context_runs_on_the_gui_thread(app):
    import threading
    a = app
    out = {}

    def worker():
        out["timer"] = a.tool_ctx.timer("focus", 15)
        out["clip"] = a.tool_ctx.clipboard("write", "hello")
    t = threading.Thread(target=worker)
    t.start()
    while t.is_alive():
        a.qapp_.processEvents()
    assert a.timer.phase == "focus" and "focus" in out["timer"]
    assert a.tool_ctx.clipboard("read", "") == "hello"
    assert "Reminder set" in a.add_reminder(5, "stretch")
    assert "youtube" in a.ai_distractions("list", "")


def test_a_late_stream_update_does_not_repeat_the_answer(app):
    """Regression: a streaming refresh that fired after the final answer added it a second time."""
    import time as _t
    a = app
    step(a, 1)
    a.open_chat()
    a.chat.add_user("who is harry potter?")
    a.chat.start_answer()
    a._ai_event("delta", "Harry Potter is a wizard")
    a._ai_event("done", "Harry Potter is a wizard in J.K. Rowling's books.")   # before the 50 ms refresh
    end = _t.monotonic() + 0.3
    while _t.monotonic() < end:
        a.qapp_.processEvents()
        _t.sleep(0.01)
    answers = [t for k, t in a.chat.entries if k == "martin"]
    assert answers == ["Harry Potter is a wizard in J.K. Rowling's books."]


def test_head_turns_towards_the_pointer(app):
    a = app
    step(a, 2)
    a.sim.plan = []
    a.sim._enter("idle", "sit")
    a.sim.wait = 1e9
    px, py = a.sim.head_pivot()
    plain = a.cat.grab().toImage()
    for _ in range(40):
        a.sim.look_at((px + 400, py - 100))
        a.sim.update(1 / 30, a.platforms)
    assert a.sim.head[0] > 0.6 and a.sim.head[1] < 0
    a.cat.sync()
    turned = a.cat.grab().toImage()
    assert turned != plain
    for _ in range(40):
        a.sim.look_at((px - 400, py))
        a.sim.update(1 / 30, a.platforms)
    assert a.sim.head[0] < -0.6
    a.sim.go_to(a.sim.x + 300)                   # walking: looks ahead again
    for _ in range(30):
        a.sim.update(1 / 30, a.platforms)
    assert abs(a.sim.head[0]) < 0.1


def test_throwing_the_toy_and_fetch_in_the_app(app):
    from PySide6.QtCore import QPointF
    a = app
    a.cursor_pos = lambda: (1300.0, 400.0)
    step(a, 1)
    assert a.toy_win.isVisible() and a.toy.state == "rest"
    corner = a.toy.x
    a._toy_grabbed(QPointF(a.toy.x, a.toy.y))
    import time as _t
    for i in range(6):
        a._toy_last -= 1 / 60
        a._toy_dragged(QPointF(corner + i * 30, a.toy.y - 20))
    a._toy_released(QPointF(corner + 150, a.toy.y))
    assert a.toy.state == "flying" and a.play.state == "chase"

    def frames(seconds):
        for _ in range(int(seconds * 30)):
            a._last_frame -= 1 / 30
            a._frame()
            a._refresh_world()
    for _ in range(50):
        frames(1)
        if a.toy.state == "carried" or not a.play.active:
            break
    assert a.toy.state == "carried" or not a.play.active
    for _ in range(40):
        frames(1)
        if not a.play.active:
            break
    assert not a.play.active and abs(a.sim.x - 1300) < 0.7 * a.sim.size
    a.toy_to_corner()
    assert a.toy.x == corner
