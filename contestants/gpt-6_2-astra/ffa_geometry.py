"""大乱斗的格网索引、墙面射线与连续碰撞预测。"""

from __future__ import annotations

from dataclasses import dataclass
from math import atan2, cos, hypot, inf, sin

from arena_physics import (
    CircleTarget,
    segment_hits_any_wall,
    step_bullet_ccd,
    step_tank_kinematics_inertial,
    trace_laser_beam,
    trace_muzzle_spawn,
)


@dataclass(frozen=True, slots=True)
class Flight:
    start: float
    end: float
    x: float
    y: float
    vx: float
    vy: float

    def clearance(self, start, end, x, y, vx=0.0, vy=0.0):
        """求同一时间窗内两条运动线段的最近距离及对应时刻。"""
        lo, hi = max(start, self.start), min(end, self.end)
        if hi < lo:
            return inf, lo
        dx = self.x + self.vx * (lo - self.start) - x - vx * (lo - start)
        dy = self.y + self.vy * (lo - self.start) - y - vy * (lo - start)
        dvx, dvy = self.vx - vx, self.vy - vy
        d2 = dvx * dvx + dvy * dvy
        offset = min(hi - lo, max(0.0, -(dx * dvx + dy * dvy) / d2)) if d2 > 1e-9 else 0.0
        return (dx + dvx * offset) ** 2 + (dy + dvy * offset) ** 2, lo + offset

    def can_reach(self, start, end, x, y, speed, margin):
        """比较弹道与随时间扩大的可达圆，保留驶入弹道时才会相撞的来弹。"""
        lo, hi = max(start, self.start), min(end, self.end)
        if hi < lo:
            return False
        dx = self.x + self.vx * (lo - self.start) - x
        dy = self.y + self.vy * (lo - self.start) - y
        radius = margin + speed * lo
        qa = self.vx * self.vx + self.vy * self.vy - speed * speed
        qb = dx * self.vx + dy * self.vy - radius * speed
        qc = dx * dx + dy * dy - radius * radius
        duration = hi - lo
        if qc <= 0 or (qa * duration + 2 * qb) * duration + qc <= 0:
            return True
        if qa > 0:
            offset = -qb / qa
            return 0 < offset < duration and qc + qb * offset <= 0
        return False


