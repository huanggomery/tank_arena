"""激光蓄力期间的可达落点、折射光路与释放判定。"""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil, hypot
from time import perf_counter

from arena_physics import CircleTarget, closest_point_on_segment, trace_laser_beam


CONTROLS = tuple((move, turn) for move in (-1, 0, 1) for turn in (-1, 0, 1))


def charge_frames(seconds, dt):
    # 消除整帧时长的浮点尾差，非整帧的剩余时间要在下一逻辑帧结算。
    return max(0, ceil(seconds / dt - 1e-9))


@dataclass(frozen=True, slots=True)
class LaserSegment:
    """所有反射段在同一逻辑帧结算。"""

    start: float
    ax: float
    ay: float
    bx: float
    by: float

    @property
    def end(self):
        return self.start

    def closest(self, x, y):
        px, py = closest_point_on_segment(x, y, self.ax, self.ay, self.bx, self.by)
        return (px - x) ** 2 + (py - y) ** 2, px, py


class LaserAim:
    def __init__(self, arena, me, enemies):
        self.arena = arena
        self.me = me
        self.enemies = enemies
        p = arena.params
        # 从决定按键的观测算起，对手还能执行激活当帧的动作。
        self.frames = 1 + charge_frames(p.laser_charge_duration, p.dt)
        self.duration = self.frames * p.dt
        self.samples = {}

    def endpoints(self, enemy, deadline):
        if enemy.id in self.samples:
            return self.samples[enemy.id]
        arena, p = self.arena, self.arena.params
        weapon = enemy.active_weapon
        frozen = charge_frames(weapon.charge_timer, p.dt) if weapon and weapon.id == "laser" else 0
        reach = p.tank_min_separation + max(p.forward_speed, p.backward_speed) * self.duration
        # 射手在此期间停驻，邻车按观测位置处理。墙和车身都可能封住理论上的横移出口。
        neighbors = (t for t in (self.me, *self.enemies) if t.id != enemy.id)
        obstacles = arena.obstacles(enemy, neighbors, reach)
        samples = []
        for move, turn in CONTROLS:
            if perf_counter() >= deadline:
                return ()
            pose = (enemy.x, enemy.y, enemy.angle, 0.0 if frozen else enemy.speed)
            for _ in range(frozen, self.frames):
                pose = arena.step(pose, move, turn, p.dt, obstacles)
            samples.append(pose[:2])
        self.samples[enemy.id] = samples
        return samples

    def aim_point(self, enemy, deadline, origin=None):
        samples = self.endpoints(enemy, deadline)
        if not samples:
            return enemy.x, enemy.y
        ox, oy = origin if origin is not None else (self.me.x, self.me.y)
        dx, dy = enemy.x - ox, enemy.y - oy
        length = max(1.0, hypot(dx, dy))
        # 按垂直于光束的偏移排序；取一个车身宽度内覆盖落点最多的区间中点。
        offsets = sorted((((y - enemy.y) * dx - (x - enemy.x) * dy) / length, x, y)
                         for x, y in samples)
        width = 2 * (self.arena.params.tank_radius - 1)
        best, point = (-1, float("-inf")), (enemy.x, enemy.y)
        left = 0
        for right, (high, x, y) in enumerate(offsets):
            while high - offsets[left][0] > width:
                left += 1
            low, lx, ly = offsets[left]
            rank = (right - left + 1, -abs(low + high))
            if rank > best:
                best, point = rank, ((lx + x) * 0.5, (ly + y) * 0.5)
        return point

    def can_fire(self, deadline):
        arena, me, p = self.arena, self.me, self.arena.params
        length = arena.size * p.laser_max_length_cells
        # 用可达圆先筛选可能被任一折射段扫过的敌车，同时排除反射自伤。
        eligible = [t for t in self.enemies if not t.invuln and
                    not any(b.id == "shield" and b.stacks > 0 for b in t.buffs)]
        reach = p.tank_radius + max(p.forward_speed, p.backward_speed) * self.duration
        beam = trace_laser_beam(me.x, me.y, me.angle, arena.walls,
                                (CircleTarget(me.id, me.x, me.y, p.tank_radius + 1),),
                                length, p.laser_max_bounces)
        if p.self_damage_enabled and any(h.segment_index > 0 for h in beam.hits):
            return False
        segments = tuple(LaserSegment(0, *a, *b) for a, b in zip(beam.points, beam.points[1:]))
        for enemy in eligible:
            if perf_counter() >= deadline:
                break
            if not any(seg.closest(enemy.x, enemy.y)[0] <= reach * reach for seg in segments):
                continue
            samples = self.endpoints(enemy, deadline)
            if not samples:
                break
            # 每种机动有独立编号，同一落点即使被多段折射穿过也只算一次。
            targets = tuple(CircleTarget(str(i), x, y, p.tank_radius - 1)
                            for i, (x, y) in enumerate(samples))
            hits = trace_laser_beam(me.x, me.y, me.angle, arena.walls, targets, length, p.laser_max_bounces).hits
            covered = {CONTROLS[int(h.target_id)] for h in hits}
            # 正在高速横穿的对手可以直接保持前进或倒车；即使其余刹车落点密集，也要覆盖这条直行轨迹。
            step = p.acceleration * p.dt
            move = int(enemy.speed > step) - int(enemy.speed < -step)
            if len(covered) >= 8 and (move, 0) in covered:
                return True
        return False
