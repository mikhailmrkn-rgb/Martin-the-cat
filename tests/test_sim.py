import json
import os
import random

from martin.sim import Area, CatSim, Platform, compute_platforms, floor_for, landing_platform

META = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                   "martin", "assets", "cat", "cat.json")))
AREA = [Area(0, 0, 1600, 852)]


def run(sim, seconds, plats_fn, fps=30):
    for _ in range(int(seconds * fps)):
        sim.update(1.0 / fps, plats_fn() if callable(plats_fn) else plats_fn)


def test_platforms_respect_overlap_and_headroom():
    wins = [(1, (800, 300, 1400, 700)),      # front
            (2, (200, 200, 1000, 800)),      # behind: right part of its top edge is covered? no, 1 starts lower
            (3, (100, 400, 1500, 820)),      # behind both: covered between 200..1400 where they overlap the line
            (4, (300, 20, 900, 600))]        # too close to the top for the cat
    plats = compute_platforms(wins, AREA, headroom=170)
    tops = {(p.hwnd, round(p.x1), round(p.x2)) for p in plats if p.kind == "window"}
    assert (1, 800, 1400) in tops
    assert (2, 200, 1000) in tops
    assert (3, 100, 200) in tops and (3, 1400, 1500) in tops
    assert not any(p.hwnd == 4 for p in plats)
    floor = floor_for(plats, 50)
    assert floor.kind == "floor" and floor.y == 852


def test_landing_picks_first_platform_crossed():
    plats = [Platform(0, 1600, 852), Platform(100, 500, 300, 7, "window")]
    assert landing_platform(plats, 200, 100, 400).hwnd == 7
    assert landing_platform(plats, 700, 100, 900).kind == "floor"
    assert landing_platform(plats, 200, 310, 400) is None


def test_falls_onto_a_window_and_follows_it():
    win = {"rect": (500, 400, 1100, 800)}
    plats = lambda: compute_platforms([(9, win["rect"])], AREA, headroom=170)
    sim = CatSim(META, 150, random.Random(1))
    sim.update(0, plats())
    sim.spawn(800, 50)
    run(sim, 1.5, plats)
    assert sim.platform is not None and sim.platform.hwnd == 9 and sim.y == 400
    x0 = sim.x
    sim.mode = "sleep"
    sim.sleep()
    win["rect"] = (600, 450, 1200, 850 - 2)   # the user drags the window
    run(sim, 0.2, plats)
    assert sim.y == 450 and abs(sim.x - (x0 + 100)) < 1e-6
    win["rect"] = None                          # closed: the cat drops to the taskbar
    run(sim, 2.0, lambda: compute_platforms([], AREA, headroom=170))
    assert sim.platform.kind == "floor" and sim.y == 852


def test_jump_to_another_window_and_swat():
    plats = compute_platforms([(5, (900, 350, 1500, 800))], AREA, headroom=170)
    sim = CatSim(META, 150, random.Random(2))
    sim.update(0, plats)
    sim.spawn(300, 600)
    run(sim, 1.0, plats)
    assert sim.platform.kind == "floor"
    swatted = []
    target = next(p for p in plats if p.hwnd == 5)
    sim.chase(target, 1000, lambda: swatted.append(sim.x))
    run(sim, 4.0, plats)
    assert swatted, sim.state
    assert target.x1 <= swatted[0] <= target.x2


def test_drag_and_drop_lands_on_screen():
    plats = compute_platforms([], AREA, headroom=170)
    sim = CatSim(META, 150, random.Random(3))
    sim.update(0, plats)
    sim.spawn(800, 852)
    run(sim, 0.5, plats)
    sim.grab(sim.x, sim.y)
    for i in range(20):
        sim.drag_to(800 + i * 40, 500 - i * 5, 1 / 60)
        sim.update(1 / 60, plats)
    sim.drop()
    run(sim, 3.0, plats)
    assert sim.platform is not None and sim.y == 852
    assert 0 <= sim.x <= 1600


def test_peek_cycle_finishes():
    plats = compute_platforms([], AREA, headroom=170)
    sim = CatSim(META, 150, random.Random(4))
    sim.update(0, plats)
    sim.spawn(100, 852)
    run(sim, 0.5, plats)
    sim.do([("peek",)])
    assert sim.state == "peek"
    run(sim, 1.0, plats)
    hidden, _ = sim.peek_offset()
    assert abs(hidden - 0.45) < 1e-6
    assert sim.look()["hidden"] == hidden
    sim.wake()
    run(sim, 2.0, plats)
    assert sim.state in ("idle", "walk") and sim.peek is None


def test_focus_mode_goes_home():
    plats = compute_platforms([], AREA, headroom=170)
    sim = CatSim(META, 150, random.Random(5))
    sim.update(0, plats)
    sim.spawn(200, 852)
    run(sim, 0.5, plats)
    sim.mode, sim.home = "focus", 1300
    sim.refresh()
    run(sim, 30, plats)
    assert abs(sim.x - 1300) < 1 and sim.pose in ("lie", "sit", "doze")


def test_long_random_run_stays_sane():
    rng = random.Random(6)
    sim = CatSim(META, 150, random.Random(7))
    wins = []
    for frame in range(30 * 400):
        if frame % 90 == 0:   # windows come, go and move around
            wins = [(i, (rng.randint(0, 1200), rng.randint(0, 700), 0, 0)) for i in range(rng.randint(0, 4))]
            wins = [(h, (l, t, l + rng.randint(200, 800), t + rng.randint(150, 500))) for h, (l, t, _, _) in wins]
        plats = compute_platforms(wins, AREA, headroom=170)
        if frame == 0:
            sim.update(0, plats)
            sim.spawn(800, 100)
        if frame % 700 == 350:
            sim.chase(rng.choice(plats), rng.uniform(0, 1600), lambda: None)
        sim.update(1 / 30, plats)
        assert -200 <= sim.x <= 1800 and -2000 < sim.y <= 852 + 400, (frame, sim.state, sim.x, sim.y)
        sim.look()
    assert sim.idle_count > 5
