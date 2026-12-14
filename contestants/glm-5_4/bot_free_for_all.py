from __future__ import annotations

"""Free-For-All (大乱斗) strategy for contestant 'glm-5_4'.

Design overview
---------------
* Every physical query goes through ``arena_physics``, the engine's own kernel
  (1:1 with the match simulation): line of sight, bullet and laser paths, the
  muzzle trace and the tank kinematics.  ``shared.Maze`` only provides the cell
  grid for navigation (Dijkstra, cell look-ups) and poly-line geometry.
* Every in-flight bullet is tracked as a deterministic poly-line, so the exact
  position of each bullet at any future frame is known (until the engine
  destroys it: bounce limit or lifetime).
* Movement uses a receding-horizon rollout: when a real bullet would reach us,
  a handful of manoeuvres are simulated with the engine kinematics and scored
  against those bullet futures, the poison flood and the navigation target; the
  safest manoeuvre wins.  Without bullets in flight the nominal plan is followed.
  An enemy laser (charging, or merely held) is modelled the same way, as a fast
  projectile along the enemy's visible barrel line.
* In a duel the gun is held on the lead point of the nearest enemy while the
  tank backs away along the gun line and jinks its speed (back / stop / short
  advance).  A bullet aimed at our lead point passes ahead of a tank that stops,
  one aimed at our current position passes behind a tank that keeps backing
  away; the rollouts pick the jink that defeats the bullets actually in flight.
  An enemy charging in a straight line is therefore shot first.
* Shots are only taken when the bullet path intersects the target's predicted
  position and the bullet cannot come back onto our own predicted trajectory
  (1 HP, self damage enabled).
* The laser stands still for a whole charge, during which the target may brake,
  turn or back away: it is fired only along a beam that covers every position the
  target can reach by the time it fires, and only where nothing in flight would
  pass the spot we have to stand on.
* Navigation keeps a stand-off distance: kite away when an enemy is close
  without a firing line, hunt to ~340 px otherwise, grab power-ups while the
  nearest enemy is at least ~300 px away, and leave the poison zone early.
  While kiting from an enemy closer than ~300 px the hull already points at it
  (backing off at a steady speed), so the gun is ready the moment the firing
  line opens.
"""

import math
import os

from arena_physics import (
    CircleTarget,
    segment_hits_any_wall,
    step_bullet_ccd,
    step_tank_kinematics_inertial,
    trace_laser_beam,
    trace_muzzle_spawn,
)
from game_params import DEFAULT_PARAMS, GameParams
from shared import Maze, wrap_angle
from tank_arena_sdk import Action, BaseBot, Observation

DT = 1.0 / 60.0
_EMPTY: frozenset = frozenset()
TRACE_PATH = os.environ.get("GLM54_TRACE")
HORIZON = 32


def _jinks(H: int):
    """Move schedules [(frames, move), ...] that jink the speed along the gun line.

    A bullet aimed at our lead point passes ahead of a tank that stops (or
    advances); one aimed at our current position passes behind a tank that keeps
    backing away.  The rollouts pick whichever defeats the bullets in flight.
    """
    return (((H, 0),), ((6, 0), (H - 6, -1)), ((8, -1), (6, 0), (H - 14, -1)),
            ((10, -1), (6, 1), (H - 16, -1)), ((4, 1), (H - 4, -1)), ((14, -1), (4, 1), (H - 18, -1)))


def _cycle_segs(k: int, f: int, r: int, H: int):
    """Move schedule [(frames, move), ...] of the gear cycle (``f`` frames forward, ``r``
    frames reverse) over the next ``H`` frames, starting at cycle frame ``k``."""
    segs = []
    left = H
    while left > 0:
        n = min(left, (f if k < f else f + r) - k)
        segs.append((n, 1 if k < f else -1))
        k = (k + n) % (f + r)
        left -= n
    return segs


_REACH = ((1, 0), (-1, 0), (0, 0), (1, 1), (1, -1), (-1, 1), (-1, -1))


def _beam_dist(pts, px: float, py: float) -> float:
    """Distance from a point to a poly-line traced by the kernel."""
    best = 1e18
    x1, y1 = pts[0]
    for i in range(1, len(pts)):
        x2, y2 = pts[i]
        dx = x2 - x1
        dy = y2 - y1
        t = ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)
        if t < 0.0:
            t = 0.0
        elif t > 1.0:
            t = 1.0
        d = math.hypot(px - x1 - dx * t, py - y1 - dy * t)
        if d < best:
            best = d
        x1, y1 = x2, y2
    return best


def _item_id(obj) -> str:
    if obj is None:
        return ""
    if isinstance(obj, str):
        return obj
    for attr in ("item_type", "weapon_id", "id", "type", "name"):
        v = getattr(obj, attr, None)
        if v:
            return str(v)
    return str(obj)


def _lengths(pts):
    """Cumulative length at every vertex of a poly-line traced by the kernel."""
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
    return cum


class _Bullet:
    __slots__ = ("x", "y", "vx", "vy", "speed", "pts", "cum", "s", "owner", "age", "mzv", "bl")

    def __init__(self, x, y, vx, vy, speed, pts, cum, owner, age, mzv, bl):
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.speed = speed
        self.pts = pts
        self.cum = cum
        self.s = 0.0
        self.owner = owner
        self.age = age
        self.mzv = mzv
        self.bl = bl


class _Enemy:
    __slots__ = ("id", "x", "y", "angle", "speed", "omega", "vx", "vy", "seen", "held", "weapon", "charge", "shield")

    def __init__(self, tid):
        self.id = tid
        self.x = 0.0
        self.y = 0.0
        self.angle = 0.0
        self.speed = 0.0
        self.omega = 0.0
        self.vx = 0.0
        self.vy = 0.0
        self.seen = 0
        self.held = None
        self.weapon = None
        self.charge = 0.0
        self.shield = False


