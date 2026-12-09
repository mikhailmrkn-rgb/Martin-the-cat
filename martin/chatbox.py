"""The chat window: message bubbles, cards for pictures and files, a typing indicator, a progress bar.

Every message is a small widget (so bubbles can have real rounded corners, and text can be selected and
copied). `ChatBox.entries` stays the single list of what was said: [(kind, text)] with the kinds
user / martin / tool / note / files / made / picture; the view only mirrors it.
"""

import math
import os
import re
import tempfile
import time

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QFontMetrics, QImage, QKeySequence, QLinearGradient, QPainter, QPainterPath,
                           QPen, QPixmap, QTextDocument)
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from . import theme
from .links import open_link, reveal_link
from .widgets import ATTACH_FILTER, IMAGE_EXT, MAX_ATTACH, ProgressBar, _setup_overlay, html_escape

MAX_ENTRIES = 40
SUGGESTIONS = [("🎨", "Draw a ginger cat in a top hat"), ("🎯", "Help me focus for 25 minutes"),
               ("📄", "Make a shopping list in Word"), ("🌤", "What's the weather like today?")]


# ---- text -----------------------------------------------------------------------------------------------
def linkify(text):
    """Escapes text for a bubble: web addresses become links (shown shortened), **bold**, `code`, lists."""
    out = html_escape(re.sub(r"(?m)^[-*]\s+", "• ", str(text)))

    def link(m):
        url = m.group(1)
        shown = url if len(url) <= 46 else url[:44] + "…"
        return "<a style='color:%s;' href='%s'>%s</a>" % (theme.LINK, url, shown)
    out = re.sub(r"(https?://[^\s<>()]+[^\s<>().,;:!?'\"])", link, out)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    out = re.sub(r"`([^`\n]+)`", r"<span style='background:rgba(255,255,255,0.13);'>&nbsp;\1&nbsp;</span>", out)
    return out.replace("\n", "<br>")


def measure(html, px, max_w):
    """(width, height) a block of rich text needs at most max_w wide. The same engine QLabel draws with."""
    doc = QTextDocument()
    doc.setDefaultFont(theme.font(px))
    doc.setDocumentMargin(0)
    doc.setHtml(html)
    doc.setTextWidth(-1)
    w = int(min(max_w, math.ceil(doc.idealWidth()) + 2))
    doc.setTextWidth(w)
    return max(w, 8), int(math.ceil(doc.size().height())) + 1


def _label(html="", px=14, color=theme.TEXT, wrap=False):
    lab = QLabel(html)
    lab.setTextFormat(Qt.RichText)
    lab.setFont(theme.font(px))
    lab.setWordWrap(wrap)
    lab.setStyleSheet("color:%s;background:transparent;border:none;" % color)
    lab.setContentsMargins(0, 0, 0, 0)
    lab.setOpenExternalLinks(False)
    lab.linkActivated.connect(open_link)
    return lab


def _file_url(path):
    """A file as a link, fully encoded: names with spaces, % or # (a picture is named after its prompt) must survive."""
    return QUrl.fromLocalFile(path).toString(QUrl.FullyEncoded)


