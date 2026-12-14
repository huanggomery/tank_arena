"""大乱斗策略入口。每帧先保证可撤离和避弹，再选择射击与道具。"""

from __future__ import annotations

from heapq import heappop, heappush
from math import atan2, ceil, cos, floor, hypot, inf, radians, sin
from time import perf_counter
from typing import Any

from arena_physics import CircleTarget, trace_laser_beam, trace_muzzle_spawn
from ffa_geometry import Arena, Flight
from game_params import DEFAULT_PARAMS, GameParams
from laser_tactics import LaserAim, LaserSegment, charge_frames
from shared import wrap_angle
from tank_arena_sdk import Action, BaseBot, Observation


# 滚动避弹只在标称动作可能受击时展开，限制密集弹幕下的求解规模。
LOOKAHEAD = 0.42
FLIGHT_HORIZON = 0.65
# 保留沙箱调度和生成动作的余量。超预算时沿用已完成的安全性比较。
DECISION_BUDGET = 0.0045
# 时间预留给至少一次完整的避让评估。候选之间检查时钟，避免中途截断一条轨迹。
EVASION_RESERVE = 0.0015
CONTROLS = ((1, 0), (1, -1), (1, 1), (-1, 0), (-1, -1), (-1, 1), (0, 0), (0, -1), (0, 1))