class Arena:
    def __init__(self, map_info, walls, params):
        self.cols, self.rows = map_info.cols, map_info.rows
        self.size = map_info.cell_size
        self.width, self.height = self.cols * self.size, self.rows * self.size
        self.walls = walls
        self.params = params
        self.vertical, self.horizontal = set(), set()
        self.grid_aligned = True
        self.centers = [(self.size * (c + 0.5), self.size * (r + 0.5))
                        for r in range(self.rows) for c in range(self.cols)]
        for wall in walls:
            x1, x2 = sorted((wall.x1, wall.x2))
            y1, y2 = sorted((wall.y1, wall.y2))
            c1, r1, c2, r2 = (round(v / self.size) for v in (x1, y1, x2, y2))
            aligned = all(abs(v - k * self.size) < 1e-6
                          for v, k in zip((x1, y1, x2, y2), (c1, r1, c2, r2)))
            if aligned and c1 == c2:
                self.vertical.update((c1, r) for r in range(r1, r2))
            elif aligned and r1 == r2:
                self.horizontal.update((c, r1) for c in range(c1, c2))
            else:
                self.grid_aligned = False
        self.edges = [self._neighbors(i) for i in range(len(self.centers))]

    def cell(self, x, y):
        col = max(0, min(self.cols - 1, int(x / self.size)))
        row = max(0, min(self.rows - 1, int(y / self.size)))
        return row * self.cols + col

    def _neighbors(self, cell):
        r, c = divmod(cell, self.cols)
        candidates = []
        if c and (c, r) not in self.vertical:
            candidates.append(cell - 1)
        if c + 1 < self.cols and (c + 1, r) not in self.vertical:
            candidates.append(cell + 1)
        if r and (c, r) not in self.horizontal:
            candidates.append(cell - self.cols)
        if r + 1 < self.rows and (c, r + 1) not in self.horizontal:
            candidates.append(cell + self.cols)
        if self.grid_aligned:
            return candidates
        x, y = self.centers[cell]
        return [i for i in candidates if self.clear(x, y, *self.centers[i])]

    def clear(self, x, y, tx, ty):
        # 保持引擎给出的墙体元组身份，让视线和后续物理步进共享原生缓存。
        return not segment_hits_any_wall(x, y, tx, ty, self.walls)

    def passage(self, x, y, tx, ty, margin):
        length = hypot(tx - x, ty - y)
        if length < 1e-7:
            return True
        ox, oy = (ty - y) * margin / length, (x - tx) * margin / length
        return (self.clear(x, y, tx, ty)
                and self.clear(x + ox, y + oy, tx + ox, ty + oy)
                and self.clear(x - ox, y - oy, tx - ox, ty - oy))

    def flights(self, x, y, vx, vy, duration, bounces, muzzle=0.0):
        """把原生折点换算成同一时间轴上的运动段，出膛距离不占用飞行时间。"""
        speed = hypot(vx, vy)
        if speed < 1e-7 or duration <= 0:
            return []
        p = self.params
        if muzzle:
            spawn = trace_muzzle_spawn(x, y, atan2(vy, vx), muzzle, speed, bounces,
                                        self.walls, (), p.bullet_radius, p.ccd_max_substeps)
            if spawn.destroyed:
                return []
            x, y, vx, vy, bounces = spawn.x, spawn.y, spawn.vx, spawn.vy, spawn.bounces_left
        path = step_bullet_ccd(x, y, vx, vy, bounces, self.walls, duration,
                               (), p.bullet_radius, p.ccd_max_substeps)
        return self.segments(path.path_points, speed)

    @staticmethod
    def segments(points, speed, start=0.0):
        flights = []
        for (ax, ay), (bx, by) in zip(points, points[1:]):
            length = hypot(bx - ax, by - ay)
            if length < 1e-8:
                continue
            end = start + length / speed
            scale = speed / length
            flights.append(Flight(start, end, ax, ay, (bx - ax) * scale, (by - ay) * scale))
            start = end
        return flights

    def predict(self, tank, time):
        """匀速外推目标。路径靠墙时分段推演，保留斜向擦墙后沿墙滑行的位移。"""
        x, y, angle, speed = tank.x, tank.y, tank.angle, tank.speed
        dist = speed * time
        if abs(dist) < 1e-6:
            return x, y
        dx, dy = cos(angle) * dist, sin(angle) * dist
        p = self.params
        scale = 1.0 + p.tank_radius / abs(dist)
        if self.passage(x, y, x + dx * scale, y + dy * scale, p.tank_radius):
            return x + dx, y + dy
        # 每段短于车身半径，避免大步跨墙。目标未来的加减速未知，沿用当前速度。
        steps = 1 + int(abs(dist) / p.tank_radius)
        dt = time / steps
        move = 1 if speed > 0 else -1
        for _ in range(steps):
            nx, ny, _, _ = step_tank_kinematics_inertial(
                x, y, angle, speed, move, 0, self.walls, self.width, self.height, dt,
                p.tank_radius, abs(speed), abs(speed), p.acceleration, p.deceleration,
                p.turn_speed, p.wall_slide_iterations,
            )
            if abs(nx - x) + abs(ny - y) < 1e-6:
                break
            x, y = nx, ny
        return x, y

    def bank(self, me, enemy, speed, laser, deadline):
        """展开一次镜面反射；只有镜像直线打在正确墙面且第二段畅通时才入选。"""
        if not self.grid_aligned:
            return None
        col, row = int(me.x / self.size), int(me.y / self.size)
        candidates = []
        for axis, grid in ((1, col), (2, row)):
            for line in range(grid - 1, grid + 3):
                wall = line * self.size
                own = me.x if axis == 1 else me.y
                other = enemy.x if axis == 1 else enemy.y
                if (own - wall) * (other - wall) <= 0 or abs(own - wall) > 122:
                    continue
                if laser:
                    # 对每面墙镜像射手，从反射段的方向比较目标机动造成的横向偏移。
                    origin = (2 * wall - me.x, me.y) if axis == 1 else (me.x, 2 * wall - me.y)
                    tx, ty = laser.aim_point(enemy, deadline, origin)
                else:
                    tx, ty = enemy.x, enemy.y
                    for _ in range(2):
                        mx, my = (2 * wall - tx, ty) if axis == 1 else (tx, 2 * wall - ty)
                        length = hypot(mx - me.x, my - me.y)
                        delay = max(0.0, (length - self.params.barrel_length) / speed)
                        tx, ty = self.predict(enemy, min(0.85, delay))
                mx, my = (2 * wall - tx, ty) if axis == 1 else (tx, 2 * wall - ty)
                length = hypot(mx - me.x, my - me.y)
                if length < 40 or length > (425 if laser else 310):
                    continue
                ux, uy = (mx - me.x) / length, (my - me.y) / length
                angle = atan2(uy, ux)
                path = trace_laser_beam(me.x, me.y, angle, self.walls, (), length, 1)
                if len(path.points) < 3:
                    continue
                cross_x, cross_y = path.points[1]
                if (abs((cross_x if axis == 1 else cross_y) - wall) > 0.001
                        or hypot(cross_x - me.x, cross_y - me.y) < self.params.barrel_length + 4):
                    continue
                if hypot(path.points[-1][0] - tx, path.points[-1][1] - ty) < 0.01:
                    # 躲在墙后的对手也要值得转炮，优先选择无需原地大转向的射线。
                    turn = abs(atan2(sin(angle - me.angle), cos(angle - me.angle)))
                    if turn < 0.95 or abs(enemy.speed) < 45:
                        candidates.append((length + 105 * turn, angle, length))
        return min(candidates, default=None)

    def step(self, pose, move, turn, dt, obstacles=()):
        x, y, angle, speed = pose
        p = self.params
        return step_tank_kinematics_inertial(
            x, y, angle, speed, move, turn, self.walls, self.width, self.height, dt,
            p.tank_radius, p.forward_speed, p.backward_speed, p.acceleration,
            p.deceleration, p.turn_speed, p.wall_slide_iterations, obstacles,
        )

    def obstacles(self, me, enemies, reach):
        radius = self.params.tank_radius
        return tuple(CircleTarget(t.id, t.x, t.y, radius) for t in enemies
                     if (t.x - me.x) ** 2 + (t.y - me.y) ** 2 <= reach * reach)
