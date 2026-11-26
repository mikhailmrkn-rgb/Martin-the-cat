"""Martin opening apps and web pages by pressing the buttons and typing (martin/show.py),
on a pretend Windows: a fake Start menu, a fake browser and a fake keyboard."""
import json
import os
import random

from martin.show import VK_CONTROL, VK_ESCAPE, VK_RETURN, Show, typing_pace
from martin.sim import Area, CatSim, compute_platforms

META = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                   "martin", "assets", "cat", "cat.json")))
BROWSER = 77


class Keyboard:
    def __init__(self):
        self.shown, self.pressed, self.visible = [], [], False

    def show_board(self, text, near_x, avoid=None):
        self.shown.append((text, avoid))
        self.visible = True

    def board_center(self):
        return (1250.0, 770.0)

    def board_rect(self):
        return (1060.0, 690.0, 1440.0, 846.0)

    def aim(self, ch, seconds):
        return seconds

    def press(self, ch):
        self.pressed.append(ch)

    def release(self):
        pass

    def hide_board(self):
        self.visible = False


class Win:
    """Start menu, a browser and the keyboard focus (`fg`), roughly like Windows does them."""

    def __init__(self, browser_open=True, start_works=True, launches=True, slow_results=False):
        self.keyboard = Keyboard()
        self.slow_results = slow_results       # the first Enter comes before Start search has results
        self.fg = "desktop"
        self.typed = ""
        self.keys = []
        self.stamps = []
        self.browser_open = browser_open
        self.start_works, self.launches = start_works, launches
        self.platforms = []
        self.log = []

    def floor_at(self, x):
        return next(p for p in self.platforms if p.kind == "floor")

    def window_platform(self, hwnd, x):
        return next((p for p in self.platforms if p.hwnd == hwnd), None)

    def stamp(self, x, y):
        self.stamps.append((x, y))

    def start_open(self):
        return self.fg == "start"

    def press_start(self):
        self.log.append("win")
        if self.start_works:
            self.fg = "start"

    def type_text(self, text):
        if self.fg in ("start", "chrome.exe"):
            self.typed += text

    def send_key(self, vk, *mods):
        self.keys.append((vk,) + mods)
        if vk == VK_RETURN and self.fg == "start" and self.slow_results:
            self.slow_results = False
            self.log.append("enter too early")
        elif vk == VK_RETURN and self.fg == "start" and self.launches:
            self.log.append("launched " + self.typed)
            if self.typed == "Google Chrome":
                self.browser_open = True
                self.fg = "chrome.exe"
            else:
                self.fg = "app"
        elif vk == VK_ESCAPE:
            self.fg = "desktop"
        elif vk in (ord("T"), ord("L")) and mods == (VK_CONTROL,):
            self.typed = ""

    def focus_rect(self):
        return (560, 300, 1040, 852)

    def describe_focus(self):
        return self.fg

    def focused(self, hwnd):
        return self.fg == "chrome.exe" and hwnd == BROWSER

    def focused_process(self):
        return self.fg

    def focus(self, hwnd):
        if self.browser_open and hwnd == BROWSER:
            self.fg = "chrome.exe"

    def browsers(self):
        return [(BROWSER, (100, 120, 1500, 840), "chrome.exe", "New Tab - Google Chrome")] if self.browser_open \
            else []

    def default_browser(self):
        return "Google Chrome"

    def browser_name(self, process):
        return "Google Chrome"


def world(env):
    windows = [(BROWSER, (100, 120, 1500, 840))] if env.browser_open else []
    return compute_platforms(windows, [Area(0, 0, 1600, 852)], headroom=170)


def run(env, kind, text, seconds=40, start_button=(0, 852, 48, 900), each=None):
    sim = CatSim(META, size=150, rng=random.Random(3))
    env.platforms = world(env)
    sim.update(0, env.platforms)
    sim.spawn(1200, 700)
    for _ in range(60):
        sim.update(1 / 60, env.platforms)
    show = Show(env, sim)
    out = {}
    show.start(kind, text, lambda result, reason: out.update(result=result, reason=reason), start_button)
    assert sim.playing
    t = 0.0
    while show.active and t < seconds:
        env.platforms = world(env)
        show.update(1 / 60)
        sim.update(1 / 60, env.platforms)
        if each:
            each(show, sim)
        t += 1 / 60
    assert not show.active and not sim.playing
    return out, sim, t


