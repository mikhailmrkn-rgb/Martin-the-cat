"""Martin's toy (a ball of yarn) and the game of fetch. Plain Python, no Qt.

The toy lies in a corner of the screen. Pick it up and Martin runs underneath it
and jumps for it. Throw it and it flies, bounces off the screen's edges and the
taskbar and rolls to a stop - Martin chases it, picks it up and carries it back
to the mouse pointer.
"""

import math
import random

from .sim import floor_for, landing_platform

# where Martin's mouth (or paws) is in each pose's picture, in sprite pixels
MOUTH = {"sit": (218, 148), "doze": (218, 150), "lie": (652, 148), "walk": (122, 262), "stand": (70, 130)}


class ToySim:
    GRAVITY = 2400.0
    WALL_BOUNCE = 0.72
    FLOOR_BOUNCE = 0.5
    MAX_SPEED = 3200.0

    def __init__(self, radius=18.0):
        self.r = float(radius)
        self.x = self.y = 0.0
        self.vx = self.vy = 0.0
        self.spin = 0.0              # radians, for drawing the ball rolling
        self.state = "rest"          # rest / held / flying / carried
        self.on_floor = True

    def place(self, x, floor_y):
        self.x, self.y = float(x), float(floor_y) - self.r
        self.vx = self.vy = 0.0
        self.state, self.on_floor = "rest", True

    # ---- the user's hand -------------------------------------------------------------
    def grab(self):
        self.state = "held"
        self.vx = self.vy = 0.0

    def hold_at(self, x, y, dt):
        if dt > 0:
            vx, vy = (x - self.x) / dt, (y - self.y) / dt
            self.vx = self.vx * 0.5 + vx * 0.5      # smoothed hand speed = throw speed
            self.vy = self.vy * 0.5 + vy * 0.5
            self.spin += (x - self.x) / self.r
        self.x, self.y = float(x), float(y)

    def throw(self):
        speed = math.hypot(self.vx, self.vy)
        if speed > self.MAX_SPEED:
            self.vx *= self.MAX_SPEED / speed
            self.vy *= self.MAX_SPEED / speed
        self.state, self.on_floor = "flying", False

    def carry(self, x, y):
        self.state = "carried"
        self.x, self.y = float(x), float(y)
        self.vx = self.vy = 0.0

    def drop(self, vx=0.0, vy=-250.0):
        self.vx, self.vy = vx, vy
        self.state, self.on_floor = "flying", False

    # ---- physics -------------------------------------------------------------------
    @property
    def speed(self):
        return math.hypot(self.vx, self.vy)

    def update(self, dt, area):
        """area: (left, top, right, bottom) of the screen it's on; bottom is the taskbar."""
        if self.state != "flying":
            return
        dt = max(0.0, min(dt, 0.05))
        left, top, right, bottom = area
        if not self.on_floor:
            self.vy += self.GRAVITY * dt
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.spin += self.vx * dt / self.r
        if self.x - self.r < left:
            self.x, self.vx = left + self.r, abs(self.vx) * self.WALL_BOUNCE
        elif self.x + self.r > right:
            self.x, self.vx = right - self.r, -abs(self.vx) * self.WALL_BOUNCE
        if self.y - self.r < top:
            self.y, self.vy = top + self.r, abs(self.vy) * self.WALL_BOUNCE
        if self.y + self.r >= bottom:
            self.y = bottom - self.r
            if self.vy > 140:
                self.vy = -self.vy * self.FLOOR_BOUNCE
                self.vx *= 0.85
                self.on_floor = False
            else:
                self.vy = 0.0
                self.on_floor = True
        if self.on_floor:
            self.vx *= math.exp(-2.2 * dt)          # rolling friction
            if abs(self.vx) < 12:
                self.vx = 0.0
                self.state = "rest"


