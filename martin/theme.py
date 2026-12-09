"""Martin's look: one palette and one set of rules for the chat, the speech bubble, the windows and the menus.

Warm and a little playful on a dark, soft background: the coral and amber of Martin's yarn ball for
everything you can press, quiet lilac-greys for the rest.
"""

from PySide6.QtGui import QColor, QFont, QPalette

FAMILIES = ["Segoe UI Variable Text", "Segoe UI", "Inter", "Helvetica Neue", "Arial"]

BG = "#1d1b24"             # windows
SURFACE = "#282530"        # cards, fields
SURFACE_HI = "#332f3e"     # hovered
LINE = "rgba(255,255,255,0.09)"
TEXT = "#f4f2f8"
MUTED = "#a29eb0"
FAINT = "#7d7990"
ACCENT = "#e8736c"         # coral (the yarn)
ACCENT_2 = "#f2a65a"       # amber (the clock's bar)
ACCENT_TEXT = "#2c1a17"    # text on the accent
LINK = "#8ab4f8"
OK = "#78d0aa"

GRADIENT = "qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 %s, stop:1 %s)" % (ACCENT, ACCENT_2)


def font(px, bold=False, weight=None):
    f = QFont()
    f.setFamilies(FAMILIES)
    f.setPixelSize(px)
    if weight is not None:
        f.setWeight(weight)
    elif bold:
        f.setBold(True)
    return f


def palette():
    p = QPalette()
    roles = {
        QPalette.Window: BG, QPalette.WindowText: TEXT, QPalette.Base: "#24212c", QPalette.AlternateBase: SURFACE,
        QPalette.Text: TEXT, QPalette.Button: SURFACE, QPalette.ButtonText: TEXT, QPalette.ToolTipBase: SURFACE_HI,
        QPalette.ToolTipText: TEXT, QPalette.Highlight: ACCENT, QPalette.HighlightedText: "#ffffff",
        QPalette.Link: LINK, QPalette.PlaceholderText: FAINT, QPalette.BrightText: "#ffffff",
    }
    for role, color in roles.items():
        p.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(FAINT))
    return p


# Only dialogs, menus, tooltips and message boxes are styled app-wide: the cat, the toy, the clock and
# the other see-through windows paint themselves and must never be touched by a broad rule.
APP_QSS = """
QDialog, QMessageBox { background: %(BG)s; color: %(TEXT)s; }
QDialog QLabel, QMessageBox QLabel { color: %(TEXT)s; }
QDialog QPushButton, QMessageBox QPushButton {
    background: %(SURFACE)s; color: %(TEXT)s; border: 1px solid %(LINE)s; border-radius: 10px;
    padding: 7px 14px; min-width: 56px; }
QDialog QPushButton:hover, QMessageBox QPushButton:hover { background: %(SURFACE_HI)s; }
QDialog QPushButton:pressed, QMessageBox QPushButton:pressed { background: %(BG)s; }
QDialog QPushButton:disabled, QMessageBox QPushButton:disabled { color: %(FAINT)s; }
QDialog QPushButton:default, QMessageBox QPushButton:default {
    background: %(GRADIENT)s; color: %(ACCENT_TEXT)s; border: none; font-weight: 600; }
QDialog QPushButton:default:hover, QMessageBox QPushButton:default:hover { background: %(ACCENT_2)s; }
QDialog QLineEdit, QDialog QComboBox, QDialog QPlainTextEdit {
    background: #24212c; color: %(TEXT)s; border: 1px solid %(LINE)s; border-radius: 9px; padding: 6px 9px;
    selection-background-color: %(ACCENT)s; selection-color: white; }
QDialog QLineEdit:focus, QDialog QComboBox:focus, QDialog QPlainTextEdit:focus {
    border: 1px solid %(ACCENT)s; }
QDialog QComboBox::drop-down { border: none; width: 22px; }
QDialog QComboBox QAbstractItemView { background: #24212c; color: %(TEXT)s; border: 1px solid %(LINE)s;
    selection-background-color: %(ACCENT)s; selection-color: white; outline: none; }
QDialog QCheckBox, QDialog QRadioButton { color: %(TEXT)s; spacing: 9px; }
QDialog QSlider::groove:horizontal { height: 6px; border-radius: 3px; background: %(SURFACE_HI)s; }
QDialog QSlider::sub-page:horizontal { border-radius: 3px; background: %(GRADIENT)s; }
QDialog QSlider::handle:horizontal { width: 16px; height: 16px; margin: -5px 0; border-radius: 8px;
    background: white; }
QDialog QProgressBar { background: %(SURFACE_HI)s; border: none; border-radius: 8px; min-height: 16px;
    text-align: center; color: %(TEXT)s; font-size: 11px; }
QDialog QProgressBar::chunk { border-radius: 8px; background: %(GRADIENT)s; }
QDialog QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
QDialog QScrollBar::handle:vertical { background: rgba(255,255,255,0.22); border-radius: 3px; min-height: 24px; }
QDialog QScrollBar::add-line, QDialog QScrollBar::sub-line { height: 0; }
QDialog QDialogButtonBox QPushButton { min-width: 84px; }
QDialog QTabWidget::pane { border: none; }
QDialog QTabBar::tab { background: transparent; color: %(MUTED)s; padding: 8px 18px; margin-right: 4px;
    border-radius: 10px; }
QDialog QTabBar::tab:selected { background: %(SURFACE_HI)s; color: %(TEXT)s; }
QDialog QTabBar::tab:hover:!selected { color: %(TEXT)s; }
QMenu { background: #24212c; color: %(TEXT)s; border: 1px solid %(LINE)s; border-radius: 12px; padding: 6px; }
QMenu::item { padding: 8px 26px 8px 14px; border-radius: 8px; margin: 1px 0; }
QMenu::item:selected { background: rgba(232,115,108,0.28); color: white; }
QMenu::item:disabled { color: %(FAINT)s; }
QMenu::separator { height: 1px; background: %(LINE)s; margin: 6px 10px; }
QToolTip { background: %(SURFACE_HI)s; color: %(TEXT)s; border: 1px solid %(LINE)s; border-radius: 8px;
    padding: 6px 9px; }
""" % dict(BG=BG, SURFACE=SURFACE, SURFACE_HI=SURFACE_HI, LINE=LINE, TEXT=TEXT, FAINT=FAINT, ACCENT=ACCENT,
           ACCENT_2=ACCENT_2, ACCENT_TEXT=ACCENT_TEXT, GRADIENT=GRADIENT, MUTED=MUTED)