# ---- small pieces -----------------------------------------------------------------------------------------
class Face(QWidget):
    """Martin's round face (his avatar picture), or a paw if there isn't one."""

    def __init__(self, size, pixmap=None):
        super().__init__()
        self.setFixedSize(size, size)
        self.pm = pixmap
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def set_pixmap(self, pm):
        self.pm = pm
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        clip = QPainterPath()
        clip.addEllipse(r)
        if self.pm is not None and not self.pm.isNull():
            p.setClipPath(clip)
            k = max(r.width() / self.pm.width(), r.height() / self.pm.height())
            w, h = self.pm.width() * k, self.pm.height() * k
            p.fillRect(r, QColor("#3a3547"))
            p.drawPixmap(QRectF(r.center().x() - w / 2, r.center().y() - h * 0.46, w, h), self.pm,
                         QRectF(self.pm.rect()))
            p.setClipping(False)
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT))
            p.drawEllipse(r)
            p.setPen(QColor("white"))
            p.setFont(theme.font(int(r.height() * 0.5)))
            p.drawText(r, Qt.AlignCenter, "🐾")
        p.setPen(QPen(QColor(255, 255, 255, 70), 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(r)
        p.end()


class TypingDots(QFrame):
    """Three dots that take turns: Martin is working on an answer."""

    def __init__(self):
        super().__init__()
        self.setObjectName("martinBubble")
        self.setFixedSize(58, 34)
        self._t = QTimer(self, interval=90)
        self._t.timeout.connect(self.update)
        self._t0 = time.monotonic()

    def showEvent(self, e):
        self._t.start()

    def hideEvent(self, e):
        self._t.stop()

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = (time.monotonic() - self._t0) * 2.4
        for i in range(3):
            k = (math.sin(t - i * 0.9) + 1) / 2
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(244, 242, 248, int(90 + 150 * k)))
            p.drawEllipse(QPointF(18 + i * 11, 17 - 2.5 * k), 3.2, 3.2)
        p.end()


class RoundedPicture(QWidget):
    """A picture with rounded corners; clicking it opens it."""

    def __init__(self, path, w, h, radius=12):
        super().__init__()
        self.path, self.radius = path, radius
        self.setFixedSize(w, h)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click to open")
        self.pm = None
        img = QImage(path)
        if not img.isNull():
            dpr = max(1.0, self.devicePixelRatioF())
            small = img.scaled(int(w * dpr), int(h * dpr), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            self.pm = QPixmap.fromImage(small)
            self.pm.setDevicePixelRatio(dpr)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            open_link(_file_url(self.path))

    def paintEvent(self, _):
        if self.pm is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), self.radius, self.radius)
        p.setClipPath(clip)
        p.drawPixmap(0, 0, self.pm)
        p.end()


class FileChip(QFrame):
    """A file as a small card: a thumbnail (pictures) or an icon, the name, and a Show in folder link."""

    H = 46

    def __init__(self, path, folder_link=False, max_w=300):
        super().__init__()
        self.path = path
        self.setObjectName("fileChip")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click to open")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(7, 5, 12, 5)
        lay.setSpacing(9)
        if path.lower().endswith(IMAGE_EXT) and os.path.isfile(path) and not QImage(path).isNull():
            lay.addWidget(RoundedPicture(path, 36, 36, 9))
        else:
            icon = _label("📄", 20)
            icon.setFixedWidth(36)
            icon.setAlignment(Qt.AlignCenter)
            lay.addWidget(icon)
        name = os.path.basename(path)
        fm = QFontMetrics(theme.font(13))
        text = fm.elidedText(name, Qt.ElideMiddle, max_w - 80)
        body = html_escape(text)
        if folder_link:
            body = "<b>%s</b><br><span style='font-size:11px'><a style='color:%s;text-decoration:none;' " \
                   "href='%s'>Show in folder</a></span>" % (body, theme.LINK, reveal_link(path))
        self.label = _label(body, 13)
        lay.addWidget(self.label)
        self.setFixedHeight(self.H)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and not self.label.hasSelectedText():
            if not self.childAt(e.position().toPoint()) or self.childAt(e.position().toPoint()) is not self.label:
                open_link(_file_url(self.path))


# ---- rows (one per entry) ---------------------------------------------------------------------------------------
class Row(QWidget):
    kind = ""
    text = ""
    takes_space = True      # (a widget that was never shown counts as hidden to Qt, so size from this instead)

    def html(self):
        return ""


