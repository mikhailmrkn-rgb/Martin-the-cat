"""Clicking a link in the chat opens it with Windows: it never turns a picture into garbled text."""
import os
import re

import pytest

pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture
def opened(monkeypatch):
    from martin import links
    got = {"urls": [], "revealed": []}
    monkeypatch.setattr(links, "_desktop_open", lambda url: got["urls"].append(url.toString(links.QUrl.FullyEncoded)) or True)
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


def test_awkward_file_names_still_open(tmp_path, opened):
    """Pictures are named after their prompt: spaces, %, #, brackets and non-English letters must all work."""
    from martin import links
    from martin.chatbox import _file_url
    names = ["Martin 2026-12-09 194017 - a ginger cat.png", "100% done #1 (v2).png", "рыжий кот & шляпа.png",
             "what?.png", "a+b.png"]
    for name in names:
        f = tmp_path / name
        f.write_bytes(b"x")
        before = len(opened["urls"])
        assert links.open_link(_file_url(str(f))), name
        assert len(opened["urls"]) == before + 1
        url = links.QUrl(opened["urls"][-1])
        assert os.path.samefile(url.toLocalFile(), f), name


def test_show_in_folder_selects_the_file(tmp_path, opened):
    from martin import links
    pic = tmp_path / "my pic (1).png"
    pic.write_bytes(b"x")
    link = links.reveal_link(str(pic))
    assert link.startswith("reveal:") and " " not in link and "(" not in link
    assert links.open_link(link) and opened["revealed"] == [str(pic)]
    assert not links.open_link(links.reveal_link(str(tmp_path / "gone.png")))


def test_clicking_a_picture_in_the_chat_opens_it_and_does_not_show_its_bytes(tmp_path, opened):
    """The reported bug: one click on a picture turned the chat into the file's raw bytes. Now a click
    goes to Windows, and 'Show in folder' selects the file."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from fake_sd import make_png
    from martin.chatbox import ChatBox, RoundedPicture
    app = QApplication.instance() or QApplication([])
    pic = tmp_path / "Martin castle.png"
    pic.write_bytes(make_png(300, 200) + b'tEXtparameters\x00version: 0.0.0 var { prompt = "a castle" }')
    chat = ChatBox()
    chat.show()
    chat.add_user("/draw a castle in the clouds")
    chat.add_picture(str(pic), "1.4 s on GeForce RTX 3060")
    app.processEvents()
    (card,) = [w for w in chat.view.widgets() if w.kind == "picture"]
    (picture,) = card.findChildren(RoundedPicture)
    QTest.mouseClick(picture, Qt.LeftButton)
    assert len(opened["urls"]) == 1 and opened["urls"][0].endswith("Martin%20castle.png")
    assert card.caption.openExternalLinks() is False             # a link is never followed by the widget itself
    hrefs = set(re.findall(r"href='([^']*)'", card.html()))
    assert any(h.startswith("file:") for h in hrefs) and any(h.startswith("reveal:") for h in hrefs)
    for href in hrefs:
        card.caption.linkActivated.emit(href)                    # (what clicking either link does)
    assert opened["revealed"] == [str(pic)] and len(opened["urls"]) == 2
    chat.hide()
