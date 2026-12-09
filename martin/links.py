"""What happens when you click a link in the chat.

Qt's text widgets "open" local file links by loading the file into themselves, which
turns a picture into a wall of garbled text. So the chat never lets a widget follow a link:
every click comes here, and Windows opens it with the right program.
"""

import os
import subprocess
import sys
import urllib.parse

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

REVEAL = "reveal:"


def _desktop_open(url):
    return QDesktopServices.openUrl(url)


def reveal_link(path):
    """The link that shows a file in its folder (the file is highlighted in Explorer)."""
    return REVEAL + urllib.parse.quote(os.path.abspath(path), safe="")


def reveal(path):
    """Opens the folder with the file selected (Explorer); elsewhere just opens the folder."""
    path = os.path.abspath(path)
    if sys.platform == "win32" and os.path.exists(path):
        subprocess.Popen(["explorer", "/select,", path], creationflags=0x08000000)
        return True
    return _desktop_open(QUrl.fromLocalFile(os.path.dirname(path) if os.path.isfile(path) else path))


def open_link(url):
    """Opens a link from the chat. Web pages go to the browser, files and folders to their program.
    Never a program file (.exe, .bat, …). Returns True if something was opened."""
    from .ai.tools import RISKY_EXT
    text = url.toString() if isinstance(url, QUrl) else str(url)
    if text.startswith(REVEAL):
        path = urllib.parse.unquote(text[len(REVEAL):])
        return bool(path) and os.path.exists(path) and reveal(path)
    link = QUrl(text)
    scheme = link.scheme().lower()
    if scheme in ("http", "https"):
        return _desktop_open(link)
    if scheme == "file":
        path = link.toLocalFile()
        if os.path.isdir(path):
            return _desktop_open(link)
        if os.path.isfile(path) and os.path.splitext(path)[1].lower() not in RISKY_EXT:
            return _desktop_open(link)
    return False
