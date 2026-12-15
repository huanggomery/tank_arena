"""大乱斗策略。迷宫路线负责选点，短时轨迹搜索负责避险，开火独立校验。"""
from __future__ import annotations

from heapq import heappop, heappush
from math import atan2, ceil, cos, hypot, radians, sin
from time import perf_counter

from arena_physics import (
    CircleTarget, closest_point_on_segment, compile_walls, segment_hits_any_wall, step_bullet_ccd,
    step_tank_kinematics_inertial, trace_laser_beam, trace_muzzle_spawn,
    world_to_cell,
)
from game_params import DEFAULT_PARAMS, GameParams
from shared import wrap_angle
from tank_arena_sdk import Action, BaseBot, Observation


def _evasion_plans():
    """固定候选按成本分层。先检查匀速与单次转弯，遇到封锁再考虑变向。"""
    options = []
    for m in (1, -1, 0):
        options.append((m, 0, 42, m, 0))
        for t in (-1, 1):
            options.append((m, t, 9, m, 0))
            options.append((m, t, 27, m, 0))
    for m in (1, -1):
        for t in (-1, 1):
            options.append((m, t, 6, m, -t))
            options.append((m, t, 12, -m, t))
            options.append((m, 0, 6, -m, t))
            options.append((m, t, 15, m, -t))
            options.append((m, t, 15, -m, -t))
            options.append((m, 0, 9, m, t))
            options.append((0, t, 9, m, 0))
    return tuple(options)


EVASION_PLANS = _evasion_plans()
HORIZON = 42


def steer(diff, tolerance):
    return 1 if diff > tolerance else -1 if diff < -tolerance else 0


def shielded(tank):
    return any(b.id == "shield" and b.stacks > 0 for b in tank.buffs)