class MessageRow(Row):
    PAD_X, PAD_Y, FACE = 14, 9, 28

    def __init__(self, kind, text, avatar, view_w):
        super().__init__()
        self.kind, self.text, self.view_w = kind, "", view_w
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.bubble = QFrame()
        self.bubble.setObjectName("userBubble" if kind == "user" else "martinBubble")
        self.label = _label("", 14, "#ffffff" if kind == "user" else theme.TEXT, wrap=True)
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        inner = QVBoxLayout(self.bubble)
        inner.setContentsMargins(self.PAD_X, self.PAD_Y, self.PAD_X, self.PAD_Y)
        inner.addWidget(self.label)
        if kind == "user":
            lay.addStretch(1)
            lay.addWidget(self.bubble, 0, Qt.AlignTop)
        else:
            self.face = Face(self.FACE, avatar)
            lay.addWidget(self.face, 0, Qt.AlignTop)
            lay.addWidget(self.bubble, 0, Qt.AlignTop)
            lay.addStretch(1)
        self.set_text(text)

    def set_text(self, text):
        self.text = text
        html = linkify(text)
        used = self.view_w - (0 if self.kind == "user" else self.FACE + 8)
        w, h = measure(html, 14, int(used * 0.88) - 2 * self.PAD_X)
        self.label.setText(html)
        self.label.setFixedSize(w + 1, h)
        self.bubble.setFixedSize(w + 1 + 2 * self.PAD_X, h + 2 * self.PAD_Y)
        self.setFixedHeight(h + 2 * self.PAD_Y)
        self.takes_space = bool(text.strip())
        self.setHidden(not self.takes_space)

    def html(self):
        return self.label.text()


class ToolRow(Row):
    def __init__(self, text, view_w):
        super().__init__()
        self.kind, self.text = "tool", text
        lay = QHBoxLayout(self)
        lay.setContentsMargins(MessageRow.FACE + 8, 0, 0, 0)
        chip = QFrame()
        chip.setObjectName("toolChip")
        chip.setFixedHeight(24)
        cl = QHBoxLayout(chip)
        cl.setContentsMargins(11, 3, 12, 3)
        self.label = _label("🐾 %s…" % html_escape(text), 12, "#f4c690")
        cl.addWidget(self.label)
        lay.addWidget(chip)
        lay.addStretch(1)
        self.setFixedHeight(26)

    def set_text(self, text):
        self.text = text
        self.label.setText("🐾 %s…" % html_escape(text))

    def html(self):
        return self.label.text()


class NoteRow(Row):
    def __init__(self, text, view_w):
        super().__init__()
        self.kind, self.view_w = "note", view_w
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.label = _label("", 12, theme.MUTED, wrap=True)
        self.label.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.label)
        self.set_text(text)

    def set_text(self, text):
        self.text = text
        html = "<i>%s</i>" % linkify(text)
        w, h = measure(html, 12, self.view_w - 40)
        self.label.setText(html)
        self.label.setFixedSize(self.view_w - 8, h)
        self.setFixedHeight(h)

    def html(self):
        return self.label.text()


class FilesRow(Row):
    """The files you attached to a message (on your side of the conversation)."""

    def __init__(self, text, view_w):
        super().__init__()
        self.kind, self.text = "files", text
        self.paths = [p for p in text.split("\n") if p]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        for p in self.paths:
            chip = FileChip(p, max_w=int(view_w * 0.7))
            lay.addWidget(chip, 0, Qt.AlignRight)
        self.setFixedHeight(len(self.paths) * (FileChip.H + 5) - 5)

    def html(self):
        return "\n".join(self.paths)


class MadeRow(Row):
    """A file Martin made or changed."""

    def __init__(self, text, view_w):
        super().__init__()
        self.kind, self.text, self.path = "made", text, text
        lay = QHBoxLayout(self)
        lay.setContentsMargins(MessageRow.FACE + 8, 0, 0, 0)
        self.chip = FileChip(text, folder_link=True, max_w=int(view_w * 0.8))
        lay.addWidget(self.chip)
        lay.addStretch(1)
        self.setFixedHeight(FileChip.H)

    def html(self):
        return self.chip.label.text()


