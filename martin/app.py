"""Martin the Cat: a desktop cat that keeps you company and chases distractions away."""

import datetime as _dt
import json
import logging
import os
import random
import re
import sys
import threading
import time

from PySide6.QtCore import QMarginsF, QObject, QPointF, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QCursor, QFont, QGuiApplication, QIcon, QPageLayout, QPageSize, QPdfWriter, \
    QTextDocument
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from . import __version__, brain, winapi
from .ai import models as ai_models
from .ai import office
from .ai import tools as ai_tools
from .ai.agent import Assistant
from .ai.imagegen import ImageError, Painter
from .config import APP_NAME, Config, app_dir
from .focus import BREAK, FOCUS, FocusTimer, fmt_clock, fmt_minutes
from .keyboard import PawKeyboard, PawStamp
from .show import Show
from .sim import Area, CatSim, Platform, compute_platforms, floor_for
from .toy import Play, ToySim
from . import theme
from .chatbox import ChatBox
from .widgets import CatWindow, SpeechBubble, TimerClock, ToyWindow

log = logging.getLogger("martin")

CHAT_HWND = -1


def resource_dir():
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, "martin", "assets")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")


def sprite_dir():
    """Sprites: a 'cat' folder in the app folder wins (to use another cat), else the built-in ones."""
    custom = os.path.join(app_dir(), "cat")
    if os.path.exists(os.path.join(custom, "cat.json")):
        return custom
    return os.path.join(resource_dir(), "cat")


def local_dir(*parts):
    """%LOCALAPPDATA%\\Martin the Cat\\… (big or throwaway files: pasted pictures, backups)."""
    path = os.path.join(os.path.dirname(ai_models.ai_dir()), *parts)
    os.makedirs(path, exist_ok=True)
    return path


def _clean_old(folder, days):
    try:
        for e in os.scandir(folder):
            if e.is_file() and time.time() - e.stat().st_mtime > days * 86400:
                os.remove(e.path)
    except OSError:
        pass


def write_pdf(markdown, path):
    """Markdown -> a PDF (A4), with Qt's own text layout and PDF writer."""
    doc = QTextDocument()
    font = QFont("Segoe UI")
    font.setPointSizeF(11)
    doc.setDefaultFont(font)
    title = os.path.splitext(os.path.basename(path))[0]
    doc.setHtml(office.markdown_to_html(markdown, title))
    writer = QPdfWriter(path)
    writer.setPageSize(QPageSize(QPageSize.A4))
    writer.setPageMargins(QMarginsF(18, 18, 18, 18), QPageLayout.Millimeter)
    writer.setTitle(title)
    writer.setCreator("Martin the Cat")
    doc.print_(writer)
    del writer                      # finishes the file
    if not os.path.isfile(path) or os.path.getsize(path) < 200:
        raise IOError("the PDF couldn't be written")
    return True


class _Bridge(QObject):
    """Carries things from the AI worker thread to the GUI thread."""
    event = Signal(str, object)
    call = Signal(object)


class _GuiCall:
    def __init__(self, fn):
        self.fn, self.result, self.error, self.done = fn, None, None, threading.Event()


class AppToolContext(ai_tools.ToolContext):
    """Connects the AI's tools to the app. Callable from any thread: the parts
    that touch the app or Qt are run on the GUI thread."""

    def __init__(self, app):
        self.app = app

    @property
    def allow_commands(self):
        return self.app.config["allow_commands"]

    def confirm(self, question):
        return self.app.on_gui(lambda: self.app.ask_user(question))

    def timer(self, action, minutes):
        return self.app.on_gui(lambda: self.app.ai_timer(action, minutes))

    def reminder(self, minutes, message):
        return self.app.on_gui(lambda: self.app.add_reminder(minutes, message))

    def clipboard(self, action, text):
        def run():
            cb = QGuiApplication.clipboard()
            if action == "write":
                cb.setText(text)
                return text
            return cb.text()
        return self.app.on_gui(run)

    def screenshot(self, path):
        return self.app.on_gui(lambda: QGuiApplication.primaryScreen().grabWindow(0).save(path))

    def distractions(self, action, keyword):
        return self.app.on_gui(lambda: self.app.ai_distractions(action, keyword))

    def cat(self, action):
        return self.app.on_gui(lambda: self.app.ai_cat(action))

    def backups_folder(self):
        return local_dir("backups")

    def make_pdf(self, markdown, path):
        return self.app.on_gui(lambda: write_pdf(markdown, path))

    def draw(self, prompt, shape, steps=None, seed=None):
        return self.app.draw_picture(prompt, shape, steps, seed)

    def file_made(self, path):
        self.app.on_gui(lambda: self.app.chat.add_made(path))

    def show(self, kind, text):
        """Martin does it on screen: walks to the Start button and types, or types into the
        browser's address bar. Waits until he's done. None: do it the quick way instead."""
        app = self.app
        if not app.config["show_actions"] or not app.can_show():
            return None
        start = None
        if kind == "start" or not winapi.browser_windows():
            start = winapi.start_button_rect()[0]       # slow the first time (asks UI Automation)
        done = threading.Event()
        box = {}

        def finished(result, reason):
            box.update(result=result, reason=reason)
            done.set()
        if not app.on_gui(lambda: app.start_show(kind, text, finished, start)):
            return None
        if not done.wait(120):
            app.on_gui(lambda: app.show.cancel("it took too long"))
            return None
        return box.get("result")


