"""The little keyboard Martin types on, the paw that comes up from the bottom of the
screen to press its keys, and the pawprints they leave.

Both windows are see-through, click-through and never take the keyboard focus
(the keys Martin presses must reach the window he's typing into).
"""

import math
import random

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from .widgets import UI_FONT, _setup_overlay

U, GAP, PAD = 30.0, 4.0, 12.0          # key size, space between keys, border around them
LAYOUTS = {
    "en": ["1234567890⌫", "qwertyuiop", "asdfghjkl↵", "⇧zxcvbnm./", "#,␣-:"],
    "ru": ["1234567890⌫", "йцукенгшщзхъ", "фывапролджэ↵", "⇧ячсмитьбю.", "#,␣-:"],
}
WIDE = {"⌫": 1.5, "↵": 1.7, "⇧": 1.5, "␣": 5.2, "#": 1.6}
LABELS = {"␣": "", "#": "?123"}
SPECIAL = set("⌫↵⇧#")
FUR = QColor(226, 214, 205)            # Martin's lilac-cream fur
FUR_DARK = QColor(178, 160, 152)
FUR_LINE = QColor(128, 110, 104)
PRINT = (150, 96, 112)                 # pawprint colour (r, g, b)


def layout_for(text):
    return "ru" if any("а" <= c.lower() <= "я" or c.lower() == "ё" for c in text) else "en"


def key_for(ch, keys):
    """The key the paw presses for a character."""
    if ch == "\n":
        return "↵"
    if ch == " ":
        return "␣"
    low = ch.lower()
    if low == "ё":
        low = "е"
    if low in keys:
        return low
    return "#"


def draw_print(p, center, size, angle, alpha):
    """A pawprint: the big pad and four toe beans."""
    p.save()
    p.translate(center)
    p.rotate(angle)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(PRINT[0], PRINT[1], PRINT[2], int(alpha)))
    s = size
    pad = QPainterPath()
    pad.moveTo(-0.26 * s, 0.22 * s)
    pad.cubicTo(-0.34 * s, 0.02 * s, -0.12 * s, -0.08 * s, 0, -0.06 * s)
    pad.cubicTo(0.12 * s, -0.08 * s, 0.34 * s, 0.02 * s, 0.26 * s, 0.22 * s)
    pad.cubicTo(0.18 * s, 0.36 * s, -0.18 * s, 0.36 * s, -0.26 * s, 0.22 * s)
    p.drawPath(pad)
    for ang, r in ((-62, 0.30), (-22, 0.36), (22, 0.36), (62, 0.30)):
        a = math.radians(ang)
        c = QPointF(math.sin(a) * r * s, -0.05 * s - math.cos(a) * r * s)
        p.drawEllipse(c, 0.085 * s, 0.105 * s)
    p.restore()


