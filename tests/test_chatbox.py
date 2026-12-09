"""The chat window: bubbles, the typing dots, the hello and its suggestions, sizing, and plain-text safety."""
import os

import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtWidgets import QApplication  # noqa: E402

from martin import theme  # noqa: E402
from martin.chatbox import ChatBox, EmptyState, Face, MessageRow, linkify  # noqa: E402

AVATAR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "martin", "assets", "cat",
                      "avatar.png")


@pytest.fixture
def chat():
    app = QApplication.instance() or QApplication([])
    c = ChatBox()
    c.set_identity("Martin", AVATAR)
    c.set_ai_state(True, "Qwen3.5 4B · on this PC")
    c.show()
    app.processEvents()
    yield c
    c.hide()


def rows(c, kind):
    return [w for w in c.view.widgets() if w.kind == kind]


def settle():
    QApplication.instance().processEvents()


def test_messages_are_bubbles_on_their_own_sides(chat):
    chat.add_user("hello Martin")
    chat.add_answer("Hi there! 🐾")
    settle()
    (user,), (martin,) = rows(chat, "user"), rows(chat, "martin")
    assert user.bubble.geometry().right() >= user.width() - 4                 # yours: on the right
    assert martin.bubble.geometry().left() >= MessageRow.FACE                 # his: after his face
    assert martin.findChildren(Face) and not user.findChildren(Face)
    assert user.bubble.objectName() == "userBubble" and martin.bubble.objectName() == "martinBubble"


def test_text_fits_its_bubble_whatever_it_says(chat):
    """The sizes come from our own measuring, so check Qt's wrapping agrees: nothing may be cut off."""
    texts = ["Hi", "a " * 300, "Done - I made the **Shopping list** and opened it. More: https://example.com/" + "x" * 90,
             "- one\n- two\n- three", "Привет! Это длинное сообщение, которое должно переноситься на несколько строк.",
             "🎨 " * 40, "line one\n\nline three", "w" * 120]
    for i, t in enumerate(texts):
        (chat.add_user if i % 2 else chat.add_answer)(t)
    settle()
    for row in chat.view.rows:
        label = row.label
        assert label.heightForWidth(label.width()) <= label.height() + 2, row.text[:30]
        assert label.width() <= ChatBox.VIEW_W
        assert row.bubble.height() == label.height() + 2 * MessageRow.PAD_Y


def test_the_window_fits_the_conversation_and_grows_upwards(chat):
    chat.move(100, 600)
    bottom = chat.y() + chat.height()
    for i in range(30):
        chat.add_answer("This is answer number %d, long enough to wrap around the bubble a couple of times." % i)
    assert chat.view.height() == ChatBox.MAX_LOG                              # right away, before any event is handled
    settle()
    assert chat.y() + chat.height() == bottom                                # the bottom edge stays put
    assert chat.view.height() == ChatBox.MAX_LOG and chat.height() == chat.layout().totalSizeHint().height()
    assert chat.view.verticalScrollBar().value() == chat.view.verticalScrollBar().maximum()   # at the newest
    # our own height sum agrees with what Qt's layout needs
    assert abs(chat.view.content.sizeHint().height() - chat.view.content_height()) <= 6


def test_a_streaming_answer_updates_one_bubble(chat):
    chat.add_user("tell me a story")
    chat.start_answer()
    settle()
    assert chat.view.status_row is not None and chat.view.status_row.dots.isVisible()      # thinking: dots
    chat.set_answer("Once", False)
    first = rows(chat, "martin")[0]
    assert chat.view.status_row is None
    chat.set_answer("Once upon a time, a lilac kitten lived on a desktop.", False)
    chat.set_answer("Once upon a time, a lilac kitten lived on a desktop. The end.", True)
    settle()
    assert rows(chat, "martin") == [first]                                   # the same widget all along
    assert first.text.endswith("The end.") and chat.entries[-1][0] == "martin"
    assert [k for k, _ in chat.entries] == ["user", "martin"] and not chat._answer_open


def test_status_words_and_dots(chat):
    chat.set_status("Waking up my brain…")
    settle()
    s = chat.view.status_row
    assert s.words.isVisibleTo(s) and not s.dots.isVisibleTo(s) and "Waking" in s.words.text()
    chat.set_status("…")
    settle()
    assert s.dots.isVisibleTo(s) and not s.words.isVisibleTo(s)
    chat.set_status("")
    settle()
    assert chat.view.status_row is None