class Gpt62AstraFreeForAllBot(BaseBot):
    """用可达路径抢位置，以相对运动预测交战。"""

    name = "gpt-6_2-astra"

    def __init__(self) -> None:
        self.on_round_start({}, {})

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        self.params = GameParams.from_round_config(config) if config else DEFAULT_PARAMS
        self.arena: Arena | None = None
        self.layout = None
        self.zones = None
        self.route_key = None
        self.goal = None
        self.route = []
        self.danger = set()
        self.warning = set()
        self.escape = False
        self.rally = False
        self.safe_cells = []
        self.depth = []
        self.progress = None
        self.blocked_edge = None
        self.detour = None
        self.cover_plan = None
        self.cover_scan_tick = 0

    def _refresh(self, obs):
        layout = (obs.final_showdown, len(obs.walls))
        if self.arena is None or layout != self.layout:
            self.arena = Arena(obs.map_info, obs.walls, self.params)
            self.cover_plan = None
            self.cover_scan_tick = 0
            self.layout = layout
            self.route_key = None
            self.zones = None
            self.blocked_edge = None
            self.detour = None
        cols = self.arena.cols
        zones = (len(obs.hazard_cells), len(obs.warning_cells), obs.safe_center)
        if zones != self.zones:
            self.danger = {r * cols + c for c, r in obs.hazard_cells}
            self.warning = {r * cols + c for c, r in obs.warning_cells}
            unsafe = self.danger | self.warning
            arena = self.arena
            self.safe_cells = [i for i in range(len(arena.centers)) if i not in unsafe]
            # 按安全区图上的步数衡量纵深。扣毒边缘与长死胡同需要提前撤离。
            self.depth = [0] * len(arena.centers)
            frontier = list(unsafe)
            for cell in frontier:
                for nxt in arena.edges[cell]:
                    if nxt not in unsafe and self.depth[nxt] == 0:
                        self.depth[nxt] = self.depth[cell] + 1
                        frontier.append(nxt)
            self.zones = zones
            self.route_key = None

    def _routes(self, source, traffic, blocked):
        arena = self.arena
        costs = [inf] * len(arena.centers)
        parents = [-1] * len(costs)
        costs[source] = 0.0
        queue = [(0.0, source)]
        while queue:
            cost, cur = heappop(queue)
            if cost != costs[cur]:
                continue
            for nxt in arena.edges[cur]:
                # 预警区可以借道，但路线尽量提早进入安全区，降低下次缩圈的撤离压力。
                toll = 44 if nxt in self.danger else (1.4 if nxt in self.warning else 0.0)
                cand = cost + 1.0 + toll + traffic.get(nxt, 0.0)
                if blocked is not None and blocked == (cur, nxt):
                    cand += 5.0
                if cand < costs[nxt]:
                    costs[nxt], parents[nxt] = cand, cur
                    heappush(queue, (cand, nxt))
        return costs, parents

    def _navigation(self, obs, cell, enemies):
        arena, me = self.arena, obs.self_tank
        tick = obs.match.tick
        old_source = self.route_key[0] if self.route_key else None
        if old_source == cell and tick - self.route_key[1] < 16 and self.route:
            return self._waypoint(me, cell)
        self.route_key = (cell, tick)
        p = self.params
        here_x, here_y = arena.centers[cell]
        sx, sy = obs.safe_center
        center = (sy * arena.cols + sx) if 0 <= sx < arena.cols and 0 <= sy < arena.rows else cell
        cx, cy = arena.centers[center]
        self.escape = cell in self.danger or cell in self.warning
        sweeping = obs.match.time_left <= p.ffa_flood_window_sec + 9.0 and not obs.final_showdown
        traffic = {}
        if len(enemies) >= 3 and not sweeping:
            # 只对附近即将进入的路口计费。能被多方同时看到的入口容易在转弯时受击。
            for nxt in arena.edges[cell]:
                x, y = arena.centers[nxt]
                risks = []
                for t in enemies:
                    d = hypot(x - t.x, y - t.y)
                    if d < 290 and arena.clear(t.x, t.y, x, y):
                        facing = cos(atan2(y - t.y, x - t.x) - t.angle)
                        risks.append(max(0.0, facing) * max(0.0, 1.0 - d / 340))
                if risks:
                    traffic[nxt] = 1.2 * max(risks) + 1.7 * (len(risks) - 1)
        if sweeping:
            for t in enemies:
                occupied = arena.cell(t.x, t.y)
                if occupied != cell:
                    traffic[occupied] = traffic.get(occupied, 0.0) + (1.0 if abs(t.speed) < 35 else 0.5)
        blocked = self.blocked_edge[:2] if self.blocked_edge and tick < self.blocked_edge[2] else None
        costs, parents = self._routes(cell, traffic, blocked)
        available = [i for i in self.safe_cells if costs[i] < inf]
        best = cell
        point = (here_x, here_y)
        self.rally = False
        if self.escape and available:
            # 第一优先级是最小撤离代价，尤其在当前格已经开始扣血时。
            best = min(available, key=lambda i: costs[i] + 0.12 * hypot(arena.centers[i][0] - cx,
                                                                         arena.centers[i][1] - cy) / arena.size
                       - 0.30 * min(3, self.depth[i]))
            point = arena.centers[best]
        elif sweeping and available:
            # 把两波之间的时间用于向安全腹地转点，避免在下一次预警才跑完整段迷宫。
            def shelter(i):
                x, y = arena.centers[i]
                return (0.55 * costs[i] + 0.95 * hypot(x - cx, y - cy) / arena.size
                        - 0.65 * min(4, self.depth[i]) + 0.45 * traffic.get(i, 0.0))

            best = min(available, key=shelter)
            point = arena.centers[best]
            self.rally = best != cell
        elif enemies:
            def approach(t):
                distance = hypot(t.x - me.x, t.y - me.y)
                cost = costs[arena.cell(t.x, t.y)] + 0.24 * distance / arena.size
                if len(enemies) >= 3:
                    # 多人局优先从侧面进入交战，避开多个对手可以同时覆盖的入口。
                    facing = cos(atan2(me.y - t.y, me.x - t.x) - t.angle)
                    crowd = sum(o.id != t.id and hypot(o.x - t.x, o.y - t.y) < 190 for o in enemies)
                    cost += 1.5 * max(0.0, facing) + 1.15 * crowd
                return cost

            pursuit = min([t for t in enemies if not t.invuln] or enemies, key=approach)
            best = arena.cell(pursuit.x, pursuit.y)
            point = (pursuit.x, pursuit.y)
            priority = costs[best] - 0.35
            if best in self.warning or best in self.danger or costs[best] == inf:
                best = min(available, key=lambda i: 0.55 * costs[i] + hypot(arena.centers[i][0] - cx,
                                                                            arena.centers[i][1] - cy) / arena.size,
                           default=cell)
                point = arena.centers[best]
                priority = costs[best] + 1.9
            held = me.held_item.id if me.held_item else None
            busy = len(enemies) >= 3
            # 对手在蓄力期间可移动超过一个车身时，少为激光绕路；多人近战优先保留护盾。
            travel = (1 + charge_frames(p.laser_charge_duration, p.dt)) * p.dt * p.forward_speed
            laser_value = (6.4 if busy else 3.1) * min(1.0, 2 * p.tank_radius / max(1.0, travel))
            item_bonus = {"shield": 6.5 if busy else 3.4, "laser": laser_value, "shotgun": 1.8}
            for power in obs.powerups:
                i = arena.cell(power.x, power.y)
                if i in self.danger or i in self.warning:
                    continue
                value = costs[i] - item_bonus.get(power.item_type, 0.0)
                if held is not None:
                    if item_bonus.get(held, 0.0) >= item_bonus.get(power.item_type, 0.0):
                        continue
                    value += item_bonus.get(held, 0.0) + 0.4
                if value < priority and costs[i] < 9:
                    best, point, priority = i, (power.x, power.y), value
        if costs[best] == inf:
            best, point = cell, (here_x, here_y)
        route = [best]
        while route[-1] != cell and parents[route[-1]] >= 0:
            route.append(parents[route[-1]])
        self.route = route[::-1]
        self.goal = point
        return self._waypoint(me, cell)

    def _detour(self, me, waypoint, enemies, tick):
        """让出门洞中线，从坦克侧面通过；候选点仍须保留墙壁间隙。"""
        x, y = waypoint
        dx, dy = x - me.x, y - me.y
        length = hypot(dx, dy)
        if length < 14:
            return waypoint
        ux, uy = dx / length, dy / length
        sep = self.params.tank_min_separation + 4.0
        blocked = []
        for enemy in enemies:
            tx, ty = enemy.x - me.x, enemy.y - me.y
            forward, side = tx * ux + ty * uy, tx * uy - ty * ux
            if 0 < forward < min(83.0, length + 11) and abs(side) < sep:
                blocked.append((forward, enemy))
        if not blocked:
            self.detour = None
            return waypoint
        _, enemy = min(blocked, key=lambda pair: pair[0])
        arena = self.arena
        margin = self.params.tank_radius + 1.0
        if self.detour and self.detour[0] == enemy.id and tick < self.detour[3]:
            _, hx, hy, _ = self.detour
            if hypot(hx - me.x, hy - me.y) > 13 and arena.passage(me.x, me.y, hx, hy, margin):
                return hx, hy
        options = []
        for side in (1, -1):
            for offset in (sep + 5.0, sep + 15.0):
                hx, hy = enemy.x + side * uy * offset, enemy.y - side * ux * offset
                if hypot(hx - me.x, hy - me.y) < 17:
                    # 已经让到对手侧面时把路点向前移，避免两辆坦克同时在让行点停车。
                    hx += ux * 28.0
                    hy += uy * 28.0
                if not arena.passage(me.x, me.y, hx, hy, margin):
                    continue
                if arena.cell(hx, hy) in self.danger:
                    continue
                if any((t.x - hx) ** 2 + (t.y - hy) ** 2 < sep * sep for t in enemies):
                    continue
                # 首段也需要绕到圆外，避免目标点安全却沿途一直顶住另一辆坦克。
                sx, sy = hx - me.x, hy - me.y
                q = max(0.0, min(1.0, ((enemy.x - me.x) * sx + (enemy.y - me.y) * sy) / (sx * sx + sy * sy)))
                clearance = hypot(enemy.x - me.x - q * sx, enemy.y - me.y - q * sy)
                score = clearance - 0.20 * hypot(x - hx, y - hy) + (2.0 if side == 1 else 0.0)
                options.append((score, hx, hy))
        if options:
            _, hx, hy = max(options)
            self.detour = (enemy.id, hx, hy, tick + 16)
            return hx, hy
        self.detour = None
        return waypoint

    def _track_progress(self, obs, cell, me, enemies):
        """门洞长时间没有位移时暂时降低该格边的通行优先级。"""
        tick = obs.match.tick
        if self.progress is None:
            self.progress = (tick, me.x, me.y)
            return False
        since, x, y = self.progress
        if tick - since < 66:
            return False
        self.progress = (tick, me.x, me.y)
        if (len(self.route) < 2 or self.route[0] != cell or hypot(x - me.x, y - me.y) > 33
                or not any((t.x - me.x) ** 2 + (t.y - me.y) ** 2 < 95 ** 2 for t in enemies)):
            return False
        self.blocked_edge = (cell, self.route[1], tick + 110)
        self.route_key = None
        return True

    def _waypoint(self, me, cell):
        arena = self.arena
        margin = self.params.tank_radius + 3.0
        if len(self.route) == 1:
            return self.goal if arena.passage(me.x, me.y, *self.goal, margin) else arena.centers[cell]
        first = self.route[1]
        x, y = arena.centers[cell]
        nx, ny = arena.centers[first]
        gate = ((x + nx) * 0.5, (y + ny) * 0.5)
        # 只沿同一条走廊拉长路点。直线拐角可能擦过墙端或切入毒格。
        for i in range(min(3, len(self.route) - 1), 0, -1):
            dest = self.route[i]
            if dest != cell + (first - cell) * i:
                continue
            tx, ty = arena.centers[dest]
            if arena.passage(me.x, me.y, tx, ty, margin):
                return tx, ty
        before_gate = (gate[0] + (x - nx) * 0.20, gate[1] + (y - ny) * 0.20)
        if self.escape or self.rally:
            # 贴着门框时先对准门洞。到门洞的线畅通，不能推出直达下一格中心也畅通。
            if hypot(me.x - gate[0], me.y - gate[1]) < 13:
                return nx, ny
            beyond_gate = (gate[0] + (nx - x) * 0.16, gate[1] + (ny - y) * 0.16)
            if arena.passage(me.x, me.y, *beyond_gate, margin):
                return beyond_gate
            if arena.passage(me.x, me.y, *gate, margin):
                return gate
            return before_gate if arena.passage(me.x, me.y, *before_gate, margin) else (x, y)
        if hypot(me.x - before_gate[0], me.y - before_gate[1]) < 11 or arena.passage(me.x, me.y, *gate, margin):
            return nx, ny
        return before_gate if arena.passage(me.x, me.y, *before_gate, margin) else (x, y)

    def _visible(self, me, enemies, speed, laser, deadline):
        arena = self.arena
        candidates = []
        for enemy in enemies:
            if perf_counter() >= deadline:
                break
            if enemy.invuln or (laser and any(b.id == "shield" and b.stacks > 0 for b in enemy.buffs)):
                continue
            dist = hypot(enemy.x - me.x, enemy.y - me.y)
            if dist > (arena.size * self.params.laser_max_length_cells if laser else 395):
                continue
            direct = arena.clear(me.x, me.y, enemy.x, enemy.y)
            if not direct and (abs(enemy.speed) < 60 or dist > 195):
                continue
            if laser:
                tx, ty = arena.predict(enemy, laser.duration)
            else:
                _, tx, ty = self._intercept(me.x, me.y, enemy, speed)
            if not arena.clear(me.x, me.y, tx, ty):
                if not direct:
                    continue
                tx, ty = enemy.x, enemy.y
            angle = atan2(ty - me.y, tx - me.x)
            diff = wrap_angle(angle - me.angle)
            shielded = any(b.id == "shield" and b.stacks > 0 for b in enemy.buffs)
            # 对手正穿过门口时提前转向预计暴露的位置，已露出的目标优先。
            score = dist + 75 * abs(diff) + 100 * (shielded or enemy.invuln) + (0 if direct else 65)
            candidates.append((score, enemy, angle, dist))
        if candidates:
            score, enemy, angle, dist = min(candidates, key=lambda row: row[0])
            if laser:
                tx, ty = laser.aim_point(enemy, deadline)
                if arena.clear(me.x, me.y, tx, ty):
                    angle = atan2(ty - me.y, tx - me.x)
            return score, enemy, angle, dist
        if self.escape or self.rally:
            return None
        # 只采用顺手可打的反射角，保留原有的出门时机与接敌速度。
        if laser or me.ammo > 2:
            for enemy in enemies:
                if perf_counter() >= deadline:
                    break
                if enemy.invuln or (enemy.x - me.x) ** 2 + (enemy.y - me.y) ** 2 > 190 ** 2:
                    continue
                bank = arena.bank(me, enemy, speed, laser, deadline)
                if bank:
                    score, angle, dist = bank
                    turn = abs(wrap_angle(angle - me.angle))
                    if turn < 0.14 and (laser or self._shot(me, (me.x, me.y, angle, me.speed), enemy, speed, False, deadline)):
                        candidates.append((score, enemy, angle, dist))
        return min(candidates, key=lambda row: row[0], default=None)

    def _covered_target(self, me, enemies, speed, tick, deadline):
        """展开格墙镜像找掩体后的交点，所有候选仍以真实墙面上的弹道为准。"""
        arena, p = self.arena, self.params
        if not arena.grid_aligned or me.ammo < 3 or self.escape or self.rally or perf_counter() >= deadline:
            return None
        if tick < self.cover_scan_tick:
            if self.cover_plan:
                target_id, ox, oy, ex, ey, angle, length = self.cover_plan
                for t in enemies:
                    if (t.id == target_id and not t.invuln and hypot(t.x - ex, t.y - ey) < 13
                            and hypot(me.x - ox, me.y - oy) < 9):
                        return length, t, angle, length
            return None
        self.cover_plan = None
        self.cover_scan_tick = tick + 6
        limit = min(speed + p.barrel_length, 3.5 * arena.size)
        near = [t for t in enemies if not t.invuln and hypot(t.x - me.x, t.y - me.y) < limit]
        if not near:
            return None
        enemy = min(near, key=lambda t: hypot(t.x - me.x, t.y - me.y))
        # 每次反射只翻转一个坐标。连续翻转后的坐标为 ±原坐标 + 2 × 格长 × 整数。
        # 枚举射程内的镜像即可覆盖水平、垂直以及多次反射，无需枚举整张地图的墙序列。
        period = 2 * arena.size
        def images(origin, target):
            for sign in (-1, 1):
                first = ceil((origin - limit - sign * target) / period)
                last = floor((origin + limit - sign * target) / period)
                for k in range(first, last + 1):
                    yield sign, k * period

        choices = []
        ys = tuple(images(me.y, enemy.y))
        for sx, ox in images(me.x, enemy.x):
            for sy, oy in ys:
                if perf_counter() >= deadline:
                    return None
                if (sx, ox, sy, oy) == (1, 0, 1, 0):
                    continue
                dx, dy = sx * enemy.x + ox - me.x, sy * enemy.y + oy - me.y
                length = hypot(dx, dy)
                if length > limit or length < p.barrel_length:
                    continue
                tx, ty = arena.predict(enemy, (length - p.barrel_length) / speed)
                dx, dy = sx * tx + ox - me.x, sy * ty + oy - me.y
                angle = atan2(dy, dx)
                turn = abs(wrap_angle(angle - me.angle))
                length = hypot(dx, dy)
                if turn < 1.05 and length <= limit:
                    choices.append((length + 110 * turn, angle, length))
        shotgun = bool(me.active_weapon and me.active_weapon.id == "shotgun")
        for _, angle, length in sorted(choices):
            if perf_counter() >= deadline:
                break
            if self._shot(me, (me.x, me.y, angle, me.speed), enemy, speed, shotgun, deadline):
                self.cover_plan = enemy.id, me.x, me.y, enemy.x, enemy.y, angle, length
                return length, enemy, angle, length
        return None

    def _drive(self, me, waypoint, visible):
        tx, ty = waypoint
        dx, dy = tx - me.x, ty - me.y
        distance = hypot(dx, dy)
        diff = wrap_angle(atan2(dy, dx) - me.angle) if distance > 0.01 else 0.0
        turn_step = self.params.turn_speed * self.params.dt
        if visible and not self.escape:
            _, enemy, aim, dist = visible
            diff = wrap_angle(aim - me.angle)
            facing = abs(wrap_angle(atan2(me.y - enemy.y, me.x - enemy.x) - enemy.angle))
            # 正面对射时，敌弹在我方首发命中前也能出膛。把减速和转出弹道的时间计入接敌距离。
            p = self.params
            closing_range = p.barrel_length + p.bullet_hit_radius + LOOKAHEAD * (p.bullet_speed + max(0.0, me.speed))
            if facing < 0.45 and dist < closing_range and abs(diff) < 0.8:
                move = -1
            elif dist < 85 and facing < 1.0:
                move = -1 if abs(diff) < 0.8 else 0
            elif abs(diff) < 0.64 and dist > 52:
                move = 1
            else:
                move = 0
        else:
            move = int(distance > 7 and abs(diff) < (0.75 if abs(me.speed) < 80 else 0.58))
        turn = (1 if diff > 0 else -1) if abs(diff) > turn_step * 0.54 else 0
        # 对准路点或目标后会停止转向。把剩余转角传给避让预测，避免把一次微调当成持续转弯。
        return (move, turn), max(1, round(abs(diff) / turn_step))

    def _incoming(self, obs, me, enemies, deadline, speed, laser):
        arena, p = self.arena, self.params
        threats = []
        beams = []
        previews = []
        nearby = []
        complete = True
        margin = p.bullet_hit_radius + 4.0
        for foe in enemies:
            weapon = foe.active_weapon
            charging = weapon and weapon.id == "laser" and weapon.charge_timer > 0
            if not charging and not (foe.held_item and foe.held_item.id == "laser"):
                continue
            frames = (charge_frames(weapon.charge_timer, p.dt) if charging else
                      1 + charge_frames(p.laser_charge_duration, p.dt))
            when = frames * p.dt
            if when > FLIGHT_HORIZON:
                continue
            path = trace_laser_beam(foe.x, foe.y, foe.angle, arena.walls, (),
                                    arena.size * p.laser_max_length_cells, p.laser_max_bounces)
            reach = p.tank_radius + 4 + (max(p.forward_speed, p.backward_speed) * when if charging else 0)
            for a, b in zip(path.points, path.points[1:]):
                segment = LaserSegment(when, *a, *b)
                gap, _, _ = segment.closest(me.x, me.y)
                if gap <= reach * reach:
                    # 已锁定的每一段都参与避让；未按键的指向只参与预判和停驻安全检查。
                    (beams if charging else previews).append((segment, when, gap, when))
        for b in obs.bullets:
            if b.owner_id == me.id and not p.self_damage_enabled:
                continue
            horizon = min(FLIGHT_HORIZON, p.bullet_lifetime - b.age)
            if horizon <= 0:
                continue
            distance = hypot(b.x - me.x, b.y - me.y)
            closing = p.forward_speed + hypot(b.vx, b.vy)
            if distance <= closing * horizon + margin:
                nearby.append(((distance - margin) / closing, horizon, b))
        nearby.sort(key=lambda row: row[0])
        for _, horizon, b in nearby:
            if perf_counter() >= deadline - EVASION_RESERVE:
                complete = False
                break
            own = b.owner_id == me.id
            grace = max(0.0, p.self_damage_grace - b.age) if own and b.bounces_left == p.bullet_max_bounces else 0.0
            for i, leg in enumerate(arena.flights(b.x, b.y, b.vx, b.vy, horizon, b.bounces_left)):
                start = grace if i == 0 else 0.0
                # 原地最近点未必是行驶中最近点，先按随时间扩张的可达区域删去无关段。
                if leg.can_reach(start, horizon, me.x, me.y, p.forward_speed, margin + 3):
                    gap, time = leg.clearance(start, horizon, me.x, me.y)
                    threats.append((leg, start, gap, time))
        # 预判可能从侧面进入的近距离对手。先处理真实轨迹，预判只用于仍可安全执行的动作。
        for foe in enemies:
            if self.escape:
                break
            if perf_counter() >= deadline - EVASION_RESERVE:
                complete = False
                break
            if foe.active_weapon and foe.active_weapon.id == "laser" and foe.active_weapon.charge_timer > 0:
                continue
            if hypot(foe.x - me.x, foe.y - me.y) > 215:
                continue
            dx, dy = me.x - foe.x, me.y - foe.y
            ux, uy = cos(foe.angle), sin(foe.angle)
            # 敌方可能瞄着我们将要驶入的位置；双方都能开火时也需要预判这一发。
            if dx * ux + dy * uy > 0 and abs(dx * uy - dy * ux) < margin + LOOKAHEAD * p.forward_speed:
                # 用对手刚射出的弹龄估计下次最早开火时间，正面对射时给侧移留出提前量。
                age = min((b.age for b in obs.bullets if b.owner_id == foe.id), default=p.fire_cooldown)
                delay = max(2 * p.dt, p.fire_cooldown - age)
                for leg in arena.flights(foe.x, foe.y, ux * speed, uy * speed, LOOKAHEAD - delay, 0, p.barrel_length):
                    projected = Flight(leg.start + delay, leg.end + delay, leg.x, leg.y, leg.vx, leg.vy)
                    gap, when = projected.clearance(delay, LOOKAHEAD, me.x, me.y)
                    if projected.can_reach(delay, LOOKAHEAD, me.x, me.y, p.forward_speed, margin):
                        previews.append((projected, delay, gap, when))
        threats.sort(key=lambda row: row[2] * 0.00024 + row[3])
        # 停驻时再留两帧起步余量，检查截断前的全部来弹和对方已瞄准的近射。
        lock_safe = bool(laser and complete and laser.duration + 2 * p.dt <= FLIGHT_HORIZON
                         and self._safe_to_stop(me, laser.duration + 2 * p.dt, threats + beams + previews))
        return beams + threats[:18], previews, lock_safe

    def _safe_to_stop(self, me, until, threats):
        for leg, grace, _, _ in threats:
            if grace > until or leg.start > until:
                continue
            if isinstance(leg, LaserSegment):
                gap, x, y = leg.closest(me.x, me.y)
                radius = self.params.tank_radius
            else:
                gap, when = leg.clearance(grace, until, me.x, me.y)
                x, y = leg.x + leg.vx * (when - leg.start), leg.y + leg.vy * (when - leg.start)
                radius = self.params.bullet_hit_radius
            if gap <= (radius + 2) ** 2 and self.arena.clear(x, y, me.x, me.y):
                return False
        return True

    def _evaluate(self, pose, action, threats, obstacles, follow=None, turn_frames=15):
        """以实际帧长推进惯性和碰撞，每三帧内用相对运动求最近点。"""
        p, arena = self.params, self.arena
        x, y, _, _ = pose
        t, clearance, first_hit = 0.0, 1000.0, inf
        move, turn = action
        horizon = max(leg.end for leg, _, _, _ in threats)
        # 第二段从第 9 帧开始，最多再转 15 帧。直接放大 dt 会高估刚起步时的位移。
        stop_turn = turn_frames if follow is None else 24
        for frame in range(0, ceil(FLIGHT_HORIZON / p.dt), 3):
            if frame == 9 and follow is not None:
                move, turn = follow
            if frame >= stop_turn:
                turn = 0
            for _ in range(3):
                pose = arena.step(pose, move, turn, p.dt, obstacles)
            nx, ny = pose[:2]
            end = t + 3 * p.dt
            vx, vy = (nx - x) / (end - t), (ny - y) / (end - t)
            for leg, grace, _, _ in threats:
                if leg.end < t - 1e-9 or leg.start > end + 1e-9 or grace > end + 1e-9:
                    continue
                if isinstance(leg, LaserSegment):
                    when = leg.start
                    tx, ty = x + vx * (when - t), y + vy * (when - t)
                    gap, bx, by = leg.closest(tx, ty)
                    # 将光束净距换算到与子弹相同的评分刻度，激光命中半径仅为车身半径。
                    gap *= (p.bullet_hit_radius / p.tank_radius) ** 2
                else:
                    start = max(t, grace)
                    gap, when = leg.clearance(start, end, x + vx * (start - t), y + vy * (start - t), vx, vy)
                    tx, ty = x + vx * (when - t), y + vy * (when - t)
                    bx = leg.x + leg.vx * (when - leg.start)
                    by = leg.y + leg.vy * (when - leg.start)
                if gap < clearance and gap < (p.bullet_hit_radius + 9.0) ** 2:
                    if arena.clear(bx, by, tx, ty):
                        clearance = gap
                        if gap < (p.bullet_hit_radius + 1.5) ** 2:
                            first_hit = min(first_hit, when)
            x, y, t = nx, ny, end
            if t >= horizon - 1e-8:
                break
        return clearance, first_hit, pose

    def _maneuver(self, me, action, waypoint, threats, obstacles, deadline, turn_frames):
        if not threats:
            return action, inf
        p = self.params
        pose = (me.x, me.y, me.angle, me.speed)
        nominal = self._evaluate(pose, action, threats, obstacles, turn_frames=turn_frames)
        if nominal[0] >= (p.bullet_hit_radius + 5) ** 2:
            return action, inf
        already_in_poison = self.arena.cell(me.x, me.y) in self.danger

        def value(candidate, result):
            gap, hit, end = result
            nx, ny = end[:2]
            score = min(gap, 780.0) * 0.045
            score -= hypot(waypoint[0] - nx, waypoint[1] - ny) * (0.45 if self.escape else 0.13)
            if candidate == action:
                score += 4.0
            if hit < inf:
                score -= 170.0 - 115.0 * hit
            if self.danger and self.arena.cell(nx, ny) in self.danger:
                score -= 150.0 if already_in_poison else 55.0
            return score

        results = [(value(action, nominal), action, nominal[1])]
        for candidate in CONTROLS:
            if perf_counter() >= deadline:
                break
            # 一次微调和持续转向可以有相同的第一帧，但后续可达位置不同。
            if candidate != action or (action[1] and turn_frames != 15):
                result = self._evaluate(pose, candidate, threats, obstacles)
                results.append((value(candidate, result), candidate, result[1]))
        best, chosen, hit = max(results)
        # 首选路线仍可能受击时，允许先避让再加速或反向。下一帧按新观测重新选取首段。
        if hit < inf:
            for _, candidate, _ in sorted(results, reverse=True)[:3]:
                for follow in ((1, -1), (1, 1), (-1, -1), (-1, 1), (0, 0)):
                    if perf_counter() >= deadline:
                        return chosen, hit
                    result = self._evaluate(pose, candidate, threats, obstacles, follow)
                    score = value(candidate, result)
                    if score > best:
                        best, chosen, hit = score, candidate, result[1]
        return chosen, hit

    def _intercept(self, x, y, enemy, speed):
        """用预测位置重新估计飞行时间，减少迎面接近和横穿路口时的提前量误差。"""
        barrel = self.params.barrel_length
        delay = (hypot(enemy.x - x, enemy.y - y) - barrel) / speed
        for iteration in range(3):
            delay = max(0.04, min(1.05, delay))
            tx, ty = self.arena.predict(enemy, delay)
            adjusted = (hypot(tx - x, ty - y) - barrel) / speed
            if iteration == 2 or abs(delay - adjusted) < self.params.dt:
                break
            delay = adjusted
        return delay, tx, ty

    def _shot(self, me, pose, enemy, speed, shotgun, deadline):
        p, arena = self.params, self.arena
        x, y, angle, self_speed = pose
        target_time, tx, ty = self._intercept(x, y, enemy, speed)
        target = CircleTarget(enemy.id, enemy.x, enemy.y, p.tank_radius)
        evx, evy = (tx - enemy.x) / target_time, (ty - enemy.y) / target_time
        if shotgun and p.shotgun_pellet_count > 1:
            half = radians(p.shotgun_spread_angle_deg) * 0.5
            offsets = [half * (2 * i / (p.shotgun_pellet_count - 1) - 1) for i in range(p.shotgun_pellet_count)]
        else:
            offsets = (0.0,)
        useful = False
        for offset in offsets:
            if perf_counter() >= deadline:
                return False
            ux, uy = cos(angle + offset), sin(angle + offset)
            # 贴身命中在当帧结算，出膛反弹则可能直接自伤。每颗散射弹都要单独判定。
            spawn = trace_muzzle_spawn(x, y, angle + offset, p.barrel_length, speed, p.bullet_max_bounces,
                                        arena.walls, (target,), p.bullet_radius, p.ccd_max_substeps)
            if spawn.hit_target_id == enemy.id and not spawn.bounce_count:
                useful = True
                continue
            if spawn.destroyed or spawn.bounce_count:
                return False
            legs = arena.flights(spawn.x, spawn.y, spawn.vx, spawn.vy, p.bullet_lifetime, spawn.bounces_left)
            first_target = inf
            for i, leg in enumerate(legs):
                if leg.start <= 1.04:
                    gap, when = leg.clearance(0.0, 1.04, enemy.x, enemy.y, evx, evy)
                    if gap < (p.bullet_hit_radius - 2.0) ** 2:
                        tx, ty = enemy.x + evx * when, enemy.y + evy * when
                        bx, by = leg.x + leg.vx * (when - leg.start), leg.y + leg.vy * (when - leg.start)
                        if arena.clear(bx, by, tx, ty):
                            first_target = min(first_target, when)
                # 霰弹的边弹可能擦过正在转向的对手。把短时间内的折返也纳入自伤检查，
                # 只有近身即将命中时，才允许在目标处截断这颗弹丸的后续轨迹。
                check_until = max(0.55, first_target) if shotgun and first_target > 0.1 else first_target
                if p.self_damage_enabled and i and leg.start < check_until:
                    gap, _ = leg.clearance(0.0, check_until, x, y)
                    if gap <= (p.bullet_hit_radius + 3) ** 2:
                        return False
                    gap, _ = leg.clearance(0.0, min(0.55, check_until), x, y, cos(angle) * self_speed, sin(angle) * self_speed)
                    if gap <= (p.bullet_hit_radius + 4) ** 2:
                        return False
                if (p.self_damage_enabled and i and first_target > 0.22 and self_speed > 65
                        and leg.start < 2.25 and ux * leg.vx + uy * leg.vy < -0.84 * speed):
                    # 长直巷里的回头弹可以在两秒后追上正在推进的坦克；即使预测会先击中敌人，也给躲开的敌方留出余量。
                    travel = max(self_speed, 0.78 * p.forward_speed)
                    vx, vy = cos(angle) * travel, sin(angle) * travel
                    gap, when = leg.clearance(0.0, 2.25, x, y, vx, vy)
                    if gap < (p.bullet_hit_radius + 14) ** 2 and arena.passage(x, y, x + vx * when, y + vy * when, p.tank_radius):
                        return False
            useful |= first_target < inf
        return useful

    def act(self, obs: Observation) -> Action:
        deadline = perf_counter() + DECISION_BUDGET
        me = obs.self_tank
        if not me.alive:
            return Action()
        if me.active_weapon and me.active_weapon.id == "laser" and me.active_weapon.charge_timer > 0:
            return Action()
        self._refresh(obs)
        p, arena = self.params, self.arena
        enemies = [t for t in obs.tanks if t.alive and (t.team_id is None or t.team_id != me.team_id)]
        cell = arena.cell(me.x, me.y)
        waypoint = self._navigation(obs, cell, enemies)
        if self.escape or self.rally:
            if self._track_progress(obs, cell, me, enemies):
                waypoint = self._navigation(obs, cell, enemies)
            waypoint = self._detour(me, waypoint, enemies, obs.match.tick)
        else:
            self.progress = None
        held = me.held_item.id if me.held_item else None
        speed = p.bullet_speed * (p.ffa_final_showdown_bullet_speed_mult if obs.final_showdown else 1.0)
        laser = LaserAim(arena, me, enemies) if held == "laser" and not (self.escape or self.rally) else None
        visible = self._visible(me, enemies, speed, laser, deadline - EVASION_RESERVE)
        if laser and visible is None:
            # 护盾或掩体挡住激光时，仍允许用普通弹破盾和压制。
            visible = self._visible(me, enemies, speed, None, deadline - EVASION_RESERVE)
        covered = None
        # 六名以上对手仍存活时，继续抢占路口，保留移动中顺手可打的反弹。
        if visible is None and held != "laser" and len(enemies) <= 5:
            # 为实际来弹的避让保留大部分帧预算；没找到射线时继续原路线。
            scan_deadline = min(deadline - 0.002, perf_counter() + 0.0008)
            covered = self._covered_target(me, enemies, speed, obs.match.tick, scan_deadline)
            visible = covered
        engaging = visible if not self.rally or (visible and visible[3] < 100 and self.depth[cell] >= 2) else None
        action, turn_frames = self._drive(me, waypoint, engaging)
        if covered:
            # 镜像角以当前射位为起点；转炮时减速，遇到来弹仍由后续避让接管。
            action = (0, action[1])
        obstacles = arena.obstacles(me, enemies, p.tank_min_separation + p.forward_speed * FLIGHT_HORIZON)
        threats, previews, lock_safe = self._incoming(obs, me, enemies, deadline, speed, laser)
        (move, turn), hit = self._maneuver(me, action, waypoint, threats, obstacles, deadline, turn_frames)
        if previews and (move, turn) == action and hit == inf and perf_counter() < deadline:
            # 已经开始的实际避让优先。仅在原动作仍安全时，用预判射线打破动作平局。
            proposed, _ = self._maneuver(
                me, action, waypoint, [*threats, *previews], obstacles, deadline, turn_frames,
            )
            if proposed != action:
                clear = not threats
                if threats and perf_counter() < deadline:
                    pose = (me.x, me.y, me.angle, me.speed)
                    _, actual_hit, _ = self._evaluate(pose, proposed, threats, obstacles)
                    clear = actual_hit == inf
                if clear:
                    move, turn = proposed
        shield = held == "shield" and (hit <= 0.34 or (hit < inf and visible is not None and visible[3] < 115))
        if held == "shield" and visible is not None:
            _, foe, _, distance = visible
            bearing = atan2(me.y - foe.y, me.x - foe.x)
            shield |= distance < 140 and abs(wrap_angle(bearing - foe.angle)) < 0.32
        # 整局倒计时也约束蓄力，最后不足一次结算窗口时继续移动或使用普通弹。
        if (lock_safe and obs.match.time_left + 1e-9 >= laser.duration
                and perf_counter() < deadline and laser.can_fire(deadline)):
            return Action(use_item=True)
        if visible is None or perf_counter() >= deadline:
            return Action(move=move, turn=turn, use_item=shield)
        _, enemy, aim, dist = visible
        if me.ammo <= 0 or me.fire_cooldown > 0 or enemy.invuln:
            return Action(move=move, turn=turn, use_item=shield)
        pose = arena.step((me.x, me.y, me.angle, me.speed), move, turn, p.dt, obstacles)
        threshold = min(0.65, 0.17 + p.bullet_hit_radius / max(dist, 1.0))
        if abs(wrap_angle(aim - pose[2])) > threshold:
            return Action(move=move, turn=turn, use_item=shield)
        shotgun = bool(me.active_weapon and me.active_weapon.id == "shotgun")
        if held == "shotgun" and not shotgun and dist < 210 and self._shot(me, pose, enemy, speed, True, deadline):
            return Action(move=move, turn=turn, fire=True, use_item=True)
        return Action(move=move, turn=turn, fire=self._shot(me, pose, enemy, speed, shotgun, deadline), use_item=shield)
