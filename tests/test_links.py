"""Clicking a link in the chat opens it with Windows: it never turns a picture into garbled text."""
import os

import pytest

pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture
def opened(monkeypatch):
    from martin import links
    got = {"urls": [], "revealed": []}
    monkeypatch.setattr(links, "_desktop_open", lambda url: got["urls"].append(url.toString()) or True)
    monkeypatch.setattr(links, "reveal", lambda path: got["revealed"].append(path) or True)
    return got


def test_which_links_are_opened(tmp_path, opened):
    from martin import links
    pic, doc, exe = tmp_path / "castle.png", tmp_path / "plan.docx", tmp_path / "setup.exe"
    for f in (pic, doc, exe):
        f.write_bytes(b"x")
    assert links.open_link("https://example.com/a?b=1") and opened["urls"][-1] == "https://example.com/a?b=1"
    assert links.open_link("file:///" + str(pic).lstrip("/")) and opened["urls"][-1].endswith("castle.png")
    assert links.open_link(links.QUrl.fromLocalFile(str(doc))) and opened["urls"][-1].endswith("plan.docx")
    assert links.open_link(links.QUrl.fromLocalFile(str(tmp_path)))                   # a folder
    n = len(opened["urls"])
    for bad in (links.QUrl.fromLocalFile(str(exe)),                                    # a program file
                links.QUrl.fromLocalFile(str(tmp_path / "missing.png")),
                "javascript:alert(1)", "ftp://example.com/x", "ms-settings:network", "data:text/html,hi", ""):
        assert not links.open_link(bad), bad
    assert len(opened["urls"]) == n


def test_show_in_folder_selects_the_file(tmp_path, opened):
    from martin import links
    pic = tmp_path / "my pic (1).png"
    pic.write_bytes(b"x")
    link = links.reveal_link(str(pic))
    assert link.startswith("reveal:") and " " not in link and "(" not in link
    assert links.open_link(link) and opened["revealed"] == [str(pic)]
    assert not links.open_link(links.reveal_link(str(tmp_path / "gone.png")))


def test_clicking_a_picture_in_the_chat_opens_it_and_does_not_show_its_bytes(tmp_path, opened):
    """The reported bug: one click on a picture turned the chat into the file's raw bytes."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from fake_sd import make_png
    from martin.widgets import ChatBox
    app = QApplication.instance() or QApplication([])
    pic = tmp_path / "Martin castle.png"
    pic.write_bytes(make_png(300, 200) + b'tEXtparameters\x00version: 0.0.0 var { prompt = "a castle" }')
    chat = ChatBox()
    chat.resize(460, 96)
    chat.show()
    chat.add_user("/draw a castle in the clouds")
    chat.add_picture(str(pic), "1.4 s on GeForce RTX 3060")
    app.processEvents()
    log = chat.log
    spots = {}
    for y in range(0, log.viewport().height(), 5):
        for x in range(0, log.viewport().width(), 5):
            href = log.anchorAt(QPoint(x, y))
            if href and href not in spots:
                spots[href] = QPoint(x, y)
    assert any(h.startswith("file:") for h in spots) and any(h.startswith("reveal:") for h in spots)
    text = log.toPlainText()
    for href, point in spots.items():
        QTest.mouseClick(log.viewport(), Qt.LeftButton, Qt.NoModifier, point)
        app.processEvents()
        assert log.toPlainText() == text and log.source().isEmpty(), href      # nothing was loaded into the chat
    assert any(u.endswith("Martin%20castle.png") or u.endswith("Martin castle.png") for u in opened["urls"])
    assert opened["revealed"] == [str(pic)]
    chat.hide()
