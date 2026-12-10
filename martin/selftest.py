"""`Martin the Cat.exe --selftest`: runs the real app for ~40 seconds on a real Windows
desktop (GitHub's build machine) and checks the parts that only Windows can show.

It writes selftest-report.txt and two screenshots to the current folder and
exits with 1 if a must-have check failed.
"""

import logging
import os
import subprocess
import sys
import threading
import time

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QPainter, QPixmap

from . import brain, winapi
from .ai import tools as ai_tools
from .focus import FOCUS

log = logging.getLogger("martin.selftest")
FAKE_TITLE = "Instagram - Martin the Cat self-test window"


def fake_window(title):
    """A stand-in for a distracting browser window, in its own process."""
    from PySide6.QtWidgets import QApplication, QLabel
    app = QApplication(sys.argv[:1])
    w = QLabel("A very distracting feed. 📸")
    w.setWindowTitle(title)
    w.setStyleSheet("background:#fafafa;font:20px 'Segoe UI';padding:40px;")
    w.resize(760, 460)
    w.move(260, 180)
    w.show()
    w.raise_()
    w.activateWindow()
    QTimer.singleShot(90_000, app.quit)
    return app.exec()


class SelfTest:
    def __init__(self, app):
        self.app = app
        self.results = []      # (name, ok, required, detail)
        self.proc = None
        self.fake = None
        self.t0 = time.monotonic()

    def check(self, name, ok, required=True, detail=""):
        self.results.append((name, bool(ok), required, detail))
        log.info("selftest %s: %s %s", name, "PASS" if ok else "FAIL", detail)

    def start(self):
        self.done = False
        QTimer.singleShot(2500, self.step_windows)
        QTimer.singleShot(240_000, self._watchdog)

    def _watchdog(self):
        if not self.done:
            self.check("finished in time", False)
            self.finish()

    # 1. the cat is on screen, see-through, and clicks pass through its empty pixels
    def step_windows(self):
        a = self.app
        try:
            self.check("cat window visible", a.cat.isVisible())
            hwnd = int(a.cat.winId())
            style = winapi.ex_style(hwnd)
            self.check("cat window is layered (per-pixel see-through)", style & 0x80000, required=False,
                       detail="exstyle=%#x" % style)
            img = a.cat.grab().toImage()
            dpr = img.devicePixelRatio() or 1.0
            solid = clear = None
            for y in range(0, img.height(), 3):
                for x in range(0, img.width(), 3):
                    alpha = img.pixelColor(x, y).alpha()
                    if solid is None and alpha > 250:
                        solid = (x / dpr, y / dpr)
                    if clear is None and alpha == 0:
                        clear = (x / dpr, y / dpr)
                if solid and clear:
                    break
            if winapi.IS_WINDOWS and solid and clear:
                g = a.cat.mapToGlobal(QPoint(int(solid[0]), int(solid[1])))
                hit_solid = winapi.window_at(*a.to_physical(g.x(), g.y()))
                g = a.cat.mapToGlobal(QPoint(int(clear[0]), int(clear[1])))
                hit_clear = winapi.window_at(*a.to_physical(g.x(), g.y()))
                self.check("clicks on the cat reach the cat", hit_solid == hwnd, required=False,
                           detail="hit=%s cat=%s" % (hit_solid, hwnd))
                self.check("clicks next to the cat go through", hit_clear != hwnd, required=False,
                           detail="hit=%s cat=%s" % (hit_clear, hwnd))
            self.check("cat landed somewhere", a.sim.state != "fall", detail="state=%s y=%.0f" % (a.sim.state, a.sim.y))
            self.check("found the taskbar edge", any(p.kind == "floor" for p in a.platforms))
            try:
                import anthropic
                client = anthropic.Anthropic(api_key="sk-ant-selftest")
                ok = client.beta.messages is not None
            except Exception as e:
                ok = False
                log.warning("anthropic not usable: %s", e)
            self.check("Claude support is bundled", ok, required=getattr(sys, "frozen", False))
            self.check("AI tools load", len(ai_tools.openai_schemas()) >= 15 and
                       "= 1081" in ai_tools.execute("calculate", {"expression": "23*47"}, ai_tools.ToolContext()))
            info = ai_tools.execute("system_info", {}, ai_tools.ToolContext())
            self.check("AI can read the PC's facts", "Memory" in info or not winapi.IS_WINDOWS, detail=info[:120])
            apps = ai_tools.installed_apps()
            self.check("AI can list installed apps", bool(apps) or not winapi.IS_WINDOWS, required=False,
                       detail="%d apps, e.g. %s" % (len(apps), ", ".join(a for a, _ in apps[:4])))
            self.check_documents()
            self.check_drawing_parts()
            self.check_look()
            self.check("API key encryption round-trip",
                       winapi.unprotect(winapi.protect("sk-ant-test-123")) == "sk-ant-test-123")
        except Exception as e:
            log.exception("selftest step failed")
            self.check("window checks ran", False, detail=repr(e))
        QTimer.singleShot(200, self.step_chat)

    def check_drawing_parts(self):
        """The drawing code is inside the .exe and the chat's progress bar and picture view work."""
        import tempfile
        a = self.app
        try:
            from .ai import imagegen
            bar = imagegen.Progress(10.0)                  # a picture planned to take 10 s
            v1, _ = bar.update({"stage": "executing"}, 0.0)
            v2, _ = bar.update({"stage": "executing"}, 2.0)
            v3, _ = bar.update({"stage": "executing"}, 5.0)
            _, label = imagegen.Progress().update({"stage": "sampling", "completed": 0, "total": 1}, 0.0)
            ok = 0 <= v1 < v2 < v3 < 1 and label == "Painting… step 1 of 1" and \
                imagegen.size_for("wide") == (768, 512)
            from PySide6.QtGui import QColor, QImage
            pic = os.path.join(tempfile.mkdtemp(prefix="martin-selftest-"), "Martin test - picture.png")
            img = QImage(64, 64, QImage.Format_RGB32)
            img.fill(QColor("#e8736c"))
            img.save(pic)
            a.open_chat()
            a.chat.set_progress(0.4, "Painting… step 1 of 1")
            shown = a.chat.progress.isVisible()
            a.chat.add_picture(pic, "0.1 s")
            from .chatbox import RoundedPicture
            has_img = any(w.kind == "picture" and w.findChildren(RoundedPicture) for w in a.chat.view.widgets())
            a.chat.set_progress(None)
            ok = ok and shown and has_img and not a.chat.progress.isVisible()
            detail = "progress %.2f -> %.2f -> %.2f, bar shown=%s, picture shown=%s" % (v1, v2, v3, shown, has_img)
        except Exception as e:
            ok, detail = False, repr(e)
        self.check("drawing code, progress bar and picture view work", ok, detail=detail)

    def check_documents(self):
        """Word, Excel, PowerPoint and PDF files can be made and read back (the libraries and
        their templates are inside the .exe)."""
        import tempfile
        from .ai import office
        folder = tempfile.mkdtemp(prefix="martin-selftest-")
        for kind, content, want in (("docx", "# Shopping\n- milk\n- eggs", "milk"),
                                    ("xlsx", "Item,Price\nmilk,1.2\ntotal,=SUM(B2:B2)", "=SUM(B2:B2)"),
                                    ("pptx", "# Cats\n- soft\n---\n# More\n- purr", "purr"),
                                    ("pdf", "# Cat facts\nCats sleep a lot.", "Cats sleep")):
            path = os.path.join(folder, "test." + kind)
            try:
                office.create(path, kind, content, pdf_writer=self.app.tool_ctx.make_pdf)
                text = " ".join(office.read(path).split())
                ok, detail = want in text, text[:80]
                if ok and kind != "pdf":
                    out, done = office.edit(path, {"replace": [{"find": want.strip("="), "replace": "X"}]})
                    ok, detail = os.path.exists(out), "; ".join(done)
            except Exception as e:
                ok, detail = False, repr(e)
            self.check("makes, reads and edits .%s files" % kind, ok, detail=detail)

    # 2. talk to it
    def step_chat(self):
        a = self.app
        try:
            a.open_chat()
            a.chat.edit.setText("can you help me focus for 30 minutes")
            QTimer.singleShot(1500, self.step_chat_send)
        except Exception as e:
            log.exception("chat failed")
            self.check("chat", False, detail=repr(e))
            QTimer.singleShot(200, self.step_fake)

    def step_chat_send(self):
        a = self.app
        a.chat._send()
        ok = a.timer.phase == FOCUS and 29.5 * 60 < a.timer.remaining() <= 30 * 60
        self.check("“help me focus for 30 minutes” starts a 30 min focus", ok,
                   detail="phase=%s left=%.0fs" % (a.timer.phase, a.timer.remaining()))
        self.check("clock shown", a.clock.isVisible())
        QTimer.singleShot(2500, self.step_screenshot)

    def step_screenshot(self):
        self._screenshot("selftest-screen-1.png")
        self._widgets("selftest-widgets.png")
        QTimer.singleShot(200, self.step_fake)

    # 3. a distracting window appears during focus: the cat must swat it
    def step_fake(self):
        if not winapi.IS_WINDOWS:
            return self.finish()
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--fake-window", FAKE_TITLE]
        else:
            script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "martin_the_cat.py")
            cmd = [sys.executable, script, "--fake-window", FAKE_TITLE]
        self.proc = subprocess.Popen(cmd)
        self.fake_started = time.monotonic()
        self.forced = False
        QTimer.singleShot(1500, self.poll_fake)

    def poll_fake(self):
        a = self.app
        waited = time.monotonic() - self.fake_started
        if self.fake is None:
            self.fake = next((w for w in winapi.list_windows(exclude_pid=a.pid) if w.title == FAKE_TITLE), None)
        if self.fake is not None:
            if winapi.is_minimized(self.fake.hwnd):
                self.check("the cat minimized the distracting window", True,
                           detail="after %.1fs%s" % (waited, " (chase started by the test)" if self.forced else ""))
                self.check("distraction counted", a.config.day()["blocked"] >= 1)
                return QTimer.singleShot(1500, self.step_show)
            fg = winapi.foreground_window()
            if waited > 5 and not (fg and fg.hwnd == self.fake.hwnd):
                winapi.bring_to_front(self.fake.hwnd)
            if waited > 10 and not self.forced and a.chasing is None:
                # Build machines don't always let a new window take the foreground; start the chase
                # the way the watcher would have, so the rest of the path is still tested.
                self.forced = True
                info = next((w for w in winapi.list_windows(exclude_pid=a.pid) if w.title == FAKE_TITLE), None)
                if info:
                    a.chase(info, brain.find_distraction(info.title, info.process, a.config["distractions"]))
            if waited > 12 and not getattr(self, "_shot2", False):
                self._shot2 = True
                self._screenshot("selftest-screen-2.png")
        if waited > 40:
            self.check("the cat minimized the distracting window", False,
                       detail="window found=%s, chasing=%s, state=%s" % (bool(self.fake), a.chasing, a.sim.state))
            return self.step_show()
        QTimer.singleShot(400, self.poll_fake)

    # 4. Martin opens an app and a web page himself: Start button, keyboard, paw
    def step_show(self):
        a = self.app
        if self.proc:
            self.proc.kill()
            self.proc = None
        a.stop_timer()                      # (no focus session: nothing gets chased now)
        rect, how = winapi.start_button_rect()
        self.check("found the Start button", rect is not None and how != "guess", required=False,
                   detail="%s %s" % (how, rect))
        self.shows = [("Martin opens Notepad: presses Start and types", "open_app", {"name": "notepad"},
                       lambda: [w for w in winapi.list_windows() if w.process == "notepad.exe"]),
                      ("Martin opens a web page: jumps to the address bar and types", "open_website",
                       {"url": "example.com"},
                       lambda: [w for w in winapi.browser_windows() if "example" in w.title.lower()])]
        self.next_show()

    def next_show(self):
        if not self.shows:
            return self.finish()
        self.show_name, tool, args, self.show_found = self.shows.pop(0)
        self.show_out, self.show_t0, self.show_shot = {}, time.monotonic(), False
        self.show_done_t = time.monotonic()
        threading.Thread(target=lambda: self.show_out.update(r=ai_tools.execute(tool, args, self.app.tool_ctx)),
                         daemon=True).start()
        QTimer.singleShot(200, self.poll_show)

    def poll_show(self):
        a = self.app
        waited = time.monotonic() - self.show_t0
        n = 2 - len(self.shows)
        if a.keyboard.isVisible() and len(a.show.typed) >= 3 and not self.show_shot:
            self.show_shot = True
            self._screenshot("selftest-typing-%d.png" % n)
            a.keyboard.grab().save("selftest-keyboard-%d.png" % n)
            self._shot_for_log("show %d typing" % n)
        if a.show.active and a.show.typed and not a.keyboard.showing and not getattr(self, "_enter_shot", 0) == n:
            self._enter_shot = n
            QTimer.singleShot(1200, lambda: self._shot_for_log("show %d 1.2 s after Enter" % n))
        result = self.show_out.get("r")
        found = self.show_found() if result is not None else []
        if result is not None and (found or waited > 90 or time.monotonic() - self.show_done_t > 10):
            self.check(self.show_name, "Martin" in result and bool(found), required=False,
                       detail="%.0fs; %s; windows=%s" % (waited, result, [w.title for w in found][:3]))
            for w in found:
                winapi.close_window(w.hwnd)
            return QTimer.singleShot(1500, self.next_show)
        if result is None:
            self.show_done_t = time.monotonic()
            if waited > 120:
                self.check(self.show_name, False, required=False, detail="no result in 120 s")
                return self.finish()
        QTimer.singleShot(250, self.poll_show)

    # ---- helpers -------------------------------------------------------------------------
    def _pixmap_for_log(self, label, pixmap, width=520):
        """A picture of one of the app's own windows as text in the build log (like _shot_for_log)."""
        try:
            import base64
            from PySide6.QtCore import QBuffer, QByteArray, QIODevice
            img = pixmap.toImage()
            if img.width() > width:
                img = img.scaledToWidth(width, Qt.SmoothTransformation)
            data = QByteArray()
            buf = QBuffer(data)
            buf.open(QIODevice.WriteOnly)
            img.save(buf, "JPEG", 72)
            with open("selftest-shots.txt", "a", encoding="ascii") as f:
                f.write("SHOT %s|%s\n" % (label.replace("|", "/"), base64.b64encode(bytes(data)).decode("ascii")))
        except Exception:
            log.exception("window picture for the log failed")

    def check_look(self):
        """The new look on a real Windows desktop: the chat with every kind of message, Settings and a menu,
        printed into the build log as small pictures so the fonts and colours can be looked at."""
        import tempfile
        from PySide6.QtGui import QColor, QImage, QPainter
        from PySide6.QtWidgets import QMenu
        a = self.app
        try:
            folder = tempfile.mkdtemp(prefix="martin-look-")
            pic = os.path.join(folder, "Martin 2026-12-09 - a castle in the clouds.png")
            img = QImage(512, 384, QImage.Format_RGB32)
            img.fill(QColor("#e8736c"))
            p = QPainter(img)
            p.fillRect(0, 0, 512, 190, QColor("#2a1f5c"))
            p.end()
            img.save(pic)
            doc = os.path.join(folder, "Shopping list.docx")
            open(doc, "wb").write(b"x")
            c = a.chat
            a.open_chat()
            c.clear()
            self._pixmap_for_log("look 1: the hello", c.grab())
            c.add_user("Draw me a castle in the clouds, then make a shopping list in Word")
            c.add_tool("painting a picture")
            c.add_picture(pic, "1.4 s on a graphics card")
            c.add_answer("Here you go! 🎨 A castle floating above the clouds.")
            c.add_made(doc)
            c.add_answer("Done - I made the **Shopping list** and opened it. More at https://example.com/a/long/link")
            c.add_user("thanks!", [pic])
            c.start_answer()
            c.set_progress(0.46, "Painting… · your graphics card")
            c.progress.shown = 0.46
            QTimer.singleShot(400, lambda: self._pixmap_for_log("look 2: a conversation", self.app.chat.grab()))
            from .settings_dialog import SettingsDialog
            d = SettingsDialog(a.config, a.avatar, open_setup=lambda: None, open_drawing=lambda: None)
            d.show()
            QTimer.singleShot(600, lambda: (self._pixmap_for_log("look 3: settings", d.grab()), d.close()))
            m = QMenu()
            from . import theme
            theme.round_menu(m)
            a._menu_actions(m)
            QTimer.singleShot(800, lambda: (self._pixmap_for_log("look 4: menu", m.grab(), 300), m.close()))
            m.popup(QPoint(40, 40))
            QTimer.singleShot(1200, lambda: (c.set_progress(None), c.clear()))
            self.check("the new look draws", True, required=False, detail="chat, settings and menu captured")
        except Exception as e:
            log.exception("look check failed")
            self.check("the new look draws", False, required=False, detail=repr(e))

    def _shot_for_log(self, label):
        """A small screenshot as text (JPEG, base64), printed in the build log: the CI machine's
        files can't always be fetched, but its log can."""
        try:
            import base64
            from PySide6.QtCore import QBuffer, QByteArray, QIODevice
            img = QGuiApplication.primaryScreen().grabWindow(0).toImage().scaledToWidth(440, Qt.SmoothTransformation)
            data = QByteArray()
            buf = QBuffer(data)
            buf.open(QIODevice.WriteOnly)
            img.save(buf, "JPEG", 42)
            with open("selftest-shots.txt", "a", encoding="ascii") as f:
                f.write("SHOT %s|%s\n" % (label.replace("|", "/"), base64.b64encode(bytes(data)).decode("ascii")))
        except Exception:
            log.exception("screenshot for the log failed")

    def _screenshot(self, name):
        try:
            QGuiApplication.primaryScreen().grabWindow(0).save(name)
        except Exception:
            log.exception("screenshot failed")

    def _widgets(self, name):
        """The app's own windows drawn onto a plain backdrop (no desktop needed)."""
        a = self.app
        try:
            pm = QPixmap(900, 520)
            pm.fill()
            p = QPainter(pm)
            p.drawPixmap(20, 20, a.cat.grab())
            p.drawPixmap(470, 40, a.clock.grab())
            p.fillRect(440, 200, 440, 140, "#2b2f36")
            p.drawPixmap(460, 220, a.chat.grab())
            a.bubble.say("Hello from the self-test! 🐾", 5)
            p.drawPixmap(470, 380, a.bubble.grab())
            p.end()
            pm.save(name)
        except Exception:
            log.exception("widget capture failed")

    def finish(self):
        if getattr(self, "done", False):
            return
        self.done = True
        a = self.app
        if self.proc:
            self.proc.kill()
        log_path = os.path.join(os.environ.get("MARTIN_HOME", "."), "martin.log")
        errors = []
        try:
            with open(log_path, encoding="utf-8") as f:
                errors = [ln.strip() for ln in f if " ERROR " in ln or " CRITICAL " in ln]
        except OSError:
            pass
        self.check("no errors in the log", not errors, detail="; ".join(errors[:3]))
        failed = [r for r in self.results if r[2] and not r[1]]
        lines = ["Martin the Cat self-test (%.0fs)" % (time.monotonic() - self.t0), ""]
        for name, ok, req, detail in self.results:
            lines.append("%-5s %s%s%s" % ("PASS" if ok else ("FAIL" if req else "WARN"), name,
                                         "" if req else " (optional)", ("  [%s]" % detail) if detail else ""))
        lines += ["", "RESULT: %s" % ("FAILED" if failed else "OK")]
        with open("selftest-report.txt", "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        a._selftest_code = 1 if failed else 0
        log.info("selftest finished: %s", "FAILED" if failed else "OK")
        for stop in (a.assistant.shutdown, a.painter.shutdown):     # the helper programs must not outlive us
            try:
                stop()
            except Exception:
                log.exception("could not stop a helper program")
        # Qt's teardown crashes now and then on the build machine, after everything has passed: leave at once.
        winapi.hard_exit(a._selftest_code)