class PictureRow(Row):
    """A picture Martin painted: a rounded card with the picture and what it took."""

    MAX_W, MAX_H = 380, 230

    def __init__(self, text, view_w):
        super().__init__()
        self.kind, self.text = "picture", text
        self.path, _, caption = text.partition("\n")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(MessageRow.FACE + 8, 0, 0, 0)
        card = QFrame()
        card.setObjectName("cardFrame")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(6, 6, 6, 7)
        cl.setSpacing(6)
        img = QImage(self.path)
        if img.isNull():
            w, h = 200, 40
            cl.addWidget(_label("🖼️ %s" % html_escape(os.path.basename(self.path)), 13))
        else:
            k = min(self.MAX_W / img.width(), self.MAX_H / img.height(), 1.0)
            w, h = max(1, int(img.width() * k)), max(1, int(img.height() * k))
            self.picture = RoundedPicture(self.path, w, h)
            cl.addWidget(self.picture)
        links = "<a style='color:%s;text-decoration:none;' href='%s'>Open</a> · <a style='color:%s;" \
                "text-decoration:none;' href='%s'>Show in folder</a>" % (
                    theme.LINK, _file_url(self.path), theme.LINK, reveal_link(self.path))
        self.caption = _label(((html_escape(caption) + " · ") if caption else "") + links, 11, theme.MUTED)
        cl.addWidget(self.caption)
        lay.addWidget(card)
        lay.addStretch(1)
        self.setFixedHeight(h + 12 + 6 + 16 + 1)

    def html(self):
        return self.caption.text()


class StatusRow(Row):
    """What Martin is up to: three dots while he thinks, or a few words."""

    def __init__(self, avatar, view_w):
        super().__init__()
        self.kind, self.view_w, self.avatar = "status", view_w, avatar
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.face = Face(MessageRow.FACE, avatar)
        lay.addWidget(self.face, 0, Qt.AlignTop)
        self.dots = TypingDots()
        lay.addWidget(self.dots, 0, Qt.AlignTop)
        self.words = _label("", 12, theme.MUTED, wrap=True)
        lay.addWidget(self.words, 0, Qt.AlignVCenter)
        lay.addStretch(1)
        self.set_status("…")

    def set_status(self, text):
        self.text = text
        typing = text in ("…", "...", "")
        self.dots.setVisible(typing)
        self.words.setVisible(not typing)
        if not typing:
            html = "<i>%s</i>" % linkify(text)
            w, h = measure(html, 12, self.view_w - MessageRow.FACE - 20)
            self.words.setText(html)
            self.words.setFixedSize(w + 1, h)
        self.setFixedHeight(34 if typing else max(MessageRow.FACE, self.words.height()))


class EmptyState(Row):
    """What the chat shows before anything is said: a hello and a few things to try."""

    def __init__(self, name, avatar, view_w, on_pick):
        super().__init__()
        self.kind, self.text = "empty", ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 4)
        lay.setSpacing(5)
        face = Face(60, avatar)
        lay.addWidget(face, 0, Qt.AlignHCenter)
        self.title = _label("Hi, I'm %s!" % html_escape(name), 18)
        self.title.setFont(theme.font(18, bold=True))
        self.title.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.title)
        sub = _label("Ask me anything, or tell me to do something on your PC.", 12, theme.MUTED)
        sub.setAlignment(Qt.AlignCenter)
        lay.addWidget(sub)
        lay.addSpacing(8)
        self.buttons = []
        for icon, text in SUGGESTIONS:
            b = QPushButton("%s   %s" % (icon, text))
            b.setObjectName("suggestion")
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedHeight(36)
            b.clicked.connect(lambda _=False, t=text: on_pick(t))
            lay.addWidget(b)
            self.buttons.append(b)
        self.setFixedHeight(lay.totalSizeHint().height())      # (what the fonts here need: it differs per PC)

    def set_name(self, name):
        self.title.setText("Hi, I'm %s!" % html_escape(name))