class Glm54FreeForAllBot(BaseBot):
    """Free-For-All (大乱斗) bot for contestant 'glm-5_4'."""

    name = "glm-5_4"
    AIM_W = 6.0  # cost per radian of mean hull deviation from the gun line in a duel
    DUEL_D = 0.0  # distance held to the enemy under fire (close in from afar); 0 = back off
    KITE_D = 420.0  # an enemy this close without a firing line is kited away from
    SHIELD_D = 260.0  # shields are stripped (one round each) only inside this distance
    SHIELD_HIT = 150.0  # shield used when the cost of the bullets about to hit exceeds this
    PRE_D = 300.0  # no firing line, enemy closer than this: hull held on it while backing off
    TURN_W = 0.5  # weight of the extra lead error allowed for a target that is turning
    LZ_RISK = 50.0  # the laser's charge-long stand-still is not paid where bullets in flight would pass
    LZ_NEAR = 150.0  # ... nor in front of an enemy with a firing line this close
    LZ_TURN = 30  # frames of turning accepted to bring the hull onto a laser solution (duel: 10)
    LZ_SURE = 12.0  # the beam stays this close to every position the target can reach by the fire frame
    LZ_EXPIRE = 1.5  # held item about to lapse (s): a long shot beats losing it
    LZ_GAMBLE = 16.0
    ITEM_D = 300.0  # items are fetched only while the nearest enemy is at least this far
    OSC_F = 12  # duel gear cycle: frames of forward gear, then OSC_R frames of reverse
    OSC_R = 16

    def __init__(self) -> None:
        self.params: GameParams = DEFAULT_PARAMS
        self.maze = Maze()
        self._reset()
        self._trace = None

    # ------------------------------------------------------------------ setup
    def _reset(self) -> None:
        self.mzv = 0
        self.walls = ()  # obs.walls of the current frame (the kernel's compiled cache)
        self.bullets: dict = {}
        self.enemies: dict = {}
        self.tick = 0
        self.hazard = _EMPTY
        self.warning = _EMPTY
        self.wave_sig = None
        self.warn_tick = -10 ** 9
        self.path = None
        self.path_tick = -10 ** 9
        self.target_cell = None
        self.item_pos = None
        self.mode = "roam"
        self.osc_k = 0  # frame of the duel gear cycle
        self.dist_c = None
        self.dist_c_sig = None
        self.step = 3.4 * DT
        self.lz_frames = 13
        self.last_shot_tick = -10 ** 9
        self._errors = 0
        self._dbg = None

    def on_round_start(self, map_info: dict, config: dict) -> None:
        self.params = GameParams.from_round_config(config)
        cols = int(map_info.get("cols", self.params.cols))
        rows = int(map_info.get("rows", self.params.rows))
        self.maze = Maze(cols, rows, float(map_info.get("cell_size", self.params.cell_size)))
        self._reset()
        self.step = self.params.turn_speed * DT
        # frames the tank stands still when it triggers a laser (ceil of the charge time)
        self.lz_frames = int(math.ceil(self.params.laser_charge_duration / DT - 1e-6))
        # Full collections scan the whole (engine) heap and can exceed the step budget;
        # the bot creates no reference cycles, so collect far less often.
        try:
            import gc
            gc.set_threshold(20000, 50, 50)
            gc.freeze()
        except Exception:
            pass
        if TRACE_PATH:
            try:
                import uuid
                # the loading directory tells apart bots that share this code (sparring copies)
                who = os.path.basename(os.path.dirname(os.path.abspath(__file__)))
                self._trace = open(f"{TRACE_PATH}_{who}_{os.getpid()}_{uuid.uuid4().hex[:8]}.jsonl", "w")
            except Exception:
                self._trace = None

    # ---------------------------------------------------------------- tracking
    def _update(self, obs: Observation, me) -> None:
        mz = self.maze
        if mz.update(obs.walls):
            self.mzv += 1
        self.tick += 1
        haz = obs.hazard_cells
        warn = obs.warning_cells
        sig = (len(haz), len(warn))
        if sig != self.wave_sig:
            self.wave_sig = sig
            self.hazard = frozenset((int(c), int(r)) for c, r in haz) if haz else _EMPTY
            self.warning = frozenset((int(c), int(r)) for c, r in warn) if warn else _EMPTY
            if warn:
                self.warn_tick = self.tick
            self.path = None
        life = self.params.bullet_lifetime
        self.walls = obs.walls
        keep = {}
        mzv = self.mzv
        for b in obs.bullets:
            rec = self.bullets.get(b.id)
            speed = math.hypot(b.vx, b.vy)
            if rec is None or rec.mzv != mzv or abs(rec.speed - speed) > 1e-6:
                pts, cum = self._bullet_path(b.x, b.y, b.vx, b.vy, b.bounces_left, life - b.age)
                rec = _Bullet(b.x, b.y, b.vx, b.vy, speed, pts, cum, b.owner_id, b.age, mzv, b.bounces_left)
            elif rec.bl != b.bounces_left:
                rec.pts, rec.cum = self._bullet_path(b.x, b.y, b.vx, b.vy, b.bounces_left, life - b.age, True)
                rec.s = 0.0
                rec.bl = b.bounces_left
            else:
                rec.s += speed * DT
                px, py = mz.point_at(rec.pts, rec.cum, rec.s)
                if (px - b.x) ** 2 + (py - b.y) ** 2 > 4.0:
                    rec.pts, rec.cum = self._bullet_path(b.x, b.y, b.vx, b.vy, b.bounces_left, life - b.age)
                    rec.s = 0.0
            rec.age = b.age
            rec.x = b.x
            rec.y = b.y
            keep[b.id] = rec
        self.bullets = keep
        seen = set()
        for t in obs.tanks:
            if not t.alive:
                continue
            seen.add(t.id)
            e = self.enemies.get(t.id)
            if e is None:
                e = _Enemy(t.id)
                self.enemies[t.id] = e
                e.x, e.y, e.angle = t.x, t.y, t.angle
            else:
                d = wrap_angle(t.angle - e.angle)
                e.omega = d / DT if abs(d) < 0.2 else 0.0
                e.x, e.y, e.angle = t.x, t.y, t.angle
            e.speed = t.speed
            e.vx = t.speed * math.cos(t.angle)
            e.vy = t.speed * math.sin(t.angle)
            e.seen = self.tick
            e.held = t.held_item
            e.weapon = t.active_weapon
            e.shield = any("shield" in _item_id(b).lower() for b in (t.buffs or ()))
            ch = 0.0
            if t.active_weapon is not None:
                ch = float(getattr(t.active_weapon, "charge_timer", 0.0) or 0.0)
            e.charge = ch
        for eid in list(self.enemies):
            if eid not in seen:
                del self.enemies[eid]

    # ------------------------------------------------------------- prediction
    def _predict(self, e: _Enemy, t: float):
        v = e.speed
        om = e.omega
        if t <= 0.0 or abs(v) < 1e-6:
            return e.x, e.y
        if abs(om) < 0.6:
            return e.x + e.vx * t, e.y + e.vy * t
        # a turning target will not keep turning for a whole second: clamp the sweep
        sweep = om * t
        if sweep > 0.9:
            sweep = 0.9
        elif sweep < -0.9:
            sweep = -0.9
        a0 = e.angle
        a1 = a0 + sweep
        k = v / om
        return e.x + k * (math.sin(a1) - math.sin(a0)), e.y - k * (math.cos(a1) - math.cos(a0))

    def _bullet_path(self, x: float, y: float, vx: float, vy: float, bl: int, t: float, nudge: bool = False):
        """Poly-line ``(points, cumulative lengths)`` of a bullet over the next
        ``t`` seconds, traced by the engine kernel (bounces, bounce limit).

        Positions come rounded to 0.1 px, so a round observed right after a
        bounce sits exactly on the wall line, where the kernel would reflect it
        again: ``nudge`` starts it a hair along its heading instead.
        """
        if nudge:
            k = 1e-4 / math.hypot(vx, vy)
            x += vx * k
            y += vy * k
        r = step_bullet_ccd(x, y, vx, vy, bl, self.walls, max(0.0, t))
        return list(r.path_points), _lengths(r.path_points)

    def _muzzle(self, x: float, y: float, angle: float, speed: float):
        """Engine muzzle trace for a round fired along ``angle``: ``(x, y, ux, uy,
        bounces_left, stuck)``.

        ``stuck`` is True when the barrel itself touches a wall (the round would
        bounce inside the barrel and kill the shooter).
        """
        p = self.params
        r = trace_muzzle_spawn(x, y, angle, p.barrel_length, speed, p.bullet_max_bounces, self.walls)
        return r.x, r.y, r.vx / speed, r.vy / speed, r.bounces_left, r.bounce_count > 0 or r.destroyed

    # ------------------------------------------------------------- navigation
    def _plan(self, obs: Observation, me, myc, flood: bool) -> None:
        mz = self.maze
        cost = {}
        hazard = self.hazard
        warning = self.warning
        since_warn = (self.tick - self.warn_tick) * DT
        warn_cost = 6.0 if since_warn < 4.0 else 400.0
        for c in warning:
            cost[c] = warn_cost
        for c in hazard:
            cost[c] = 600.0
        enemies = [(e.x, e.y) for e in self.enemies.values()]
        if not flood:
            for (ex, ey) in enemies:
                ec = mz.cell_of(ex, ey)
                for nb in mz.nbr.get(ec, ()):
                    cost[nb] = cost.get(nb, 0.0) + 2.5
        dist, prev = mz.dijkstra(myc, cost)
        self.path_tick = self.tick
        all_cells = mz.nbr.keys()
        target = None
        if flood:
            safe = [c for c in all_cells if c not in hazard and c not in warning]
            if not safe:
                sc = obs.safe_center
                target = (int(sc[0]), int(sc[1]))
            else:
                if self.dist_c is None or self.dist_c_sig != self.wave_sig:
                    cc = sum(c for c, _ in safe) / len(safe)
                    rr = sum(r for _, r in safe) / len(safe)
                    best = None
                    for c in safe:
                        d = (c[0] - cc) ** 2 + (c[1] - rr) ** 2
                        if best is None or d < best[0]:
                            best = (d, c)
                    wc = {c: 600.0 for c in all_cells if c not in safe}
                    self.dist_c, _ = mz.dijkstra(best[1], wc)
                    self.dist_c_sig = self.wave_sig
                dc = self.dist_c
                best = None
                for c in safe:
                    d = dist.get(c)
                    if d is None:
                        continue
                    sc = d + 0.7 * dc.get(c, 0.0) + (50.0 if d >= 500.0 else 0.0)
                    if best is None or sc < best[0]:
                        best = (sc, c)
                target = best[1]
            self.mode = "flood"
        else:
            ne = None
            nd = 1e9
            for e in self.enemies.values():
                d = math.hypot(e.x - me.x, e.y - me.y)
                if d < nd:
                    nd, ne = d, e
            self.item_pos = None
            best = None
            go = ne is None or nd > self.ITEM_D
            for pu in obs.powerups if go else ():
                c = mz.cell_of(pu.x, pu.y)
                d = dist.get(c)
                if d is None or d >= 700.0:
                    continue
                if best is None or d < best[0]:
                    best = (d, c, pu.x, pu.y)
            if best is not None:
                target = best[1]
                self.item_pos = (best[2], best[3])
                self.mode = "item"
            elif ne is not None and nd < self.KITE_D:
                # too close for comfort without a firing line: open the gap
                best = None
                for c, d in dist.items():
                    if d >= 520.0:
                        continue
                    x, y = mz.center(*c)
                    ed = min(math.hypot(x - ex, y - ey) for ex, ey in enemies)
                    sc = min(ed, 650.0) - 0.35 * d
                    if best is None or sc > best[0]:
                        best = (sc, c)
                target = best[1]
                self.mode = "kite"
            elif ne is not None:
                # stand-off hunt: a cell about 340 px from the nearest enemy, in its sight
                cand = []
                for c, d in dist.items():
                    if d >= 700.0:
                        continue
                    x, y = mz.center(*c)
                    ed = math.hypot(x - ne.x, y - ne.y)
                    cand.append((abs(ed - 340.0) + 0.6 * d, c))
                cand.sort()
                target = cand[0][1]
                for sc, c in cand[:14]:
                    x, y = mz.center(*c)
                    if not segment_hits_any_wall(x, y, ne.x, ne.y, self.walls):
                        target = c
                        break
                self.mode = "hunt"
            else:
                target = (mz.cols // 2, mz.rows // 2)
                self.mode = "roam"
        if target is None:
            target = myc
        self.target_cell = target
        self.path = mz.path_to(prev, target) if target in prev else [myc]

    def _carrot(self, obs: Observation, me, myc):
        mz = self.maze
        flood = self.mode == "flood" or bool(self.hazard) or bool(self.warning) or obs.match.time_left <= 61.0
        if self.path is None or self.path_tick < self.tick - 6 or (self.path and self.path[0] != myc and self.path_tick < self.tick - 2):
            self._plan(obs, me, myc, flood)
        path = self.path
        if not path:
            return me.x + math.cos(me.angle), me.y + math.sin(me.angle), True
        cs = mz.cs
        pts = [(me.x, me.y)]
        for c in path[1:]:
            pts.append(((c[0] + 0.5) * cs, (c[1] + 0.5) * cs))
        if len(pts) < 2:
            if self.mode == "item" and self.item_pos is not None:
                return self.item_pos[0], self.item_pos[1], False
            return me.x + math.cos(me.angle), me.y + math.sin(me.angle), True
        look = 130.0
        poly = [pts[0]]
        total = 0.0
        for i in range(1, len(pts)):
            x1, y1 = poly[-1]
            x2, y2 = pts[i]
            seg = math.hypot(x2 - x1, y2 - y1)
            if total + seg >= look:
                f = (look - total) / seg if seg > 1e-9 else 0.0
                poly.append((x1 + (x2 - x1) * f, y1 + (y2 - y1) * f))
                break
            poly.append((x2, y2))
            total += seg
        best = None
        n = len(poly) - 1
        idx = n
        while idx >= 1:
            x, y = poly[idx]
            if mz.path_clear(me.x, me.y, x, y, 15.0):
                best = (x, y)
                break
            idx -= 1
        if best is None:
            x2, y2 = poly[1]
            for f in (0.7, 0.45, 0.25):
                x = me.x + (x2 - me.x) * f
                y = me.y + (y2 - me.y) * f
                if mz.path_clear(me.x, me.y, x, y, 15.0):
                    best = (x, y)
                    break
            if best is None:
                best = poly[1]
        last = idx >= n and len(path) <= 2
        return best[0], best[1], last

    # --------------------------------------------------------------- movement
    def _pattern(self, me, heading: float, segs, H: int):
        """``H`` frame manoeuvre holding the hull on ``heading`` (dithering around
        it by one turn step) while the move command follows ``segs`` =
        [(frames, move), ...].  Reverse / forward is suppressed while the hull
        is more than ~90 deg off, so the tank never drives towards the target."""
        seq = []
        a = me.angle
        step = self.step
        for n, mv in segs:
            for _ in range(n):
                d = wrap_angle(heading - a)
                tn = 1 if d > 0.5 * step else (-1 if d < -0.5 * step else 0)
                seq.append((0 if (mv and abs(d) > 1.6) else mv, tn))
                a += tn * step
        return seq

    def _seq_to(self, me, heading: float, mv: int, H: int):
        """``H`` frame navigation manoeuvre: turn the hull onto ``heading`` (only
        moving once it is roughly aligned), then hold it while moving in
        direction ``mv``."""
        seq = []
        a = me.angle
        step = self.step
        lim = 1.3 if mv > 0 else 1.05
        for _ in range(H):
            best = None
            for tn in (0, 1, -1):
                d = abs(wrap_angle(heading - (a + tn * step)))
                if best is None or d < best[0]:
                    best = (d, tn)
            tn = best[1]
            seq.append((mv if abs(wrap_angle(heading - a)) < lim else 0, tn))
            a += tn * step
        return seq

    # ---------------------------------------------------------------- rollouts
    def _threats(self, me, H: int):
        """(pts, cum, s0, speed, weight, real) for bullets / aimed enemies near us."""
        mz = self.maze
        p = self.params
        out = []
        speed = p.bullet_speed * (p.ffa_final_showdown_bullet_speed_mult if self.final else 1.0)
        reach = (H + 4) * DT * speed
        for b in self.bullets.values():
            s0 = b.s
            if b.owner == me.id and b.age < p.self_damage_grace:
                # own young bullet: dangerous from the grace end or the first bounce on
                g = p.self_damage_grace - b.age
                if len(b.cum) > 1 and b.cum[1] - b.s < g * b.speed:
                    g = max(0.0, b.cum[1] - b.s) / b.speed
                s0 += g * b.speed
            if s0 >= b.cum[-1]:
                continue
            d, _ = mz.seg_dist(b.pts, b.cum, me.x, me.y, s0, s0 + reach)
            if d < 85.0:
                out.append((b.pts, b.cum, s0, b.speed, 1.0, True, d))
        self._laser_threats(me, out)
        out.sort(key=lambda t: t[6])
        del out[10:]
        return [t[:6] for t in out]

    def _laser_threats(self, me, out):
        """An enemy charging a laser fires along its (visible) barrel line when the
        charge completes: model it as a fast bullet that reaches us at that frame.
        A laser that is merely held may be fired at any moment: same model with a
        softer weight, which keeps us moving off the holder's barrel line."""
        p = self.params
        spd = 1200.0
        for e in self.enemies.values():
            charging = e.charge > 0.0 and "laser" in _item_id(e.weapon).lower()
            if not charging and "laser" not in _item_id(e.held).lower():
                continue
            kc = int(e.charge / DT + 0.5) if charging else self.lz_frames + 3
            if kc < 1:
                kc = 1
            pts = trace_laser_beam(e.x, e.y, e.angle, self.walls,
                                   max_length=p.laser_max_length_cells * p.cell_size,
                                   max_bounces=p.laser_max_bounces).points
            cum = _lengths(pts)
            d, s = self.maze.seg_dist(pts, cum, me.x, me.y, 0.0, cum[-1])
            if d < (70.0 if charging else 40.0):
                s0 = max(0.0, s + 12.0 - kc * spd * DT)
                out.append((pts, cum, s0, spd, 1.0 if charging else 0.5, charging, d))

    def _rollout(self, me, seq, H: int, obstacles, tp, cx, cy):
        mz = self.maze
        cs = mz.cs
        kstep = step_tank_kinematics_inertial
        walls = self.walls
        aw = mz.w
        ah = mz.h
        haz = self.hazard
        warn = self.warning
        x, y, a, v = me.x, me.y, me.angle, me.speed
        if len(obstacles) > 1:
            # the hull moves at most 2.5 px per frame: distant tanks cannot interfere
            reach = H * 2.5 + 18.0
            obstacles = [o for o in obstacles if (o.x - x) ** 2 + (o.y - y) ** 2 < (reach + o.radius) ** 2]
        cost = 0.0
        traj = []
        haz_run = 0
        still = 0
        for k in range(H):
            mv, tn = seq[k]
            x, y, a, v = kstep(x, y, a, v, mv, tn, walls, aw, ah, DT, obstacles=obstacles)
            traj.append((x, y))
            for (bp, w, _real) in tp:
                bx, by = bp[k]
                d2 = (bx - x) ** 2 + (by - y) ** 2
                if d2 < 529.0:
                    cost += w * (440.0 - 400.0 * math.sqrt(d2) / 23.0)
                elif d2 < 900.0:
                    cost += w * (30.0 - math.sqrt(d2)) * 1.2
            c = int(x // cs)
            r = int(y // cs)
            if (c, r) in haz:
                haz_run += 1
                cost += 60.0 + haz_run * 12.0
            else:
                haz_run = 0
            if (c, r) in warn:
                cost += 3.0
            if mv != 0 and abs(v) < 8.0:
                still += 1
                cost += 2.0
        return cost, traj, still

    def _threat_points(self, threats, n: int):
        """Per threat (see ``_threats``): its positions over the next ``n`` frames,
        the weight and whether it is a real bullet."""
        mz = self.maze
        return [([mz.point_at(pts, cum, s0 + k * DT * speed) for k in range(n)], w, real)
                for (pts, cum, s0, speed, w, real) in threats]

    def _choose(self, me, nom, alts, H: int, obstacles, tp, cx, cy, aim, radial, hd):
        """Return (seq, traj, real_cost, nominal_cost): the manoeuvre chosen among ``nom``
        (nominal) and ``alts`` (same intent) and its trajectory.

        Emergency manoeuvres are tried only when all of those are still hit.
        ``aim`` (direction to the target) biases the choice towards manoeuvres
        that keep the gun usable, ``hd`` is the heading emergency manoeuvres
        steer towards.
        """
        tail = len(tp[0][0]) - H if tp else 0

        def tail_danger(tr):
            # assume we stop at the end of the horizon: bullets arriving shortly after
            x, y = tr[-1]
            c = 0.0
            for k in range(H, H + tail, 4):
                for (bp, w, _real) in tp:
                    bx, by = bp[k]
                    d2 = (bx - x) ** 2 + (by - y) ** 2
                    if d2 < 1600.0:
                        c += w * (40.0 - math.sqrt(d2)) * 2.0
            return c

        c0, traj0, st0 = self._rollout(me, nom, H, obstacles, tp, cx, cy)
        c0 += tail_danger(traj0)
        step = self.step
        mid = H // 2

        def score(seq, first):
            c, tr, st = self._rollout(me, seq, H, obstacles, tp, cx, cy)
            c += tail_danger(tr)
            if radial is not None:
                # duel: only the radial intent counts (sgn = -1 opening the gap,
                # +1 closing it while still approaching the target)
                ex, ey, sgn = radial
                prog = sgn * (math.hypot(ex - tr[-1][0], ey - tr[-1][1]) - math.hypot(ex - me.x, ey - me.y))
            else:
                ex, ey = tr[-1]
                prog = math.hypot(cx - me.x, cy - me.y) - math.hypot(cx - ex, cy - ey)
            c -= 0.15 * max(-40.0, min(60.0, prog))
            if st > 6:
                c += 4.0
            if aim is not None:
                # keep the gun usable: deviation of the hull over the horizon
                a = me.angle
                dev = 0.0
                for k in range(H):
                    a += seq[k][1] * step
                    if k == mid or k == H - 1:
                        dev += abs(wrap_angle(aim - a))
                c += self.AIM_W * 0.5 * dev
            return c - (1.5 if first else 0.0), tr

        cands = [nom] + list(alts)
        best = None
        for seq in cands:
            c, tr = score(seq, seq is nom)
            if best is None or c < best[0]:
                best = (c, seq, tr)
        if best[0] > 10.0:
            # emergency: steer towards the goal heading (spinning in place dodges
            # nothing) while backing, stopping or advancing, plus hard arcs
            cands = [self._pattern(me, hd, segs, H) for segs in
                     (((H, -1),), ((H, 0),), ((H, 1),), ((8, 0), (H - 8, -1)), ((8, 0), (H - 8, 1)))]
            cands += [[(-1, 1)] * H, [(-1, -1)] * H, [(1, 1)] * H, [(1, -1)] * H]
            for seq in cands:
                c, tr = score(seq, False)
                if c < best[0]:
                    best = (c, seq, tr)
        return best[1], best[2], self._hit_cost(best[2], tp), c0

    def _hit_cost(self, traj, tp) -> float:
        """Cost of the real bullets that pass inside the hit radius along ``traj``."""
        c = 0.0
        for k, (x, y) in enumerate(traj):
            for bp, w, real in tp:
                if not real:
                    continue
                bx, by = bp[k]
                d2 = (bx - x) ** 2 + (by - y) ** 2
                if d2 < 484.0:
                    c += w * (440.0 - 400.0 * math.sqrt(d2) / 22.0)
        return c

    # ------------------------------------------------------------------- firing
    def _fire_decision(self, obs: Observation, me, traj, H: int):
        """Returns (fire, fire_turn)."""
        p = self.params
        if me.ammo <= 0 or me.fire_cooldown > 0.0:
            return False, 0, None
        if me.active_weapon is not None and float(getattr(me.active_weapon, "charge_timer", 0.0) or 0.0) > 0.0:
            return False, 0, None
        myid = me.id
        p = self.params
        speed = p.bullet_speed * (p.ffa_final_showdown_bullet_speed_mult if obs.final_showdown else 1.0)
        shotgun = "shotgun" in _item_id(me.active_weapon).lower()
        sx, sy, _, _, _, _ = self._muzzle(me.x, me.y, me.angle, speed)
        best = None
        aim = None
        dbg = [] if self._trace is not None else None
        loose = -4.0 if me.ammo >= 4 else 0.0
        final = bool(obs.final_showdown)
        hr = p.bullet_hit_radius
        st = self.step
        for e in self.enemies.values():
            dist = math.hypot(e.x - sx, e.y - sy)
            if dist > 1500.0 or dist < 1e-6:
                continue
            if dist <= p.tank_radius + p.bullet_radius + p.barrel_length + 2.0 and not e.shield:
                ang = math.atan2(e.y - sy, e.x - sx)
                for tn_ in (0, 1, -1):
                    if abs(wrap_angle(ang - (me.angle + tn_ * st))) < 0.35:
                        # the target must be reachable from the muzzle: a wall corner in
                        # between sends the round straight back into us
                        mx, my_, _, _, _, stuck = self._muzzle(me.x, me.y, me.angle + tn_ * st, speed)
                        if not stuck and not segment_hits_any_wall(mx, my_, e.x, e.y, self.walls):
                            return True, tn_, None
            t = dist / speed
            px, py = self._predict(e, t)
            t = math.hypot(px - sx, py - sy) / speed
            px, py = self._predict(e, t)
            phi = math.atan2(py - sy, px - sx)
            if segment_hits_any_wall(sx, sy, px, py, self.walls):
                if dbg is not None:
                    dbg.append([round(dist), "nolos"])
                continue
            D = math.hypot(px - sx, py - sy)
            lx = (px - sx) / D
            ly = (py - sy) / D
            vperp = abs(e.vx * -ly + e.vy * lx)
            curve = 2.0 * abs(e.speed / e.omega) if abs(e.omega) > 1e-6 else 1e9
            margin = 0.8 + 1.5 * t + 0.08 * vperp * t + min(self.TURN_W * abs(e.speed * e.omega) * t * t, curve)
            if e.speed < 25.0 and abs(e.omega) < 0.3:
                margin *= 0.5
            if e.charge > 0.0:
                # frozen for the rest of its own charge: nearly a sitting target
                margin *= 0.25 if t < e.charge else 0.4
            if shotgun:
                margin = max(1.0, margin - 9.0)
            if final:
                # tiny open arena: shots cannot be dodged, the first hit wins
                margin *= 0.6
                loose = -6.0 if me.ammo >= 3 else loose
            q_al = hr - margin
            if e.shield:
                # a shield soaks up one round: strip it only close enough for a follow-up
                q_al = -99.0 if D > self.SHIELD_D else q_al - 8.0
            if q_al <= loose:
                if dbg is not None:
                    dbg.append([round(D), "lowq", round(q_al, 1)])
                continue
            err = 1e9
            fturn = 0
            for tn_ in (0, 1, -1):
                e_ = abs(wrap_angle(phi - (me.angle + tn_ * st))) * D
                if e_ < err:
                    err = e_
                    fturn = tn_
            q = q_al - err
            safe = False
            if q > 0.0:
                ang = me.angle + fturn * st
                mx, my_, ux, uy, bl, stuck = self._muzzle(me.x, me.y, ang, speed)
                if not stuck:
                    pts, cum = self._bullet_path(mx, my_, ux * speed, uy * speed, bl, p.bullet_lifetime)
                    safe = self._shot_safe(pts, cum, speed, traj, H)
            if dbg is not None:
                dbg.append([round(D), round(err, 1), round(margin, 1), round(q, 1), safe, round(e.speed), round(vperp)])
            if not safe:
                continue
            if q > 0.0 and (best is None or q > best[0]):
                best = (q, fturn)
            if aim is None or q_al > aim[1]:
                aim = (phi, q_al)
        if dbg is not None:
            self._dbg["fd"] = dbg
        if best is not None:
            self.last_shot_tick = self.tick
            return True, best[1], None
        return False, 0, (aim[0] if aim is not None else None)

    def _shot_safe(self, pts, cum, speed, traj, H: int) -> bool:
        """Bullet path (assuming the target is missed) must stay clear of us.

        A bullet hurts its owner once it has bounced or once the self-damage
        grace elapsed, whichever comes first.
        """
        mz = self.maze
        grace = self.params.self_damage_grace * speed
        s_lo = min(grace, cum[1]) if len(cum) > 1 else grace
        dt = speed * DT
        if traj is None:
            d, _ = mz.seg_dist(pts, cum, self._me_x, self._me_y, s_lo, s_lo + 60.0 * dt)
            return d > 26.0
        worst = 1e9
        n = len(traj)
        if self.final:
            # small arena: every shot comes back sooner or later, only the immediate
            # return (which cannot be dodged) is forbidden
            n = 14
        for k in range(0, n, 2):
            x, y = traj[k]
            d, _ = mz.seg_dist(pts, cum, x, y, s_lo + k * dt, s_lo + (k + 2) * dt)
            if d < worst:
                worst = d
        if not self.final:
            # afterwards assume we linger near the end point for a while
            x, y = traj[-1]
            d, _ = mz.seg_dist(pts, cum, x, y, s_lo + len(traj) * dt, s_lo + (len(traj) + 40) * dt)
            if d < worst:
                worst = d
        return worst > 24.0

    # --------------------------------------------------------------------- items
    def _use_item(self, obs: Observation, me, real_cost: float, combat: bool, D_near: float) -> bool:
        item = _item_id(me.held_item).lower()
        if not item:
            return False
        if "shield" in item:
            if real_cost > self.SHIELD_HIT:
                return True
            if combat and D_near < 180.0:
                # knife fight: the shield only counts while it lasts, so do not hoard it
                return True
            if self.final and combat and D_near < 420.0:
                return True
            return False
        if "shotgun" in item:
            return combat and D_near < 520.0
        return False  # the laser is fired by _laser_plan, not here

    def _laser_safe(self, me, tp, e_near, D_near: float) -> bool:
        """The laser freezes us for ``lz_frames`` frames and we then start from rest:
        no bullet in flight may pass the spot we stand on, and no enemy with a
        firing line may be close enough to shoot at a sitting target."""
        if any("shield" in _item_id(b).lower() for b in (me.buffs or ())):
            return True
        if self._hit_cost([(me.x, me.y)] * (self.lz_frames + 8), tp) > self.LZ_RISK:
            return False
        return e_near is None or D_near >= self.LZ_NEAR or e_near.charge > 0.0

    def _reach(self, e: _Enemy, n: int):
        """Per manoeuvre of ``_REACH``, the enemy's position after each of the next
        ``n`` frames (engine kinematics, walls included).  An enemy charging its own
        laser stands still until that charge completes and then starts from rest."""
        x, y, a, v = e.x, e.y, e.angle, e.speed
        kstep = step_tank_kinematics_inertial
        walls = self.walls
        aw = self.maze.w
        ah = self.maze.h
        kf = 0
        if e.charge > 0.0:
            kf = min(n, int(e.charge / DT + 0.5))
            v = 0.0
        out = []
        for mv, tn in _REACH:
            row = [(x, y)] * kf
            xx, yy, aa, vv = x, y, a, v
            for _ in range(n - kf):
                xx, yy, aa, vv = kstep(xx, yy, aa, vv, mv, tn, walls, aw, ah, DT)
                row.append((xx, yy))
            out.append(row)
        return out

    def _laser_plan(self, me, kmax: int):
        """Laser solution on the hull's turn grid, straight or off a wall.

        In ``kmax`` frames of turning the hull can only take the angles
        ``me.angle + k * step``.  The beam is traced for a coarse sweep of those
        angles and for every grid angle around the best one.  Each beam is measured
        against the positions every enemy can reach by the frame the charge
        completes (the target has that whole time to brake, turn or back away, so
        aiming at one predicted point misses whoever does): ``dmax`` is the
        greatest of those distances for the enemy the beam covers best.
        Returns ``(k, dmax)`` for the best beam, or None.
        """
        mz = self.maze
        p = self.params
        reach = p.laser_max_length_cells * p.cell_size
        st = self.step
        n0 = self.lz_frames
        targets = [e for e in self.enemies.values() if not e.shield]
        if not targets:
            return None
        sets = [(self._reach(e, n0 + kmax), e) for e in targets]
        best = None

        def probe(k):
            nonlocal best
            ang = me.angle + k * st
            pts = trace_laser_beam(me.x, me.y, ang, self.walls,
                                   max_length=reach, max_bounces=p.laser_max_bounces).points
            cum = _lengths(pts)
            if len(cum) > 1 and mz.seg_dist(pts, cum, me.x, me.y, cum[1], cum[-1])[0] < p.tank_radius + 12.0:
                return  # a reflected segment would come back onto us
            n = n0 + abs(k)
            far = p.forward_speed * n * DT + 48.0  # nothing the enemy can reach scores from farther
            for rows, e in sets:
                if _beam_dist(pts, e.x, e.y) > far:
                    continue  # no reachable position lies anywhere near the beam
                dmax = 0.0
                for row in rows:
                    d = _beam_dist(pts, *row[n - 1])
                    if d > dmax:
                        dmax = d
                        if dmax > 48.0:
                            break
                sc = dmax + 0.25 * abs(k) + 0.01 * math.hypot(e.x - me.x, e.y - me.y)
                if best is None or sc < best[0]:
                    best = (sc, k, dmax)

        stepc = 3
        for k0 in range(0, kmax + 1, stepc):
            probe(k0)
            if k0:
                probe(-k0)
        if best is None:
            return None
        kc = best[1]
        for k in range(max(-kmax, kc - stepc + 1), min(kmax, kc + stepc - 1) + 1):
            if abs(k - kc) >= stepc:
                probe(k)
        return best[1], best[2]

    # ---------------------------------------------------------------------- main
    def _decide(self, obs: Observation, me):
        mz = self.maze
        p = self.params
        myc = mz.cell_of(me.x, me.y)
        self.final = bool(obs.final_showdown)
        self._dbg = {"c": None}
        near = None  # nearest enemy: fought when it has a firing line, else pre-aimed at
        near_los = None
        for e in self.enemies.values():
            D = math.hypot(e.x - me.x, e.y - me.y)
            if near is None or D < near[0]:
                near = (D, e)
            if D < 680.0 and (near_los is None or D < near_los[0]) and not segment_hits_any_wall(me.x, me.y, e.x, e.y, self.walls):
                near_los = (D, e)
        D_near, e_near = (near if near is not None else (1e9, None))
        combat = False
        pre = False  # pre-aim: no firing line, hull held on the nearest enemy anyway
        aim_phi = None
        sgn = -1.0
        if near_los is not None and near_los[1] is e_near:
            if self.final or (myc not in self.hazard and myc not in self.warning):
                combat = True
                D_near, e_near = near_los
        obstacles = tuple(CircleTarget(e.id, e.x, e.y, p.tank_radius) for e in self.enemies.values())
        H = HORIZON
        if combat:
            self.mode = "duel" if self.final else "combat"
            # hold the gun on the lead point of the nearest enemy, back off along
            # the gun line and jink the speed; the rollouts pick the jink that
            # defeats the bullets actually in flight
            sp = p.bullet_speed * (p.ffa_final_showdown_bullet_speed_mult if self.final else 1.0)
            px, py = self._predict(e_near, D_near / sp)
            aim_phi = math.atan2(py - me.y, px - me.x)
            heading = aim_phi
            # hold the gun on the target and hold the distance DUEL_D: outside it close
            # in (forward gear is the faster one), inside it back off
            sgn = 1.0 if 0.0 < self.DUEL_D < D_near else -1.0
            if self.final:
                nominal = self._pattern(me, aim_phi, ((HORIZON, int(sgn)),), HORIZON)
                alts = [self._pattern(me, aim_phi, segs, HORIZON) for segs in _jinks(HORIZON)]
            else:
                # the gear changes on a clock, not from the speed the tank happens to
                # have: a plan rebuilt every frame from the current speed never leaves
                # top speed (each frame it asks for one more frame there)
                cyc = self.OSC_F + self.OSC_R
                nominal = self._pattern(me, aim_phi, _cycle_segs(self.osc_k, self.OSC_F, self.OSC_R, HORIZON), HORIZON)
                alts = [self._pattern(me, aim_phi, segs, HORIZON) for segs in _jinks(HORIZON)]
                alts.insert(0, self._pattern(me, aim_phi,
                                            _cycle_segs((self.osc_k + cyc // 2) % cyc, self.OSC_F, self.OSC_R, HORIZON), HORIZON))
            nmv, ntn = nominal[0]
            cx = me.x + sgn * math.cos(aim_phi) * 60.0
            cy = me.y + sgn * math.sin(aim_phi) * 60.0
        else:
            alts = []
            cx, cy, last = self._carrot(obs, me, myc)
            if e_near is not None and D_near < self.PRE_D and self.mode == "kite" and not self.final:
                # no firing line yet, but the enemy is close: the line may open within a
                # frame or two, so the hull is held on it (as in a duel) while backing off
                heading = math.atan2(e_near.y - me.y, e_near.x - me.x)
                cx = me.x - math.cos(heading) * 60.0
                cy = me.y - math.sin(heading) * 60.0
                nominal = self._pattern(me, heading, ((HORIZON, -1),), HORIZON)
                alts = [self._pattern(me, heading, segs, HORIZON) for segs in _jinks(HORIZON)]
                pre = True
                aim_phi = heading
            if not pre:
                if self.mode == "hunt" and self.target_cell is not None:
                    if D_near < 300.0:
                        cx, cy = me.x, me.y
                        last = True
                hd = math.atan2(cy - me.y, cx - me.x)
                if last and math.hypot(cx - me.x, cy - me.y) < 10.0:
                    nominal = [(0, 0)] * H
                else:
                    nominal = self._seq_to(me, hd, 1, H)
            nmv, ntn = nominal[0]
        threats = self._threats(me, H)
        traj = None
        real_cost = 0.0
        seq = None
        tp = ()
        if threats:
            tp = self._threat_points(threats, H + 24)
            seq, traj, real_cost, _c0 = self._choose(
                me, nominal, alts, H, obstacles, tp, cx, cy,
                aim_phi if (combat or pre) else None,
                (e_near.x, e_near.y, sgn) if (combat or pre) else None,
                heading if (combat or pre) else hd)
            mv, tn = seq[0]
            traj = self._rollout(me, [(mv, tn)] * H, H, obstacles, (), cx, cy)[1]
        else:
            mv, tn = nmv, ntn
        fire, fturn, aim = self._fire_decision(obs, me, traj, H)
        if fire:
            if fturn == tn:
                tn = fturn
            elif seq is not None:
                # the shot needs its own turn this frame: keep it when the rest of the
                # chosen manoeuvre still clears every bullet with that turn
                rest = [(mv, fturn)] + list(seq[1:])
                if self._hit_cost(self._rollout(me, rest, H, obstacles, (), cx, cy)[1], tp) > 0.0:
                    fire = False
                else:
                    tn = fturn
            else:
                tn = fturn
        elif aim is not None and not combat and real_cost < 50.0:
            d = wrap_angle(aim - me.angle)
            if abs(d) > self.step * 0.5:
                tn = 1 if d > 0.0 else -1
            if mv > 0 and abs(d) > 0.95:
                mv = 0
        use = self._use_item(obs, me, real_cost, combat, D_near)
        lz = None
        if "laser" in _item_id(me.held_item).lower():
            use = False
            lim = self.LZ_SURE
            if float(getattr(me.held_item, "remaining_time", 99.0) or 99.0) < self.LZ_EXPIRE:
                lim = self.LZ_GAMBLE  # about to lapse: a long shot now beats an item never used
            safe = self._laser_safe(me, tp, e_near if combat else None, D_near)
            self._dbg["lzs"] = int(safe)
            if safe:
                lz = self._laser_plan(me, 10 if combat else self.LZ_TURN)
            if lz is not None:
                k, dmax = lz
                self._dbg["lz"] = [k, round(dmax, 1)]
                if dmax <= lim:
                    if k == 0:
                        # the beam covers the target whatever it does until it fires
                        use = True
                        fire = False
                    elif not fire:
                        # bring the hull onto the beam (no bullet threatens the spot we
                        # stand on, so the turn is affordable)
                        tn = 1 if k > 0 else -1
        if combat and not self.final:
            self.osc_k = (self.osc_k + 1) % (self.OSC_F + self.OSC_R)
        self._dbg.update({"mode": self.mode, "combat": combat, "pre": pre, "D": round(D_near),
                          "real": round(real_cost), "nthr": len(threats)})
        return Action(move=mv, turn=tn, fire=fire, use_item=use)  # type: ignore[arg-type]

    def act(self, obs: Observation) -> Action:
        me = obs.self_tank
        if not me.alive:
            return Action()
        self._me_x = me.x
        self._me_y = me.y
        try:
            self._update(obs, me)
            act = self._decide(obs, me)
        except Exception:
            # never let an internal error escape: an empty action keeps the tank alive
            self._errors += 1
            if self._trace is not None and self._errors <= 5:
                try:
                    import traceback
                    self._trace.write("ERR " + traceback.format_exc() + "\n")
                except Exception:
                    pass
            act = Action()
        if self._trace is not None:
            self._log(obs, me, act)
        return act

    def _log(self, obs, me, act) -> None:
        import json

        idx = {eid: i for i, eid in enumerate(self.enemies)}
        rec = {
            "t": obs.match.elapsed,
            "me": [round(me.x, 1), round(me.y, 1), round(me.angle, 3), round(me.speed, 1), me.ammo, round(me.fire_cooldown, 3)],
            "act": [act.move, act.turn, act.fire, act.use_item],
            "held": _item_id(me.held_item),
            "weapon": _item_id(me.active_weapon),
            "buffs": [_item_id(b) for b in (me.buffs or ())],
            "enemies": [[round(e.x, 1), round(e.y, 1), round(e.angle, 3), round(e.speed, 1), _item_id(e.held), _item_id(e.weapon), round(e.charge, 2), e.shield] for e in self.enemies.values()],
            "bullets": [[round(b.x, 1), round(b.y, 1), round(b.vx, 1), round(b.vy, 1), round(b.age, 3), -1 if b.owner == me.id else idx.get(b.owner, 99)] for b in self.bullets.values()],
        }
        if self.tick == 1:
            rec["walls"] = [[w.x1, w.y1, w.x2, w.y2] for w in obs.walls]
        rec.update(self._dbg)
        self._trace.write(json.dumps(rec, ensure_ascii=False) + "\n")