class PawKeyboard(QWidget):
    def __init__(self):
        super().__init__()
        _setup_overlay(self, click_through=True)
        self.setWindowTitle("Martin's keyboard")
        self.layout_name = "en"
        self.keys = {}                 # label -> QRectF (board coordinates)
        self.board = QRectF()
        self.rise = 0.0                # 0 hidden … 1 fully up
        self.showing = False
        self.paw = QPointF(0, 0)       # paw centre (widget coordinates)
        self.paw_from = QPointF(0, 0)
        self.paw_to = QPointF(0, 0)
        self.paw_t, self.paw_T = 1.0, 0.1
        self.down = None               # key being pressed
        self.shift = False
        self.prints = []               # [(QPointF, angle, age)]
        self.rng = random.Random()
        self._build("en")

    # ---- geometry ----------------------------------------------------------------------
    def _build(self, name):
        self.layout_name = name
        rows = LAYOUTS[name]
        widths = [sum(WIDE.get(k, 1.0) * U + GAP for k in row) - GAP for row in rows]
        bw = max(widths) + 2 * PAD
        bh = len(rows) * (U + GAP) - GAP + 2 * PAD
        self.keys = {}
        for r, row in enumerate(rows):
            x = (bw - widths[r]) / 2
            y = PAD + r * (U + GAP)
            for k in row:
                w = WIDE.get(k, 1.0) * U
                self.keys[k] = QRectF(x, y, w, U)
                x += w + GAP
        self.board = QRectF(0, 0, bw, bh)

    def board_size(self):
        return self.board.width(), self.board.height()

    def show_board(self, text, near_x, avoid=None, area=None):
        """Pops up, standing on the bottom of the work area. `area`: (left, top, right, bottom) of the
        work area (screen above the taskbar), `avoid`: a rect to keep clear of (the Start menu)."""
        self._build(layout_for(text))
        area = area or self.area_for(near_x)
        bw, bh = self.board_size()
        left, top, right, bottom = area
        x = near_x - bw / 2
        if avoid is not None:                            # beside the Start menu, where there's room
            room_left, room_right = avoid[0] - left, right - avoid[2]
            if room_right >= bw + 24 and (room_right >= room_left or room_left < bw + 24):
                x = avoid[2] + 16
            elif room_left >= bw + 24:
                x = avoid[0] - 16 - bw
        x = min(max(x, left + 8), right - bw - 8)
        screen_bottom = self.screen_bottom_for(near_x, bottom)
        margin = 18.0
        self.board.moveTo(margin, margin)
        for k, r in self.keys.items():
            r.translate(margin, margin)
        height = bh + margin + 6 + (screen_bottom - bottom) + 8
        self.setGeometry(int(x - margin), int(bottom - 6 - bh - margin), int(bw + 2 * margin), int(height))
        self.prints = []
        self.down, self.shift = None, False
        self.paw = self.paw_from = self.paw_to = QPointF(self.width() * 0.5, self.height() + U * 1.2)
        self.paw_t = 1.0
        self.rise = 0.0
        self.showing = True
        self.show()
        self.update()

    def area_for(self, x):
        from PySide6.QtGui import QGuiApplication
        for s in QGuiApplication.screens():
            g = s.geometry()
            if g.left() <= x <= g.right():
                a = s.availableGeometry()
                return a.left(), a.top(), a.right() + 1, a.bottom() + 1
        a = QGuiApplication.primaryScreen().availableGeometry()
        return a.left(), a.top(), a.right() + 1, a.bottom() + 1

    def screen_bottom_for(self, x, fallback):
        from PySide6.QtGui import QGuiApplication
        for s in QGuiApplication.screens():
            g = s.geometry()
            if g.left() <= x <= g.right():
                return g.bottom() + 1
        return fallback

    def board_rect(self):
        """(left, top, right, bottom) of the keyboard on the screen."""
        g = self.geometry()
        b = self.board
        return (g.x() + b.left(), g.y() + b.top(), g.x() + b.right(), g.y() + b.bottom())

    def board_center(self):
        g = self.geometry()
        return (g.x() + self.board.center().x(), g.y() + self.board.center().y())

    # ---- the paw ------------------------------------------------------------------------
    def aim(self, ch, seconds):
        """Moves the paw over the key for `ch`. Returns how long that takes."""
        key = key_for(ch, self.keys)
        self.shift = ch != ch.lower()
        r = self.keys.get(key, self.keys["#"])
        target = r.center() + QPointF(self.rng.uniform(-2, 2), self.rng.uniform(-1, 2))
        self.paw_from, self.paw_to = QPointF(self.paw), target
        self.paw_t, self.paw_T = 0.0, max(0.03, seconds)
        return self.paw_T

    def press(self, ch):
        self.down = key_for(ch, self.keys)
        self.paw = QPointF(self.paw_to)
        self.paw_t = 1.0
        self.prints.append((QPointF(self.paw) + QPointF(0, U * 0.08), self.rng.uniform(-14, 14), 0.0))
        self.prints = self.prints[-60:]
        self.update()

    def release(self):
        self.down = None
        self.update()

    def hide_board(self):
        if self.showing:
            self.showing = False
            self.paw_from, self.paw_to = QPointF(self.paw), QPointF(self.paw.x(), self.height() + U * 2)
            self.paw_t, self.paw_T = 0.0, 0.25

    def tick(self, dt):
        if self.isHidden():
            return
        self.rise = min(1.0, self.rise + dt / 0.28) if self.showing else max(0.0, self.rise - dt / 0.3)
        if self.paw_t < 1.0:
            self.paw_t = min(1.0, self.paw_t + dt / self.paw_T)
            u = self.paw_t
            k = u * u * (3 - 2 * u)                       # smooth start and stop
            self.paw = self.paw_from + (self.paw_to - self.paw_from) * k
        self.prints = [(c, a, age + dt) for c, a, age in self.prints]
        if not self.showing and self.rise <= 0.0:
            self.hide()
            return
        self.update()

    # ---- drawing -----------------------------------------------------------------------
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        ease = 1 - (1 - self.rise) ** 3
        drop = (1 - ease) * (self.board.height() + 40)
        p.save()
        p.translate(0, drop)
        p.setOpacity(min(1.0, 0.2 + ease))
        self._draw_board(p)
        p.restore()
        if self.rise > 0.5 or not self.showing:
            self._draw_arm(p)

    def _draw_board(self, p):
        b = self.board
        shadow = QRadialGradient(QPointF(b.center().x(), b.bottom() + 4), b.width() * 0.55)
        shadow.setColorAt(0, QColor(0, 0, 0, 45))
        shadow.setColorAt(1, QColor(0, 0, 0, 0))
        p.save()
        p.translate(b.center().x(), b.bottom() + 4)
        p.scale(1.0, 0.12)
        p.setPen(Qt.NoPen)
        p.setBrush(shadow)
        p.drawEllipse(QPointF(0, 0), b.width() * 0.55, b.width() * 0.55)
        p.restore()
        g = QLinearGradient(b.topLeft(), b.bottomLeft())
        g.setColorAt(0, QColor(60, 64, 74, 245))
        g.setColorAt(1, QColor(34, 37, 44, 245))
        p.setPen(QPen(QColor(255, 255, 255, 40), 1))
        p.setBrush(g)
        p.drawRoundedRect(b, 14, 14)
        f = QFont(UI_FONT)
        f.setPixelSize(13)
        p.setFont(f)
        small = QFont(UI_FONT)
        small.setPixelSize(10)
        for k, r in self.keys.items():
            pressed = k == self.down or (k == "⇧" and self.shift and self.down is not None)
            rr = r.translated(0, 1.5) if pressed else r
            if not pressed:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(0, 0, 0, 90))
                p.drawRoundedRect(r.translated(0, 2), 6, 6)
            kg = QLinearGradient(rr.topLeft(), rr.bottomLeft())
            base = QColor(96, 102, 114) if pressed else (QColor(62, 67, 77) if k in SPECIAL else QColor(78, 84, 95))
            kg.setColorAt(0, base.lighter(112))
            kg.setColorAt(1, base)
            p.setPen(QPen(QColor(255, 255, 255, 28), 1))
            p.setBrush(kg)
            p.drawRoundedRect(rr, 6, 6)
            label = LABELS.get(k, k.upper() if self.shift and k.isalpha() else k)
            if label:
                p.setFont(small if len(label) > 1 else f)
                p.setPen(QColor(236, 238, 242))
                p.drawText(rr, Qt.AlignCenter, label)
        for c, a, age in self.prints:               # fresh prints are darker, then they fade a little
            alpha = 150 - min(1.0, age / 3.0) * 80
            draw_print(p, c, U * 0.78, a, alpha)

    def _draw_arm(self, p):
        paw = self.paw
        pressing = self.down is not None
        base = QPointF(self.board.center().x() + (paw.x() - self.board.center().x()) * 0.45, self.height() + U)
        ctrl = QPointF(base.x(), paw.y() + (base.y() - paw.y()) * 0.55)
        arm = QPainterPath(base)
        arm.quadTo(ctrl, paw)
        width = U * 0.82
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 45), width + 10, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(arm.translated(4, 6))                        # soft shadow
        p.setPen(QPen(FUR_LINE, width + 3, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(arm)
        p.setPen(QPen(FUR_DARK, width, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(arm)
        p.setPen(QPen(FUR, width * 0.62, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(arm.translated(-width * 0.12, 0))
        # the paw, pointing along the arm
        d = paw - ctrl
        angle = math.degrees(math.atan2(d.x(), -d.y()))
        lift = 1.32 * (1.0 if pressing else (1.07 if self.paw_t < 1.0 else 1.03))
        p.save()
        p.translate(paw)
        p.rotate(angle)
        p.scale(lift, lift)
        if not pressing:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 50))
            p.drawEllipse(QPointF(3, 7), U * 0.6, U * 0.52)
        g = QRadialGradient(QPointF(-U * 0.18, -U * 0.25), U * 0.9)
        g.setColorAt(0, FUR.lighter(108))
        g.setColorAt(1, FUR_DARK)
        p.setPen(QPen(FUR_LINE, 1.6))
        p.setBrush(g)
        p.drawEllipse(QPointF(0, U * 0.05), U * 0.58, U * 0.52)
        for ang in (-48, -16, 16, 48):                          # toes
            a = math.radians(ang)
            c = QPointF(math.sin(a) * U * 0.45, U * 0.02 - math.cos(a) * U * 0.45)
            p.drawEllipse(c, U * 0.2, U * 0.19)
        p.setPen(QPen(FUR_LINE, 1.2))
        for ang in (-32, 0, 32):                                # lines between the toes
            a = math.radians(ang)
            p.drawLine(QPointF(math.sin(a) * U * 0.32, -math.cos(a) * U * 0.32),
                       QPointF(math.sin(a) * U * 0.55, -math.cos(a) * U * 0.55))
        p.restore()


class PawStamp(QWidget):
    """A pawprint with a ring, where Martin presses a button on the screen."""

    SIZE = 96

    def __init__(self):
        super().__init__()
        _setup_overlay(self, click_through=True)
        self.setWindowTitle("Martin's pawprint")
        self.resize(self.SIZE, self.SIZE)
        self.age = 9.0
        self.angle = 0.0

    def stamp(self, x, y):
        self.move(int(x - self.SIZE / 2), int(y - self.SIZE / 2))
        self.age = 0.0
        self.angle = random.uniform(-12, 12)
        self.show()
        self.raise_()
        self.update()

    def tick(self, dt):
        if self.isHidden():
            return
        self.age += dt
        if self.age > 1.3:
            self.hide()
        else:
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QPointF(self.SIZE / 2, self.SIZE / 2)
        u = min(1.0, self.age / 0.5)
        ring = 14 + u * 30
        p.setPen(QPen(QColor(255, 255, 255, int(200 * (1 - u))), 3))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(c, ring, ring)
        fade = 1.0 if self.age < 0.7 else max(0.0, 1 - (self.age - 0.7) / 0.6)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, int(110 * fade)))
        p.drawEllipse(c, 21, 21)
        draw_print(p, c + QPointF(0, 3), 34, self.angle, 220 * fade)