class ChatView(QScrollArea):
    """The conversation: rows of widgets that mirror `entries`, scrolled to the newest."""

    GAP = 8

    def __init__(self, view_w, on_pick):
        super().__init__()
        self.view_w, self.on_pick = view_w, on_pick
        self.name, self.avatar = "Martin", None
        self.setObjectName("chatScroll")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.viewport().setAutoFillBackground(False)
        self.content = QWidget()
        self.content.setObjectName("chatContent")
        self.content.setAutoFillBackground(False)
        self.box = QVBoxLayout(self.content)
        self.box.setContentsMargins(0, 2, 6, 2)      # (a gap beside the scroll bar)
        self.box.setSpacing(self.GAP)
        self.box.addStretch(1)
        self.setWidget(self.content)
        self.rows = []              # one per entry, in order
        self.status_row = None
        self.empty = None
        self._stick = True
        bar = self.verticalScrollBar()
        bar.rangeChanged.connect(lambda lo, hi: self._stick and bar.setValue(hi))
        bar.valueChanged.connect(lambda v: setattr(self, "_stick", v >= bar.maximum() - 6))

    # building
    def _make(self, kind, text):
        if kind in ("user", "martin"):
            return MessageRow(kind, text, self.avatar, self.view_w)
        factory = {"tool": ToolRow, "note": NoteRow, "files": FilesRow, "made": MadeRow, "picture": PictureRow}[kind]
        return factory(text, self.view_w)

    def _insert(self, index, widget):
        self.box.insertWidget(index, widget)

    def _remove(self, widget):
        self.box.removeWidget(widget)
        widget.hide()
        widget.deleteLater()

    def drop_front(self, n):
        for _ in range(min(n, len(self.rows))):
            self._remove(self.rows.pop(0))

    def sync(self, entries, status):
        """Makes the rows match `entries` (changing only what changed: answers stream in here)."""
        for i, (kind, text) in enumerate(entries):
            if i < len(self.rows):
                row = self.rows[i]
                if row.kind == kind and row.text == text:
                    continue
                if row.kind == kind and hasattr(row, "set_text"):
                    row.set_text(text)
                    continue
                self._remove(row)
                self.rows[i] = new = self._make(kind, text)
                self._insert(i, new)
            else:
                new = self._make(kind, text)
                self.rows.append(new)
                self._insert(i, new)
        while len(self.rows) > len(entries):
            self._remove(self.rows.pop())
        # what Martin is doing right now, and the hello before anything has been said
        if status and self.status_row is None:
            self.status_row = StatusRow(self.avatar, self.view_w)
            self._insert(len(self.rows), self.status_row)
        elif not status and self.status_row is not None:
            self._remove(self.status_row)
            self.status_row = None
        if self.status_row is not None:
            self.status_row.set_status(status)
        if not entries and not status and self.empty is None:
            self.empty = EmptyState(self.name, self.avatar, self.view_w, self.on_pick)
            self._insert(0, self.empty)
        elif (entries or status) and self.empty is not None:
            self._remove(self.empty)
            self.empty = None

    def set_identity(self, name, avatar):
        self.name, self.avatar = name, avatar
        for w in self.widgets():                      # rows already on screen get the new face too
            for face in w.findChildren(Face):
                face.set_pixmap(avatar)
        if self.empty is not None:
            self.empty.set_name(name)

    def widgets(self):
        return list(self.rows) + ([self.status_row] if self.status_row is not None else []) + \
            ([self.empty] if self.empty is not None else [])

    def content_height(self):
        shown = [w for w in self.widgets() if w.takes_space]
        if not shown:
            return 0
        return sum(w.height() for w in shown) + self.GAP * (len(shown) - 1) + 4

    def scroll_to_end(self):
        self._stick = True
        QTimer.singleShot(0, lambda: self.verticalScrollBar().setValue(self.verticalScrollBar().maximum()))