class ShowEnv:
    """What a show (Martin pressing buttons and typing) needs from the app and Windows."""

    def __init__(self, app):
        self.app = app

    @property
    def keyboard(self):
        return self.app.keyboard

    def floor_at(self, x):
        return floor_for(self.app.platforms, x)

    def window_platform(self, hwnd, x):
        plats = [p for p in self.app.platforms if p.kind == "window" and p.hwnd == hwnd]
        return next((p for p in plats if p.holds(x)), plats[0] if plats else None)

    def stamp(self, x, y):
        self.app.stamp_win.stamp(x, y)
        winapi.make_topmost(int(self.app.stamp_win.winId()))

    def start_open(self):
        return winapi.start_menu_open()

    def describe_focus(self):
        return winapi.describe_focus()

    def press_start(self):
        winapi.send_key(winapi.VK_LWIN)

    def type_text(self, text):
        winapi.type_text(text)

    def send_key(self, vk, *mods):
        winapi.send_key(vk, *mods)

    def focus_rect(self):
        fg = winapi.foreground_raw()
        return self.app.to_logical(fg[3]) if fg and fg[3] else None

    def focused(self, hwnd):
        fg = winapi.foreground_raw()
        return bool(fg) and fg[0] == hwnd

    def focused_process(self):
        fg = winapi.foreground_raw()
        return fg[2] if fg else None

    def focus(self, hwnd):
        winapi.window_command(hwnd, "focus")

    def browsers(self):
        found = [(w.hwnd, self.app.to_logical(w.rect), w.process, w.title) for w in winapi.browser_windows()]
        if not found:     # a browser that's just starting may have no title yet: the focused window counts
            fg = winapi.foreground_raw()
            if fg and fg[2] in winapi.BROWSERS and fg[3] and fg[3][2] - fg[3][0] > 300:
                found = [(fg[0], self.app.to_logical(fg[3]), fg[2], "")]
        return found

    def default_browser(self):
        found = winapi.default_browser()
        return found[0] if found else None

    def browser_name(self, process):
        return winapi.BROWSERS.get(process, "the browser")