def test_old_messages_are_dropped_with_their_widgets(chat):
    for i in range(45):
        chat.add_note("note %d" % i)
    settle()
    assert len(chat.entries) == 40 and len(chat.view.rows) == 40
    assert chat.entries[0] == ("note", "note 5") and chat.view.rows[0].text == "note 5"
    assert chat.view.content.layout().count() == 41                          # the rows and the stretch


def test_the_hello_offers_things_to_try(chat):
    hello = chat.view.empty
    assert isinstance(hello, EmptyState) and len(hello.buttons) == 4
    assert hello.title.text() == "Hi, I'm Martin!"
    sent = []
    chat.submitted.connect(lambda text, files: sent.append((text, files)))
    hello.buttons[0].click()
    assert sent == [("Draw a ginger cat in a top hat", [])]
    chat.add_user("hi")
    settle()
    assert chat.view.empty is None                                           # gone once there's a conversation
    resets = []
    chat.reset_requested.connect(lambda: resets.append(1))
    chat.new_btn.click()
    settle()
    assert chat.entries == [] and chat.view.empty is not None and resets == [1]


def test_the_hello_is_as_tall_as_its_content_needs(chat):
    """On a real Windows PC the fonts were taller than a hand-added height, and a scroll bar appeared."""
    hello = chat.view.empty
    assert hello.height() == hello.layout().totalSizeHint().height()
    assert chat.view.content_height() == hello.height() + 4
    assert not chat.view.verticalScrollBar().isVisible()


def test_nothing_you_type_becomes_markup(chat):
    chat.add_user('<b>bold</b> <img src="file:///C:/secret.png"> javascript:alert(1) https://example.com/ok')
    settle()
    html = rows(chat, "user")[0].html()
    assert "&lt;b&gt;" in html and "<img" not in html and "<b>" not in html
    assert html.count("href=") == 1 and "href='https://example.com/ok'" in html       # only web links
    long = linkify("see https://example.com/" + "a" * 80)
    assert "…" in long and long.count("href='https://example.com/" + "a" * 80 + "'") == 1   # shortened to show, whole to open


def test_the_send_button_follows_what_there_is_to_send(chat, tmp_path):
    assert not chat.send_btn.isEnabled()
    chat.edit.setText("hello")
    assert chat.send_btn.isEnabled()
    chat.edit.setText("   ")
    assert not chat.send_btn.isEnabled()
    f = tmp_path / "a.txt"
    f.write_text("x")
    chat.add_attachments([str(f)])
    assert chat.send_btn.isEnabled()                                          # a file alone can be sent
    sent = []
    chat.submitted.connect(lambda text, files: sent.append((text, files)))
    chat._send()
    assert sent == [("", [str(f)])] and not chat.send_btn.isEnabled()
    chat._send()
    assert len(sent) == 1                                                     # nothing to send: nothing sent


def test_who_is_talking(chat):
    chat.add_answer("hi")
    chat.set_identity("Mochi", AVATAR)
    settle()
    assert chat.title.text() == "Mochi" and chat.view.empty is None
    chat.clear()
    assert chat.view.empty.title.text() == "Hi, I'm Mochi!"
    chat.set_ai_state(False, "")
    assert chat.setup_btn.isVisibleTo(chat) and "brain" in chat.brain_label.text()
    chat.set_ai_state(True, "Qwen3.5 9B · on this PC")
    assert not chat.setup_btn.isVisibleTo(chat) and chat.brain_label.text().startswith("Qwen3.5 9B")


def test_the_theme_only_styles_what_it_should():
    """Broad rules would paint the see-through cat, toy and keyboard windows."""
    for line in theme.APP_QSS.splitlines():
        head = line.split("{")[0].strip()
        assert not head.startswith(("QWidget", "*")), line
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMenu
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    assert app.styleSheet() == theme.APP_QSS                                   # (the style itself is wrapped by Qt)
    menu = theme.round_menu(QMenu())
    assert menu.testAttribute(Qt.WA_TranslucentBackground) and menu.windowFlags() & Qt.FramelessWindowHint