# ---- the window ---------------------------------------------------------------------------------------------------
class ChatBox(QWidget):
    """The chat window Martin sits on. It grows upwards as the conversation gets longer.
    Files can be added to a message with 📎, by dropping them on the window, or by pasting
    (a copied picture or copied files)."""

    submitted = Signal(str, list)      # (text, attached file paths)
    closed = Signal()
    setup_requested = Signal()
    reset_requested = Signal()

    WIDTH = 480
    MARGIN = 16
    MAX_LOG = 400
    VIEW_W = WIDTH - 2 * MARGIN - 8

    def __init__(self):
        super().__init__()
        _setup_overlay(self, focusable=True)
        self.setWindowTitle("Ask Martin")
        self.setAcceptDrops(True)
        self.setStyleSheet(theme.CHAT_QSS)
        self.history = []
        self._hist_i = 0
        self.entries = []            # [(kind, text)]: user / martin / tool / note / files / made / picture
        self.attachments = []        # files waiting to go with the next message
        self.paste_folder = os.path.join(tempfile.gettempdir(), "Martin the Cat pasted")
        self._answer_open = False
        self.status = ""
        self.name = "Martin"
        self.avatar_pm = None
        self.setFixedWidth(self.WIDTH)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(self.MARGIN, 14, self.MARGIN, 14)
        lay.setSpacing(8)

        # header: face, name and what's running, then the little buttons
        head = QHBoxLayout()
        head.setSpacing(10)
        self.face = Face(38)
        head.addWidget(self.face)
        names = QVBoxLayout()
        names.setSpacing(0)
        self.title = _label("Martin", 15)
        self.title.setFont(theme.font(15, bold=True))
        self.brain_label = _label("", 11, theme.MUTED)
        names.addWidget(self.title)
        names.addWidget(self.brain_label)
        head.addLayout(names)
        head.addStretch(1)
        self.setup_btn = QPushButton("Set up AI")
        self.setup_btn.setObjectName("setupPill")
        self.setup_btn.setCursor(Qt.PointingHandCursor)
        self.setup_btn.setFocusPolicy(Qt.NoFocus)
        self.setup_btn.setFixedHeight(26)             # (a corner radius over half the height isn't drawn round)
        self.setup_btn.clicked.connect(self.setup_requested.emit)
        head.addWidget(self.setup_btn)
        self.new_btn = self._icon_button("↺", "Start a new conversation")
        self.new_btn.clicked.connect(self.clear)
        head.addWidget(self.new_btn)
        self.exit_btn = self._icon_button("✕", "Close (Esc)")
        self.exit_btn.clicked.connect(self.close_box)
        head.addWidget(self.exit_btn)
        lay.addLayout(head)

        self.view = ChatView(self.VIEW_W, self._suggested)
        lay.addWidget(self.view)
        self.progress = ProgressBar()
        lay.addWidget(self.progress)
        self.chips = QLabel("")
        self.chips.setWordWrap(True)
        self.chips.setTextFormat(Qt.RichText)
        self.chips.setStyleSheet("color:#f4c690;font-size:12px;padding:0 8px;background:transparent;")
        self.chips.linkActivated.connect(self._chip_clicked)
        self.chips.hide()
        lay.addWidget(self.chips)

        # the input pill
        self.pill = QFrame()
        self.pill.setObjectName("pill")
        self.pill.setFixedHeight(46)
        row = QHBoxLayout(self.pill)
        row.setContentsMargins(8, 5, 6, 5)
        row.setSpacing(6)
        self.attach_btn = self._icon_button("📎", "Add files or pictures (you can also drop them here or paste them)")
        self.attach_btn.clicked.connect(self.pick_files)
        row.addWidget(self.attach_btn)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Ask anything…")
        self.edit.setMaxLength(2000)
        self.edit.setFont(theme.font(15))
        self.edit.setStyleSheet("QLineEdit{color:%s;background:transparent;border:none;"
                                "selection-background-color:%s;selection-color:white;}" % (theme.TEXT, theme.ACCENT))
        self.edit.setAcceptDrops(False)
        self.edit.installEventFilter(self)
        self.edit.returnPressed.connect(self._send)
        self.edit.textChanged.connect(self._sync_send)
        row.addWidget(self.edit, 1)
        self.send_btn = QPushButton("↑")
        self.send_btn.setObjectName("sendButton")
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.setFocusPolicy(Qt.NoFocus)
        self.send_btn.setFixedSize(34, 34)
        self.send_btn.setToolTip("Send (Enter)")
        self.send_btn.clicked.connect(self._send)
        row.addWidget(self.send_btn)
        lay.addWidget(self.pill)
        self._sync_send()
        self.set_identity("Martin", None)
        self._render()

    @staticmethod
    def _icon_button(glyph, tip):
        b = QPushButton(glyph)
        b.setObjectName("iconButton")
        b.setCursor(Qt.PointingHandCursor)
        b.setFocusPolicy(Qt.NoFocus)
        b.setFixedSize(32, 32)
        b.setToolTip(tip)
        return b

    # ---- who's talking ----------------------------------------------------------------------------
    def set_identity(self, name, avatar_path=None):
        self.name = name
        if avatar_path and os.path.isfile(avatar_path):
            self.avatar_pm = QPixmap(avatar_path)
        self.title.setText(html_escape(name))
        self.face.set_pixmap(self.avatar_pm)
        self.view.set_identity(name, self.avatar_pm)

    # ---- state --------------------------------------------------------------------------------------
    def set_ai_state(self, ready, label):
        self.setup_btn.setVisible(not ready)
        self.brain_label.setText(label if ready else "needs a brain to chat")

    def open_box(self):
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus()
        self.view.scroll_to_end()

    def close_box(self):
        if self.isVisible():
            self.hide()
            self.closed.emit()

    def clear(self):
        """A new conversation."""
        self.entries = []
        self.attachments = []
        self.status = ""
        self._answer_open = False
        self.view.drop_front(len(self.view.rows))
        self._show_chips()
        self._render()
        self.reset_requested.emit()

    def _suggested(self, text):
        self.edit.setText(text)
        self._send()

    # ---- attachments --------------------------------------------------------------------------------------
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
            name = QFontMetrics(theme.font(12)).elidedText(os.path.basename(p), Qt.ElideMiddle, 150)
            chips.append("%s %s <a href='remove:%d' style='color:#a29eb0;text-decoration:none;'>✕</a>" % (
                icon, html_escape(name), i))
        self.chips.setText("&nbsp;&nbsp;&nbsp;".join(chips))
        self.chips.setVisible(bool(chips))
        self.edit.setPlaceholderText("Ask about the file…" if chips else "Ask anything…")
        self._sync_send()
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
        if obj is self.edit:
            if e.type() == QEvent.KeyPress and e.matches(QKeySequence.Paste) and self.paste():
                return True
            if e.type() in (QEvent.FocusIn, QEvent.FocusOut):
                self.pill.setProperty("focused", e.type() == QEvent.FocusIn)
                self.pill.style().unpolish(self.pill)
                self.pill.style().polish(self.pill)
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

    # ---- the conversation -----------------------------------------------------------------------------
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
        """A file Martin made or changed: a card that opens it."""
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
        over = len(self.entries) - MAX_ENTRIES
        if over > 0:
            del self.entries[:over]
            self.view.drop_front(over)
        self.view.sync(self.entries, self.status)
        self._fit()

    def _fit(self):
        """Grows the window upwards to fit the conversation (up to MAX_LOG)."""
        h = self.view.content_height()
        self.view.setVisible(h > 0)
        self.view.setFixedHeight(min(self.MAX_LOG, h))
        want = self.layout().totalSizeHint().height()
        if want != self.height():
            bottom = self.y() + self.height()
            self.setFixedHeight(want)
            self.move(self.x(), bottom - want)
        self.view.scroll_to_end() if self.view._stick else None

    # ---- typing -------------------------------------------------------------------------------------------
    def _sync_send(self):
        self.send_btn.setEnabled(bool(self.edit.text().strip()) or bool(self.attachments))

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

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self._fit)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0.0, QColor(52, 47, 66, 247))
        g.setColorAt(0.5, QColor(32, 30, 40, 248))
        g.setColorAt(1.0, QColor(24, 22, 30, 249))
        p.setPen(QPen(QColor(255, 255, 255, 38), 1))
        p.setBrush(g)
        p.drawRoundedRect(r, 26, 26)
        shine = QLinearGradient(r.topLeft(), QPointF(r.left(), r.top() + 36))
        shine.setColorAt(0, QColor(255, 255, 255, 20))
        shine.setColorAt(1, QColor(255, 255, 255, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(shine)
        p.drawRoundedRect(r.adjusted(1, 1, -1, -r.height() + 36), 25, 25)
        p.end()