class MartinTheCatApp(QObject):
    def __init__(self, qapp, selftest=False):
        super().__init__()
        self.qapp = qapp
        self.selftest = selftest
        self.config = Config()
        self.timer = FocusTimer()
        self.rng = random.Random()
        self.pid = os.getpid()
        self.hidden_by_user = False
        self.hidden_for_fullscreen = False
        self.chasing = None            # hwnd being chased
        self.chase_started = 0.0
        self.windows = []              # [(hwnd, logical rect, WinInfo)] front-most first
        self.platforms = []
        self.areas = []
        self._last_frame = time.monotonic()
        self._last_focus_count = 0.0
        self.timer_len_minutes = 0.0
        self.swatted = False
        self._idle_nap = False

        sdir = sprite_dir()
        with open(os.path.join(sdir, "cat.json"), encoding="utf-8") as f:
            meta = json.load(f)
        self.avatar = os.path.join(sdir, "avatar.png")
        self.icon = QIcon(self.avatar)
        qapp.setWindowIcon(self.icon)

        self.sim = CatSim(meta, self.config["size"], self.rng)
        self.cat = CatWindow(self.sim, sdir)
        self.bubble = SpeechBubble()
        self.chat = ChatBox()
        self.chat.set_identity(self.config["cat_name"], self.avatar)
        self.chat.paste_folder = local_dir("pasted")
        _clean_old(self.chat.paste_folder, days=7)
        self.clock = TimerClock()
        self.clock.set_scale(self.config["size"] / 150.0)
        self.toy = ToySim(radius=self.config["size"] * 0.11)
        self.toy_win = ToyWindow(self.toy)
        self.keyboard = PawKeyboard()
        self.stamp_win = PawStamp()
        self.show = Show(ShowEnv(self), self.sim)
        self.play = Play(self.sim, self.toy, say=lambda text: self.say(text, 2.5), rng=self.rng)
        self._toy_grab_off = (0.0, 0.0)
        self._toy_last = time.monotonic()

        self.bridge = _Bridge()
        self.bridge.event.connect(self._ai_event, Qt.QueuedConnection)
        self.bridge.call.connect(self._run_gui_call, Qt.QueuedConnection)
        self.tool_ctx = AppToolContext(self)
        self.assistant = Assistant(lambda name, args: ai_tools.execute(name, args, self.tool_ctx),
                                   self.bridge.event.emit)
        self.painter = Painter()
        self.reminders = []
        self._answer = ""
        # streamed text is shown at most every 50 ms; the final answer cancels a pending update
        self._flush_timer = QTimer(self, singleShot=True, interval=50)
        self._flush_timer.timeout.connect(self._flush_answer)
        self._answer_final = True
        self._last_cursor = (None, 0.0)
        self._setup_dialog = None
        self._minute = 0

        self.cat.clicked.connect(self.toggle_chat)
        self.cat.double_clicked.connect(self.pet)
        self.cat.menu_requested.connect(self.show_menu)
        self.cat.grabbed.connect(self._on_grab)
        self.chat.submitted.connect(self.on_message)
        self.chat.closed.connect(self._chat_closed)
        self.chat.setup_requested.connect(self.open_ai_setup)
        self.chat.reset_requested.connect(self.assistant.reset)
        self.toy_win.grabbed.connect(self._toy_grabbed)
        self.toy_win.dragged.connect(self._toy_dragged)
        self.toy_win.released.connect(self._toy_released)
        self.clock.clicked.connect(self.toggle_pause)
        self.clock.menu_requested.connect(self.show_menu)

        self._make_tray()
        self._refresh_world()
        self._spawn()
        self.toy_to_corner()
        if winapi.IS_WINDOWS:     # finding the Start button takes a second the first time: do it now
            threading.Thread(target=lambda: winapi.start_button_rect(), daemon=True).start()

        self.frame_timer = QTimer(self, interval=33, timeout=self._frame)
        self.world_timer = QTimer(self, interval=120, timeout=self._refresh_world)
        self.slow_timer = QTimer(self, interval=1000, timeout=self._each_second)
        self.frame_timer.start()
        self.world_timer.start()
        self.slow_timer.start()
        self.cat.show()
        if self.config["toy"]:
            self.toy_win.show()

        if not self.config["welcomed"] and not selftest:
            QTimer.singleShot(1800, lambda: self.say(brain.say("welcome", name=self.config["cat_name"]), 9))
            self.config["welcomed"] = True
            self.config.save()

    # ---- the world ---------------------------------------------------------------------
    def _screens_areas(self):
        return [Area(s.availableGeometry().left(), s.availableGeometry().top(),
                     s.availableGeometry().right() + 1, s.availableGeometry().bottom() + 1)
                for s in QGuiApplication.screens()]

    def to_logical(self, rect):
        """Physical-pixel rect (from Windows) -> Qt's logical points."""
        l, t, r, b = rect
        cx, cy = (l + r) / 2, (t + b) / 2
        best = QGuiApplication.primaryScreen()
        for s in QGuiApplication.screens():
            g, d = s.geometry(), s.devicePixelRatio()
            if g.x() <= cx < g.x() + g.width() * d and g.y() <= cy < g.y() + g.height() * d:
                best = s
                break
        g, d = best.geometry(), best.devicePixelRatio()
        return (g.x() + (l - g.x()) / d, g.y() + (t - g.y()) / d,
                g.x() + (r - g.x()) / d, g.y() + (b - g.y()) / d)

    def to_physical(self, x, y):
        for s in QGuiApplication.screens():
            g = s.geometry()
            if g.contains(int(x), int(y)):
                d = s.devicePixelRatio()
                return g.x() + (x - g.x()) * d, g.y() + (y - g.y()) * d
        return x, y

    def _refresh_world(self):
        try:
            self.areas = self._screens_areas()
            infos = winapi.list_windows(exclude_pid=self.pid)
            self.windows = [(w.hwnd, self.to_logical(w.rect), w) for w in infos]
            plats = compute_platforms([(h, r) for h, r, _ in self.windows], self.areas,
                                      headroom=self.sim.size * 1.15)
            if self.chat.isVisible():
                g = self.chat.geometry()
                plats.append(Platform(g.left() + 16, g.right() - 16, g.top() + 1, CHAT_HWND, "chat", g.left()))
            self.platforms = plats
        except Exception:
            log.exception("refreshing windows failed")

    def _spawn(self):
        scr = QGuiApplication.primaryScreen().availableGeometry()
        x = scr.left() + scr.width() * self.rng.uniform(0.55, 0.8)
        self.sim.update(0, self.platforms)
        self.sim.spawn(x, scr.top() + scr.height() * 0.15)

    # ---- every frame ------------------------------------------------------------------------
    def _frame(self):
        now = time.monotonic()
        dt, self._last_frame = now - self._last_frame, now
        try:
            cursor = self.cursor_pos()
            self.play.update(dt, self.platforms, cursor)
            self.show.update(dt)
            if self.toy.state == "flying":
                self.toy.update(dt, self._toy_area())
            if self.show.gaze is not None:
                self.sim.look_at(self.show.gaze)             # watching the paw type
            elif self.play.active and self.play.state != "fetch":
                self.sim.look_at((self.toy.x, self.toy.y))   # eyes on the toy
            else:
                self.sim.look_at(self._gaze_point(now))
            self.sim.update(dt, self.platforms)
            self.keyboard.tick(dt)
            self.stamp_win.tick(dt)
            if self.toy.state == "carried" and self.play.state == "fetch":
                mx, my = self.play.mouth()
                self.toy.carry(mx, my + self.toy.r * 0.4)
            if not self.toy_win.isHidden():
                self.toy_win.sync(self._toy_area()[3])
            if not self.cat.isHidden():
                self.cat.sync()
                if self.bubble.active:
                    tip = self.cat.head_point()
                    self.bubble.place(tip, self._area_at(tip))
        except Exception:
            log.exception("frame failed")

    def cursor_pos(self):
        pos = QCursor.pos()
        return (pos.x(), pos.y())

    # ---- the toy ------------------------------------------------------------------------
    def _toy_area(self):
        """(left, top, right, bottom) of the screen work area the toy is over (same as Martin's floor)."""
        areas = self.areas or self._screens_areas()
        a = next((a for a in areas if a.left <= self.toy.x < a.right), None) or \
            min(areas, key=lambda a: min(abs(a.left - self.toy.x), abs(a.right - self.toy.x)))
        return (a.left, a.top, a.right, a.bottom)

    def toy_to_corner(self):
        areas = self.areas or self._screens_areas()
        prim = QGuiApplication.primaryScreen().geometry()
        a = next((a for a in areas if a.left <= prim.center().x() < a.right), areas[0])
        self.toy.place(a.left + self.toy.r * 3, a.bottom)
        if self.play.active:
            self.play.stop()
        self.toy_win.sync(a.bottom)

    def _toy_grabbed(self, pos):
        self._toy_grab_off = (self.toy.x - pos.x(), self.toy.y - pos.y())
        self._toy_last = time.monotonic()
        self.toy.grab()
        self.toy_win.raise_()
        self.play.grabbed()
        self.bubble.dismiss()

    def _toy_dragged(self, pos):
        now = time.monotonic()
        self.toy.hold_at(pos.x() + self._toy_grab_off[0], pos.y() + self._toy_grab_off[1], now - self._toy_last)
        self._toy_last = now
        self.toy_win.sync(self._toy_area()[3])

    def _toy_released(self, pos):
        if time.monotonic() - self._toy_last > 0.12:     # held still before letting go: just a drop
            self.toy.vx = self.toy.vy = 0.0
        self.toy.throw()
        self.play.thrown()

    def toggle_toy(self):
        self.config["toy"] = not self.config["toy"]
        self.config.save()
        if self.config["toy"]:
            self.toy_to_corner()
            self.toy_win.show()
        else:
            self.play.stop()
            self.toy_win.hide()

    def _gaze_point(self, now):
        """Where Martin should look: the mouse pointer, unless it hasn't moved for a while."""
        pos = QCursor.pos()
        p = (pos.x(), pos.y())
        last, since = self._last_cursor
        if p != last:
            self._last_cursor = (p, now)
            return p
        return p if now - since < 15 else None

    def _area_at(self, pt):
        s = QGuiApplication.screenAt(pt.toPoint()) or QGuiApplication.primaryScreen()
        return s.availableGeometry()

    def _each_second(self):
        try:
            self._tick_timer()
            self._watch_distractions()
            self._watch_fullscreen()
            self._watch_idle()
            self._minute += 1
            if self._minute % 60 == 0:
                self.assistant.tick(idle_unload_minutes=20)
                self.painter.tick(idle_unload_minutes=5)       # gives the graphics memory back
            for w in (self.cat, self.clock, self.toy_win, self.keyboard, self.bubble):
                if w.isVisible():
                    winapi.make_topmost(int(w.winId()))
        except Exception:
            log.exception("periodic check failed")

    # ---- speech ---------------------------------------------------------------------------------
    def say(self, text, seconds=None):
        if self.cat.isHidden():
            return
        self.bubble.say(text, seconds)
        tip = self.cat.head_point()
        self.bubble.place(tip, self._area_at(tip))

    # ---- chat ------------------------------------------------------------------------------------
    def toggle_chat(self):
        if self.chat.isVisible():
            self.chat.close_box()
        else:
            self.open_chat()

    def open_chat(self):
        if self.cat.isHidden():
            self.show_cat()
        sx = self.sim.x
        screen = QGuiApplication.screenAt(QPointF(sx, self.sim.y - 5).toPoint()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        w, h = self.chat.width(), self.chat.height()
        x = min(max(sx - w * 0.68, area.left() + 8), area.right() - w - 8)
        y = area.bottom() - h - max(18, int(self.sim.size * 0.12))
        if self.sim.platform is not None and self.sim.platform.kind == "window":
            y = min(y, int(self.sim.y) + 24)
        y = max(y, area.top() + int(self.sim.size * 1.3))
        self.chat.move(int(x), int(y))
        self.chat.set_ai_state(self.ai_ready(), self._brain_label())
        self.chat.open_box()
        if self.ai_ready():
            self.assistant.warm_up(self.ai_settings())
        self._refresh_world()
        chat_plat = next((p for p in self.platforms if p.kind == "chat"), None)
        self.sim.mode = "chat"
        if chat_plat is not None:
            spot = min(max(sx, chat_plat.x1 + w * 0.55), chat_plat.x2 - self.sim.margin())
            self.sim.go_to(spot, chat_plat, then=[("pose", "sit", 4.0)])

    def _brain_label(self):
        if self.config["brain"] == "claude":
            return "Claude"
        return ai_models.MODELS[self.config["model"]]["label"].split(" - ")[0] + " · on this PC"

    def open_ai_setup(self, mode="all"):
        from .setup_dialog import SetupDialog
        if self._setup_dialog is not None and self._setup_dialog.isVisible():
            self._setup_dialog.raise_()
            self._setup_dialog.activateWindow()
            return
        self._setup_dialog = SetupDialog(self.config, self.icon, mode=mode if isinstance(mode, str) else "all")
        self._setup_dialog.finished_ok.connect(self._ai_installed)
        self._setup_dialog.show()

    def open_drawing_setup(self):
        self.open_ai_setup("images")

    def _ai_installed(self):
        self.assistant.reset()
        self.chat.set_ai_state(self.ai_ready(), self._brain_label())
        draw = "Try: /draw a ginger cat in a top hat 🎨"
        if self.ai_ready() and self.drawing_ready():
            self.reply("My brain and my paints are ready! Ask me anything, or tell me to draw something. " + draw, 9)
        elif self.drawing_ready():
            self.reply("My paints are ready! " + draw, 8)
        else:
            self.reply("My brain is ready! Ask me anything, or tell me to do something on your PC. 🐾", 8)

    def _chat_closed(self):
        self._refresh_world()
        self.sim.mode = self._base_mode()
        self.sim.refresh()

    def _base_mode(self):
        return "focus" if self.timer.phase == FOCUS else "free"

    def status_text(self):
        if self.timer.phase == FOCUS:
            s = "focus session, %s left" % fmt_clock(self.timer.remaining())
        elif self.timer.phase == BREAK:
            s = "on a break, %s left" % fmt_clock(self.timer.remaining())
        else:
            s = "no timer running"
        if self.timer.paused:
            s += " (paused)"
        day = self.config.day()
        return s + "; today: %d sessions, %s focused" % (day["sessions"], fmt_minutes(day["focus_minutes"]))

    def ai_ready(self):
        cfg = self.config
        if cfg["brain"] == "claude":
            return bool(winapi.unprotect(cfg["api_key"]))
        return ai_models.ready(cfg["model"], cfg["llama_variant"])

    def ai_settings(self):
        cfg = self.config
        return {"brain": cfg["brain"], "model": cfg["model"], "use_gpu": cfg["use_gpu"],
                "variant": cfg["llama_variant"], "api_key": winapi.unprotect(cfg["api_key"]),
                "cat_name": cfg["cat_name"], "status": self.status_text()}

    def can_show(self):
        """Martin can press real buttons and type (Windows only)."""
        return winapi.IS_WINDOWS

    def start_show(self, kind, text, on_done, start_button=None):
        """Starts Martin doing it on screen (GUI thread). False if he's busy with another show."""
        if self.show.active or self.cat.isHidden():
            return False
        if self.play.active:
            self.play.stop()
        rect = self.to_logical(start_button) if start_button else None
        self.bubble.dismiss()
        return self.show.start(kind, text, on_done, start_button=rect)

    def can_see(self):
        """Martin can look at pictures (Claude always can; the built-in model needs its picture reader)."""
        return self.config["brain"] == "claude" or ai_models.vision_installed(self.config["model"])

    DRAW_COMMAND = re.compile(r"^/(?:draw|paint|image|img)\s+(.+)$", re.I | re.S)

    def draw_settings(self):
        cfg = self.config
        return {"image_model": cfg["image_model"], "draw_variant": cfg["draw_variant"], "use_gpu": cfg["use_gpu"]}

    def drawing_ready(self):
        return Painter.ready(self.draw_settings())

    def offer_drawing_setup(self):
        self.reply("I need my painting set first - a one-time download of about %.1f GB, made for your graphics "
                   "card. Opening the setup…" % ai_models.IMAGE_MODELS[self.config["image_model"]]["size_gb"])
        QTimer.singleShot(600, self.open_drawing_setup)

    def draw_picture(self, prompt, shape="square", steps=None, seed=None):
        """Paints a picture (on the worker thread: the progress bar and the picture reach the chat through
        events). Returns the saved file's path; raises ValueError with a message the AI can pass on."""
        settings = self.draw_settings()
        if not Painter.ready(settings):
            self.on_gui(self.offer_drawing_setup)
            raise ValueError("drawing isn't set up yet: I opened the setup window for the user, so tell them to "
                             "click 'Download and start' and then ask again")
        emit = self.bridge.event.emit
        try:
            path, pic = self.painter.draw(prompt, shape, settings, ai_tools.pictures_dir(), steps, seed,
                                          progress=lambda f, label: emit("progress", (f, label)),
                                          status=lambda text: emit("status", text))
        except ImageError as e:
            raise ValueError("couldn't draw it: %s" % e)
        finally:
            emit("progress", None)
        caption = "%.1f s%s" % (pic.seconds, (" on " + pic.device) if pic.device else " on the processor")
        self.on_gui(lambda: self._picture_ready(path, caption))
        return path

    def _picture_ready(self, path, caption):
        self.chat.add_picture(path, caption)
        if not self.chat.isVisible():
            self.say("Your picture is ready! 🎨 Click me to see it.", 6)

    def _draw_command(self, prompt):
        """'/draw a ginger cat': paints it straight away, without the chat brain (which would only add
        waiting). Not-English text goes through the brain, because the painter only reads English."""
        if re.search("[^\x00-\x7f]", prompt) and self.ai_ready():
            if self.assistant.ask("Draw this picture: " + prompt, self.ai_settings()):
                self._answer = ""
                self.chat.start_answer()
                self.bubble.dismiss()
            else:
                self.chat.add_note(brain.say("busy"))
            return
        if not self.drawing_ready():
            self.offer_drawing_setup()
            return
        if self.painter.busy:
            self.chat.add_note(brain.say("busy"))
            return
        self._answer = ""
        self.chat.start_answer()
        self.bubble.dismiss()

        def work():
            try:
                self.draw_picture(prompt)
                self.bridge.event.emit("done", "Here you go! 🎨")
            except ValueError as e:
                self.bridge.event.emit("error", str(e))
        threading.Thread(target=work, daemon=True).start()

    def on_message(self, text, attachments=()):
        attachments = list(attachments or [])
        self.chat.add_user(text, attachments)
        m = self.DRAW_COMMAND.match(text.strip()) if not attachments else None
        if m:
            self._draw_command(m.group(1))
            return
        if self.ai_ready():
            pictures = [p for p in attachments if p.lower().endswith(tuple(ai_tools.IMAGE_EXT))]
            if pictures and len(pictures) == len(attachments) and not self.can_see():
                self.reply("I can't see pictures yet - I need my eyes first (a one-time download of about "
                           "%.1f GB). Opening the setup…" % ai_models.MODELS[self.config["model"]]["mmproj_gb"])
                QTimer.singleShot(600, self.open_ai_setup)
                return
            if self.assistant.ask(text, self.ai_settings(), attachments):
                self._answer = ""
                self.chat.start_answer()
                self.bubble.dismiss()
            else:
                self.chat.add_note(brain.say("busy"))
            return
        intent = brain.parse(text) if not attachments else None
        if intent is not None:
            self.reply(self.perform(intent))
            return
        self.reply("I need my AI brain for that - it's a one-time download. Opening the setup…")
        QTimer.singleShot(600, self.open_ai_setup)

    def reply(self, text, seconds=None):
        """Martin answers: in the chat box if it's open, else in a speech bubble."""
        if self.chat.isVisible():
            self.chat.add_answer(text)
        else:
            self.say(text, seconds)

    # ---- the assistant's progress (GUI thread) ----------------------------------------
    def _ai_event(self, kind, data):
        if kind == "status":
            self.chat.set_status(data)
            if not self.chat.isVisible():
                self.bubble.say("", typing=True)
        elif kind == "delta":
            self._answer = data
            self._answer_final = False
            if not self._flush_timer.isActive():
                self._flush_timer.start()
        elif kind == "progress":
            if data is None:
                self.chat.set_progress(None)
            else:
                self.chat.set_progress(*data)
                if not self.chat.isVisible():
                    self.bubble.say("Painting… %d%%" % round(data[0] * 100), typing=True)
        elif kind == "tool":
            name, args = data
            self.chat.add_tool(self._describe_tool(name, args))
        elif kind == "done":
            self._answer = data
            self._flush_timer.stop()
            self._flush_answer(final=True)
        elif kind == "error":
            self.chat.set_status("")
            self.chat.set_progress(None)
            self.reply("Mrrp… " + str(data))

    def _flush_answer(self, final=False):
        if self._answer_final and not final:
            return              # a late streaming update after the answer was finished
        self._answer_final = final
        if self.chat.isVisible() or not final:
            self.chat.set_answer(self._answer, final)
        if final:
            if not self.chat.isVisible():
                text = self._answer if len(self._answer) < 240 else self._answer[:230].rsplit(" ", 1)[0] + "… (click me)"
                self.say(text)

    @staticmethod
    def _describe_tool(name, args):
        nice = {"open_app": "opening %(name)s", "open_website": "opening %(url)s",
                "web_search": "searching the web for “%(query)s”", "get_weather": "checking the weather",
                "calculate": "calculating %(expression)s", "open_path": "opening %(path)s",
                "find_files": "looking for %(name)s", "read_file": "reading %(path)s",
                "write_note": "writing a note", "clipboard": "using the clipboard",
                "take_screenshot": "taking a screenshot", "system_info": "checking the PC",
                "media": "pressing %(action)s", "window": "%(action)s window %(target)s",
                "computer": "%(action)s", "run_powershell": "running a command", "timer": "timer: %(action)s",
                "set_reminder": "setting a reminder", "distractions": "updating the chase list", "cat": "%(action)s",
                "search_in_browser": "searching for “%(query)s”",
                "generate_image": "painting a picture",
                "create_file": "making %(name)s.%(file_type)s", "edit_file": "changing %(path)s",
                "view_image": "looking at %(path)s", "look_at_screen": "looking at the screen"}
        if "path" in args:
            args = dict(args, path=os.path.basename(str(args["path"]).rstrip("\\/")) or args["path"])
        try:
            return nice.get(name, name) % {k: str(v)[:60] for k, v in dict(args, **{
                k: "" for k in ("name", "url", "query", "expression", "path", "action", "target", "file_type")
                if k not in args}).items()}
        except (KeyError, TypeError, ValueError):
            return name

    # ---- running things on the GUI thread for the worker ------------------------------------
    def on_gui(self, fn, timeout=600):
        if QThread.currentThread() is self.thread():
            return fn()
        call = _GuiCall(fn)
        self.bridge.call.emit(call)
        if not call.done.wait(timeout):
            raise TimeoutError("the app didn't answer")
        if call.error is not None:
            raise call.error
        return call.result

    def _run_gui_call(self, call):
        try:
            call.result = call.fn()
        except Exception as e:
            call.error = e
        finally:
            call.done.set()

    def ask_user(self, question):
        box = QMessageBox(QMessageBox.Question, "Martin the Cat", question, QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        box.setWindowIcon(self.icon)
        box.setIconPixmap(self.icon.pixmap(64, 64))
        box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        return box.exec() == QMessageBox.Yes

    # ---- what the AI's tools do inside the app ------------------------------------------------
    def ai_timer(self, action, minutes):
        intent = brain.Intent({"focus": "focus", "break": "break", "pause": "pause", "resume": "resume",
                               "stop": "stop"}.get(action, "status"), minutes=minutes)
        self.perform(intent)
        if self.timer.running:
            return "Timer: %s, %s left%s." % (self.timer.phase, fmt_clock(self.timer.remaining()),
                                              " (paused)" if self.timer.paused else "")
        return "No timer is running now."

    def add_reminder(self, minutes, message):
        t = QTimer(self, singleShot=True)
        t.timeout.connect(lambda: self._remind(message, t))
        t.start(int(minutes * 60_000))
        self.reminders.append(t)
        at = _dt.datetime.now() + _dt.timedelta(minutes=minutes)
        return "Reminder set for %s." % at.strftime("%H:%M")

    def _remind(self, message, t):
        if t in self.reminders:
            self.reminders.remove(t)
        self._chime()
        if self.hidden_by_user:
            self.show_cat()
        self.sim.wake()
        self.say("⏰ " + message, 15)
        self.tray.showMessage("Martin the Cat", message, self.icon, 15000)

    def ai_distractions(self, action, keyword):
        if action == "list" or not keyword:
            return "Chased during focus: " + ", ".join(self.config["distractions"])
        return self.perform(brain.Intent("block" if action == "add" else "unblock", target=keyword))

    def ai_cat(self, action):
        {"nap": self.nap, "wake": self.wake, "come_here": self.call_here}.get(action, lambda: None)()
        return "Done."

    def perform(self, intent):
        """Runs a command and returns what the cat says about it."""
        a, cfg = intent.action, self.config
        if a == "focus":
            m = intent.minutes or cfg["focus_minutes"]
            self.start_focus(m)
            return brain.say("focus", m=int(m) if m == int(m) else m)
        if a == "break":
            m = intent.minutes or cfg["break_minutes"]
            self.start_break(m)
            return brain.say("break", m=int(m) if m == int(m) else m)
        if a == "stop":
            if not self.timer.running:
                return brain.say("stop_idle")
            self.stop_timer()
            return brain.say("stop")
        if a == "pause":
            self.timer.pause()
            self._update_clock()
            return brain.say("pause") if self.timer.running else brain.say("stop_idle")
        if a == "resume":
            self.timer.resume()
            self._update_clock()
            return brain.say("resume") if self.timer.running else brain.say("stop_idle")
        if a == "status":
            if self.timer.phase == FOCUS:
                return brain.say("status_focus", left=fmt_clock(self.timer.remaining()))
            if self.timer.phase == BREAK:
                return brain.say("status_break", left=fmt_clock(self.timer.remaining()))
            return brain.say("status_idle")
        if a == "stats":
            return self.stats_line()
        if a == "sleep":
            self.nap()
            return brain.say("sleep")
        if a == "wake":
            self.wake()
            return brain.say("wake")
        if a == "come":
            self.call_here()
            return brain.say("come")
        if a == "list":
            sites = ", ".join(brain.pretty_site(k) for k in cfg["distractions"]) or "nothing yet"
            return brain.say("list", sites=sites)
        if a == "block":
            kw = intent.target.lower()
            if kw not in cfg["distractions"]:
                cfg["distractions"] = cfg["distractions"] + [kw]
                cfg.save()
            return brain.say("block", t=intent.target)
        if a == "unblock":
            kw = intent.target.lower()
            if kw not in cfg["distractions"]:
                return brain.say("unblock_missing", t=intent.target)
            cfg["distractions"] = [k for k in cfg["distractions"] if k != kw]
            cfg.save()
            return brain.say("unblock", t=intent.target)
        if a == "rename":
            cfg["cat_name"] = intent.target
            cfg.save()
            self._make_menu()
            return brain.say("rename", t=cfg["cat_name"])
        if a == "pet":
            self.pet(quiet=True)
        return brain.say(a)

    def stats_line(self):
        day = self.config.day()
        streak = self.config.streak()
        line = "Today: %d session%s, %s of focus" % (day["sessions"], "" if day["sessions"] == 1 else "s",
                                                     fmt_minutes(day["focus_minutes"]))
        if day["blocked"]:
            line += ", %d distraction%s swatted" % (day["blocked"], "" if day["blocked"] == 1 else "s")
        if streak > 1:
            line += ". %d-day streak! 🔥" % streak
        return line + "."

    # ---- timer ------------------------------------------------------------------------------
    def start_focus(self, minutes):
        self._count_focus(final=False)
        self.timer.start_focus(minutes)
        self._last_focus_count = 0.0
        self.sim.mode = "chat" if self.chat.isVisible() else "focus"
        self._place_clock()
        if self.chat.isVisible():
            QTimer.singleShot(900, self.chat.close_box)
        self.sim.refresh()
        self._update_clock()

    def start_break(self, minutes):
        self._count_focus(final=False)
        self.timer.start_break(minutes)
        self.sim.mode = "chat" if self.chat.isVisible() else "free"
        self._place_clock()
        self.sim.refresh()
        self._update_clock()

    def stop_timer(self):
        self._count_focus(final=False)
        self.timer.stop()
        self.clock.hide()
        self.sim.mode = "chat" if self.chat.isVisible() else "free"
        self.sim.home = None
        self.sim.refresh()
        self._make_menu()

    def toggle_pause(self):
        if not self.timer.running:
            return
        if self.timer.paused:
            self.timer.resume()
            self.say(brain.say("resume"))
        else:
            self.timer.pause()
            self.say(brain.say("pause"))
        self._update_clock()

    def _count_focus(self, final):
        """Adds focus minutes done since the last count to today's stats."""
        if self.timer.phase != FOCUS:
            return
        done = self.timer.elapsed() / 60.0
        self.config.add_focus(done - self._last_focus_count, finished=final)
        self._last_focus_count = done
        self.config.save()

    def _place_clock(self):
        screen = QGuiApplication.screenAt(QPointF(self.sim.x, self.sim.y - 5).toPoint()) or \
            QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.clock.set_scale(self.config["size"] / 150.0)
        cw, ch = self.clock.width(), self.clock.height()
        x = area.right() - cw - int(area.width() * 0.08)
        self.clock.move(x, area.bottom() + 1 - ch)
        self.clock.show()
        self.clock.raise_()
        # Martin lies just left of the clock, front paws under it
        self.sim.home = x - self.sim.size * 0.75
        self._make_menu()

    def _update_clock(self):
        t = self.timer
        if not t.running:
            return
        self.clock.set_state(fmt_clock(t.remaining()), t.phase, t.progress(), t.paused)

    def _tick_timer(self):
        event = self.timer.tick()
        if self.timer.phase == FOCUS and self.timer.elapsed() / 60.0 - self._last_focus_count >= 1.0:
            self._count_focus(final=False)
        self._update_clock()
        if event == "focus_done":
            self.config.add_focus(self.timer_len_minutes - self._last_focus_count, finished=True)
            self.config.save()
            self._chime()
            self.say(brain.say("focus_done", m=int(round(self.timer_len_minutes))), 8)
            self.sim.wake()
            self.sim.mode = "free"
            self.timer.start_break(self.config["break_minutes"])
            self._update_clock()
            self.sim.refresh()
            self._make_menu()
        elif event == "break_done":
            self._chime()
            self.clock.set_state("00:00", "break", 1.0, done=True)
            QTimer.singleShot(8000, lambda: None if self.timer.running else self.clock.hide())
            self.say(brain.say("break_done"), 8)
            self.sim.wake()
            self._make_menu()
        self.timer_len_minutes = self.timer.length / 60.0 if self.timer.running else getattr(
            self, "timer_len_minutes", 0.0)

    def _chime(self):
        if not self.config["sound"]:
            return
        path = os.path.join(app_dir(), "chime.wav")
        try:
            if not os.path.exists(path):
                winapi.write_chime(path)
            if not winapi.play_chime(path):
                QApplication.beep()
        except Exception:
            log.exception("chime failed")

    # ---- distractions -----------------------------------------------------------------------------
    def _watch_distractions(self):
        if self.timer.phase != FOCUS or self.timer.paused:
            self.chasing = None
            return
        fg = winapi.foreground_window()
        if fg is None or fg.pid == self.pid:
            return
        kw = brain.find_distraction(fg.title, fg.process, self.config["distractions"])
        if self.chasing:
            if kw and fg.hwnd == self.chasing:
                if time.monotonic() - self.chase_started > 12:
                    self.chasing = None          # took too long: start over next second
                return
            if kw is None and not self.swatted:   # they switched away before the swat
                self.say(brain.say("fled"))
            self.chasing = None
            self.sim.refresh()
        if kw:
            self.chase(fg, kw)

    def chase(self, info, keyword):
        site = brain.pretty_site(keyword)
        self.chasing = info.hwnd
        self.swatted = False
        self.chase_started = time.monotonic()
        if self.hidden_by_user:
            return self._swat(info.hwnd, site)
        if winapi.is_fullscreen(info) or self.cat.isHidden():
            self._swat(info.hwnd, site)
            return
        self.say(brain.say("chase", site=site), 3)
        l, t, r, b = self.to_logical(info.rect)
        plat = None
        for p in self.platforms:
            if p.kind == "window" and p.hwnd == info.hwnd:
                if plat is None or abs((p.x1 + p.x2) / 2 - (l + r) / 2) < abs((plat.x1 + plat.x2) / 2 - (l + r) / 2):
                    plat = p
        if plat is not None:
            x = min(max(self.sim.x, plat.x1 + (plat.x2 - plat.x1) * 0.25), plat.x2 - (plat.x2 - plat.x1) * 0.25)
        else:
            plat = floor_for(self.platforms, (l + r) / 2)
            x = min(max((l + r) / 2, l + self.sim.size), r - self.sim.size)
        self.sim.chase(plat, x, lambda h=info.hwnd, s=site: self._swat(h, s))

    def _swat(self, hwnd, site):
        if self.chasing != hwnd:
            return
        self.swatted = True
        if self.config["distraction_action"] == "minimize":
            ok = winapi.minimize(hwnd)
            if ok:
                self.config.add_blocked()
                self.config.save()
                QTimer.singleShot(500, lambda: self.say(brain.say("chased")))
            else:
                self.say(brain.say("remind", site=site))
        else:
            self.say(brain.say("remind", site=site))
        QTimer.singleShot(1500, self._chase_over)

    def _chase_over(self):
        self.chasing = None
        self.sim.refresh()

    # ---- full screen apps and idle ------------------------------------------------------------------
    def _watch_fullscreen(self):
        fg = winapi.foreground_window()
        full = bool(fg and fg.pid != self.pid and winapi.is_fullscreen(fg))
        if full and not self.hidden_for_fullscreen and not self.chat.isVisible():
            self.hidden_for_fullscreen = True
            self._set_visible(False)
        elif not full and self.hidden_for_fullscreen:
            self.hidden_for_fullscreen = False
            if not self.hidden_by_user:
                self._set_visible(True)

    def _watch_idle(self):
        idle = winapi.idle_seconds()
        if idle > 240 and self.sim.state in ("idle", "walk") and not self.chat.isVisible():
            self._idle_nap = True
            self.sim.sleep()
        elif idle < 2 and self._idle_nap:
            self._idle_nap = False
            if self.sim.mode != "sleep":
                self.sim.wake()

    def _set_visible(self, on):
        for w in (self.cat, self.clock, self.toy_win) if on else (self.cat, self.clock, self.toy_win, self.bubble):
            if on:
                if w is self.clock and not self.timer.running:
                    continue
                if w is self.toy_win and not self.config["toy"]:
                    continue
                w.show()
            else:
                w.hide()

    def show_cat(self):
        self.hidden_by_user = False
        self._set_visible(True)
        self._make_menu()

    def hide_cat(self):
        self.hidden_by_user = True
        self.chat.close_box()
        self._set_visible(False)
        self._make_menu()

    # ---- little actions ---------------------------------------------------------------------------------
    def pet(self, quiet=False):
        self.sim.pet()
        if not quiet:
            self.say(brain.say("pet"), 2.5)

    def nap(self):
        self.sim.mode = "sleep"
        self.sim.sleep()
        self._make_menu()

    def wake(self):
        self.sim.mode = "chat" if self.chat.isVisible() else self._base_mode()
        self.sim.wake()
        self.sim.refresh()
        self._make_menu()

    def call_here(self):
        if self.cat.isHidden():
            self.show_cat()
        if self.sim.mode == "sleep":
            self.wake()
        pos = QCursor.pos()
        floor = floor_for(self.platforms, pos.x())
        if floor is not None:
            self.sim.go_to(pos.x(), floor, then=[("face", 1 if pos.x() > self.sim.x else -1),
                                                 ("pose", "sit", 6.0)])

    def _on_grab(self):
        self.bubble.dismiss()
        if self.sim.mode == "sleep":
            self.sim.mode = self._base_mode()

    # ---- tray and menus --------------------------------------------------------------------------------
    def _make_tray(self):
        self.tray = QSystemTrayIcon(self.icon, self)
        self.tray.setToolTip(APP_NAME)
        self.tray.activated.connect(lambda reason: self.toggle_chat()
                                    if reason == QSystemTrayIcon.Trigger else None)
        self._make_menu()
        self.tray.show()

    def _menu_actions(self, menu):
        name = self.config["cat_name"]
        cfg = self.config

        def add(text, fn, enabled=True):
            act = QAction(text, menu)
            act.triggered.connect(fn)
            act.setEnabled(enabled)
            menu.addAction(act)
            return act

        add("Talk to %s…" % name, self.open_chat)
        if not self.ai_ready():
            add("Set up %s's AI brain…" % name, self.open_ai_setup)
        if not self.drawing_ready():
            add("Set up %s's painting set…" % name, self.open_drawing_setup)
        menu.addSeparator()
        if self.timer.running:
            add("Resume" if self.timer.paused else "Pause", self.toggle_pause)
            add("Stop the timer", lambda: (self.stop_timer(), self.say(brain.say("stop"))))
            if self.timer.phase == FOCUS:
                add("Take a break now (%d min)" % cfg["break_minutes"],
                    lambda: self.say(self.perform(brain.Intent("break"))))
        else:
            add("Start focusing (%d min)" % cfg["focus_minutes"],
                lambda: self.say(self.perform(brain.Intent("focus"))))
            add("Take a break (%d min)" % cfg["break_minutes"],
                lambda: self.say(self.perform(brain.Intent("break"))))
        menu.addSeparator()
        add("Call %s here" % name, self.call_here)
        if self.sim.mode == "sleep":
            add("Wake %s up" % name, lambda: (self.wake(), self.say(brain.say("wake"))))
        else:
            add("Nap time", lambda: (self.nap(), self.say(brain.say("sleep"))))
        pictures = ai_tools.pictures_dir()
        if os.path.isdir(pictures) and hasattr(os, "startfile"):
            add("Open %s's pictures" % name, lambda: os.startfile(pictures))
        if self.hidden_by_user:
            add("Show %s" % name, self.show_cat)
        else:
            add("Hide %s" % name, self.hide_cat)
        if self.config["toy"]:
            add("Put the toy back in the corner", self.toy_to_corner)
            add("Hide the toy", self.toggle_toy)
        else:
            add("Show the toy", self.toggle_toy)
        menu.addSeparator()
        add(self.stats_line(), lambda: self.say(self.stats_line()))
        add("Settings…", self.open_settings)
        add("Open app folder", lambda: os.startfile(app_dir()) if hasattr(os, "startfile") else None)
        menu.addSeparator()
        add("Quit", self.quit)

    def _make_menu(self):
        """(Re)builds the tray menu. It is also rebuilt each time it opens, so it's never stale."""
        menu = getattr(self, "_tray_menu", None)
        if menu is None:
            menu = self._tray_menu = theme.round_menu(QMenu())
            menu.aboutToShow.connect(self._make_menu)
            self.tray.setContextMenu(menu)
        menu.clear()
        self._menu_actions(menu)

    def show_menu(self, pos):
        menu = theme.round_menu(QMenu())
        self._menu_actions(menu)
        menu.exec(pos)

    def open_settings(self):
        from .settings_dialog import SettingsDialog
        dlg = SettingsDialog(self.config, self.avatar, open_setup=self.open_ai_setup,
                             open_drawing=self.open_drawing_setup)
        if dlg.exec():
            dlg.apply()
            self.sim.set_size(self.config["size"])
            self.cat.resize_for_size()
            self.toy_win.resize_for(self.config["size"] * 0.11)
            self.toy_to_corner()
            self.clock.set_scale(self.config["size"] / 150.0)
            if self.timer.running:
                self._place_clock()
            winapi.set_autostart(self.config["start_with_windows"])
            self.assistant.reset()
            self.chat.set_identity(self.config["cat_name"], self.avatar)
            self._make_menu()

    def quit(self):
        self._count_focus(final=False)
        self.assistant.shutdown()
        self.painter.shutdown()
        self.tray.hide()
        self.qapp.quit()


# ---- start-up -----------------------------------------------------------------------------------------------
def _setup_logging():
    path = os.path.join(app_dir(), "martin.log")
    try:
        if os.path.exists(path) and os.path.getsize(path) > 1_000_000:
            os.replace(path, path + ".old")
    except OSError:
        pass
    logging.basicConfig(filename=path, level=logging.INFO, encoding="utf-8",
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.excepthook = lambda *exc: log.critical("uncaught", exc_info=exc)


def _already_running():
    """If another copy is running, ask it to open the chat box and return True."""
    sock = QLocalSocket()
    sock.connectToServer("MartinTheCat-" + (os.environ.get("USERNAME") or os.environ.get("USER") or "me"))
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.waitForBytesWritten(300)
        sock.disconnectFromServer()
        return True
    return False


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    if "--fake-window" in argv:     # used by the self-test: a stand-in for a distracting browser window
        from .selftest import fake_window
        return fake_window(argv[argv.index("--fake-window") + 1])
    selftest = "--selftest" in argv
    if selftest:
        os.environ.setdefault("MARTIN_HOME", os.path.join(os.getcwd(), "selftest-home"))
    _setup_logging()
    log.info("Martin the Cat %s starting", __version__)
    QGuiApplication.setApplicationName(APP_NAME)
    qapp = QApplication(argv)
    qapp.setQuitOnLastWindowClosed(False)
    theme.apply(qapp)
    if not selftest and _already_running():
        return 0
    server = QLocalServer()
    name = "MartinTheCat-" + (os.environ.get("USERNAME") or os.environ.get("USER") or "me")
    QLocalServer.removeServer(name)
    server.listen(name)
    app = MartinTheCatApp(qapp, selftest=selftest)

    def on_connection():
        conn = server.nextPendingConnection()
        if conn is not None:
            conn.readyRead.connect(lambda: (conn.readAll(), app.show_cat(), app.open_chat()))
    server.newConnection.connect(on_connection)
    if selftest:
        from .selftest import SelfTest
        app._selftest = SelfTest(app)
        app._selftest.start()
    code = qapp.exec()
    code = getattr(app, "_selftest_code", code)
    if selftest:
        # The report and screenshots are written. Qt's and Python's teardown crashes now and then on the build
        # machine (exit code 0xC0000409) and would fail a run whose checks all passed: leave at once instead.
        try:
            logging.shutdown()
            for stream in (sys.stdout, sys.stderr):     # both are None in the windowed .exe
                if stream is not None:
                    stream.flush()
        except Exception:
            pass
        os._exit(code)
    return code