def test_martin_opens_an_app_from_the_start_menu():
    env = Win(browser_open=False)
    seen = {}

    def watch(show, sim):
        if env.log == ["win"] and "x" not in seen:
            seen["x"] = sim.x                    # where Martin was when he pressed Start
    def watch_more(show, sim):
        watch(show, sim)
        if len(show.typed) == 3:
            seen["typing_x"] = sim.x
    out, sim, t = run(env, "start", "Spotify", each=watch_more)
    assert out["result"] == "Martin pressed the Start button and typed “Spotify”"
    assert env.log == ["win", "launched Spotify"] and env.typed == "Spotify"
    assert env.keyboard.pressed == list("Spotify") + ["\n"] and not env.keyboard.visible
    assert env.keyboard.shown == [("Spotify", (560, 300, 1040, 852))]      # kept beside the Start menu
    assert env.stamps == [(24, 876)] and seen["x"] < 120                    # he walked over and pounced
    assert t < 20
    # while the paw types he sits by the keyboard, not under the Start menu (Windows draws it over him)
    assert not 560 - 45 < seen["typing_x"] < 1040 + 45 and 1000 < seen["typing_x"] < 1600


def test_a_second_enter_when_start_search_was_slow():
    env = Win(browser_open=False, slow_results=True)
    out, _, _ = run(env, "start", "Notepad")
    assert out["result"] is not None, out
    assert env.log == ["win", "enter too early", "launched Notepad"]
    assert env.keyboard.pressed == list("Notepad") + ["\n", "\n"]


def test_typing_stops_if_the_focus_moves():
    env = Win(browser_open=False)

    def click_elsewhere(show, sim):
        if len(show.typed) == 3:
            env.fg = "desktop"                    # the user clicked another window
    out, _, _ = run(env, "start", "Spotify", each=click_elsewhere)
    assert out["result"] is None and "focus" in out["reason"]
    assert env.typed == "Spo" and not env.keyboard.visible


def test_no_start_menu_means_the_quick_way():
    env = Win(browser_open=False, start_works=False)
    out, _, t = run(env, "start", "Notepad")
    assert out["result"] is None and "Start menu" in out["reason"] and env.typed == ""


def test_start_search_that_opens_nothing_is_closed_again():
    env = Win(browser_open=False, launches=False)
    out, _, _ = run(env, "start", "Notepad")
    assert out["result"] is None and env.keys[-1] == (VK_ESCAPE,) and env.fg == "desktop"


def test_martin_types_into_the_open_browser_in_a_new_tab():
    env = Win(browser_open=True)
    out, sim, _ = run(env, "browser", "cat videos")
    assert out["result"].startswith("Martin jumped up to Google Chrome's address bar")
    assert (ord("T"), VK_CONTROL) in env.keys and env.keys[-1] == (VK_RETURN,)
    assert env.typed == "cat videos" and env.log == []                      # no Start menu needed
    (x, y), = env.stamps
    assert 100 < x < 1500 and y == 170                                      # on the address bar


def test_with_no_browser_open_martin_starts_one_first():
    env = Win(browser_open=False)
    out, _, _ = run(env, "browser", "youtube.com", seconds=60)
    assert out["result"] is not None, out
    assert env.log == ["win", "launched Google Chrome"]
    assert (ord("L"), VK_CONTROL) in env.keys and env.typed == "youtube.com"


def test_picking_martin_up_stops_the_show():
    env = Win(browser_open=False)

    def grab(show, sim):
        if show.clock > 0.3 and sim.state != "drag":
            sim.grab(sim.x, sim.y - 50)
    out, _, _ = run(env, "start", "Spotify", each=grab)
    assert out["result"] is None and "picked up" in out["reason"]


def test_long_text_is_typed_faster():
    assert typing_pace("hi") == 0.14 and typing_pace("x" * 200) == 0.05
    assert typing_pace("a" * 60) * 60 <= 6.01