def apply(qapp):
    """Fusion draws the same everywhere (the native Windows style ignores much of a style sheet);
    the dark palette and the style sheet make it Martin's."""
    qapp.setStyle("Fusion")
    qapp.setPalette(palette())
    qapp.setFont(font(13))
    qapp.setStyleSheet(APP_QSS)


def round_menu(menu):
    """Lets a menu's rounded corners show (the window behind them must be see-through)."""
    from PySide6.QtCore import Qt
    menu.setWindowFlag(Qt.FramelessWindowHint, True)
    menu.setWindowFlag(Qt.NoDropShadowWindowHint, True)
    menu.setAttribute(Qt.WA_TranslucentBackground, True)
    return menu


# The chat's own rules, by object name (the bubbles are widgets, so they are styled here).
CHAT_QSS = """
#userBubble { background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #cf5853, stop:1 #bb4749);
    border-radius: 17px; border-bottom-right-radius: 5px; }
#martinBubble { background: rgba(255,255,255,0.075); border: 1px solid rgba(255,255,255,0.07);
    border-radius: 17px; border-top-left-radius: 5px; }
#toolChip { background: rgba(242,166,90,0.12); border: 1px solid rgba(242,166,90,0.24); border-radius: 12px; }
#cardFrame { background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.08); border-radius: 16px; }
#fileChip { background: rgba(255,255,255,0.07); border: 1px solid rgba(255,255,255,0.09); border-radius: 13px; }
#suggestion { background: rgba(255,255,255,0.07); border: 1px solid rgba(255,255,255,0.10); border-radius: 15px;
    color: %(TEXT)s; text-align: left; padding: 8px 13px; font-size: 13px; }
#suggestion:hover { background: rgba(232,115,108,0.22); border: 1px solid rgba(232,115,108,0.55); }
#pill { background: rgba(255,255,255,0.075); border: 1px solid rgba(255,255,255,0.10); border-radius: 23px; }
#pill[focused="true"] { border: 1px solid rgba(232,115,108,0.75); background: rgba(255,255,255,0.095); }
#iconButton { background: transparent; border: none; border-radius: 15px; color: #b9b5c7; font-size: 16px; }
#iconButton:hover { background: rgba(255,255,255,0.10); color: white; }
#sendButton { background: %(GRADIENT)s; border: none; border-radius: 17px; color: %(ACCENT_TEXT)s; font-size: 17px;
    font-weight: 700; }
#sendButton:hover { background: %(ACCENT_2)s; }
#sendButton:disabled { background: rgba(255,255,255,0.10); color: rgba(255,255,255,0.35); }
#setupPill { background: rgba(242,166,90,0.14); border: 1px solid rgba(242,166,90,0.55); border-radius: 13px;
    color: #f4c690; padding: 0 12px; font-size: 12px; }
#setupPill:hover { background: rgba(242,166,90,0.28); }
#chatScroll, #chatContent { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 7px; margin: 0; }
QScrollBar::handle:vertical { background: rgba(255,255,255,0.22); border-radius: 3px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: rgba(255,255,255,0.38); }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
""" % dict(TEXT=TEXT, GRADIENT=GRADIENT, ACCENT_2=ACCENT_2, ACCENT_TEXT=ACCENT_TEXT)
