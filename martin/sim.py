"""How the cat moves and what it decides to do. Pure Python (no Qt, no Windows),
so all of it can be tested headless.

Coordinates are logical screen points, y pointing down. The cat's position
(x, y) is the spot between its paws on whatever it stands on.

Things to stand on ("platforms") are the top of each screen's taskbar, the
visible part of each window's top edge, and the chat box while it's open.
"""

import math
import random
from dataclasses import dataclass


@dataclass
class Platform:
    x1: float
    x2: float
    y: float
    hwnd: int = 0          # the window it belongs to; 0 for a screen's floor
    kind: str = "floor"    # "floor", "window" or "chat"
    left: float = 0.0      # left edge of its window, to follow the window when it moves

    def holds(self, x, slack=0.0):
        return self.x1 - slack <= x <= self.x2 + slack

    def same(self, other):
        return other is not None and self.kind == other.kind and self.hwnd == other.hwnd


@dataclass
class Area:
    """A screen's work area (the screen minus the taskbar)."""
    left: float
    top: float
    right: float
    bottom: float

    def contains_x(self, x):
        return self.left <= x < self.right


def _subtract(segments, a, b):
    out = []
    for s, e in segments:
        if b <= s or a >= e:
            out.append((s, e))
            continue
        if a > s:
            out.append((s, a))
        if b < e:
            out.append((b, e))
    return out


def compute_platforms(windows, areas, headroom, min_width=70.0):
    """windows: [(hwnd, (left, top, right, bottom)), …] front-most first, in logical points.

    A window's top edge is a platform where no window in front of it covers
    it, where the cat fits above it, and where it is inside a screen.
    """
    plats = [Platform(a.left, a.right, a.bottom, 0, "floor", a.left) for a in areas]
    for i, (hwnd, (l, t, r, b)) in enumerate(windows):
        area = next((a for a in areas if a.contains_x((l + r) / 2) and a.top <= t < a.bottom), None)
        if area is None or t < area.top + headroom or t > area.bottom - 40:
            continue
        segs = [(max(l, area.left), min(r, area.right))]
        for _, (l2, t2, r2, b2) in windows[:i]:
            if t2 <= t + 1 and b2 > t - 1:
                segs = _subtract(segs, l2, r2)
            if not segs:
                break
        for s, e in segs:
            if e - s >= min_width:
                plats.append(Platform(s, e, t, hwnd, "window", l))
    return plats


def floor_for(platforms, x):
    floors = [p for p in platforms if p.kind == "floor"]
    if not floors:
        return None
    inside = [p for p in floors if p.holds(x)]
    if inside:
        return inside[0]
    return min(floors, key=lambda p: min(abs(p.x1 - x), abs(p.x2 - x)))


def landing_platform(platforms, x, y_from, y_to):
    """First platform the paws cross while moving from y_from down to y_to."""
    best = None
    for p in platforms:
        if p.holds(x) and y_from - 0.5 <= p.y <= y_to + 0.5:
            if best is None or p.y < best.y:
                best = p
    return best


def _ease_out(u):
    return 1 - (1 - u) ** 3


def _arc_height(y0, y1, apex):
    """H for y(t) = y0 + (y1-y0)t - 4H t(1-t) so that the highest point is `apex`."""
    lo, hi = 0.0, 20000.0
    for _ in range(40):
        h = (lo + hi) / 2
        t = min(1.0, max(0.0, (4 * h - (y1 - y0)) / (8 * h))) if h > 0 else 0.0
        top = y0 + (y1 - y0) * t - 4 * h * t * (1 - t)
        if top > apex:
            lo = h
        else:
            hi = h
    return (lo + hi) / 2


IDLE_POSES = ("sit", "lie", "doze")


