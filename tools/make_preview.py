"""Makes docs/preview.png: the app's real windows drawn onto a pretend desktop (not a real screenshot).

    QT_QPA_PLATFORM=offscreen python tools/make_preview.py [picture.png]

The optional picture is shown as the painted picture in the chat (a real one made by the app's engine).
"""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from martin import theme  # noqa: E402
from martin.chatbox import ChatBox  # noqa: E402
from martin.widgets import TimerClock  # noqa: E402

W, H = 1180, 760
CAT = os.path.join(ROOT, "martin", "assets", "cat")


def window(p, x, y, w, h, title_w=0.34):
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, 28))
    p.drawRoundedRect(QRectF(x + 3, y + 6, w, h), 12, 12)
    p.setBrush(QColor("#fbfaff"))
    p.drawRoundedRect(QRectF(x, y, w, h), 12, 12)
    p.setBrush(QColor("#ece9f7"))
    p.drawRoundedRect(QRectF(x, y, w, 32), 12, 12)
    p.drawRect(QRectF(x, y + 20, w, 12))
    for i, c in enumerate(("#ff6159", "#ffbd2e", "#28c940")):
        p.setBrush(QColor(c))
        p.drawEllipse(QPointF(x + 18 + i * 20, y + 16), 5.5, 5.5)
    p.setBrush(QColor("#dcd8ec"))
    for i, k in enumerate((0.62, 0.9, 0.78, 0.5, 0.86, 0.7, 0.4, 0.82)):
        p.drawRoundedRect(QRectF(x + 24, y + 58 + i * 28, (w - 48) * k, 8), 4, 4)


def main():
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    out = os.path.join(ROOT, "docs", "preview.png")
    shot = sys.argv[1] if len(sys.argv) > 1 else None
    folder = tempfile.mkdtemp(prefix="martin-preview-")

    chat = ChatBox()
    chat.set_identity("Martin", os.path.join(CAT, "avatar.png"))
    chat.set_ai_state(True, "Qwen3.5 4B · on this PC")
    chat.show()
    chat.add_user("/draw a red apple on a wooden table")
    chat.add_tool("painting a picture")
    if shot:
        chat.add_picture(os.path.abspath(shot), "56.6 s on the processor")
    chat.add_answer("Here you go! 🎨 Want it wider, or a different light?")
    for _ in range(6):
        app.processEvents()
    chat._fit()
    app.processEvents()
    chat_pm = chat.grab()

    clock = TimerClock()
    clock.set_state("24:31", "focus", 0.04)
    clock_pm = clock.grab()

    pm = QPixmap(W, H)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    g = QLinearGradient(0, 0, W, H)
    g.setColorAt(0, QColor("#b9b6e8"))
    g.setColorAt(1, QColor("#d9c6ec"))
    p.fillRect(0, 0, W, H, g)
    window(p, 40, 36, 560, 330)
    window(p, 690, 70, 450, 330)
    bar = QRectF(0, H - 52, W, 52)
    p.fillRect(bar, QColor(26, 24, 33, 245))
    p.setPen(Qt.NoPen)
    for i in range(7):
        p.setBrush(QColor(255, 255, 255, 40 if i else 90))
        p.drawRoundedRect(QRectF(W / 2 - 150 + i * 46, H - 41, 30, 30), 8, 8)
    # Martin sits on top of the chat; another Martin lies by the focus clock
    cx, cy = 90, H - 52 - chat_pm.height() / chat_pm.devicePixelRatio() - 18
    p.drawPixmap(int(cx), int(cy), chat_pm)
    sit = QPixmap(os.path.join(CAT, "sit.png")).scaledToHeight(205, Qt.SmoothTransformation)
    p.drawPixmap(int(cx + chat_pm.width() / chat_pm.devicePixelRatio() * 0.55), int(cy - sit.height() + 22), sit)
    lie = QPixmap(os.path.join(CAT, "lie.png")).scaledToHeight(150, Qt.SmoothTransformation)
    p.drawPixmap(W - 470, H - 52 - lie.height() + 6, lie)
    p.drawPixmap(W - 170, H - 52 - int(clock_pm.height() / clock_pm.devicePixelRatio()) + 14, clock_pm)
    p.end()
    pm.save(out)
    print("wrote", out, W, H)


if __name__ == "__main__":
    main()
