"""Runs the real app headless (Qt offscreen) on a pretend desktop with a fake Windows layer."""
import pytest

pytest.importorskip("PySide6.QtWidgets")
from martin.chatbox import RoundedPicture  # noqa: E402


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("MARTIN_HOME", str(tmp_path))
    monkeypatch.setenv("MARTIN_AI_DIR", str(tmp_path / "ai"))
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
    assert "<a " in chat_rows(a, "martin")[-1].html()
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


def test_files_can_be_added_to_a_message(app, tmp_path):
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication
    a = app
    a.open_chat()
    doc = tmp_path / "homework.txt"
    doc.write_text("2 + 2 = ?")
    pic = tmp_path / "sum.png"
    img = QImage(60, 40, QImage.Format_RGB32)
    img.fill(0xFFFFFF)
    img.save(str(pic))
    assert a.chat.add_attachments([str(doc), str(pic), str(doc), str(tmp_path / "missing.txt")]) == 2
    assert a.chat.chips.isVisible() and "homework.txt" in a.chat.chips.text()
    a.chat.remove_attachment(0)
    assert a.chat.attachments == [str(pic)]
    # pasting a copied picture attaches it as a file
    QApplication.clipboard().setImage(img)
    assert a.chat.paste() and len(a.chat.attachments) == 2
    pasted = a.chat.attachments[1]
    assert pasted.startswith(a.chat.paste_folder) and pasted.endswith(".png")
    sent = []
    a.chat.submitted.disconnect()
    a.chat.submitted.connect(lambda t, f: sent.append((t, f)))
    a.chat._send()                                 # files alone can be sent
    assert sent == [("", [str(pic), pasted])]
    assert a.chat.attachments == [] and not a.chat.chips.isVisible()
    a.on_message("what's this?", [str(pic)])      # no AI yet: offers the setup instead
    assert a.chat.entries[-3] == ("user", "what's this?") and a.chat.entries[-2] == ("files", str(pic))
    assert "brain" in a.chat.entries[-1][1]
    (files,) = chat_rows(a, "files")                       # your attachment shows as a card with a thumbnail
    assert files.paths == [str(pic)] and files.findChildren(RoundedPicture)
    a.chat.add_made(str(doc))
    made = chat_rows(a, "made")[-1].html()
    assert "homework.txt" in made and "Show in folder" in made


def test_martin_writes_pdfs(app, tmp_path):
    pypdf = pytest.importorskip("pypdf")
    a = app
    path = str(tmp_path / "notes.pdf")
    assert a.tool_ctx.make_pdf("# Cat facts\n- Cats sleep **16 hours** a day\n\n| a | b |\n|--|--|\n| 1 | 2 |", path)
    text = " ".join(pypdf.PdfReader(path).pages[0].extract_text().split())
    assert "Cat facts" in text and "16 hours" in text
    from martin.ai import tools
    a.tool_ctx.files_folder = lambda: str(tmp_path)
    a.tool_ctx.open_file = lambda p: False
    out = tools.execute("create_file", {"file_type": "pdf", "name": "Report", "content": "# Hi"}, a.tool_ctx)
    assert out.startswith("Made %s" % (tmp_path / "Report.pdf")) and a.chat.entries[-1] == ("made", str(
        tmp_path / "Report.pdf"))


def _fake_start_menu(monkeypatch, state):
    """A pretend Windows for the show: Win opens Start search, typing goes there, Enter launches."""
    from martin import winapi
    from martin.ai import tools
    monkeypatch.setattr(winapi, "IS_WINDOWS", True)
    monkeypatch.setattr(tools, "installed_apps", lambda: [("Spotify", "SpotifyAB.SpotifyMusic!Spotify")])
    monkeypatch.setattr(winapi, "start_button_rect", lambda: ((0, 852, 48, 900), "test"))
    monkeypatch.setattr(winapi, "browser_windows", lambda: [])
    monkeypatch.setattr(winapi, "make_topmost", lambda hwnd: None)

    def send_key(vk, *mods):
        state["keys"].append(vk)
        if vk == winapi.VK_LWIN:
            state["fg"] = (1, "Windows.UI.Core.CoreWindow", "searchhost.exe", (500, 300, 1100, 852))
        elif vk == winapi.VK_RETURN and state["fg"]:
            state["launched"] = state["typed"]
            state["fg"] = (2, "Chrome_WidgetWin_1", "spotify.exe", (0, 0, 900, 700))
    monkeypatch.setattr(winapi, "send_key", send_key)
    monkeypatch.setattr(winapi, "type_text", lambda t: state.update(typed=state["typed"] + t))
    monkeypatch.setattr(winapi, "foreground_raw", lambda: state["fg"])
    monkeypatch.setattr(winapi, "start_menu_open",
                        lambda: bool(state["fg"]) and state["fg"][2] in winapi.START_PROCESSES)


