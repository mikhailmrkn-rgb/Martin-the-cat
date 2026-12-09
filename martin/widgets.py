"""The windows on screen: the cat, its speech bubble, the chat box and the focus clock.

All of them are frameless, see-through, always-on-top windows. Windows only
sends clicks to their visible pixels, so the empty parts never get in the way.
"""

import math
import os
import re
import tempfile
import time

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QImage, QKeySequence, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QRadialGradient, QRegion)
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTextBrowser, QVBoxLayout, QWidget)

from .links import open_link, reveal_link

UI_FONT = "Segoe UI"


def overlay_flags(focusable=False, click_through=False):
    f = (Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint)
    if not focusable:
        f |= Qt.WindowDoesNotAcceptFocus
    if click_through:
        f |= Qt.WindowTransparentForInput
    return f


def _setup_overlay(w, focusable=False, click_through=False):
    w.setWindowFlags(overlay_flags(focusable, click_through))
    w.setAttribute(Qt.WA_TranslucentBackground)
    w.setAttribute(Qt.WA_NoSystemBackground)
    if not focusable:
        w.setAttribute(Qt.WA_ShowWithoutActivating)


class CatWindow(QWidget):
    clicked = Signal()
    double_clicked = Signal()
    menu_requested = Signal(QPoint)
    grabbed = Signal()

    def __init__(self, sim, sprite_dir):
        super().__init__()
        _setup_overlay(self)
        self.setWindowTitle("Martin the Cat")
        self.sim = sim
        self.sprites = {}
        self.turns = {}       # pose -> head-turn frames and pupil pictures (for looking at the pointer)
        for pose in sim.meta:
            self.sprites[pose] = QPixmap(os.path.join(sprite_dir, sim.meta[pose]["file"]))
            t = sim.meta[pose].get("turn")
            if t:
                frames = [QPixmap(os.path.join(sprite_dir, f)) for f in t["frames"]]
                eyes = [{k: QPixmap(os.path.join(sprite_dir, e[k]["file"])) for k in ("pupil", "glint") if k in e}
                        for e in t["eyes"]]
                if all(not f.isNull() for f in frames):
                    self.turns[pose] = {"frames": frames, "eyes": eyes}
        self._cache = {}
        self._press = None
        self._drag = False
        self._grab_off = QPointF()
        self._last_drag_t = 0.0
        self._click_timer = QTimer(self, singleShot=True, timeout=self.clicked.emit)
        self.setCursor(Qt.OpenHandCursor)
        self.resize_for_size()

    # ---- geometry -------------------------------------------------------------------
    def resize_for_size(self):
        s = self.sim.size
        self.resize(int(s * 2.6), int(s * 2.4))
        self.anchor = QPointF(self.width() / 2, self.height() - max(10.0, s * 0.08))
        self._cache.clear()

    def sync(self):
        """Moves the window so its anchor sits on the cat's position, and repaints."""
        x = round(self.sim.x - self.anchor.x())
        y = round(self.sim.y - self.anchor.y())
        if x != self.x() or y != self.y():
            self.move(x, y)
        self.update()

    def head_point(self):
        """Screen point just above the cat's head (for the speech bubble)."""
        look = self.sim.look()
        w, h = self.sim.dims(look["pose"])
        h *= (1 - look["hidden"])
        return QPointF(self.sim.x, self.sim.y - h * look["sy"] - look["lift"] + 4)

    def _pixmap(self, pose, src=None, key=None):
        """The pose's picture (or another picture `src` of it, cached under `key`) scaled for the screen."""
        dpr = self.devicePixelRatioF() or 1.0
        ck = (pose, key, round(self.sim.scale, 4), dpr)
        pm = self._cache.get(ck)
        if pm is None:
            if src is None:
                src = self.sprites[pose]
                w, h = self.sim.dims(pose)
            else:
                w, h = src.width() * self.sim.scale, src.height() * self.sim.scale
            pm = src.scaled(QSize(max(1, round(w * dpr)), max(1, round(h * dpr))),
                            Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            pm.setDevicePixelRatio(dpr)
            self._cache[ck] = pm
        return pm

    # ---- drawing -----------------------------------------------------------------------
    def paintEvent(self, _):
        sim = self.sim
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        ax, ay = self.anchor.x(), self.anchor.y()
        look = sim.look()
        pose = look["pose"]
        w, h = sim.dims(pose)
        m = sim.meta[pose]
        gx, gy = m["ground_x"] * sim.scale, m["ground_y"] * sim.scale

        if sim.state in ("idle", "walk", "sleep", "swat"):
            sw = w * (0.55 if pose != "lie" else 0.75)
            grad = QRadialGradient(QPointF(ax, ay), sw / 2)
            grad.setColorAt(0.0, QColor(0, 0, 0, 70))
            grad.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.save()
            p.translate(ax, ay)
            p.scale(1.0, 0.13)
            p.translate(-ax, -ay)
            p.setPen(Qt.NoPen)
            p.setBrush(grad)
            p.drawEllipse(QPointF(ax, ay), sw / 2, sw / 2)
            p.restore()

        p.save()
        hidden = look["hidden"]
        if hidden > 0:
            p.setClipRect(QRectF(0, 0, self.width(), ay))   # peeks over the taskbar edge
        p.translate(ax, ay - look["lift"])
        p.rotate(look["rot"])
        p.scale(-look["sx"] if look["flip"] else look["sx"], look["sy"])
        target = QRectF(-gx, -gy + hidden * h, w, h)
        yaw, _ = look["head"] or (0.0, 0.0)
        ex, ey = look["eyes"] or (0.0, 0.0)
        if pose in self.turns and (abs(yaw) > 0.01 or abs(ex) > 0.02 or abs(ey) > 0.02):
            sign = -1 if look["flip"] else 1      # the painter is mirrored: turn the other way in the picture
            self._draw_looking(p, pose, target, sign * yaw, sign * ex, ey)
        else:
            pm = self._pixmap(pose)
            p.drawPixmap(target, pm, QRectF(pm.rect()))
        p.restore()

        self._draw_effects(p, ax, ay - h * look["sy"] * (1 - hidden), w)
        p.end()

    def _turn_frame(self, pose, i):
        """The whole pose with head-turn frame i pasted in, at full size, then scaled (cached)."""
        dpr = self.devicePixelRatioF() or 1.0
        ck = (pose, ("turn", i), round(self.sim.scale, 4), dpr)
        pm = self._cache.get(ck)
        if pm is None:
            rx, ry, _, _ = self.sim.meta[pose]["turn"]["rect"]
            img = self.sprites[pose].toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
            painter = QPainter(img)
            painter.setCompositionMode(QPainter.CompositionMode_Source)   # replace, don't blend
            painter.drawPixmap(int(rx), int(ry), self.turns[pose]["frames"][i])
            painter.end()
            w, h = self.sim.dims(pose)
            pm = QPixmap.fromImage(img).scaled(QSize(max(1, round(w * dpr)), max(1, round(h * dpr))),
                                               Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            pm.setDevicePixelRatio(dpr)
            self._cache[ck] = pm
        return pm

    def _draw_looking(self, p, pose, target, yaw, ex, ey):
        """The head turned towards the pointer (pre-rendered frames, smoothly bent - no cut
        edges) and the pupils moved inside the eyes."""
        s = self.sim.scale
        t = self.sim.meta[pose]["turn"]
        art = self.turns[pose]
        # the head: cross-fade between the two nearest frames (each a whole picture, so the
        # body underneath is identical in both and nothing shows at the edges of the head area)
        yaws = t["yaws"]
        yaw = max(yaws[0], min(yaws[-1], yaw))
        i = max(0, min(len(yaws) - 2, next((k for k in range(len(yaws) - 1) if yaw <= yaws[k + 1]), len(yaws) - 2)))
        f = (yaw - yaws[i]) / (yaws[i + 1] - yaws[i])
        a = self._turn_frame(pose, i)
        p.drawPixmap(target, a, QRectF(a.rect()))
        if f > 0.02:
            b = self._turn_frame(pose, i + 1)
            p.save()
            p.setOpacity(f)
            p.drawPixmap(target, b, QRectF(b.rect()))
            p.restore()
        # the eyes: pupils slide towards the pointer (clipped to the eye), catch-lights stay put
        c0, c1 = t["eye_centers"][i], t["eye_centers"][i + 1]
        for n, eye in enumerate(t["eyes"]):
            cx = c0[n][0] + (c1[n][0] - c0[n][0]) * f
            cy = c0[n][1] + (c1[n][1] - c0[n][1]) * f
            erx, ery = eye["r"]
            for kind in ("pupil", "glint"):
                info = eye.get(kind)
                src = art["eyes"][n].get(kind)
                if info is None or src is None or src.isNull():
                    continue
                dx, dy = (ex * 0.45 * erx, ey * 0.35 * ery) if kind == "pupil" else (0.0, 0.0)
                pm = self._pixmap(pose, src, (kind, n))
                rect = QRectF(target.left() + (cx + info["off"][0] + dx) * s,
                              target.top() + (cy + info["off"][1] + dy) * s, info["w"] * s, info["h"] * s)
                p.save()
                if kind == "pupil":
                    ell = QPainterPath()
                    ell.addEllipse(QRectF(target.left() + (cx - erx) * s, target.top() + (cy - ery) * s,
                                          2 * erx * s, 2 * ery * s))
                    p.setClipPath(ell, Qt.IntersectClip)
                p.drawPixmap(rect, pm, QRectF(pm.rect()))
                p.restore()

    def _draw_effects(self, p, ax, top, w):
        sim = self.sim
        now = sim.clock
        if sim.state == "sleep" or (sim.state == "peek" and sim.peek and sim.peek["phase"] == "doze"):
            font = QFont(UI_FONT)
            font.setBold(True)
            for i in range(3):
                u = ((now * 0.45) + i / 3.0) % 1.0
                font.setPixelSize(int(sim.size * (0.07 + 0.06 * u)))
                p.setFont(font)
                p.setPen(QColor(70, 90, 140, int(230 * math.sin(math.pi * u))))
                p.drawText(QPointF(ax + sim.size * (0.15 + 0.35 * u), top + sim.size * (0.15 - 0.45 * u)), "z")
        for kind, start in sim.effects:
            u = (now - start) / 2.2
            if u < 0:
                continue
            if kind == "hearts":
                for i in range(4):
                    v = u * 1.2 - i * 0.12
                    if not 0 <= v <= 1:
                        continue
                    x = ax + math.sin(v * 6 + i * 2) * sim.size * 0.18 + (i - 1.5) * sim.size * 0.1
                    y = top - v * sim.size * 0.55
                    self._heart(p, QPointF(x, y), sim.size * 0.06 * (0.8 + 0.4 * v), int(255 * (1 - v)))
            elif kind == "swipe" and u < 0.25:
                k = u / 0.25
                side = sim.facing
                cx = ax + side * w * 0.45
                cy = top + sim.size * 0.35
                pen = QPen(QColor(255, 255, 255, int(240 * (1 - k))), max(2.0, sim.size * 0.018))
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                for i in range(3):
                    r = sim.size * (0.18 + 0.06 * i)
                    rect = QRectF(cx - r, cy - r + i * sim.size * 0.05, 2 * r, 2 * r)
                    start = 60 if side > 0 else 120
                    p.drawArc(rect, int(start * 16), int(-side * 70 * 16 * (0.4 + 0.6 * k)))

    @staticmethod
    def _heart(p, c, r, alpha):
        path = QPainterPath()
        path.moveTo(c.x(), c.y() + r * 0.9)
        path.cubicTo(c.x() - r * 1.6, c.y() - r * 0.2, c.x() - r * 0.6, c.y() - r * 1.4, c.x(), c.y() - r * 0.5)
        path.cubicTo(c.x() + r * 0.6, c.y() - r * 1.4, c.x() + r * 1.6, c.y() - r * 0.2, c.x(), c.y() + r * 0.9)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(236, 90, 120, alpha))
        p.drawPath(path)

    # ---- mouse ---------------------------------------------------------------------------
    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            self.menu_requested.emit(e.globalPosition().toPoint())
            return
        if e.button() == Qt.LeftButton:
            self._press = e.globalPosition()
            self._drag = False

    def mouseMoveEvent(self, e):
        if self._press is None:
            return
        g = e.globalPosition()
        if not self._drag and (g - self._press).manhattanLength() > 6:
            self._drag = True
            self._click_timer.stop()
            self._grab_off = QPointF(self.sim.x, self.sim.y) - self._press
            self._grab_off.setY(min(self._grab_off.y(), self.sim.size * 0.9))
            self.sim.grab(self.sim.x, self.sim.y)
            self._last_drag_t = time.monotonic()
            self.setCursor(Qt.ClosedHandCursor)
            self.grabbed.emit()
        if self._drag:
            now = time.monotonic()
            pos = g + self._grab_off
            self.sim.drag_to(pos.x(), pos.y(), now - self._last_drag_t)
            self._last_drag_t = now
            self.sync()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or self._press is None:
            return
        if self._drag:
            self.sim.drop()
            self.setCursor(Qt.OpenHandCursor)
        else:
            self._click_timer.start(QApplication.doubleClickInterval())
        self._press = None
        self._drag = False

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._click_timer.stop()
            self._press = None
            self.double_clicked.emit()


class ToyWindow(QWidget):
    """Martin's ball of yarn. Drag it to play; let go while moving to throw it."""

    grabbed = Signal(QPointF)
    dragged = Signal(QPointF)
    released = Signal(QPointF)

    def __init__(self, toy):
        super().__init__()
        _setup_overlay(self)
        self.setWindowTitle("Martin's toy")
        self.toy = toy
        self.floor_gap = 999.0
        self._press = None
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("Martin's toy - pick it up, or throw it!")
        self.resize_for(toy.r)

    def resize_for(self, r):
        self.toy.r = r
        side = int(r * 3.4)
        self.resize(side, side)

    def sync(self, floor_y=None):
        self.floor_gap = 999.0 if floor_y is None else max(0.0, floor_y - (self.toy.y + self.toy.r))
        self.move(round(self.toy.x - self.width() / 2), round(self.toy.y - self.height() / 2))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.toy.r
        c = QPointF(self.width() / 2, self.height() / 2)
        if self.floor_gap < 3 * r and self.toy.state != "carried":   # shadow on the floor
            k = 1 - self.floor_gap / (3 * r)
            g = QRadialGradient(QPointF(c.x(), c.y() + r + self.floor_gap), r * 1.1)
            g.setColorAt(0, QColor(0, 0, 0, int(70 * k)))
            g.setColorAt(1, QColor(0, 0, 0, 0))
            p.save()
            p.translate(c.x(), c.y() + r + min(self.floor_gap, r * 0.6))
            p.scale(1.0, 0.25)
            p.setPen(Qt.NoPen)
            p.setBrush(g)
            p.drawEllipse(QPointF(0, 0), r * 1.1, r * 1.1)
            p.restore()
        p.translate(c)
        p.rotate(math.degrees(self.toy.spin))
        # a loose strand
        tail = QPainterPath()
        tail.moveTo(r * 0.55, r * 0.75)
        tail.cubicTo(r * 1.1, r * 1.25, r * 1.5, r * 0.6, r * 1.55, r * 1.3)
        p.setPen(QPen(QColor(205, 84, 92), max(1.5, r * 0.11), Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawPath(tail)
        # the ball
        g = QRadialGradient(QPointF(-r * 0.35, -r * 0.4), r * 1.5)
        g.setColorAt(0, QColor(252, 150, 150))
        g.setColorAt(0.55, QColor(226, 92, 100))
        g.setColorAt(1, QColor(158, 48, 64))
        p.setPen(QPen(QColor(140, 40, 56), max(1.0, r * 0.05)))
        p.setBrush(g)
        p.drawEllipse(QPointF(0, 0), r, r)
        # wound strands
        p.setClipRegion(QRegion(QRect(int(-r), int(-r), int(2 * r), int(2 * r)), QRegion.Ellipse))
        p.setBrush(Qt.NoBrush)
        for i, (ang, rx, ry) in enumerate([(20, 1.0, 0.45), (75, 0.95, 0.4), (130, 1.0, 0.5), (-35, 0.9, 0.35),
                                           (100, 0.6, 0.95)]):
            p.save()
            p.rotate(ang)
            p.setPen(QPen(QColor(255, 196, 196, 170) if i % 2 else QColor(176, 58, 76, 160), max(1.0, r * 0.07)))
            for k in (0.0, 0.25, 0.5):
                p.drawEllipse(QPointF(0, k * r * 0.6 - r * 0.15), r * rx * (1 - k * 0.3), r * ry * (1 - k * 0.3))
            p.restore()
        p.end()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = e.globalPosition()
            self.setCursor(Qt.ClosedHandCursor)
            self.grabbed.emit(e.globalPosition())

    def mouseMoveEvent(self, e):
        if self._press is not None:
            self.dragged.emit(e.globalPosition())

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._press is not None:
            self._press = None
            self.setCursor(Qt.OpenHandCursor)
            self.released.emit(e.globalPosition())


class SpeechBubble(QWidget):
    """A white speech bubble that follows the cat. Clicks go straight through it."""

    MAX_W = 260

    def __init__(self):
        super().__init__()
        _setup_overlay(self, click_through=True)
        self.text = ""
        self.typing = False
        self.opacity = 0.0
        self._fade_to = 0.0
        self._hide_at = 0.0
        self.font_ = QFont(UI_FONT)
        self.font_.setPixelSize(14)
        self.tail_x = 0.0
        self._timer = QTimer(self, interval=33, timeout=self._tick)

    def say(self, text, seconds=None, typing=False):
        self.text = text
        self.typing = typing
        if seconds is None:
            seconds = 2.8 + 0.055 * len(text)
        self._hide_at = time.monotonic() + seconds if not typing else time.monotonic() + 90
        self._fade_to = 1.0
        self._layout()
        if not self.isVisible():
            self.show()
        self._timer.start()
        self.update()

    def dismiss(self):
        self._hide_at = 0.0

    @property
    def active(self):
        return self._fade_to > 0 or self.opacity > 0

    def _layout(self):
        fm = QFontMetrics(self.font_)
        text = self.text if not self.typing else "• • •"
        r = fm.boundingRect(0, 0, self.MAX_W - 28, 2000, Qt.TextWordWrap, text)
        self._text_rect = QRectF(14, 10, r.width() + 2, r.height())
        self.resize(int(r.width() + 30), int(r.height() + 22 + 12))

    def place(self, tip, area):
        """Puts the tail tip at `tip` (above the cat's head), keeping the bubble on screen."""
        x = tip.x() - self.width() / 2
        x = min(max(x, area.left() + 4), area.right() - self.width() - 4)
        y = tip.y() - self.height()
        if y < area.top() + 4:
            y = area.top() + 4
        self.tail_x = min(max(tip.x() - x, 18), self.width() - 18)
        self.move(int(x), int(y))

    def _tick(self):
        if time.monotonic() > self._hide_at:
            self._fade_to = 0.0
        step = 0.12
        if abs(self.opacity - self._fade_to) <= step:
            self.opacity = self._fade_to
        else:
            self.opacity += step if self._fade_to > self.opacity else -step
        if self.opacity <= 0 and self._fade_to <= 0:
            self._timer.stop()
            self.hide()
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(self.opacity)
        body = QRectF(2, 2, self.width() - 4, self.height() - 16)
        path = QPainterPath()
        path.addRoundedRect(body, 14, 14)
        tail = QPainterPath()
        tx = self.tail_x
        tail.moveTo(tx - 9, body.bottom() - 1)
        tail.lineTo(tx, self.height() - 3)
        tail.lineTo(tx + 9, body.bottom() - 1)
        tail.closeSubpath()
        path = path.united(tail)
        for i, a in ((3, 18), (2, 26), (1, 34)):    # soft shadow
            p.setPen(QPen(QColor(0, 0, 0, a), i * 2))
            p.drawPath(path.translated(0, 1))
        p.setPen(QPen(QColor(0, 0, 0, 30), 1))
        p.setBrush(QColor(255, 255, 255, 250))
        p.drawPath(path)
        p.setFont(self.font_)
        p.setPen(QColor(31, 35, 40))
        if self.typing:
            n = int(time.monotonic() * 3) % 4
            p.drawText(self._text_rect, Qt.AlignCenter, "•" * max(1, n) + " " * (3 - max(1, n)))
        else:
            p.drawText(self._text_rect, Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignVCenter, self.text)
        p.end()


IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff")
ATTACH_FILTER = ("Files Martin can read (*.docx *.xlsx *.pptx *.pdf *.txt *.md *.csv *.json *.html *.png *.jpg "
                 "*.jpeg *.gif *.bmp *.webp);;Pictures (*.png *.jpg *.jpeg *.gif *.bmp *.webp);;All files (*)")
MAX_ATTACH = 6


class ProgressBar(QWidget):
    """A slim bar with what's happening on the left and the percentage on the right (while Martin
    paints). The shown value eases towards the real one, so it glides instead of jumping."""

    HEIGHT = 36

    def __init__(self):
        super().__init__()
        self.setFixedHeight(self.HEIGHT)
        self.value = self.shown = 0.0
        self.label = ""
        self._last = time.monotonic()
        self._phase = 0.0
        self._timer = QTimer(self, interval=33)
        self._timer.timeout.connect(self._tick)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()

    def reset(self):
        self.value = self.shown = 0.0
        self.label = ""

    def set(self, value, label):
        self.value, self.label = max(0.0, min(1.0, float(value))), str(label)
        self.update()

    def showEvent(self, e):
        self._last = time.monotonic()
        self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()

    def _tick(self):
        now = time.monotonic()
        dt, self._last = min(0.1, now - self._last), now
        self.shown += (self.value - self.shown) * min(1.0, dt * 9)
        if abs(self.value - self.shown) < 0.002:
            self.shown = self.value
        self._phase = (self._phase + dt * 0.9) % 1.0
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        f = QFont(UI_FONT)
        f.setPixelSize(12)
        p.setFont(f)
        p.setPen(QColor(190, 192, 202))
        p.drawText(QRectF(0, 0, w - 44, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(f).elidedText(self.label, Qt.ElideRight, int(w - 48)))
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(244, 244, 246))
        p.drawText(QRectF(w - 44, 0, 44, 18), Qt.AlignRight | Qt.AlignVCenter, "%d%%" % round(self.shown * 100))
        track = QRectF(0, 23, w, 7)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 30))
        p.drawRoundedRect(track, 3.5, 3.5)
        fill = QRectF(0, 23, max(7.0, w * self.shown), 7)
        g = QLinearGradient(fill.topLeft(), fill.topRight())
        g.setColorAt(0, QColor(232, 115, 108))          # Martin's yarn colour
        g.setColorAt(1, QColor(242, 166, 90))
        p.setBrush(g)
        p.drawRoundedRect(fill, 3.5, 3.5)
        if self.shown < 0.999:                           # a soft shine sweeping along the fill
            x = fill.left() + (fill.width() + 60) * self._phase - 60
            p.setClipRect(fill)
            sh = QLinearGradient(QPointF(x, 0), QPointF(x + 60, 0))
            sh.setColorAt(0, QColor(255, 255, 255, 0))
            sh.setColorAt(0.5, QColor(255, 255, 255, 90))
            sh.setColorAt(1, QColor(255, 255, 255, 0))
            p.setBrush(sh)
            p.drawRoundedRect(fill, 3.5, 3.5)
        p.end()


class ChatBox(QWidget):
    """The "Ask anything…" box: a short conversation with Martin above the input.
    It grows upwards as the conversation gets longer; Martin sits on top of it.
    Files can be added to a message with 📎, by dropping them on the box, or by pasting
    (a copied picture or copied files)."""

    submitted = Signal(str, list)      # (text, attached file paths)
    closed = Signal()
    setup_requested = Signal()

    WIDTH = 460
    MAX_LOG = 320

    def __init__(self):
        super().__init__()
        _setup_overlay(self, focusable=True)
        self.setWindowTitle("Ask Martin")
        self.setAcceptDrops(True)
        self.history = []
        self._hist_i = 0
        self.entries = []            # [(kind, text)]: user / files / martin / tool / note / made
        self.attachments = []        # files waiting to go with the next message
        self.paste_folder = os.path.join(tempfile.gettempdir(), "Martin the Cat pasted")
        self._answer_open = False
        self.status = ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 12, 14, 14)
        lay.setSpacing(6)
        top = QHBoxLayout()
        self.exit_btn = QPushButton("Exit")
        self.exit_btn.setCursor(Qt.PointingHandCursor)
        self.exit_btn.setFocusPolicy(Qt.NoFocus)
        pill = ("QPushButton{color:#cfcfd6;background:transparent;border:1px solid rgba(255,255,255,0.28);"
                "border-radius:9px;padding:1px 10px;font:12px '%s';}"
                "QPushButton:hover{background:rgba(255,255,255,0.10);color:white;}" % UI_FONT)
        self.exit_btn.setStyleSheet(pill)
        self.exit_btn.clicked.connect(self.close_box)
        top.addWidget(self.exit_btn)
        self.setup_btn = QPushButton("Set up AI")
        self.setup_btn.setCursor(Qt.PointingHandCursor)
        self.setup_btn.setFocusPolicy(Qt.NoFocus)
        self.setup_btn.setStyleSheet(pill.replace("#cfcfd6", "#f2c38b").replace("0.28", "0.45"))
        self.setup_btn.clicked.connect(self.setup_requested.emit)
        top.addWidget(self.setup_btn)
        top.addStretch(1)
        self.brain_label = QLabel("")
        self.brain_label.setStyleSheet("color:#8e8e96;font:11px '%s';" % UI_FONT)
        top.addWidget(self.brain_label)
        lay.addLayout(top)
        self.log = _ChatLog()
        self.log.setOpenLinks(False)                  # a widget that follows a file link shows its bytes as text
        self.log.setOpenExternalLinks(False)
        self.log.anchorClicked.connect(open_link)
        self.log.setFrameShape(QFrame.NoFrame)
        self.log.setFocusPolicy(Qt.NoFocus)
        self.log.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.log.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.log.setStyleSheet(
            "QTextBrowser{background:transparent;color:#f4f4f6;font:14px '%s';}"
            "QScrollBar:vertical{background:transparent;width:6px;}"
            "QScrollBar::handle:vertical{background:rgba(255,255,255,0.25);border-radius:3px;min-height:20px;}"
            "QScrollBar::add-line,QScrollBar::sub-line{height:0;}" % UI_FONT)
        self.log.document().setDocumentMargin(2)
        self.log.setAcceptDrops(False)
        self.log.hide()
        lay.addWidget(self.log)
        self.progress = ProgressBar()
        lay.addWidget(self.progress)
        self.chips = QLabel("")
        self.chips.setWordWrap(True)
        self.chips.setTextFormat(Qt.RichText)
        self.chips.setStyleSheet("color:#d9b27c;font:12px '%s';" % UI_FONT)
        self.chips.linkActivated.connect(self._chip_clicked)
        self.chips.hide()
        lay.addWidget(self.chips)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.attach_btn = QPushButton("📎")
        self.attach_btn.setCursor(Qt.PointingHandCursor)
        self.attach_btn.setFocusPolicy(Qt.NoFocus)
        self.attach_btn.setFixedSize(28, 28)
        self.attach_btn.setToolTip("Add files or pictures (you can also drop them here or paste them)")
        self.attach_btn.setStyleSheet(
            "QPushButton{color:#bdbdc6;background:transparent;border:none;font:16px '%s';}"
            "QPushButton:hover{background:rgba(255,255,255,0.10);border-radius:8px;}" % UI_FONT)
        self.attach_btn.clicked.connect(self.pick_files)
        row.addWidget(self.attach_btn)
        self.edit = QLineEdit()
        self.edit.setAcceptDrops(False)
        self.edit.installEventFilter(self)
        self.edit.setPlaceholderText("Ask anything…")
        self.edit.setMaxLength(2000)
        self.edit.setStyleSheet(
            "QLineEdit{color:#f4f4f6;background:transparent;border:none;font:16px '%s';"
            "selection-background-color:#6b6b78;}" % UI_FONT)
        pal = self.edit.palette()
        pal.setColor(pal.ColorRole.PlaceholderText, QColor(150, 150, 160))
        self.edit.setPalette(pal)
        self.edit.returnPressed.connect(self._send)
        row.addWidget(self.edit, 1)
        self.send_btn = QPushButton("↵")
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.setFocusPolicy(Qt.NoFocus)
        self.send_btn.setFixedSize(30, 28)
        self.send_btn.setToolTip("Send (Enter)")
        self.send_btn.setStyleSheet(
            "QPushButton{color:#bdbdc6;background:transparent;border:none;font:18px '%s';}"
            "QPushButton:hover{color:white;}" % UI_FONT)
        self.send_btn.clicked.connect(self._send)
        row.addWidget(self.send_btn)
        lay.addLayout(row)
        self.base_height = 96
        self.resize(self.WIDTH, self.base_height)

    # ---- state ------------------------------------------------------------------------
    def set_ai_state(self, ready, label):
        self.setup_btn.setVisible(not ready)
        self.brain_label.setText(label if ready else "")

    def open_box(self):
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus()

    def close_box(self):
        if self.isVisible():
            self.hide()
            self.closed.emit()

    # ---- attachments ------------------------------------------------------------------
    def add_attachments(self, paths):
        added = 0
        for p in paths:
            p = os.path.normpath(p)
            if os.path.isfile(p) and p not in self.attachments and len(self.attachments) < MAX_ATTACH:
                self.attachments.append(p)
                added += 1
        self._show_chips()
        return added

    def remove_attachment(self, i):
        if 0 <= i < len(self.attachments):
            self.attachments.pop(i)
        self._show_chips()

    def _chip_clicked(self, link):
        if link.startswith("remove:"):
            self.remove_attachment(int(link[7:]))

    def _show_chips(self):
        chips = []
        for i, p in enumerate(self.attachments):
            icon = "🖼️" if p.lower().endswith(IMAGE_EXT) else "📄"
            chips.append("%s %s <a href='remove:%d' style='color:#8e8e96;text-decoration:none;'>✕</a>" % (
                icon, html_escape(_short(os.path.basename(p))), i))
        self.chips.setText("&nbsp;&nbsp;&nbsp;".join(chips))
        self.chips.setVisible(bool(chips))
        self.edit.setPlaceholderText("Ask about the file…" if chips else "Ask anything…")
        self._fit()

    def pick_files(self):
        start = os.path.dirname(self.attachments[-1]) if self.attachments else os.path.expanduser("~")
        paths, _ = QFileDialog.getOpenFileNames(self, "Give Martin files", start, ATTACH_FILTER)
        self.add_attachments(paths)
        self.open_box()

    def paste(self):
        """Ctrl+V: a copied picture or copied files are attached; text is pasted as usual."""
        data = QApplication.clipboard().mimeData()
        if data is None:
            return False
        files = [u.toLocalFile() for u in data.urls() if u.isLocalFile()] if data.hasUrls() else []
        if files:
            return self.add_attachments(files) > 0
        if data.hasImage() and not data.hasText():
            img = QImage(data.imageData())
            if img.isNull():
                return False
            os.makedirs(self.paste_folder, exist_ok=True)
            path = os.path.join(self.paste_folder, "pasted %s-%03d.png" % (time.strftime("%Y-%m-%d %H%M%S"),
                                                                          int(time.time() * 1000) % 1000))
            if img.save(path):
                return self.add_attachments([path]) > 0
        return False

    def eventFilter(self, obj, e):
        if obj is self.edit and e.type() == QEvent.KeyPress and e.matches(QKeySequence.Paste) and self.paste():
            return True
        return super().eventFilter(obj, e)

    @staticmethod
    def _dropped(e):
        data = e.mimeData()
        return [u.toLocalFile() for u in data.urls() if u.isLocalFile() and os.path.isfile(u.toLocalFile())] \
            if data.hasUrls() else []

    def dragEnterEvent(self, e):
        if self._dropped(e):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if self._dropped(e):
            e.acceptProposedAction()

    def dropEvent(self, e):
        if self.add_attachments(self._dropped(e)):
            e.acceptProposedAction()
            self.open_box()

    # ---- the conversation -------------------------------------------------------------
    def add_user(self, text, attachments=()):
        self._answer_open = False
        if text:
            self.entries.append(("user", text))
        if attachments:
            self.entries.append(("files", "\n".join(attachments)))
        self._render()

    def set_progress(self, value, label=""):
        """The progress bar under the conversation (while Martin paints). None hides it."""
        if value is None:
            if self.progress.isVisible():
                self.progress.hide()
                self._fit()
            return
        if not self.progress.isVisible():
            self.progress.reset()
            self.progress.show()
            self._fit()
        if self.status:
            self.status = ""             # the bar says what's going on
            self._render()
        self.progress.set(value, label)

    def add_picture(self, path, caption=""):
        """A picture Martin painted, shown in the conversation."""
        self.entries.append(("picture", path + "\n" + caption))
        self._render()

    def add_made(self, path):
        """A file Martin made or changed: a link that opens it."""
        self.entries.append(("made", path))
        self._render()

    def add_note(self, text):
        self.entries.append(("note", text))
        self._render()

    def add_tool(self, text):
        self.status = ""
        if self._answer_open and self.entries and self.entries[-1][0] == "martin" and not self.entries[-1][1]:
            self.entries.pop()
        self.entries.append(("tool", text))
        self._answer_open = False
        self._render()

    def start_answer(self):
        self.status = "…"
        self._answer_open = False
        self._render()

    def set_status(self, text):
        self.status = text
        self._render()

    def set_answer(self, text, final=False):
        """Shows Martin's answer so far (it streams in)."""
        if not self._answer_open and not final and self.entries and self.entries[-1] == ("martin", text):
            return              # already shown in full
        if not self._answer_open:
            self.entries.append(("martin", ""))
            self._answer_open = True
        self.entries[-1] = ("martin", text)
        if final:
            self._answer_open = False
            self.status = ""
            if not text.strip():
                self.entries.pop()
        elif text:
            self.status = ""
        self._render()

    def add_answer(self, text):
        self._answer_open = False
        self.status = ""
        self.entries.append(("martin", text))
        self._render()

    def _render(self):
        self.entries = self.entries[-40:]
        parts = []
        for kind, text in self.entries:
            body = _linkify(text)
            if kind == "user":
                parts.append("<p style='margin:6px 0 2px 0;color:#9aa0a8;'>%s</p>" % body)
            elif kind == "tool":
                parts.append("<p style='margin:1px 0;color:#d9b27c;font-size:12px;'>🐾 %s…</p>" % body)
            elif kind == "note":
                parts.append("<p style='margin:2px 0;color:#8e8e96;font-size:12px;font-style:italic;'>%s</p>" % body)
            elif kind == "files":
                parts.append("<p style='margin:1px 0 2px 0;color:#9aa0a8;font-size:12px;'>%s</p>" % "<br>".join(
                    _file_html(p, thumb=self.log.thumb) for p in text.split("\n")))
            elif kind == "picture":
                path, _, caption = text.partition("\n")
                pic = self.log.picture(path, 400, 280)
                url = QUrl.fromLocalFile(path).toString()
                folder = reveal_link(path)
                img = ("<a href='%s'><img src='%s' width='%d' height='%d'></a><br>" % (url, pic[0], pic[1], pic[2])
                       if pic else "🖼️ ")
                parts.append("<p style='margin:5px 0 3px 0;'>%s<span style='color:#8e8e96;font-size:11px;'>%s"
                             "<a style='color:#8ab4f8;' href='%s'>Open</a> · <a style='color:#8ab4f8;' "
                             "href='%s'>Show in folder</a></span></p>" % (
                                 img, (html_escape(caption) + " · ") if caption else "", url, folder))
            elif kind == "made":
                folder = reveal_link(text)
                parts.append("<p style='margin:2px 0;font-size:13px;'>%s &nbsp;<a style='color:#8e8e96;"
                             "font-size:11px;' href='%s'>show in folder</a></p>" % (_file_html(text, True), folder))
            elif text:
                parts.append("<p style='margin:2px 0 4px 0;color:#f4f4f6;'>%s</p>" % body)
        if self.status:
            parts.append("<p style='margin:2px 0;color:#8e8e96;font-size:12px;'>%s</p>" % html_escape(self.status))
        self.log.setHtml("".join(parts))
        self.log.setVisible(bool(parts))
        self._fit()
        sb = self.log.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _fit(self):
        """Grows the box upwards to fit the conversation (up to MAX_LOG)."""
        if not self.log.isVisible():
            want = self.base_height
        else:
            self.log.document().setTextWidth(self.log.viewport().width() or (self.WIDTH - 40))
            want = self.base_height + 6 + min(self.MAX_LOG, int(self.log.document().size().height()) + 4)
        if self.chips.isVisible():
            want += self.chips.sizeHint().height() + 6
        if self.progress.isVisible():
            want += ProgressBar.HEIGHT + 6
        if want != self.height():
            bottom = self.y() + self.height()
            self.setFixedHeight(want)
            self.move(self.x(), bottom - want)

    # ---- typing ---------------------------------------------------------------------
    def _send(self):
        text = self.edit.text().strip()
        files = [p for p in self.attachments if os.path.isfile(p)]
        if not text and not files:
            return
        if text:
            self.history = (self.history + [text])[-20:]
            self._hist_i = len(self.history)
        self.edit.clear()
        self.attachments = []
        self._show_chips()
        self.submitted.emit(text, files)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close_box()
            return
        if e.key() in (Qt.Key_Up, Qt.Key_Down) and self.history:
            self._hist_i = max(0, min(len(self.history), self._hist_i + (-1 if e.key() == Qt.Key_Up else 1)))
            self.edit.setText(self.history[self._hist_i] if self._hist_i < len(self.history) else "")
            return
        super().keyPressEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0.0, QColor(58, 58, 66, 246))
        g.setColorAt(0.45, QColor(30, 30, 36, 246))
        g.setColorAt(1.0, QColor(22, 22, 27, 246))
        p.setPen(QPen(QColor(255, 255, 255, 34), 1))
        p.setBrush(g)
        p.drawRoundedRect(r, 22, 22)
        shine = QLinearGradient(r.topLeft(), QPointF(r.left(), r.top() + 30))
        shine.setColorAt(0, QColor(255, 255, 255, 22))
        shine.setColorAt(1, QColor(255, 255, 255, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(shine)
        p.drawRoundedRect(r.adjusted(1, 1, -1, -r.height() + 30), 21, 21)
        p.end()


def html_escape(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _short(name, n=34):
    return name if len(name) <= n else name[:n - 12] + "…" + name[-11:]


def _file_html(path, bold=False, thumb=None):
    """A file in the chat: a small preview for pictures, else an icon; the name opens it."""
    url = QUrl.fromLocalFile(path).toString()
    name = html_escape(_short(os.path.basename(path), 46))
    small = thumb(path) if thumb is not None and path.lower().endswith(IMAGE_EXT) else None
    if small is not None:
        return "<a href='%s'><img src='%s' height='%d'></a>" % (url, small[0], small[1])
    style = "color:#8ab4f8;" + ("font-weight:600;" if bold else "")
    return "📄 <a style='%s' href='%s'>%s</a>" % (style, url, name)


class _ChatLog(QTextBrowser):
    """The chat's text. Picture previews are made once and kept (the log is redrawn often
    while an answer streams in, and photos can be big)."""
    THUMB_HEIGHT = 72

    def __init__(self):
        super().__init__()
        self._thumbs = {}            # path -> (url, height, QImage) or None

    def thumb(self, path):
        """-> (url, height) of a small preview of a picture file, or None."""
        if path not in self._thumbs:
            img = QImage(path)
            if img.isNull():
                self._thumbs[path] = None
            else:
                h = min(self.THUMB_HEIGHT, img.height())
                small = img.scaledToHeight(min(img.height(), h * 2), Qt.SmoothTransformation)   # sharp on HiDPI
                self._thumbs[path] = ("thumb:%d" % len(self._thumbs), h, small)
        t = self._thumbs[path]
        return (t[0], t[1]) if t else None

    def picture(self, path, max_w, max_h):
        """-> (url, width, height) of a picture scaled to fit max_w x max_h (kept for redraws), or None."""
        key = ("picture", path, max_w, max_h)
        if key not in self._thumbs:
            img = QImage(path)
            if img.isNull():
                self._thumbs[key] = None
            else:
                k = min(max_w / img.width(), max_h / img.height(), 1.0)
                w, h = max(1, int(img.width() * k)), max(1, int(img.height() * k))
                small = img if k >= 1.0 else img.scaled(min(img.width(), w * 2), min(img.height(), h * 2),
                                                        Qt.KeepAspectRatio, Qt.SmoothTransformation)
                self._thumbs[key] = ("picture:%d" % len(self._thumbs), h, small, w)
        t = self._thumbs[key]
        return (t[0], t[3], t[1]) if t else None

    def loadResource(self, kind, url):
        for t in self._thumbs.values():
            if t and url.toString() == t[0]:
                return t[2]
        return super().loadResource(kind, url)


def _linkify(text):
    """Escapes text for the chat log, turning web addresses and **bold** into HTML."""
    out = html_escape(text)
    out = re.sub(r"(https?://[^\s<>()]+[^\s<>().,;:!?'\"])",
                 r"<a style='color:#8ab4f8;' href='\1'>\1</a>", out)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    return out.replace("\n", "<br>")


class TimerClock(QWidget):
    """A little cream alarm clock showing the focus or break countdown."""

    clicked = Signal()
    menu_requested = Signal(QPoint)

    def __init__(self):
        super().__init__()
        _setup_overlay(self)
        self.setWindowTitle("Martin the Cat timer")
        self.text = "25:00"
        self.phase = "focus"
        self.progress = 0.0
        self.paused = False
        self.done = False
        self.k = 1.0
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click to pause or resume · right-click for more")
        self.set_scale(1.0)

    def set_scale(self, k):
        self.k = max(0.7, min(1.6, k))
        self.resize(int(136 * self.k), int(92 * self.k))

    def set_state(self, text, phase, progress, paused=False, done=False):
        changed = (text, phase, round(progress, 3), paused, done) != (
            self.text, self.phase, round(self.progress, 3), self.paused, self.done)
        self.text, self.phase, self.progress, self.paused, self.done = text, phase, progress, paused, done
        if changed or paused or done:
            self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()
        elif e.button() == Qt.RightButton:
            self.menu_requested.emit(e.globalPosition().toPoint())

    def paintEvent(self, _):
        k = self.k
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        W, H = self.width(), self.height()
        # feet and bells
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(176, 152, 120))
        p.drawRoundedRect(QRectF(W * 0.18, H - 9 * k, 16 * k, 8 * k), 3 * k, 3 * k)
        p.drawRoundedRect(QRectF(W * 0.82 - 16 * k, H - 9 * k, 16 * k, 8 * k), 3 * k, 3 * k)
        p.setBrush(QColor(214, 192, 160))
        p.drawRoundedRect(QRectF(W * 0.26, 1 * k, 18 * k, 9 * k), 4 * k, 4 * k)
        p.drawRoundedRect(QRectF(W * 0.74 - 18 * k, 1 * k, 18 * k, 9 * k), 4 * k, 4 * k)
        # body
        body = QRectF(2 * k, 6 * k, W - 4 * k, H - 13 * k)
        g = QLinearGradient(body.topLeft(), body.bottomLeft())
        g.setColorAt(0, QColor(246, 236, 220))
        g.setColorAt(0.6, QColor(234, 219, 196))
        g.setColorAt(1, QColor(214, 196, 168))
        p.setPen(QPen(QColor(190, 168, 136), 1.2))
        p.setBrush(g)
        p.drawRoundedRect(body, 20 * k, 20 * k)
        # screen
        scr = body.adjusted(11 * k, 11 * k, -11 * k, -12 * k)
        sg = QLinearGradient(scr.topLeft(), scr.bottomLeft())
        sg.setColorAt(0, QColor(52, 58, 68))
        sg.setColorAt(1, QColor(30, 34, 41))
        p.setPen(QPen(QColor(20, 22, 26), 1.5))
        p.setBrush(sg)
        p.drawRoundedRect(scr, 11 * k, 11 * k)
        # progress bar
        accent = QColor(242, 166, 90) if self.phase == "focus" else QColor(120, 208, 170)
        bar = QRectF(scr.left() + 10 * k, scr.bottom() - 7 * k, scr.width() - 20 * k, 2.5 * k)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 30))
        p.drawRoundedRect(bar, 1.2 * k, 1.2 * k)
        p.setBrush(accent)
        p.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * max(0.0, min(1.0, self.progress)),
                                 bar.height()), 1.2 * k, 1.2 * k)
        # label + digits
        blink = (self.paused or self.done) and int(time.monotonic() * 2) % 2 == 0
        f = QFont(UI_FONT)
        f.setPixelSize(int(9 * k))
        f.setBold(True)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 1.2 * k)
        p.setFont(f)
        p.setPen(QColor(accent.red(), accent.green(), accent.blue(), 220))
        label = "PAUSED" if self.paused else ("BREAK" if self.phase == "break" else "FOCUS")
        p.drawText(QRectF(scr.left(), scr.top() + 4 * k, scr.width(), 12 * k), Qt.AlignHCenter, label)
        f = QFont(UI_FONT)
        f.setPixelSize(int((26 if len(self.text) <= 5 else 20) * k))
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(QColor(233, 240, 247, 90 if blink else 255))
        p.drawText(QRectF(scr.left(), scr.top() + 10 * k, scr.width(), scr.height() - 16 * k),
                   Qt.AlignCenter, self.text)
        p.end()
