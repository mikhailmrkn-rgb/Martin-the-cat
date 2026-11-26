"""Martin the Cat: a desktop cat that keeps you company and chases distractions away."""

import json
import logging
import os
import random
import sys
import time

from PySide6.QtCore import QObject, QPointF, QRect, QTimer, Signal
from PySide6.QtGui import QAction, QCursor, QGuiApplication, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import __version__, brain, claude, winapi
from .config import APP_NAME, Config, app_dir
from .focus import BREAK, FOCUS, FocusTimer, fmt_clock, fmt_minutes
from .sim import Area, CatSim, Platform, compute_platforms, floor_for
from .widgets import CatWindow, ChatBox, SpeechBubble, TimerClock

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


class _Bridge(QObject):
    """Carries results from the Claude worker thread to the GUI thread."""
    reply = Signal(str)
    action = Signal(str, dict)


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
        self.clock = TimerClock()
        self.clock.set_scale(self.config["size"] / 150.0)

        self.bridge = _Bridge()
        self.bridge.reply.connect(self._claude_reply)
        self.bridge.action.connect(self._claude_action)
        self.claude = claude.ClaudeChat(on_reply=self.bridge.reply.emit, on_action=self._claude_action_from_worker)
        self._action_results = {}

        self.cat.clicked.connect(self.toggle_chat)
        self.cat.double_clicked.connect(self.pet)
        self.cat.menu_requested.connect(self.show_menu)
        self.cat.grabbed.connect(self._on_grab)
        self.chat.submitted.connect(self.on_message)
        self.chat.closed.connect(self._chat_closed)
        self.clock.clicked.connect(self.toggle_pause)
        self.clock.menu_requested.connect(self.show_menu)

        self._make_tray()
        self._refresh_world()
        self._spawn()

        self.frame_timer = QTimer(self, interval=33, timeout=self._frame)
        self.world_timer = QTimer(self, interval=120, timeout=self._refresh_world)
        self.slow_timer = QTimer(self, interval=1000, timeout=self._each_second)
        self.frame_timer.start()
        self.world_timer.start()
        self.slow_timer.start()
        self.cat.show()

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
            self.sim.update(dt, self.platforms)
            if not self.cat.isHidden():
                self.cat.sync()
                if self.bubble.active:
                    tip = self.cat.head_point()
                    self.bubble.place(tip, self._area_at(tip))
        except Exception:
            log.exception("frame failed")

    def _area_at(self, pt):
        s = QGuiApplication.screenAt(pt.toPoint()) or QGuiApplication.primaryScreen()
        return s.availableGeometry()

    def _each_second(self):
        try:
            self._tick_timer()
            self._watch_distractions()
            self._watch_fullscreen()
            self._watch_idle()
            for w in (self.cat, self.clock, self.bubble):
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
        self.chat.open_box()
        self._refresh_world()
        chat_plat = next((p for p in self.platforms if p.kind == "chat"), None)
        self.sim.mode = "chat"
        if chat_plat is not None:
            spot = min(max(sx, chat_plat.x1 + w * 0.55), chat_plat.x2 - self.sim.margin())
            self.sim.go_to(spot, chat_plat, then=[("pose", "sit_front", 4.0)])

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

    def on_message(self, text):
        intent = brain.parse(text)
        key = winapi.unprotect(self.config["api_key"])
        if intent is None and key and claude.available():
            if self.claude.ask(text, self.status_text(), key, self.config["cat_name"]):
                self.bubble.say("", typing=True)
            else:
                self.say(brain.say("busy"))
            return
        self.say(self.perform(intent) if intent else brain.say("unknown"))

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

    # Claude's tool calls arrive on its worker thread: hand them to the GUI thread.
    def _claude_action_from_worker(self, name, args):
        self.bridge.action.emit(name, args)
        return {"start_focus": "Focus timer started.", "start_break": "Break timer started.",
                "stop_timer": "Timer stopped.", "take_nap": "Napping.",
                "block_site": "Added to the chase list.", "unblock_site": "Removed from the chase list."
                }.get(name, "done")

    def _claude_action(self, name, args):
        mins = args.get("minutes")
        try:
            mins = float(mins) if mins is not None else None
        except (TypeError, ValueError):
            mins = None
        mapping = {"start_focus": brain.Intent("focus", minutes=mins and min(240.0, max(1.0, mins))),
                   "start_break": brain.Intent("break", minutes=mins and min(120.0, max(1.0, mins))),
                   "stop_timer": brain.Intent("stop"), "take_nap": brain.Intent("sleep"),
                   "block_site": brain.Intent("block", target=str(args.get("keyword", "")).strip()[:60]),
                   "unblock_site": brain.Intent("unblock", target=str(args.get("keyword", "")).strip()[:60])}
        intent = mapping.get(name)
        if intent is None or (intent.action in ("block", "unblock") and not intent.target):
            return
        self.perform(intent)

    def _claude_reply(self, text):
        self.say(text)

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
        # the cat rests just left of the clock, half behind it
        self.sim.home = x - self.sim.size * 0.34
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
        for w in (self.cat, self.clock) if on else (self.cat, self.clock, self.bubble):
            if on:
                if w is self.clock and not self.timer.running:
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
                                                 ("pose", "sit_front", 6.0)])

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
        if self.hidden_by_user:
            add("Show %s" % name, self.show_cat)
        else:
            add("Hide %s" % name, self.hide_cat)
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
            menu = self._tray_menu = QMenu()
            menu.aboutToShow.connect(self._make_menu)
            self.tray.setContextMenu(menu)
        menu.clear()
        self._menu_actions(menu)

    def show_menu(self, pos):
        menu = QMenu()
        self._menu_actions(menu)
        menu.exec(pos)

    def open_settings(self):
        from .settings_dialog import SettingsDialog
        dlg = SettingsDialog(self.config, self.avatar)
        if dlg.exec():
            dlg.apply()
            self.sim.set_size(self.config["size"])
            self.cat.resize_for_size()
            self.clock.set_scale(self.config["size"] / 150.0)
            if self.timer.running:
                self._place_clock()
            winapi.set_autostart(self.config["start_with_windows"])
            self.claude.reset()
            self._make_menu()

    def quit(self):
        self._count_focus(final=False)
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
    return getattr(app, "_selftest_code", code)