class Gpt63AstraFreeForAllBot(BaseBot):
    name = "gpt-6_3-astra"

    def __init__(self) -> None:
        self.params = DEFAULT_PARAMS
        self.stage = None

    def on_round_start(self, map_info: dict, config: dict) -> None:
        self.params = GameParams.from_round_config(config)
        self.stage = None

    def _map(self, obs):
        """在首帧或内墙溶解时重建连通图，避免使用已经失效的捷径。"""
        p, m = self.params, obs.map_info
        self.stage = obs.final_showdown
        self.walls = compile_walls(obs.walls)
        self.size = c = m.cell_size
        self.cols, self.rows = m.cols, m.rows
        self.width, self.height = c * m.cols, c * m.rows
        self.center = {(i, j): ((i + 0.5) * c, (j + 0.5) * c)
                       for i in range(m.cols) for j in range(m.rows)}
        self.graph = {k: [] for k in self.center}
        for (i, j), pt in self.center.items():
            for nxt in ((i + 1, j), (i, j + 1)):
                if nxt in self.center and not segment_hits_any_wall(*pt, *self.center[nxt], self.walls):
                    self.graph[i, j].append(nxt)
                    self.graph[nxt].append((i, j))
        self.speed = p.bullet_speed * (p.ffa_final_showdown_bullet_speed_mult if self.stage else 1)
        self.da = p.dt * p.turn_speed
        self.beam_window = int(p.laser_charge_duration/(3*p.dt))
        self.spread = radians(p.shotgun_spread_angle_deg) / 2
        self.route_key = None
        self.bank = None
        self.bank_target = None
        self.last_fire = {}
        self.frame = 0
        self.shore = None
        self.plan = None
        self.peek_until = 0

    def _cell(self, x, y):
        return world_to_cell(x, y, self.cols, self.rows, self.size)

    def _clear(self, x, y):
        # 中线畅通时车身仍可能卡在拐角，额外检查两侧的扫掠边界。
        a, b = self.x, self.y
        if segment_hits_any_wall(a, b, x, y, self.walls):
            return False
        dx, dy = x - a, y - b
        if self.danger:
            # 直线捷径可能切进凹形毒区，保留安全的绕行路线。
            count = ceil(hypot(dx, dy) / (self.size * 0.16))
            for i in range(1, count):
                cell = self._cell(a + dx*i/count, b + dy*i/count)
                if cell in self.hazard or (not self.escape and cell in self.warning):
                    return False
        k = (self.params.tank_radius + 1.5) / max(hypot(dx, dy), 1.0)
        u, v = -dy * k, dx * k
        return not (segment_hits_any_wall(a+u, b+v, x+u, y+v, self.walls)
                    or segment_hits_any_wall(a-u, b-v, x-u, y-v, self.walls))

    def _route(self, obs, enemies):
        start = self.cell
        key = (start, len(self.hazard), len(self.warning), len(enemies),
               tuple(item.id for item in obs.powerups), self.held)
        if key != self.route_key or self.frame % 12 == 0:
            self.route_key = key
            # 预警中的车辆仍需沿连通通道撤离，已变毒的格子代价远高于绕路。
            dist, prev, heap = {start: 0}, {}, [(0, start)]
            while heap:
                d, cur = heappop(heap)
                if d != dist[cur]:
                    continue
                for nxt in self.graph[cur]:
                    cost = d + (100 if nxt in self.hazard else 3 if nxt in self.warning else 1)
                    if cost < dist.get(nxt, 1e6):
                        dist[nxt] = cost
                        prev[nxt] = cur
                        heappush(heap, (cost, nxt))
            cx, cy = obs.safe_center
            safe = [k for k in dist if k not in self.danger]
            best = min(safe or [start], key=lambda k: dist[k] + 0.35 * hypot(k[0]-cx, k[1]-cy))
            self.goal = self.center[best]
            self.target = None
            if self.escape and safe:
                # 车身刚跨界时仍有惯性，先深入安全格再交还给交战逻辑。
                self.shore = self.goal
            if not self.escape:
                score = 1e4
                for e in enemies:
                    k = self._cell(e.x, e.y)
                    if k not in dist or k in self.danger:
                        continue
                    value = dist[k] + (2 if shielded(e) else 0)
                    if value < score:
                        best, score = k, value
                        self.goal = e.x, e.y
                        self.target = e.id
                for item in obs.powerups:
                    k = self._cell(item.x, item.y)
                    if k not in dist or k in self.danger:
                        continue
                    # 隔墙相持时优先争取能打破僵局的道具，避免两车同时冲向窄口。
                    bonus = {"shield": 9, "laser": 8, "shotgun": 2}.get(item.item_type, 0)
                    if self.held == "shield" or (self.held and item.item_type != "shield"):
                        continue
                    value = 1.35 * dist[k] - bonus
                    if value < score and dist[k] < 13:
                        best, score = k, value
                        self.goal = item.x, item.y
                        self.target = None
                if score == 1e4:
                    best = min(safe or [start], key=lambda k: hypot(k[0]-cx, k[1]-cy) + 0.15 * dist[k])
                    self.goal = self.center[best]
            path = []
            while best != start:
                path.append(self.center[best])
                best = prev[best]
            self.path = list(reversed(path))
        # 优先对准最远的可达拐点，转弯处通过格心修正侧向偏差。
        if len(self.path) < 4 and self._clear(*self.goal):
            return self.goal
        for pt in reversed(self.path[:4]):
            if self._clear(*pt):
                return pt
        return self.path[0] if self.path else self.center[start]

    def _predict(self, enemy, seconds):
        """按当前有符号速度向前推演，遇墙后使用实际滑动速度。"""
        x, y, a, s = enemy.x, enemy.y, enemy.angle, enemy.speed
        if abs(s) > 3 and seconds > 0:
            n = max(1, ceil(seconds * 12))
            for _ in range(n):
                x, y, a, s = step_tank_kinematics_inertial(
                    x, y, a, s, 1 if s > 0 else -1, 0, self.walls,
                    self.width, self.height, seconds/n, tank_radius=self.params.tank_radius,
                    forward_speed=abs(s), backward_speed=abs(s))
        return x, y

    def _aim(self, enemy, d):
        # 两次修正到达时间，正面接近时减少提前量。
        p = self.params
        t = max(0, (d - p.barrel_length) / self.speed)
        x, y = self._predict(enemy, min(t, 0.65))
        t = max(0, (hypot(x-self.x, y-self.y) - p.barrel_length) / self.speed)
        u, v = self._predict(enemy, min(t, 0.65))
        if self.held == "laser":
            u, v = self._predict(enemy, p.laser_charge_duration)
        self.future = u, v
        return atan2(v-self.y, u-self.x)

    def _bank_aim(self, enemy):
        """只搜索转向步长能到达的角度。用短时反弹命中寻找拐角另一侧的目标。"""
        if self.frame % 5 == 1 and perf_counter() < self.deadline:
            self.bank = None
            self.bank_target = enemy.id
            u, v = self._predict(enemy, 0.36)
            targets = (CircleTarget(enemy.id, u, v, 13), CircleTarget(enemy.id, enemy.x, enemy.y, 11))
            score = 0
            for i in range(-16, 17):
                a = self.angle + self.da * i
                ray = step_bullet_ccd(self.x, self.y, self.speed*cos(a), self.speed*sin(a),
                                      2, self.walls, 0.98, targets)
                if ray.hit_target_id:
                    cost = abs(i) + ray.bounces_this_step * 4
                    if 28 - cost > score:
                        score = 28 - cost
                        self.bank = a
        return self.bank if self.bank_target == enemy.id else None

    def _laser(self, x, y, a, targets=()):
        p = self.params
        return trace_laser_beam(x, y, a, self.walls, targets,
                                self.size*p.laser_max_length_cells, p.laser_max_bounces)

    def _laser_aim(self, enemy, windows):
        """枚举可转到的折射角。能立即命中时，还需保证整个停驻期安全。"""
        p = self.params
        charge = ceil(p.laser_charge_duration / p.dt)
        targets = (CircleTarget(self.me.id, self.x, self.y, p.tank_radius+1),
                   CircleTarget(enemy.id, *self.future, p.tank_radius-1))
        for step in range(13):
            if perf_counter() > self.deadline:
                break
            for offset in ((-step, step) if step else (0,)):
                a = self.angle + offset*self.da
                beam = self._laser(self.x, self.y, a, targets)
                if not any(h.target_id == enemy.id for h in beam.hits):
                    continue
                if any(h.target_id == self.me.id and h.segment_index for h in beam.hits):
                    continue
                if step:
                    return a, False
                # 只拒绝会穿过停车位置的弹道，侧面安全掠过的弹丸可以忽略。
                for shots in windows[:ceil((charge+2)/3)]:
                    for x, y, dx, dy, _, _, radius in shots:
                        u, v = self.x-x, self.y-y
                        h = min(1., max(0., (u*dx+v*dy) / max(dx*dx+dy*dy, 1e-9)))
                        if hypot(u-h*dx, v-h*dy) < radius+2:
                            return None, False
                return a, True
        return None, False

    def _threats(self, obs, enemies):
        """将每条原生弹道按时间切片，同一时间窗内保留所有反弹段。"""
        p = self.params
        dt = p.dt
        x, y = self.x, self.y
        windows = [[] for _ in range(HORIZON // 3)]
        for b in obs.bullets:
            if b.age < 0.065:
                self.last_fire[b.owner_id] = obs.match.elapsed - b.age
            if b.owner_id == self.me.id and not p.self_damage_enabled:
                continue
            life = min(HORIZON * dt, p.bullet_lifetime - b.age)
            speed = hypot(b.vx, b.vy)
            if life <= 0 or speed < 1 or hypot(x-b.x, y-b.y) > (speed+p.forward_speed)*life+26:
                continue
            path = step_bullet_ccd(b.x, b.y, b.vx, b.vy, b.bounces_left, self.walls, life).path_points
            t = 0.
            for (x0, y0), (x1, y1) in zip(path, path[1:]):
                length = hypot(x1-x0, y1-y0)
                if length < 1e-6:
                    continue
                end = t + length / speed
                # 大量远处擦过的弹道不可能和本车的可达位置相交。
                reach = p.forward_speed * end + 27
                if (min(x0, x1)-reach <= x <= max(x0, x1)+reach and
                        min(y0, y1)-reach <= y <= max(y0, y1)+reach):
                    vx, vy = (x1-x0)*speed/length, (y1-y0)*speed/length
                    for i in range(int(t/(3*dt)), min(len(windows), ceil(end/(3*dt)))):
                        lo, hi = max(t, 3*i*dt), min(end, (3*i+3)*dt)
                        a, c = x0 + (lo-t)*vx, y0 + (lo-t)*vy
                        dx, dy = (hi-lo)*vx, (hi-lo)*vy
                        if hypot(x-a-dx*0.5, y-c-dy*0.5) > 27 + p.forward_speed*hi + speed*(hi-lo)*0.5:
                            continue
                        # 未反弹的自弹离开车身的速度更快，无需为它改变刚选好的动作。
                        if b.owner_id == self.me.id and t == 0 and b.bounces_left == p.bullet_max_bounces:
                            continue
                        # 记录这段弹道在三帧窗口里的起止时刻。反射前后的两段
                        # 只占各自的一部分时间，不能都按三帧全程与车辆求交。
                        start = min(1., (lo/dt - 3*i + 0.5) / 3)
                        span = min(1., (hi/dt - 3*i + 0.5) / 3) - start
                        windows[i].append((a, c, dx, dy, start, span, p.bullet_hit_radius))
                t = end
        for e in enemies:
            weapon = e.active_weapon
            if not weapon or weapon.charge_timer <= 0:
                continue
            beam = self._laser(e.x, e.y, e.angle)
            k = ceil(weapon.charge_timer / dt)
            # 瞬时光束只检查蓄力完成时的车身位置。
            if 0 < k <= HORIZON:
                i = (k-1)//3
                for (a, c), (u, v) in zip(beam.points, beam.points[1:]):
                    qx, qy = closest_point_on_segment(x, y, a, c, u, v)
                    if hypot(qx-x, qy-y) > p.tank_radius + p.forward_speed*k*dt + 3:
                        continue
                    dx, dy = u-a, v-c
                    windows[i].append((a, c, dx, dy, (k-3*i)/3, 0., p.tank_radius))
        return windows

    def _laser_warning(self, enemy):
        """对手持有激光时，提前检查当前朝向及相邻角度的反射段。"""
        p = self.params
        horizon = ceil(p.laser_charge_duration / p.dt)
        lines = []
        for step in (0, -1, 1, -2, 2):
            beam = self._laser(enemy.x, enemy.y, enemy.angle + self.da*step)
            for (a, b), (u, v) in zip(beam.points, beam.points[1:]):
                x, y = closest_point_on_segment(self.x, self.y, a, b, u, v)
                if hypot(x-self.x, y-self.y) > 27 + (horizon+abs(step))*p.dt*p.forward_speed:
                    continue
                dx, dy = u-a, v-b
                lines.append((a, b, dx, dy, 1/max(1e-9, dx*dx+dy*dy), 1.6/(1+abs(step))))
        return lines

    def _dodge(self, windows, move, turn, heading):
        """搜索不同油门、转弯长度的轨迹。危险无解时优先推迟首次命中。"""
        args = self.motion
        best, choice = 1e9, (move, turn)
        # 先评估上一帧逃生路线的后缀，避免反复换向导致计划一直无法执行。
        options = [(move, turn, 12, move, 0)]
        if self.plan:
            options.append(self.plan)
        options.extend(EVASION_PLANS)
        prefixes = {}
        for num, (m, t, limit, then, rot2) in enumerate(options):
            if num >= 17 and best < 17:
                break
            x, y, a, s = self.pose
            # 同一油门与转向的前缀轨迹完全一致。只在本帧内复用，换向后重新积分。
            prefix = prefixes.setdefault((m, t), [])
            cost = 0.
            for i, shots in enumerate(windows):
                px, py = x, y
                drive, rot = (m, t) if 3*i < limit else (then, rot2)
                # 最初几帧直接模拟惯性，远期以三帧为一步控制搜索成本。
                if i < len(prefix) and 3*i < limit:
                    x, y, a, s = prefix[i]
                else:
                    if i < 5:
                        for _ in range(3):
                            x, y, a, s = step_tank_kinematics_inertial(x, y, a, s, drive, rot, *args)
                    else:
                        x, y, a, s = step_tank_kinematics_inertial(x, y, a, s, drive, rot, *self.coarse)
                    if 3*i < limit:
                        prefix.append((x, y, a, s))
                if self.danger:
                    cell = self._cell(x, y)
                    if cell in self.hazard and self.cell not in self.hazard:
                        cost += 400
                    elif cell in self.warning and not self.escape:
                        cost += 12
                # 在车身的相对坐标系下找最近点。贴墙滑动时车速方向与车头
                # 不同，直接使用积分后的真实位移，避免误判墙角的安全间隙。
                if shots:
                    vx, vy = x-px, y-py
                    for u, v, dx, dy, start, span, radius in shots:
                        rx, ry = px+vx*start-u, py+vy*start-v
                        sx, sy = dx-vx*span, dy-vy*span
                        h = min(1., max(0., (rx*sx+ry*sy)/max(1e-9, sx*sx+sy*sy)))
                        margin = hypot(rx-h*sx, ry-h*sy)-radius
                        if margin >= 11:
                            continue
                        tau = min(1., start+h*span)
                        if segment_hits_any_wall(px+tau*vx, py+tau*vy, u+h*dx, v+h*dy, self.walls):
                            continue
                        if margin < (0.35 if i < 3 else 1.35):
                            cost += 2500 - i*145 + (2-margin)*4
                        else:
                            cost += (11-margin)**2 * 0.15 * (1-i*0.05)
                if cost > best+10 or cost > 450:
                    break
                if self.incoming and i == self.incoming[0]:
                    # 对方尚未出手，只把预判当作软代价，始终让真实弹道优先。
                    _, ex, ey, ux, uy, weight = self.incoming
                    side = abs((x-ex)*uy - (y-ey)*ux)
                    cost += weight * max(0., 25-side)
                if self.beams and i == self.beam_window:
                    # 尚未锁定角度时不能当作必中的来弹。提前保持车速，
                    # 避免停在墙角，等看到蓄力线时已经无法起步。
                    penalty = 0.
                    for u, v, dx, dy, inv, weight in self.beams:
                        h = min(1., max(0., ((x-u)*dx+(y-v)*dy)*inv))
                        gap = hypot(x-u-h*dx, y-v-h*dy)
                        penalty = max(penalty, weight*(25-gap))
                    cost += penalty + 0.06 * max(0., 110-abs(s))
                if i == 3:
                    cost += 6.0*abs(wrap_angle(a-heading))
                    if self.duel:
                        ex, ey, safe_range = self.duel
                        dist = hypot(x-ex, y-ey)
                        if safe_range > 145:
                            # 只看末端距离会选中先冲到对方脸上、再绕走的轨迹。
                            # 在对方下一次冷却结束前，优先给自己留出转向空间。
                            cost += 0.20 * max(0., min(158, safe_range)-dist)
            if self.duel:
                # 近距离迎头接近时，等看到来弹再转向已经没有足够的横移空间。
                ex, ey, safe_range = self.duel
                gap = hypot(x-ex, y-ey)
                cost += 0.105*max(0., safe_range-gap) + 0.066*max(0., gap-safe_range)
                cost += 1.5*abs(wrap_angle(a-heading))
            else:
                cost += 0.08*((self.x-x)*cos(self.nav)+(self.y-y)*sin(self.nav))
            cost += 2.1*(turn != t) + 2.3*(move != m)
            if cost < best:
                best, choice = cost, (m, t)
                self.plan = (m, t, limit-1, then, rot2) if limit > 1 else (then, rot2, 42, then, rot2)
            # 为最终开火检查和引擎调度留出余量，超出搜索预算时直接采用已验证动作。
            if perf_counter() > self.deadline:
                break
        return choice

    def _next_shot(self, enemy, d, facing, elapsed):
        """按对方最近一次出手时间推测下次直射到达时机，提前开始横移。"""
        if d > 238 or facing > 0.42:
            return None
        p = self.params
        wait = max(0., self.last_fire.get(enemy.id, -10) + p.fire_cooldown - elapsed)
        flight = (d - p.barrel_length) / self.speed
        index = int((wait + flight)/(3*p.dt))
        if index >= HORIZON//3:
            return None
        weight = (0.55 if facing < 0.19 else 0.25) * (1 - 2*wait)
        return index, enemy.x, enemy.y, cos(enemy.angle), sin(enemy.angle), weight

    def _returns_early(self, args, x, y, angle, speed):
        """对反弹段做相对运动求交，筛掉静止时安全、前进时会撞上的回弹。"""
        ray = step_bullet_ccd(*args, 0.27)
        if not ray.bounces_this_step:
            return False
        vx, vy = speed*cos(angle), speed*sin(angle)
        t = 0.
        for i, ((ax, ay), (bx, by)) in enumerate(zip(ray.path_points, ray.path_points[1:])):
            dt = hypot(bx-ax, by-ay) / self.speed
            if i:
                u, v = ax-x-vx*t, ay-y-vy*t
                dx, dy = bx-ax-vx*dt, by-ay-vy*dt
                h = min(1., max(0., -(u*dx+v*dy)/max(1e-9, dx*dx+dy*dy)))
                if hypot(u+h*dx, v+h*dy) < self.params.bullet_hit_radius + 2:
                    return True
            t += dt
        return False

    def _attack(self, enemy, d, move, turn, visible):
        """从下一帧的真实出膛位置校验即时命中、反弹自伤和弹药收益。"""
        me, p = self.me, self.params
        if me.ammo < 1 or me.fire_cooldown > p.dt + 1e-6 or d > 510:
            return False, False
        # 把最后两发留给近身接敌，隔墙封路优先消耗即将补满的弹药。
        if ((not visible and me.ammo <= 4 and d > 90) or
                (me.ammo <= 2 and d > 132) or (me.ammo <= 3 and d > 205)
                or (me.ammo <= 5 and d > 330)):
            return False, False
        x, y, a, s = step_tank_kinematics_inertial(*self.pose, move, turn, *self.motion)
        use = self.held == "shotgun" and d < 310
        fan = use or (me.active_weapon and me.active_weapon.id == "shotgun")
        aims = (a, a-self.spread, a+self.spread) if fan else (a,)
        targets = (CircleTarget(enemy.id, *self.future, p.tank_radius),
                   CircleTarget(enemy.id, enemy.x, enemy.y, p.tank_radius))
        if me.ammo > 4 and not visible and d > 160 and self.target == enemy.id and 3 <= len(self.path) <= 5:
            targets += (CircleTarget(enemy.id, *self.path[-2], 12),)
        own = (CircleTarget(me.id, x, y, p.tank_radius+0.7),)
        good = False
        for angle in aims:
            muzzle = trace_muzzle_spawn(x, y, angle, p.barrel_length, self.speed,
                                         p.bullet_max_bounces, self.walls, self.obstacles)
            if muzzle.hit_target_id:
                good = True
                continue
            if muzzle.bounce_count or muzzle.destroyed:
                return False, False
            args = (muzzle.x, muzzle.y, muzzle.vx, muzzle.vy, muzzle.bounces_left, self.walls)
            shot = step_bullet_ccd(*args, min(1.55, d/self.speed+0.52), targets)
            if shot.hit_target_id and (shot.bounces_this_step <= 1 or me.ammo >= 5):
                good = True
            if p.self_damage_enabled:
                back = step_bullet_ccd(*args, 0.67, own)
                if back.hit_target_id and not (d < 64 and shot.hit_target_id and not shot.bounces_this_step):
                    return False, False
                if (fan or d > 64) and s > 15 and self._returns_early(args, x, y, a, s):
                    return False, False
        if not good:
            return False, False
        return True, use

    def act(self, obs: Observation) -> Action:
        self.deadline = perf_counter() + 0.0032
        self.me = me = obs.self_tank
        if not me.alive or (me.active_weapon and me.active_weapon.charge_timer > 0):
            return Action()
        if self.stage != obs.final_showdown:
            self._map(obs)
        self.frame += 1
        p = self.params
        self.held = me.held_item.id if me.held_item else None
        self.x, self.y, self.angle = me.x, me.y, me.angle
        self.pose = (me.x, me.y, me.angle, me.speed)
        self.cell = self._cell(me.x, me.y)
        self.hazard, self.warning = set(obs.hazard_cells), set(obs.warning_cells)
        self.danger = self.hazard | self.warning
        self.escape = self.cell in self.danger
        if self.shore and not self.escape:
            if not self.danger or hypot(self.shore[0]-me.x, self.shore[1]-me.y) < 23:
                self.shore = None
            else:
                self.escape = True
        enemies = [e for e in obs.tanks if e.alive and (e.team_id is None or e.team_id != me.team_id)]
        if not enemies:
            return Action()
        self.obstacles = tuple(CircleTarget(e.id, e.x, e.y, p.tank_radius)
                               for e in enemies if hypot(e.x-me.x, e.y-me.y) < 140)
        self.motion = (self.walls, self.width, self.height, p.dt, p.tank_radius,
                       p.forward_speed, p.backward_speed, p.acceleration, p.deceleration, p.turn_speed,
                       p.wall_slide_iterations, self.obstacles)
        self.coarse = (*self.motion[:3], p.dt*3, *self.motion[4:])
        x, y = self._route(obs, enemies)
        self.nav = heading = atan2(y-me.y, x-me.x)
        move = 1 if abs(wrap_angle(heading-me.angle)) < 1.15 else 0
        windows = self._threats(obs, enemies)
        best = 1e6
        for e in enemies:
            dist = hypot(e.x-me.x, e.y-me.y)
            los = not segment_hits_any_wall(me.x, me.y, e.x, e.y, self.walls)
            cost = dist + (0 if los else 280) + (60 if shielded(e) else 0)
            if cost < best:
                best, enemy, d, visible = cost, e, dist, los
        self.future = enemy.x, enemy.y
        self.duel = None
        self.incoming = None
        self.beams = ()
        if d < 640:
            aim = self._aim(enemy, d)
            facing = abs(wrap_angle(atan2(me.y-enemy.y, me.x-enemy.x)-enemy.angle))
            guard = shielded(me) or self.held == "shield"
            if not guard and not self.escape and enemy.held_item and enemy.held_item.id == "laser":
                self.beams = self._laser_warning(enemy)
            closing = enemy.speed * cos(facing)
            if visible and not self.escape and (d < 345 or (d < 460 and self.held == "laser")):
                heading = aim
                # 即使对手刚开火，惯性也使我们无法在其下次开火前完成冲刺和刹停。
                exposed = facing < 1.35
                separation = 180 if exposed else 88
                if me.ammo < 2 or shielded(enemy):
                    separation = 232
                elif guard:
                    separation = 85 if exposed else 42
                elif facing > 2.15:
                    separation = 60
                separation += 0.24 * max(0., closing)
                self.duel = enemy.x, enemy.y, separation
                if not guard:
                    self.incoming = self._next_shot(enemy, d, facing, obs.match.elapsed)
                aligned = cos(heading-me.angle)
                if d < separation-6:
                    move = -1 if aligned > 0 else 1
                elif d > separation+16 and aligned > 0.48:
                    move = 1
                else:
                    move = 0
            elif not visible and d < 300 and not self.escape:
                bank = self._bank_aim(enemy) if me.ammo > 2 else None
                if bank is not None and abs(wrap_angle(bank-self.nav)) < 1.30:
                    heading = bank
                # 墙后的敌人也可能已经对准出口。先倒车预瞄，避免绕墙时车身
                # 高速横穿对方视线。对方转身、有盾或改道拿道具时可以继续推进。
                if (not guard and d < 215 and self.target == enemy.id
                        and len(self.path) <= 3 and facing < 1.35):
                    ahead = me.x+cos(self.nav)*44, me.y+sin(self.nav)*44
                    if (self.frame > self.peek_until + 36 and
                            (d < 150 or not segment_hits_any_wall(*ahead, enemy.x, enemy.y, self.walls))):
                        self.peek_until = self.frame+28
                    if self.frame < self.peek_until:
                        heading = aim
                        if bank is not None and abs(wrap_angle(bank-aim)) < 0.58:
                            heading = bank
                        self.duel = enemy.x, enemy.y, 166
                        move = -1 if d < 148 and cos(heading-me.angle) > 0 else 0
            else:
                self.bank = None
            if self.held == "laser" and not self.escape:
                angle, ready = self._laser_aim(enemy, windows)
                if ready:
                    return Action(use_item=True)
                if angle is not None:
                    heading = angle
        turn = steer(wrap_angle(heading-me.angle), self.da*0.51)
        if self.beams or self.incoming or any(windows) or (self.danger and not self.escape):
            move, turn = self._dodge(windows, move, turn, heading)
        else:
            self.plan = None
        # 若弹道密集或本帧被调度打断，保留已选的避险和开盾动作，稍后再择机开火。
        fire, use = False, False
        if perf_counter() < self.deadline + 0.002:
            fire, use = self._attack(enemy, d, move, turn, visible)
        if self.held == "shield" and (windows[0] or (d < 100 and visible) or me.held_item.remaining_time < 0.15):
            use = True
        return Action(move=move, turn=turn, fire=fire, use_item=use)
