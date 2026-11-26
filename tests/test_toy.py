import json
import os
import random

from martin.sim import Area, CatSim, compute_platforms
from martin.toy import Play, ToySim

META = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                   "martin", "assets", "cat", "cat.json")))
AREA = (0, 0, 1600, 852)


def test_thrown_toy_bounces_off_the_sides_and_settles():
    toy = ToySim(16)
    toy.place(200, 852)
    toy.grab()
    for i in range(5):                         # a fast flick to the right and up
        toy.hold_at(200 + i * 60, 800 - i * 30, 1 / 60)
    toy.throw()
    assert toy.vx > 1500
    hit_wall = touched_floor = False
    for _ in range(60 * 20):
        toy.update(1 / 60, AREA)
        assert 16 - 1e-6 <= toy.x <= 1600 - 16 + 1e-6 and 16 - 1e-6 <= toy.y <= 852 - 16 + 1e-6
        hit_wall |= toy.vx < 0
        touched_floor |= toy.y >= 852 - 16 - 1e-6
        if toy.state == "rest":
            break
    assert hit_wall and touched_floor and toy.state == "rest" and toy.y == 852 - 16


def test_toy_bounces_off_the_top_too():
    toy = ToySim(16)
    toy.place(800, 852)
    toy.vx, toy.vy = 0.0, -3000.0
    toy.throw()
    for _ in range(60 * 3):
        toy.update(1 / 60, AREA)
        assert toy.y >= 16 - 1e-6


def world():
    plats = compute_platforms([], [Area(*AREA)], headroom=170)
    sim = CatSim(META, 150, random.Random(1))
    sim.update(0, plats)
    sim.spawn(500, 852)
    for _ in range(30):
        sim.update(1 / 30, plats)
    toy = ToySim(16)
    said = []
    play = Play(sim, toy, say=said.append, rng=random.Random(2))
    return plats, sim, toy, play, said


def step(plats, sim, toy, play, cursor, seconds, fps=60):
    for _ in range(int(seconds * fps)):
        play.update(1 / fps, plats, cursor)
        if toy.state == "flying":
            toy.update(1 / fps, AREA)
        sim.update(1 / fps, plats)


def test_martin_jumps_for_the_toy_you_hold():
    plats, sim, toy, play, _ = world()
    toy.place(900, 852)
    toy.grab()
    toy.hold_at(900, 852 - 1.6 * 150, 0.1)
    play.grabbed()
    jumped = False
    for _ in range(60 * 6):
        step(plats, sim, toy, play, None, 1 / 60)
        if sim.state == "jump" and abs(sim.x - 900) < 0.8 * 150:
            jumped = True
            break
    assert jumped and sim.jump["x0"] == sim.jump["x1"]          # straight up, towards the toy


def test_fetch_brings_the_toy_to_the_pointer():
    plats, sim, toy, play, said = world()
    toy.place(300, 852)
    toy.grab()
    for i in range(5):
        toy.hold_at(300 + i * 40, 700, 1 / 60)
    toy.throw()
    play.thrown()
    cursor = (1350, 500)
    picked = False
    for _ in range(60 * 45):
        step(plats, sim, toy, play, cursor, 1 / 60)
        picked |= toy.state == "carried"
        if picked and not play.active:
            break
    assert picked, (toy.state, sim.state, play.state)
    assert not play.active and abs(sim.x - 1350) < 0.6 * 150
    assert said
    step(plats, sim, toy, play, cursor, 2.0)                    # the dropped toy lands next to Martin
    assert toy.state == "rest" and abs(toy.x - sim.x) < 150
