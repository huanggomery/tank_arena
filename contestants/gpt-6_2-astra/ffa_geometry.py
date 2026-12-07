"""大乱斗的格网索引、墙面射线与连续碰撞预测。"""

from __future__ import annotations

from dataclasses import dataclass
from math import atan2, cos, floor, hypot, inf, sin

from arena_physics import (
    CircleTarget,
    step_tank_kinematics_inertial,
    trace_laser_beam,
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
        self.buckets = [[] for _ in self.centers]
        pad = max(params.tank_radius, params.bullet_hit_radius) + 2.0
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
            for row in range(max(0, floor((y1 - pad) / self.size)),
                             min(self.rows - 1, floor((y2 + pad) / self.size)) + 1):
                for col in range(max(0, floor((x1 - pad) / self.size)),
                                 min(self.cols - 1, floor((x2 + pad) / self.size)) + 1):
                    self.buckets[row * self.cols + col].append(wall)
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

    def _boundary(self, x, y, ux, uy, limit):
        """按穿过的格边找首撞。角点交给 SDK 处理 T 字路口与法线合并。"""
        size = self.size
        sx, sy = (1 if ux >= 0 else -1), (1 if uy >= 0 else -1)
        c = max(0, min(self.cols - 1, floor((x - sx * 1e-8) / size)))
        r = max(0, min(self.rows - 1, floor((y - sy * 1e-8) / size)))
        ix, iy = (1.0 / ux if abs(ux) > 1e-10 else 0.0), (1.0 / uy if abs(uy) > 1e-10 else 0.0)
        qx, qy = int(sx > 0), int(sy > 0)
        tx = ((c + qx) * size - x) * ix if ix else inf
        ty = ((r + qy) * size - y) * iy if iy else inf
        stepx, stepy = sx * size * ix, sy * size * iy
        while 0 <= c < self.cols and 0 <= r < self.rows:
            t = min(tx, ty)
            if t > limit + 1e-8:
                break
            if abs(tx - ty) < 0.002:
                return t, 0
            if tx < ty:
                if (c + qx, r) in self.vertical:
                    return max(0.0, tx), 1
                c += sx
                tx += stepx
            else:
                if (c, r + qy) in self.horizontal:
                    return max(0.0, ty), 2
                r += sy
                ty += stepy
        return limit, -1

    def points(self, x, y, ux, uy, distance, bounces):
        if self.grid_aligned:
            points = [(x, y)]
            for _ in range(bounces + 1):
                length, side = self._boundary(x, y, ux, uy, distance)
                if side == 0:
                    break
                x, y = x + ux * length, y + uy * length
                points.append((x, y))
                distance -= length
                if side == -1 or distance <= 1e-8:
                    return points
                if side == 1:
                    ux = -ux
                    x += 1e-4 if ux > 0 else -1e-4
                else:
                    uy = -uy
                    y += 1e-4 if uy > 0 else -1e-4
            else:
                return points
        # 角点只重算剩余射线，其前缀已经过确定的单面反射。
        used = len(points) - 1 if self.grid_aligned else 0
        tail = trace_laser_beam(x, y, atan2(uy, ux), self.walls,
                                max_length=distance, max_bounces=bounces - used)
        return points + list(tail.points[1:]) if self.grid_aligned else list(tail.points)

    def clear(self, x, y, tx, ty):
        distance = hypot(tx - x, ty - y)
        if distance < 1e-7:
            return True
        ux, uy = (tx - x) / distance, (ty - y) / distance
        if self.grid_aligned:
            length, side = self._boundary(x, y, ux, uy, distance)
            if side != 0:
                return length >= distance - 1e-5
        endpoint = trace_laser_beam(x, y, atan2(uy, ux), self.walls,
                                   max_length=distance, max_bounces=0)
        return endpoint.total_length >= distance - 1e-5

    def passage(self, x, y, tx, ty, margin):
        length = hypot(tx - x, ty - y)
        if length < 1e-7:
            return True
        ox, oy = (ty - y) * margin / length, (x - tx) * margin / length
        return (self.clear(x, y, tx, ty)
                and self.clear(x + ox, y + oy, tx + ox, ty + oy)
                and self.clear(x - ox, y - oy, tx - ox, ty - oy))

    def flights(self, x, y, vx, vy, duration, bounces, muzzle=0.0):
        speed = hypot(vx, vy)
        if speed < 1e-7 or duration <= 0:
            return []
        points = self.points(x, y, vx / speed, vy / speed, duration * speed + muzzle, bounces)
        flights = []
        start = -muzzle / speed
        for (ax, ay), (bx, by) in zip(points, points[1:]):
            length = hypot(bx - ax, by - ay)
            if length < 1e-8:
                continue
            end = start + length / speed
            ux, uy = (bx - ax) * speed / length, (by - ay) * speed / length
            if end >= 0:
                offset = max(0.0, -start)
                flights.append(Flight(start + offset, end, ax + offset * ux, ay + offset * uy, ux, uy))
            start = end
        return flights

    def predict(self, tank, time):
        dx, dy = cos(tank.angle) * tank.speed * time, sin(tank.angle) * tank.speed * time
        dist = hypot(dx, dy)
        if dist < 1e-6:
            return tank.x, tank.y
        gap = dist + self.params.tank_radius
        if self.grid_aligned:
            length, side = self._boundary(tank.x, tank.y, dx / dist, dy / dist, gap)
            if side == -1:
                return tank.x + dx, tank.y + dy
        else:
            length = trace_laser_beam(tank.x, tank.y, atan2(dy, dx), self.walls,
                                      max_length=gap, max_bounces=0).total_length
        scale = min(1.0, max(0.0, (length - self.params.tank_radius) / dist))
        return tank.x + dx * scale, tank.y + dy * scale

    def bank(self, me, enemy, speed, charge):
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
                length = 0.0
                tx, ty = enemy.x, enemy.y
                for _ in range(2):
                    mx, my = (2 * wall - tx, ty) if axis == 1 else (tx, 2 * wall - ty)
                    length = hypot(mx - me.x, my - me.y)
                    delay = charge or max(0.0, (length - self.params.barrel_length) / speed)
                    tx, ty = self.predict(enemy, min(0.85, delay))
                mx, my = (2 * wall - tx, ty) if axis == 1 else (tx, 2 * wall - ty)
                length = hypot(mx - me.x, my - me.y)
                if length < 40 or length > (425 if charge else 310):
                    continue
                ux, uy = (mx - me.x) / length, (my - me.y) / length
                travel, side = self._boundary(me.x, me.y, ux, uy, length)
                if side != axis or travel < self.params.barrel_length + 4:
                    continue
                cross_x, cross_y = me.x + travel * ux, me.y + travel * uy
                if abs((cross_x if axis == 1 else cross_y) - wall) > 0.001:
                    continue
                ax = cross_x + (1e-4 if own > wall else -1e-4) if axis == 1 else cross_x
                ay = cross_y + (1e-4 if own > wall else -1e-4) if axis == 2 else cross_y
                if self.clear(ax, ay, tx, ty):
                    angle = atan2(uy, ux)
                    # 躲在墙后的对手也要值得转炮，优先选择无需原地大转向的射线。
                    turn = abs(atan2(sin(angle - me.angle), cos(angle - me.angle)))
                    if turn < 0.95 or abs(enemy.speed) < 45:
                        candidates.append((length + 105 * turn, angle, length))
        return min(candidates, default=None)

    def step(self, pose, move, turn, dt, obstacles=()):
        x, y, angle, speed = pose
        p = self.params
        # 局部前推只需要起点与终点邻近的墙；跨格时合并两侧索引。
        heading = angle + turn * p.turn_speed * dt
        sign = speed if abs(speed) > p.acceleration * dt else move
        reach = max(abs(speed), p.forward_speed if move > 0 else p.backward_speed) * dt
        tx = x + cos(heading) * reach * (1 if sign >= 0 else -1)
        ty = y + sin(heading) * reach * (1 if sign >= 0 else -1)
        first, last = self.cell(x, y), self.cell(tx, ty)
        walls = self.buckets[first]
        if first != last:
            walls = (*walls, *self.buckets[last])
        return step_tank_kinematics_inertial(
            x, y, angle, speed, move, turn, walls, self.width, self.height, dt,
            p.tank_radius, p.forward_speed, p.backward_speed, p.acceleration,
            p.deceleration, p.turn_speed, p.wall_slide_iterations, obstacles,
        )

    def obstacles(self, me, enemies, reach):
        radius = self.params.tank_radius
        return tuple(CircleTarget(t.id, t.x, t.y, radius) for t in enemies
                     if (t.x - me.x) ** 2 + (t.y - me.y) ** 2 <= reach * reach)