class Play:
    """What Martin does with the toy."""

    def __init__(self, sim, toy, say=None, rng=None):
        self.sim, self.toy = sim, toy
        self.say = say or (lambda text: None)
        self.rng = rng or random.Random()
        self.state = None            # None / "watch" / "chase" / "fetch"
        self.t = 0.0
        self.retarget = 0.0
        self.next_hop = 0.0
        self.goal = None             # (x, platform) Martin is heading for

    @property
    def active(self):
        return self.state is not None

    def mouth(self):
        """Screen point of Martin's mouth (where the toy is carried)."""
        sim = self.sim
        look = sim.look()
        pose = look["pose"]
        m = sim.meta[pose]
        mx, my = MOUTH.get(pose, (m["w"] / 2, m["h"] * 0.3))
        sign = -1 if look["flip"] else 1
        return (sim.x + sign * (mx - m["ground_x"]) * sim.scale * look["sx"],
                sim.y + (my - m["ground_y"]) * sim.scale * look["sy"] - look["lift"])

    def paw_height(self):
        """How high Martin's front paws reach when he stands up (screen points above the feet)."""
        m = self.sim.meta["stand"]
        return (m["ground_y"] - MOUTH["stand"][1]) * self.sim.scale

    # ---- events from the user ---------------------------------------------------------
    def grabbed(self):
        if self.toy.state == "carried":
            self.sim.run = False
        self._begin("watch")
        if self.sim.state == "sleep":
            self.sim.wake()

    def thrown(self):
        self._begin("chase")

    def _begin(self, state):
        self.state, self.t, self.retarget = state, 0.0, 0.0
        self.goal = None
        self.sim.playing = True

    def stop(self):
        self.state = None
        self.sim.playing = False
        self.sim.run = False
        self.goal = None

    # ---- every frame -------------------------------------------------------------------
    def update(self, dt, platforms, cursor):
        if self.state is None:
            return
        self.t += dt
        self.retarget -= dt
        self.next_hop -= dt
        getattr(self, "_" + self.state)(dt, platforms, cursor)

    def _surface_under(self, platforms, x, y):
        p = landing_platform(platforms, x, y, y + 10000)
        return p or floor_for(platforms, x)

    def _go(self, x, plat, run=True):
        sim = self.sim
        if sim.state not in ("idle", "walk") or sim.platform is None or plat is None:
            return
        x = sim._clamp_on(plat, x)
        if self.goal and abs(self.goal[0] - x) < 0.25 * sim.size and self.goal[1].same(plat) and \
                (sim.state == "walk" or abs(sim.x - x) < 3):
            return
        self.goal = (x, plat)
        sim.run = run
        sim.go_to(x, plat, then=[("pose", "sit", 0.6)])

    def _watch(self, dt, platforms, cursor):
        """You're holding the toy: run underneath it and jump for it."""
        toy, sim = self.toy, self.sim
        if toy.state != "held":
            return
        if self.retarget <= 0:
            self.retarget = 0.25
            plat = self._surface_under(platforms, toy.x, toy.y)
            if plat is not None and (abs(sim.x - toy.x) > 0.45 * sim.size or not
                                     (sim.platform is not None and sim.platform.same(plat))):
                self._go(toy.x, plat)
                return
        above = sim.y - toy.y
        paws = self.paw_height()
        if sim.state == "idle" and sim.platform is not None and abs(sim.x - toy.x) < 0.7 * sim.size \
                and 0.3 * sim.size < above < paws + 2.6 * sim.size and self.next_hop <= 0:
            self.next_hop = self.rng.uniform(0.9, 1.6)
            sim.facing = 1 if toy.x >= sim.x else -1
            if above < paws * 0.95:            # within reach: stand up and bat at it
                sim.do([("swat", None)])
            else:                              # jump so the paws reach the toy
                sim.hop(toy.y + paws * 0.92)
            if self.rng.random() < 0.25:
                self.say(self.rng.choice(["Mrrp!", "Gimme!", "*wiggles*", "Mine!"]))

    def _chase(self, dt, platforms, cursor):
        """The toy is loose: run to it and pick it up (or catch it in the air)."""
        toy, sim = self.toy, self.sim
        if toy.state == "held":
            self._begin("watch")
            return
        mx, my = self.mouth()
        near = math.hypot(toy.x - mx, toy.y - my) < toy.r + 0.25 * sim.size
        resting_close = toy.state == "rest" and abs(toy.x - sim.x) < 0.45 * sim.size + toy.r and \
            sim.platform is not None and abs(toy.y + toy.r - sim.y) < 0.3 * sim.size
        if (near and toy.speed < 1500) or resting_close:
            toy.carry(mx, my)
            self.state, self.t, self.goal = "fetch", 0.0, None
            self.retarget = 0.0
            if self.rng.random() < 0.5:
                self.say(self.rng.choice(["Got it!", "Mrrp! 🧶", "*proud cat noises*"]))
            return
        if self.retarget <= 0:
            self.retarget = 0.2
            plat = self._surface_under(platforms, toy.x, toy.y)
            self._go(toy.x, plat)
        if self.t > 25:
            self.stop()

    def _fetch(self, dt, platforms, cursor):
        """Carry the toy back to the mouse pointer and drop it there."""
        toy, sim = self.toy, self.sim
        if toy.state != "carried":
            self.stop()
            return
        mx, my = self.mouth()
        toy.carry(mx, my + toy.r * 0.4)
        if cursor is None:
            cursor = (sim.x, sim.y)
        plat = self._surface_under(platforms, cursor[0], cursor[1])
        if plat is None:
            return
        target = sim._clamp_on(plat, cursor[0])
        arrived = sim.state == "idle" and sim.platform is not None and sim.platform.same(plat) and \
            abs(sim.x - target) < 0.4 * sim.size
        if arrived or self.t > 30:
            side = 1 if cursor[0] >= sim.x else -1
            sim.facing = side
            toy.drop(vx=side * 90.0, vy=-260.0)
            self.stop()
            sim.do([("pose", "sit", 6.0)])
            self.say(self.rng.choice(["Again! 🐾", "Throw it again?", "Mrrp! Here you go.", "Again?"]))
            return
        if self.retarget <= 0:
            self.retarget = 0.4
            self._go(cursor[0], plat, run=False)