def _run_tool(a, name, args, seconds=30, each=None):
    import threading
    import time as _t
    from martin.ai import tools
    out = {}
    t = threading.Thread(target=lambda: out.update(r=tools.execute(name, args, a.tool_ctx)))
    t.start()
    end = _t.monotonic() + seconds
    while t.is_alive() and _t.monotonic() < end:
        a._last_frame = _t.monotonic() - 1 / 30          # 30 frames a second of Martin's time, fast
        a.qapp_.processEvents()
        a._frame()
        if each:
            each()
    t.join(1)
    return out.get("r")


def test_martin_opens_an_app_by_pressing_start_and_typing(app, monkeypatch):
    a = app
    state = {"fg": None, "typed": "", "keys": []}
    _fake_start_menu(monkeypatch, state)
    step(a, 1)
    seen = {}

    def watch():
        if a.keyboard.isVisible() and len(a.show.typed) == 4 and "shot" not in seen:
            seen["shot"] = a.keyboard.grab().toImage()
            seen["gaze"] = a.sim.gaze
    result = _run_tool(a, "open_app", {"name": "spotify"}, each=watch)
    assert result == "Opened Spotify (Martin pressed the Start button and typed “Spotify”)."
    assert state["launched"] == "Spotify" and state["keys"][0] == 0x5B and state["keys"][-1] == 0x0D
    assert seen["gaze"] == a.keyboard.board_center()           # Martin watched the paw type
    img = seen["shot"]
    assert img.width() > 300 and any(img.pixelColor(x, img.height() // 3).alpha() > 200
                                     for x in range(0, img.width(), 5))
    assert not a.show.active and not a.sim.playing
    for _ in range(40):
        a._last_frame -= 1 / 30
        a._frame()
    assert a.keyboard.isHidden()


def test_quick_way_when_turned_off(app, monkeypatch):
    from martin.ai import tools
    a = app
    state = {"fg": None, "typed": "", "keys": []}
    _fake_start_menu(monkeypatch, state)
    a.config["show_actions"] = False
    started = []
    monkeypatch.setattr(tools.subprocess, "Popen", lambda cmd, **k: started.append(cmd))
    assert _run_tool(a, "open_app", {"name": "spotify"}) == "Opened Spotify."
    assert started == [["explorer.exe", "shell:AppsFolder\\SpotifyAB.SpotifyMusic!Spotify"]] and state["keys"] == []


# ---- drawing --------------------------------------------------------------------------------------------
def chat_rows(a, kind):
    """The widgets the chat shows for one kind of message."""
    return [w for w in a.chat.view.widgets() if w.kind == kind]


def _drawing_app(a, monkeypatch, tmp_path, fake):
    """The app with a (fake) drawing engine installed."""
    import types
    from martin.ai import imagegen, models, tools
    monkeypatch.setattr(models, "image_ready", lambda key=None, variant=None: True)
    monkeypatch.setattr(tools, "pictures_dir", lambda: str(tmp_path / "pics"))
    monkeypatch.setattr(imagegen, "POLL", 0.005)
    server = imagegen.ImageServer("sd-turbo", None, True)
    server.port, server.backend, server.device = fake.port, "gpu", "GeForce RTX 3060"
    server.proc = types.SimpleNamespace(poll=lambda: None)
    server.ensure_started = lambda status=None, force_cpu=False: None
    a.painter.server_for = lambda settings: server
    return server


def _pump(a, until, seconds=10):
    import time as _t
    end = _t.monotonic() + seconds
    while not until() and _t.monotonic() < end:
        a.qapp_.processEvents()
        _t.sleep(0.01)
    a.qapp_.processEvents()


def test_the_chat_shows_a_progress_bar_and_the_picture(app, monkeypatch, tmp_path):
    from fake_sd import FakeSD
    a = app
    fake = FakeSD()
    try:
        _drawing_app(a, monkeypatch, tmp_path, fake)
        step(a, 1)
        a.open_chat()
        seen, real = [], a.chat.set_progress

        def record(value, label=""):                       # every update the chat gets, not a sample of it
            real(value, label)
            if value is not None:
                seen.append((a.chat.progress.isVisible(), a.chat.progress.value, a.chat.progress.label))
        a.chat.set_progress = record
        a.on_message("/draw a red apple on a table")
        _pump(a, lambda: any(k == "picture" for k, _ in a.chat.entries))
        pictures = [t for k, t in a.chat.entries if k == "picture"]
        assert len(pictures) == 1
        path, _, caption = pictures[0].partition("\n")
        assert path.startswith(str(tmp_path / "pics")) and open(path, "rb").read(8) == b"\x89PNG\r\n\x1a\n"
        assert caption.endswith("on GeForce RTX 3060")
        assert any(v for v, _, _ in seen)                                   # the bar was shown while painting
        labels = {l for _, _, l in seen if l}
        assert any(l.startswith("Painting") for l in labels) and any("RTX 3060" in l for l in labels)
        _pump(a, lambda: a.chat.entries[-1] == ("martin", "Here you go! 🎨"))
        assert a.chat.entries[-1] == ("martin", "Here you go! 🎨") and not a.chat.progress.isVisible()
        (card,) = chat_rows(a, "picture")
        assert card.findChildren(RoundedPicture) and "Show in folder" in card.html() and "RTX 3060" in card.html()
        body = fake.submitted()[0]
        assert body["prompt"] == "a red apple on a table" and body["sample_params"]["sample_steps"] == 1
    finally:
        fake.close()


def test_progress_events_move_the_bar_and_hide_it(app):
    a = app
    step(a, 1)
    a.open_chat()
    a._ai_event("progress", (0.42, "Painting… step 1 of 1 · GeForce RTX 3060"))
    assert a.chat.progress.isVisible() and a.chat.progress.value == 0.42
    assert a.chat.progress.label.startswith("Painting")
    img = a.chat.grab().toImage()
    assert img.width() > 300
    a.chat.close_box()
    a._ai_event("progress", (0.7, "Painting…"))            # chat closed: a speech bubble keeps count
    assert a.bubble.text == "Painting… 70%"
    a.open_chat()
    a._ai_event("progress", None)
    assert not a.chat.progress.isVisible()
    a._ai_event("error", "couldn't draw it: out of memory")
    assert not a.chat.progress.isVisible() and "out of memory" in a.chat.entries[-1][1]


def test_drawing_before_the_painting_set_is_installed_offers_the_setup(app, monkeypatch):
    from martin.ai import models
    a = app
    monkeypatch.setattr(models, "image_ready", lambda key=None, variant=None: False)
    opened = []
    monkeypatch.setattr(a, "open_drawing_setup", lambda: opened.append(1))
    step(a, 1)
    a.open_chat()
    a.on_message("/draw a cat")
    _pump(a, lambda: opened, seconds=3)
    assert opened and "painting set" in a.chat.entries[-1][1] and "GB" in a.chat.entries[-1][1]
    assert not any(k == "picture" for k, _ in a.chat.entries)


def test_other_languages_go_through_the_brain_to_be_translated(app, monkeypatch):
    a = app
    asked = []
    monkeypatch.setattr(a, "ai_ready", lambda: True)
    monkeypatch.setattr(a.assistant, "ask", lambda text, settings, attachments=(): asked.append(text) or True)
    step(a, 1)
    a.open_chat()
    a.on_message("/draw рыжий кот в шляпе")
    assert asked == ["Draw this picture: рыжий кот в шляпе"]


def test_the_chat_brain_can_draw_through_the_tool(app, monkeypatch, tmp_path):
    import threading
    from fake_sd import FakeSD
    from martin.ai import tools
    a = app
    fake = FakeSD()
    try:
        _drawing_app(a, monkeypatch, tmp_path, fake)
        step(a, 1)
        a.open_chat()
        out = {}
        t = threading.Thread(target=lambda: out.update(r=tools.execute(
            "generate_image", {"prompt": "a ginger cat in a top hat", "shape": "wide"}, a.tool_ctx)))
        t.start()
        _pump(a, lambda: not t.is_alive() and any(k == "picture" for k, _ in a.chat.entries))
        assert out["r"].startswith("Drew the picture and saved it as ") and str(tmp_path / "pics") in out["r"]
        assert (fake.submitted()[0]["width"], fake.submitted()[0]["height"]) == (768, 512)
        assert not a.chat.progress.isVisible()
    finally:
        fake.close()