class CatSim:
    GRAVITY = 2600.0

    def __init__(self, meta, size=150, rng=None):
        self.meta = meta                 # pose -> {"w", "h", "ground_x", "ground_y", "faces"}
        self.rng = rng or random.Random()
        self.set_size(size)
        self.x, self.y = 0.0, 0.0
        self.vx, self.vy = 0.0, 0.0
        self.platform = None
        self.platforms = []
        self.facing = -1                 # -1 looks/walks left, 1 right
        self.pose = "sit"
        self.state = "fall"
        self.t = 0.0                     # seconds in the current state
        self.clock = 0.0
        self.mode = "free"               # "free", "focus", "chat", "sleep"
        self.home = None                 # x on the floor where the cat rests in focus mode
        self.plan = []
        self.wait = 2.0
        self.land_t = 9.0                # time since the last landing (for the squash)
        self.walk_phase = 0.0
        self.target_x = None
        self.jump = None
        self.swat_fn = None
        self.swat_fired = False
        self.swing = 0.0
        self.peek = None
        self.effects = []                # [(kind, start_clock)]
        self.idle_count = 0
        self.happy_until = 0.0
        self.run = False                 # running (chasing the toy): faster than walking
        self.playing = False             # a game of fetch is on: don't wander off or go home
        self.gaze = None                 # screen point Martin looks at (the mouse pointer), or None
        self.head = [0.0, 0.0]           # current head turn: yaw (-1 left … 1 right), pitch (-1 up … 1 down)
        self.eyes = [0.0, 0.0]           # where the pupils point (-1 … 1 each way); they move faster

    # ---- sizes ---------------------------------------------------------------
    def set_size(self, size):
        self.size = float(size)
        self.scale = self.size / float(self.meta["sit"]["h"])
        self.speed = 1.0 * self.size          # walking: a body length a second

    def dims(self, pose=None):
        m = self.meta[pose or self.pose]
        return m["w"] * self.scale, m["h"] * self.scale

    def margin(self):
        return 0.32 * self.size

    # ---- placing ---------------------------------------------------------------
    def spawn(self, x, y):
        self.x, self.y = float(x), float(y)
        self.vx = self.vy = 0.0
        self.platform = None
        self._enter("fall")

    def _enter(self, state, pose=None):
        self.state = state
        self.t = 0.0
        if pose:
            self.pose = pose

    def _land(self, p):
        self.platform = p
        self.y = p.y
        self.x = min(max(self.x, p.x1 + 1), p.x2 - 1)
        self.vx = self.vy = 0.0
        self.land_t = 0.0
        self._arrive()

    def _fall(self):
        self.platform = None
        self.vy = 0.0
        self.jump = None
        self._enter("fall", "stand")

    # ---- plans -------------------------------------------------------------------
    def go_to(self, x, platform=None, then=None):
        """Walks (same platform) or jumps (another one) to x, then runs `then` steps."""
        platform = platform or self.platform or floor_for(self.platforms, x)
        steps = []
        if platform is not None:
            x = self._clamp_on(platform, x)
            if self.platform is not None and platform.same(self.platform) and abs(platform.y - self.y) < 2:
                steps.append(("walk", x))
            else:
                reach = 5.0 * self.size
                if self.platform is not None and abs(x - self.x) > reach:
                    near = x - math.copysign(reach * 0.8, x - self.x)
                    steps.append(("walk", self._clamp_on(self.platform, near)))
                steps.append(("jump", x, platform))
        self.plan = steps + list(then or [])
        if self.state in ("idle", "walk", "swat", "sleep"):
            self._arrive()

    def do(self, steps):
        """Replaces the plan with `steps` and starts it (unless the cat is in the air)."""
        self.plan = list(steps)
        if self.state in ("idle", "walk", "sleep"):
            self._arrive()

    def _clamp_on(self, p, x):
        m = min(self.margin(), (p.x2 - p.x1) / 2 - 1)
        return min(max(x, p.x1 + m), p.x2 - m)

    def _arrive(self):
        while self.plan:
            step = self.plan.pop(0)
            kind = step[0]
            if kind == "walk":
                if self.platform is None:
                    continue
                self.target_x = self._clamp_on(self.platform, step[1])
                if abs(self.target_x - self.x) < 3:
                    continue
                self.facing = 1 if self.target_x > self.x else -1
                self._enter("walk", "walk")
                return
            if kind == "jump":
                if self.platform is not None and step[2].same(self.platform) and abs(step[2].y - self.y) < 2:
                    self.plan.insert(0, ("walk", step[1]))   # already up there: just walk
                    continue
                self._start_jump(step[1], step[2])
                return
            if kind == "swat":
                self.swat_fn = step[1]
                self.swat_fired = False
                self._enter("swat", "stand")
                return
            if kind == "pose":
                self.wait = step[2]
                self._enter("idle", step[1])
                return
            if kind == "face":
                self.facing = step[1]
                continue
            if kind == "call":
                step[1]()
                continue
            if kind == "sleep":
                self._enter("sleep", "doze")
                return
            if kind == "peek":
                self._start_peek()
                return
        self._enter("idle", self.pose if self.pose in IDLE_POSES else "sit")
        self.wait = self.rng.uniform(1.5, 4.0)

    # ---- user actions -------------------------------------------------------------
    def grab(self, x, y):
        self.plan = []
        self.platform = None
        self.jump = None
        self.peek = None
        self.x, self.y = x, y
        self.vx = self.vy = 0.0
        self._enter("drag", "stand")

    def drag_to(self, x, y, dt):
        if self.state != "drag":
            return
        if dt > 0:
            vx = (x - self.x) / dt
            self.vx = self.vx * 0.6 + vx * 0.4
            self.vy = self.vy * 0.6 + (y - self.y) / dt * 0.4
        self.x, self.y = x, y

    def drop(self):
        if self.state != "drag":
            return
        self.vx = max(-1400.0, min(1400.0, self.vx * 0.6))
        self.vy = max(-900.0, min(600.0, self.vy * 0.4))
        self._enter("fall", "stand")

    def sleep(self):
        self.plan = []
        if self.state in ("idle", "walk", "swat", "peek"):
            self.peek = None
            self._enter("sleep", "doze")
        else:
            self.plan = [("sleep",)]

    def wake(self):
        if self.state == "sleep":
            self.land_t = 0.0
            self._enter("idle", "sit")
            self.wait = self.rng.uniform(2.0, 4.0)
        if self.state == "peek" and self.peek:
            self.peek["phase"] = "wake"
            self.peek["t"] = 0.0

    def refresh(self):
        """Re-decide now (after the mode or home spot changed)."""
        if self.state in ("idle", "sleep"):
            self._decide()
        elif self.state == "peek" and self.peek and self.peek["phase"] in ("look", "doze"):
            self.peek.update(phase="wake", t=0.0)

    def pet(self):
        self.effects.append(("hearts", self.clock))
        if self.state in ("idle", "sleep"):
            self._enter("idle", "sit")
            self.wait = 3.0
        self.happy_until = self.clock + 1.6    # eyes closed with pleasure

    def chase(self, platform, x, on_swat):
        """Goes to `x` on `platform` (a distracting window's title bar, or the floor
        under it) and swats; `on_swat` runs at the moment of the swat."""
        self.peek = None
        if self.state in ("sleep", "peek"):
            self._enter("idle", "sit")
        target = self._clamp_on(platform, x)
        face = 1 if x >= target else -1
        self.go_to(target, platform, then=[("face", face), ("swat", on_swat)])

    # ---- the frame loop ---------------------------------------------------------------
    def look_at(self, point):
        self.gaze = point

    def head_pivot(self, look=None):
        """Screen position of the neck joint of the current pose (None if the head can't turn)."""
        look = look or self.look()
        head = self.meta[look["pose"]].get("turn")
        if head is None:
            return None
        m = self.meta[look["pose"]]
        px, py = head["pivot"]
        sign = -1 if look["flip"] else 1
        x = self.x + sign * (px - m["ground_x"]) * self.scale
        y = self.y + (py - m["ground_y"] + look["hidden"] * m["h"]) * self.scale
        return x, y

    def _update_head(self, dt):
        target, eyes = (0.0, 0.0), (0.0, 0.0)
        look = self.look()
        can_look = self.state in ("idle", "peek") and look["pose"] in ("sit", "lie") and \
            self.meta[look["pose"]].get("turn") is not None
        if can_look and self.gaze is not None:
            px, py = self.head_pivot(look)
            face_y = py - 0.25 * self.size        # look from the eyes, not the neck
            dx, dy = self.gaze[0] - px, self.gaze[1] - face_y
            if math.hypot(dx, dy) < 9 * self.size:
                clamp = lambda v: max(-1.0, min(1.0, v))
                target = (clamp(dx / (2.2 * self.size)), clamp(dy / (2.2 * self.size)))
                eyes = (clamp(dx / (0.9 * self.size)), clamp(dy / (0.9 * self.size)))
        k = min(1.0, dt * 6.0)
        self.head[0] += (target[0] - self.head[0]) * k
        self.head[1] += (target[1] - self.head[1]) * k
        k = min(1.0, dt * 14.0)                   # eyes are quicker than the head
        self.eyes[0] += (eyes[0] - self.eyes[0]) * k
        self.eyes[1] += (eyes[1] - self.eyes[1]) * k

    def update(self, dt, platforms):
        dt = max(0.0, min(dt, 0.1))
        self.platforms = platforms
        self.clock += dt
        self.t += dt
        self.land_t += dt
        self.effects = [(k, s) for k, s in self.effects if self.clock - s < 2.2]
        if self.state in ("idle", "walk", "swat", "sleep"):
            if not self._follow_platform():
                self._fall()
        getattr(self, "_u_" + self.state)(dt)
        self._update_head(dt)

    def _follow_platform(self):
        """Keeps the cat on its platform when the window moves. False if it's gone."""
        old = self.platform
        if old is None:
            return False
        if old.kind == "floor":
            p = floor_for(self.platforms, self.x)
            if p is None:
                return False
            self.platform, self.y = p, p.y
            return True
        best = None
        for p in self.platforms:
            if p.same(old):
                nx = self.x + (p.left - old.left)
                if p.holds(nx, slack=4) and (best is None or abs(p.y - old.y) < abs(best[0].y - old.y)):
                    best = (p, nx)
        if best is None:
            return False
        p, nx = best
        if self.target_x is not None and self.state == "walk":
            self.target_x += p.left - old.left
        self.platform, self.x, self.y = p, nx, p.y
        return True

    def _u_idle(self, dt):
        if self.t >= self.wait:
            self._decide()

    def _u_walk(self, dt):
        if self.platform is None or self.target_x is None:
            self._arrive()
            return
        step = self.speed * (2.1 if self.run else 1.0) * dt
        d = self.target_x - self.x
        if abs(d) <= step:
            self.x = self.target_x
            self.target_x = None
            self._arrive()
            return
        self.facing = 1 if d > 0 else -1
        self.x += math.copysign(step, d)
        self.walk_phase += step / (0.42 * self.size)

    def hop(self, apex_y):
        """Jumps straight up (towards apex_y, at most ~3 cat heights) and lands where it started."""
        if self.platform is None or self.state not in ("idle", "walk"):
            return False
        self.plan = []
        apex = max(apex_y, self.y - 3.2 * self.size)
        self._start_jump(self.x, self.platform, apex=min(apex, self.y - 0.3 * self.size))
        self.effects.append(("swipe", self.clock + self.jump["crouch"] + self.jump["T"] * 0.35))
        return True

    def _start_jump(self, x, platform, apex=None):
        if self.platform is None:
            self._fall()
            return
        dx, dy = x - self.x, platform.y - self.y
        if apex is None:
            apex = min(self.y, platform.y) - (0.25 * self.size + 0.12 * abs(dx))
        duration = 0.38 + abs(dx) / 2400.0 + abs(dy) / 3000.0 + max(0.0, min(self.y, platform.y) - apex) / 2600.0
        self.facing = 1 if dx > 0 else (-1 if dx < 0 else self.facing)
        self.jump = {"x0": self.x, "y0": self.y, "x1": x, "y1": platform.y, "T": duration,
                     "H": _arc_height(self.y, platform.y, apex), "p": platform, "crouch": 0.12}
        self.platform = None
        self._enter("jump", "stand")

    def _u_jump(self, dt):
        j = self.jump
        if j is None:
            self._fall()
            return
        if self.t < j["crouch"]:
            return
        u = min(1.0, (self.t - j["crouch"]) / j["T"])
        self.x = j["x0"] + (j["x1"] - j["x0"]) * u
        self.y = j["y0"] + (j["y1"] - j["y0"]) * u - 4 * j["H"] * u * (1 - u)
        if u >= 1.0:
            target = None
            for p in self.platforms:   # is the platform still there (windows move)?
                if p.same(j["p"]) and p.holds(self.x, slack=6) and abs(p.y - j["y1"]) < 30:
                    target = p
                    break
            self.jump = None
            if target is None:
                self._fall()
            else:
                self._land(target)

    def _u_fall(self, dt):
        y0 = self.y
        self.vy += self.GRAVITY * dt
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.vx *= 0.995
        floors = [p for p in self.platforms if p.kind == "floor"]
        if floors:   # stay on the screens
            lo, hi = min(p.x1 for p in floors), max(p.x2 for p in floors)
            m = self.margin() * 0.6
            if self.x < lo + m or self.x > hi - m:
                self.x = min(max(self.x, lo + m), hi - m)
                self.vx = -self.vx * 0.4
        if self.vy > 0:
            p = landing_platform(self.platforms, self.x, y0, self.y)
            if p is not None:
                self._land(p)
                return
            lowest = max((p.y for p in floors), default=None)
            if lowest is not None and self.y > lowest + 400:   # fell past everything: back on the floor
                p = floor_for(self.platforms, self.x)
                self.x = min(max(self.x, p.x1), p.x2)
                self._land(p)

    def _u_drag(self, dt):
        target = max(-28.0, min(28.0, -self.vx / 45.0))
        self.swing += (target - self.swing) * min(1.0, dt * 8)
        self.vx *= 0.85
        self.vy *= 0.85

    def _u_swat(self, dt):
        if not self.swat_fired and self.t >= 0.45:
            self.swat_fired = True
            self.effects.append(("swipe", self.clock))
            if self.swat_fn:
                fn, self.swat_fn = self.swat_fn, None
                fn()
        if self.t >= 0.95:
            self._enter("idle", "sit")
            self.wait = 1.2

    def _u_sleep(self, dt):
        pass

    # ---- peeking over the taskbar edge ------------------------------------------------
    def _start_peek(self):
        floor = floor_for(self.platforms, self.x)
        if floor is None:
            self._arrive()
            return
        self.platform = floor
        self.y = floor.y
        self.peek = {"phase": "rise", "t": 0.0, "stay": self.rng.uniform(6, 12),
                     "doze": self.rng.uniform(12, 30), "side": 0}
        self._enter("peek", "sit")

    def _u_peek(self, dt):
        pk = self.peek
        if pk is None:
            self._enter("idle", "sit")
            return
        pk["t"] += dt
        ph = pk["phase"]
        if ph == "rise" and pk["t"] > 0.8:
            pk.update(phase="look", t=0.0)
        elif ph == "look" and pk["t"] > pk["stay"]:
            pk.update(phase="doze", t=0.0)
        elif ph == "doze" and pk["t"] > pk["doze"]:
            pk.update(phase="wake", t=0.0)
        elif ph == "wake" and pk["t"] > 0.7:
            pk.update(phase="sink", t=0.0)
        elif ph == "sink" and pk["t"] > 0.6:
            self.peek = None
            self.x = self._clamp_on(self.platform, self.x)
            self.land_t = 0.0
            self._enter("idle", "sit")
            self.wait = self.rng.uniform(2, 5)

    def peek_offset(self):
        """(how far below the taskbar edge the sprite is pushed, 0..1 of its height; dozing 0/1)."""
        pk = self.peek
        if pk is None:
            return 0.0, 0.0
        ph, t = pk["phase"], pk["t"]
        hidden = 0.45          # only head and shoulders show over the edge
        if ph == "rise":
            hidden = 0.45 + 0.55 * (1 - _ease_out(min(1.0, t / 0.8)))
        elif ph == "sink":
            hidden = 0.45 + 0.55 * min(1.0, t / 0.6) ** 2
        return hidden, 1.0 if ph == "doze" else 0.0

    # ---- choosing what to do next -------------------------------------------------------
    def _decide(self):
        self.idle_count += 1
        r = self.rng
        if self.playing:                 # the game decides where Martin goes
            self._enter("idle", "sit")
            self.wait = 0.5
            return
        if self.mode == "sleep":
            self._enter("sleep", "doze")
            return
        if self.mode == "chat":
            self._enter("idle", "sit")
            self.wait = r.uniform(3, 6)
            return
        if self.mode == "focus" and self.home is not None:
            floor = floor_for(self.platforms, self.home)
            if floor is not None and (self.platform is None or not self.platform.same(floor)
                                      or abs(self.x - self.home) > 6):
                self.go_to(self.home, floor, then=[("face", 1), ("pose", "lie", r.uniform(25, 45))])
                return
            self.facing = 1
            pose = r.choices(["lie", "doze", "sit"], [6, 2, 1])[0]
            self._enter("idle", pose)
            self.wait = r.uniform(25, 50) if pose != "sit" else r.uniform(6, 14)
            return
        # free time: wander about
        choice = r.choices(["sit", "doze", "walk", "lie", "explore", "peek"],
                           [3.0, 0.8, 3.0, 1.6, 1.4, 0.6 if self.idle_count > 3 else 0.0])[0]
        if choice in IDLE_POSES:
            self._enter("idle", choice)
            self.wait = r.uniform(5, 12) if choice == "sit" else r.uniform(15, 35)
            if choice == "sit" and r.random() < 0.5:
                self.facing = -self.facing
            return
        if choice == "walk" and self.platform is not None:
            p = self.platform
            span = p.x2 - p.x1
            x = self.x + r.uniform(-0.45, 0.45) * min(span, 9 * self.size)
            self.go_to(x, p, then=[("pose", "sit", r.uniform(3, 8))])
            return
        if choice == "explore":
            spots = [p for p in self.platforms if p.kind == "window" and p.x2 - p.x1 > 2 * self.margin()
                     and not p.same(self.platform)]
            if self.platform is not None and self.platform.kind == "window":
                spots.append(floor_for(self.platforms, self.x))
            spots = [p for p in spots if p is not None]
            if spots:
                p = r.choice(spots)
                self.go_to(r.uniform(p.x1, p.x2), p, then=[("pose", r.choice(["sit", "lie"]), r.uniform(5, 12))])
                return
        if choice == "peek" and self.platform is not None and self.platform.kind == "floor":
            self.do([("peek",)])     # peekaboo from behind the taskbar
            return
        self._enter("idle", "sit")
        self.wait = r.uniform(4, 9)

    # ---- what to draw ------------------------------------------------------------------
    def look(self):
        """Pose, mirroring and squash/stretch for the renderer."""
        pose = self.pose
        hidden = 0.0
        if self.state == "peek" and self.peek:
            hidden, dozing = self.peek_offset()
            pose = "doze" if dozing else "sit"
        elif pose == "sit" and self.clock < self.happy_until:
            pose = "doze"
        faces = self.meta[pose]["faces"]
        flip = (faces == "left" and self.facing > 0) or (faces == "right" and self.facing < 0) or \
            (faces == "front" and self.facing > 0)
        sx = sy = 1.0
        rot = 0.0
        lift = 0.0          # move up, in points
        c = self.clock
        if self.state in ("idle", "sleep") or (self.state == "peek"):
            period, depth = (4.6, 0.02) if pose in ("lie", "doze") else (3.3, 0.012)
            b = math.sin(2 * math.pi * c / period)
            sy, sx = 1 + depth * b, 1 - depth * 0.4 * b
        elif self.state == "walk":
            ph = self.walk_phase
            lift = abs(math.sin(ph * math.pi)) * 0.035 * self.size
            rot = self.facing * 5 + math.sin(ph * 2 * math.pi) * 2.0
            sy = 1 + 0.015 * math.sin(ph * 2 * math.pi)
        elif self.state == "jump" and self.jump:
            if self.t < self.jump["crouch"]:
                k = self.t / self.jump["crouch"]
                sy, sx = 1 - 0.12 * k, 1 + 0.07 * k
            else:
                u = min(1.0, (self.t - self.jump["crouch"]) / self.jump["T"])
                sy, sx = 1.06 - 0.06 * u, 0.96 + 0.04 * u
                rot = self.facing * (-10 + 20 * u)
        elif self.state == "fall":
            sy, sx = 1.05, 0.97
            rot = max(-15.0, min(15.0, self.vx / 60.0))
        elif self.state == "drag":
            rot = self.swing
            sy = 1.04
        elif self.state == "swat":
            u = self.t / 0.95
            rot = self.facing * 14 * math.sin(math.pi * min(1.0, u * 1.6))
            sx = 1 + 0.05 * math.sin(math.pi * min(1.0, u * 1.6))
        if self.land_t < 0.2 and self.state in ("idle", "walk", "sleep", "swat"):
            k = 1 - self.land_t / 0.2
            sy *= 1 - 0.13 * k
            sx *= 1 + 0.09 * k
        turns = self.meta[pose].get("turn") is not None
        return {"pose": pose, "flip": flip, "sx": sx, "sy": sy, "rot": rot, "lift": lift, "hidden": hidden,
                "head": tuple(self.head) if turns else None, "eyes": tuple(self.eyes) if turns else None}
