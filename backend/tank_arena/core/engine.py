from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np

from tank_arena.core.config import MatchConfig, ParticipantConfig
from tank_arena.core.geometry import (
    CircleTarget,
    CompiledWalls,
    can_bullet_hit_target,
    compile_walls,
    is_within_pickup_radius,
    step_bullet_ccd,
    step_tank_kinematics_inertial,
    trace_muzzle_spawn,
)
from tank_arena.core.maze import Cell, MazeData, bfs_distances, generate_maze_from_config
from tank_arena.core.types import (
    ActiveWeaponState,
    BulletState,
    GameEvent,
    HeldItemState,
    PowerUpPickup,
    ShotPoint,
    StepResult,
    TankState,
    WallSegment,
    WorldState,
)
from tank_arena.modes import BaseGameMode, ModeRegistry
from tank_arena.powerups import PowerUpRegistry
from tank_arena.sdk.models import (
    Action,
    ActiveWeaponView,
    BuffView,
    BulletView,
    HeldItemView,
    MapInfoView,
    MatchView,
    Observation,
    PowerUpView,
    SelfTankView,
    TankView,
    WallView,
)

DEFAULT_COLORS = [
    "#dc2626",
    "#d97706",
    "#16a34a",
    "#2563eb",
    "#9333ea",
    "#0891b2",
    "#db2777",
    "#4f46e5",
]


@dataclass
class _LaserFlash:
    shooter_id: str
    points: list[list[float]]
    remaining_time: float
    duration: float


def player_events(events: list[dict[str, Any]], viewer: str) -> list[dict[str, Any]]:
    """训练事件与 SDK 观测保持一致，前端和回放使用完整事件。"""
    visible = []
    for event in events:
        kind = event["type"]
        if kind == "laser_charging" and event["shooter_id"] != viewer:
            continue
        if event.get("tank_id") != viewer:
            item = event.get("item_type")
            if kind == "powerup_activated" and item == "laser":
                continue
            # 真实背包与公开图标可能不同。对手从公开状态读取替换和到期，
            # 避免用拾取时的空槽或缺失的到期事件反推出激活时刻。
            if kind == "powerup_picked":
                event = {k: v for k, v in event.items() if k != "replaced_item_type"}
            if (kind == "held_item_expired" and item == "laser") or (
                kind == "powerup_expired" and item == "shotgun"
            ):
                continue
        visible.append(event)
    return visible


class SimulationEngine:
    """Deterministic 60Hz headless simulation core.

    Strictly free of Web, asyncio, and wall-clock time dependencies.
    """

    def __init__(self, config: MatchConfig, seed: int = 0) -> None:
        self.config: MatchConfig = config.model_copy(deep=True)
        self.seed: int = int(seed)
        self.rng: np.random.Generator = np.random.default_rng(self.seed)
        self.mode: BaseGameMode = ModeRegistry.create(self.config.mode.mode_id)
        self.maze: MazeData = generate_maze_from_config(
            self.config.maze,
            cell_size=self.config.physics.cell_size,
            seed=self.seed,
        )
        self.world: WorldState = WorldState(
            cols=self.maze.cols,
            rows=self.maze.rows,
            cell_size=self.maze.cell_size,
            mode_id=self.config.mode.mode_id,
        )
        self._step_events: list[GameEvent] = []
        self._fatal_shots: dict[str, list[ShotPoint]] = {}
        self._laser_flashes: list[_LaserFlash] = []
        self._cached_wall_views: tuple[WallView, ...] | None = None
        self._cached_walls_sig: tuple[int, bool, int, int] | None = None
        self._compiled_walls: CompiledWalls | None = None
        self._compiled_walls_sig: tuple[int, bool, int, int] | None = None
        self.reset(seed=self.seed)

    def reset(self, seed: int | None = None) -> dict[str, Any]:
        if seed is not None:
            self.seed = int(seed)
        self.rng = np.random.default_rng(self.seed)
        self.mode = ModeRegistry.create(self.config.mode.mode_id)

        participants = self.config.participants
        if not participants:
            participants = [
                ParticipantConfig(id="p1", name="P1", role="bot", color=DEFAULT_COLORS[0]),
                ParticipantConfig(id="p2", name="P2", role="bot", color=DEFAULT_COLORS[1]),
            ]

        tanks: dict[str, TankState] = {}
        for idx, p in enumerate(participants):
            color = p.color or DEFAULT_COLORS[idx % len(DEFAULT_COLORS)]
            team_id = p.team_id if p.team_id is not None else p.id
            tanks[p.id] = TankState(
                id=p.id,
                name=p.name,
                role=p.role,
                color=color,
                team_id=team_id,
                hp=self.config.physics.tank_max_hp,
                max_hp=self.config.physics.tank_max_hp,
                ammo=self.config.physics.max_ammo,
                max_ammo=self.config.physics.max_ammo,
            )

        self.world = WorldState(
            cols=self.config.maze.cols,
            rows=self.config.maze.rows,
            cell_size=self.config.physics.cell_size,
            tanks=tanks,
            mode_id=self.config.mode.mode_id,
            round_index=0,
            total_rounds=1,
        )
        self.mode.on_match_start(self.world, self.config)
        return self.start_next_round()

    def start_next_round(self) -> dict[str, Any]:
        next_round = self.world.round_index + 1
        round_seed = self.seed + next_round * 10007
        self.rng = np.random.default_rng(round_seed)
        self.maze = generate_maze_from_config(
            self.config.maze,
            cell_size=self.config.physics.cell_size,
            rng=self.rng,
        )

        self.world.cols = self.maze.cols
        self.world.rows = self.maze.rows
        self.world.cell_size = self.maze.cell_size
        self.world.walls = [
            WallSegment(
                x1=w.x1,
                y1=w.y1,
                x2=w.x2,
                y2=w.y2,
                is_inner=w.is_inner,
                wall_type=w.wall_type,
                hp=w.hp,
            )
            for w in self.maze.walls
        ]
        self.world.showdown_walls = []
        self.world.safe_center = self.maze.safe_center
        self.world.bfs_distances = [
            [self.maze.bfs_dist.get((c, r), 0) for c in range(self.maze.cols)]
            for r in range(self.maze.rows)
        ]
        self.world.bullets = []
        self.world.powerups = []
        self.world.hazard_cells = []
        self.world.warning_cells = []
        self.world.zones = []
        self.world.objectives = []
        self.world.round_index = next_round
        self.world.tick = 0
        self.world.elapsed = 0.0
        self.world.round_over = False
        self.world.round_winner_id = None
        self.world.final_showdown = False
        self.world.wall_blink = False
        self.world.wall_blink_timer = 0.0
        self.world.walls_dissolved = False
        self.world.powerup_spawn_timer = self.config.powerups.first_spawn_delay
        self.world.events = []
        self._step_events = []
        self._laser_flashes = []
        self._cached_wall_views = None
        self._cached_walls_sig = None
        self._compiled_walls = None
        self._compiled_walls_sig = None

        # Spawn all tanks on well-separated random cells (farthest-point sampling)
        chosen_cells = self._select_well_separated_spawns(len(self.world.tanks))

        for idx, tank in enumerate(self.world.tanks.values()):
            c, r = chosen_cells[idx % len(chosen_cells)]
            cx, cy = self.maze.cell_center(c, r)
            tank.x = cx
            tank.y = cy
            tank.angle = float(self.rng.uniform(0.0, math.tau))
            tank.speed = 0.0
            tank.hp = self.config.physics.tank_max_hp
            tank.max_hp = self.config.physics.tank_max_hp
            tank.ammo = self.config.physics.max_ammo
            tank.max_ammo = self.config.physics.max_ammo
            tank.fire_cooldown = 0.0
            tank.ammo_refill_timer = 0.0
            tank.alive = True
            tank.invuln_timer = 0.0
            tank.respawn_timer = 0.0
            tank.hit_flash_timer = 0.0
            tank.poison_tick_timer = 0.0
            tank.held_item = None
            tank.active_weapon = None
            tank.buffs = []
            tank.eliminated_order = None

        self.mode.on_round_start(self.world, self.config, self.maze)
        return self.get_map_info()

    def _select_well_separated_spawns(self, count: int) -> list[Cell]:
        """Select spawn cells maximizing pairwise min maze-graph & Euclidean separation."""
        all_cells: list[Cell] = [
            (c, r) for r in range(self.maze.rows) for c in range(self.maze.cols)
        ]
        if count <= 0 or not all_cells:
            return []
        if count >= len(all_cells):
            perm = self.rng.permutation(len(all_cells))
            return [all_cells[int(i)] for i in perm]

        # Pick the first spawn randomly from outer/distant cells to preserve map variety
        sorted_by_center = sorted(
            all_cells,
            key=lambda cell: self.maze.bfs_dist.get(cell, 0),
            reverse=True,
        )
        top_k = max(1, len(sorted_by_center) // 3)
        first_cell = sorted_by_center[int(self.rng.integers(0, top_k))]

        chosen: list[Cell] = [first_cell]
        chosen_set: set[Cell] = {first_cell}
        bfs_maps: list[dict[Cell, int]] = [bfs_distances(self.maze.adj, first_cell)]

        while len(chosen) < count:
            best_score: tuple[int, float] | None = None
            tied: list[Cell] = []

            for cand in all_cells:
                if cand in chosen_set:
                    continue
                min_graph = min(bmap.get(cand, 0) for bmap in bfs_maps)
                min_euclid = min(
                    math.hypot(cand[0] - ch[0], cand[1] - ch[1]) for ch in chosen
                )
                score = (min_graph, round(min_euclid, 6))
                if best_score is None or score > best_score:
                    best_score = score
                    tied = [cand]
                elif score == best_score:
                    tied.append(cand)

            picked = tied[int(self.rng.integers(0, len(tied)))]
            chosen.append(picked)
            chosen_set.add(picked)
            if len(chosen) < count:
                bfs_maps.append(bfs_distances(self.maze.adj, picked))

        # Shuffle assignment order so player seats don't map to deterministic corners
        perm = self.rng.permutation(len(chosen))
        return [chosen[int(i)] for i in perm]

    def emit_event(self, event_type: str, **data: Any) -> None:
        ev = GameEvent(
            type=event_type,
            tick=self.world.tick,
            elapsed=round(self.world.elapsed, 4),
            data=data,
        )
        self._step_events.append(ev)
        self.world.events.append(ev)

    def register_laser_flash(
        self,
        shooter_id: str,
        points: list[list[float]],
        duration: float,
    ) -> None:
        self._laser_flashes.append(
            _LaserFlash(
                shooter_id=shooter_id,
                points=points,
                remaining_time=duration,
                duration=duration,
            )
        )

    def apply_damage(
        self,
        victim: TankState,
        attacker_id: str | None,
        amount: int,
        source: str,
        cause: str,
    ) -> bool:
        """Apply damage respecting invulnerability and buff hooks (e.g. Shield)."""
        if not victim.alive:
            return False
        if victim.invuln_timer > 0.0 and source != "poison":
            return False

        # Let active buffs intercept damage (e.g., Shield blocks bullet/laser, not poison)
        for buff in list(victim.buffs):
            powerup = PowerUpRegistry.get(buff.id)
            if powerup is not None:
                allowed = powerup.on_before_damage(
                    self.world, victim, source, attacker_id, self
                )
                if not allowed:
                    return False

        victim.hp = max(0, victim.hp - amount)
        victim.hit_flash_timer = self.config.physics.hit_flash_duration
        self.emit_event(
            "tank_hit",
            victim_id=victim.id,
            attacker_id=attacker_id,
            source=source,
            cause=cause,
            hp_left=victim.hp,
        )
        self.mode.on_tank_damaged(self.world, self.config, victim, attacker_id, source)

        if victim.hp <= 0:
            victim.alive = False
            victim.speed = 0.0
            victim.held_item = None
            victim.active_weapon = None
            self.emit_event(
                "tank_killed",
                victim_id=victim.id,
                killer_id=attacker_id,
                cause=cause,
                source=source,
                victim_x=round(victim.x, 2),
                victim_y=round(victim.y, 2),
            )
            self.mode.on_tank_killed(self.world, self.config, victim, attacker_id, cause)
        return True

    def spawn_bullet_for_tank(
        self,
        tank: TankState,
        angle_offset: float = 0.0,
    ) -> BulletState | None:
        phys = self.config.physics
        fire_angle = (tank.angle + angle_offset) % math.tau
        bullet_speed = phys.bullet_speed * (
            self.config.mode.ffa_final_showdown_bullet_speed_mult
            if self.world.final_showdown
            else 1.0
        )
        targets = [
            CircleTarget(target_id=t.id, x=t.x, y=t.y, radius=phys.tank_radius)
            for t in self.world.tanks.values()
            if t.alive and t.id != tank.id
        ]
        spawn = trace_muzzle_spawn(
            tank_x=tank.x,
            tank_y=tank.y,
            angle=fire_angle,
            barrel_length=phys.barrel_length,
            bullet_speed=bullet_speed,
            max_bounces=phys.bullet_max_bounces,
            walls=self.get_compiled_walls(),
            targets=targets,
            bullet_radius=phys.bullet_radius,
            max_substeps=phys.ccd_max_substeps,
        )
        if spawn.hit_target_id is not None:
            victim = self.world.tanks.get(spawn.hit_target_id)
            if victim is not None:
                cause = "ricochet" if spawn.bounce_count > 0 else "direct_hit"
                dealt = self.apply_damage(
                    victim=victim,
                    attacker_id=tank.id,
                    amount=1,
                    source="bullet",
                    cause=cause,
                )
                # 枪口直接击杀时没有飞行帧，用同帧的炮口路径标记命中。
                if dealt and not victim.alive:
                    self._fatal_shots[victim.id] = [
                        (self.world.tick - 1, tank.x, tank.y),
                        (self.world.tick, spawn.x, spawn.y),
                    ]
            return None
        if spawn.destroyed:
            return None

        bullet_id = f"b{self.world.next_bullet_seq}"
        self.world.next_bullet_seq += 1
        bullet = BulletState(
            id=bullet_id,
            owner_id=tank.id,
            x=spawn.x,
            y=spawn.y,
            vx=spawn.vx,
            vy=spawn.vy,
            bounces_left=spawn.bounces_left,
            bounces_made=spawn.bounce_count,
            age=0.0,
            alive=True,
            # 出膛后本帧还会步进一次，起点对应本帧开始的时刻。
            trail=[(self.world.tick - 1, spawn.x, spawn.y)],
        )
        self.world.bullets.append(bullet)
        self.emit_event("bullet_fired", bullet_id=bullet_id, owner_id=tank.id)
        return bullet

    def _handle_use_item(self, tank: TankState) -> None:
        if not tank.alive or tank.held_item is None:
            return
        if tank.active_weapon is not None and tank.active_weapon.charge_timer > 0.0:
            return

        held = tank.held_item
        previous = tank.active_weapon
        tank.held_item = None
        pu = PowerUpRegistry.get(held.id)
        if pu is not None:
            pu.on_activate(self.world, tank, self.config.powerups, self)
            weapon = tank.active_weapon
            if held.id == "laser" and weapon and weapon.charge_timer > 0:
                weapon.public_item = held
                if previous and previous.id == "shotgun":
                    weapon.public_weapon = previous
            self.emit_event(
                "powerup_activated",
                tank_id=tank.id,
                item_type=held.id,
                slot=pu.slot,
            )

    def _handle_fire(self, tank: TankState) -> None:
        if not tank.alive:
            return
        # Firing cancels respawn invulnerability immediately
        if tank.invuln_timer > 0.0:
            tank.invuln_timer = 0.0

        if tank.active_weapon is not None:
            pu = PowerUpRegistry.get(tank.active_weapon.id)
            if pu is not None and pu.on_fire(self.world, tank, self.config.powerups, self):
                return

        phys = self.config.physics
        if tank.ammo <= 0 or tank.fire_cooldown > 0.0:
            return
        tank.ammo -= 1
        tank.fire_cooldown = phys.fire_cooldown
        self.spawn_bullet_for_tank(tank)

    def _purge_hazard_powerups(self) -> None:
        if not self.world.hazard_cells or not self.world.powerups:
            return
        hazards = set(self.world.hazard_cells)
        kept: list[PowerUpPickup] = []
        for pickup in self.world.powerups:
            cell = self.maze.world_to_cell(pickup.x, pickup.y)
            if cell in hazards:
                self.emit_event(
                    "powerup_destroyed_by_hazard",
                    pickup_id=pickup.id,
                    item_type=pickup.item_type,
                )
            else:
                kept.append(pickup)
        self.world.powerups = kept

    def _tick_powerup_spawns_and_pickups(self, dt: float) -> None:
        pcfg = self.config.powerups
        if not pcfg.enabled:
            return

        self._purge_hazard_powerups()

        enabled_items = PowerUpRegistry.enabled_items(pcfg)
        if enabled_items and len(self.world.powerups) < pcfg.max_on_map:
            self.world.powerup_spawn_timer -= dt
            if self.world.powerup_spawn_timer <= 0.0:
                self.world.powerup_spawn_timer = pcfg.spawn_interval
                self._try_spawn_powerup(enabled_items)

        # Check pickup collisions -> store in 1-slot inventory (replaces existing item)
        pickup_r = self.config.physics.pickup_radius
        remaining_pickups: list[PowerUpPickup] = []
        for pickup in self.world.powerups:
            picked_by: TankState | None = None
            for tank in self.world.tanks.values():
                if not tank.alive:
                    continue
                if is_within_pickup_radius(tank.x, tank.y, pickup.x, pickup.y, pickup_r):
                    picked_by = tank
                    break
            if picked_by is not None:
                replaced_id = (
                    picked_by.held_item.id if picked_by.held_item is not None else None
                )
                picked_by.held_item = HeldItemState(
                    id=pickup.item_type,
                    remaining_time=pcfg.inventory_ttl,
                    max_duration=pcfg.inventory_ttl,
                )
                pu = PowerUpRegistry.get(pickup.item_type)
                if pu is not None:
                    pu.on_pickup(self.world, picked_by, pcfg, self)
                self.emit_event(
                    "powerup_picked",
                    tank_id=picked_by.id,
                    item_type=pickup.item_type,
                    slot=pickup.slot,
                    replaced_item_type=replaced_id,
                )
            else:
                remaining_pickups.append(pickup)
        self.world.powerups = remaining_pickups

    def _try_spawn_powerup(self, enabled_items: list[Any]) -> None:
        pcfg = self.config.powerups
        hazards = set(self.world.hazard_cells)
        warnings = set(self.world.warning_cells)
        occupied_cells = {
            self.maze.world_to_cell(p.x, p.y) for p in self.world.powerups
        }
        min_dist_px = pcfg.min_spawn_tank_distance_cells * self.world.cell_size

        safe_far: list[tuple[int, int]] = []
        safe_any: list[tuple[int, int]] = []
        warn_far: list[tuple[int, int]] = []
        warn_any: list[tuple[int, int]] = []
        for r in range(self.maze.rows):
            for c in range(self.maze.cols):
                cell = (c, r)
                if cell in hazards or cell in occupied_cells:
                    continue
                cx, cy = self.maze.cell_center(c, r)
                far_enough = all(
                    math.hypot(cx - t.x, cy - t.y) >= min_dist_px
                    for t in self.world.tanks.values()
                    if t.alive
                )
                if cell not in warnings:
                    safe_any.append(cell)
                    if far_enough:
                        safe_far.append(cell)
                else:
                    warn_any.append(cell)
                    if far_enough:
                        warn_far.append(cell)

        pool = safe_far or safe_any or warn_far or warn_any
        if not pool:
            return
        cell = pool[int(self.rng.integers(0, len(pool)))]
        item = enabled_items[int(self.rng.integers(0, len(enabled_items)))]
        cx, cy = self.maze.cell_center(cell[0], cell[1])
        pid = f"pu{self.world.next_pickup_seq}"
        self.world.next_pickup_seq += 1
        self.world.powerups.append(
            PowerUpPickup(
                id=pid,
                item_type=item.item_id,
                slot=item.slot,
                x=cx,
                y=cy,
            )
        )
        self.emit_event(
            "powerup_spawned",
            pickup_id=pid,
            item_type=item.item_id,
            x=round(cx, 2),
            y=round(cy, 2),
        )

    def _step_bullets(self, dt: float) -> None:
        phys = self.config.physics
        alive_targets = [
            CircleTarget(target_id=t.id, x=t.x, y=t.y, radius=phys.tank_radius)
            for t in self.world.tanks.values()
            if t.alive
        ]
        kept: list[BulletState] = []

        for bullet in self.world.bullets:
            if not bullet.alive:
                continue

            def _can_hit(
                target_id: str,
                bounces_so_far: int,
                elapsed_in_step: float,
                _b: BulletState = bullet,
            ) -> bool:
                return can_bullet_hit_target(
                    target_id=target_id,
                    owner_id=_b.owner_id,
                    bounces_made=_b.bounces_made + bounces_so_far,
                    age=_b.age + elapsed_in_step,
                    self_damage_enabled=phys.self_damage_enabled,
                    self_damage_grace=phys.self_damage_grace,
                )

            res = step_bullet_ccd(
                x=bullet.x,
                y=bullet.y,
                vx=bullet.vx,
                vy=bullet.vy,
                bounces_left=bullet.bounces_left,
                walls=self.get_compiled_walls(),
                dt=dt,
                targets=alive_targets,
                bullet_radius=phys.bullet_radius,
                max_substeps=phys.ccd_max_substeps,
                target_filter=_can_hit,
            )
            # 同一子弹的各段随弹体保存，霰弹、同时命中和反弹自伤都按实际弹体区分。
            # 碰撞帧内可能有多次反弹，按累计路程还原每个折点的时刻。
            if res.bounces_this_step or res.hit_target_id is not None:
                start = self.world.tick - 1
                if not bullet.trail:
                    bullet.trail.append((start, bullet.x, bullet.y))
                step_length = math.hypot(bullet.vx, bullet.vy) * dt
                distance = 0.0
                # 普通帧的最后一点是步进终点，只有击中目标时才把终点写入轨迹。
                count = res.bounces_this_step + int(res.hit_target_id is not None)
                for i in range(count):
                    a, b = res.path_points[i], res.path_points[i + 1]
                    distance += math.dist(a, b)
                    at = start + min(1.0, distance / step_length) if step_length else start
                    bullet.trail.append((at, b[0], b[1]))
            bullet.x = res.x
            bullet.y = res.y
            bullet.vx = res.vx
            bullet.vy = res.vy
            bullet.bounces_left = res.bounces_left
            bullet.bounces_made += res.bounces_this_step
            bullet.age += dt

            if res.hit_target_id is not None:
                victim = self.world.tanks.get(res.hit_target_id)
                if victim is not None and victim.alive:
                    if victim.id == bullet.owner_id:
                        cause = "self_ricochet"
                    elif bullet.bounces_made > 0:
                        cause = "ricochet"
                    else:
                        cause = "direct_hit"
                    dealt = self.apply_damage(
                        victim=victim,
                        attacker_id=bullet.owner_id,
                        amount=1,
                        source="bullet",
                        cause=cause,
                    )
                    if dealt and not victim.alive:
                        self._fatal_shots[victim.id] = bullet.trail
                bullet.alive = False
                continue

            if res.destroyed_by_bounce_limit or bullet.age >= phys.bullet_lifetime:
                bullet.alive = False
                continue

            kept.append(bullet)

        self.world.bullets = kept

    def step(
        self,
        actions: dict[str, Action] | None = None,
        *,
        build_snapshot: bool = True,
    ) -> StepResult:
        if self.world.round_over:
            standings = self.mode.compute_standings(self.world, self.config)
            return StepResult(
                tick=self.world.tick,
                round_index=self.world.round_index,
                elapsed=self.world.elapsed,
                time_left=self.world.time_left,
                final_showdown=self.world.final_showdown,
                wall_blink=self.world.wall_blink,
                walls_dissolved=self.world.walls_dissolved,
                round_over=True,
                round_winner_id=self.world.round_winner_id,
                match_over=self.world.match_over,
                events=[],
                standings=standings,
                state_snapshot=self.build_state_snapshot(standings, []) if build_snapshot else {},
            )

        phys = self.config.physics
        dt = phys.dt
        action_map = actions or {}
        self._step_events = []
        self._fatal_shots = {}

        self.world.tick += 1
        self.world.elapsed += dt
        self.world.time_left = max(0.0, self.world.time_left - dt)

        # Decay laser flashes
        self._laser_flashes = [
            _LaserFlash(
                shooter_id=lf.shooter_id,
                points=lf.points,
                remaining_time=lf.remaining_time - dt,
                duration=lf.duration,
            )
            for lf in self._laser_flashes
            if lf.remaining_time - dt > 0.0
        ]

        # 1. Tank timers, movement, and firing
        arena_w = self.maze.width
        arena_h = self.maze.height
        for tank in self.world.tanks.values():
            if tank.hit_flash_timer > 0.0:
                tank.hit_flash_timer = max(0.0, tank.hit_flash_timer - dt)
            if not tank.alive:
                continue

            if tank.invuln_timer > 0.0:
                tank.invuln_timer = max(0.0, tank.invuln_timer - dt)
            if tank.fire_cooldown > 0.0:
                tank.fire_cooldown = max(0.0, tank.fire_cooldown - dt)

            # Inventory held-item TTL countdown
            if tank.held_item is not None:
                tank.held_item.remaining_time -= dt
                if tank.held_item.remaining_time <= 1e-9:
                    expired_id = tank.held_item.id
                    tank.held_item = None
                    self.emit_event(
                        "held_item_expired",
                        tank_id=tank.id,
                        item_type=expired_id,
                    )

            # Background per-shot auto ammo refill (halved interval during FINAL SHOWDOWN overdrive)
            refill_interval = phys.ammo_refill_interval * (
                self.config.mode.ffa_final_showdown_refill_mult
                if self.world.final_showdown
                else 1.0
            )
            if tank.ammo < tank.max_ammo:
                tank.ammo_refill_timer += dt
                if tank.ammo_refill_timer >= refill_interval - 1e-9:
                    tank.ammo_refill_timer = max(0.0, tank.ammo_refill_timer - refill_interval)
                    tank.ammo = min(tank.max_ammo, tank.ammo + 1)
                    if tank.ammo >= tank.max_ammo:
                        tank.ammo_refill_timer = 0.0
            else:
                tank.ammo_refill_timer = 0.0

            act = action_map.get(tank.id, Action())

            # 激活帧即锁定朝向。发射帧也先按惯性和碰撞规则移动，再从实际落点结算。
            if act.use_item:
                self._handle_use_item(tank)

            is_charging = (
                tank.active_weapon is not None and tank.active_weapon.charge_timer > 0.0
            )
            other_tank_obstacles = [
                CircleTarget(
                    target_id=other.id,
                    x=other.x,
                    y=other.y,
                    radius=phys.tank_radius,
                )
                for other in self.world.tanks.values()
                if other.alive and other.id != tank.id
            ]
            nx, ny, nangle, nspeed = step_tank_kinematics_inertial(
                x=tank.x,
                y=tank.y,
                angle=tank.angle,
                current_speed=tank.speed,
                move=act.move,
                turn=0 if is_charging else act.turn,
                walls=self.get_compiled_walls(),
                arena_width=arena_w,
                arena_height=arena_h,
                dt=dt,
                tank_radius=phys.tank_radius,
                forward_speed=phys.forward_speed,
                backward_speed=phys.backward_speed,
                acceleration=phys.acceleration,
                deceleration=phys.deceleration,
                turn_speed=phys.turn_speed,
                relaxation_passes=phys.wall_slide_iterations,
                obstacles=other_tank_obstacles,
            )
            tank.x, tank.y, tank.angle, tank.speed = nx, ny, nangle, nspeed

            if act.fire and not is_charging:
                self._handle_fire(tank)

        # 2. Tick active weapon/buff powerups on tanks
        for tank in self.world.tanks.values():
            if not tank.alive:
                continue
            if tank.active_weapon is not None:
                pu = PowerUpRegistry.get(tank.active_weapon.id)
                if pu is not None:
                    pu.on_tick(self.world, tank, dt, self.config.powerups, self)
            for buff in list(tank.buffs):
                pu = PowerUpRegistry.get(buff.id)
                if pu is not None:
                    pu.on_tick(self.world, tank, dt, self.config.powerups, self)

        # 3. Power-up map spawns and pickups
        self._tick_powerup_spawns_and_pickups(dt)

        # 4. Step active bullets
        self._step_bullets(dt)

        # 5. Mode tick (DM respawns, FFA BFS flood + FINAL SHOWDOWN)
        self.mode.on_tick(self.world, self.config, self.maze, dt, self)
        self._purge_hazard_powerups()

        # 6. Check round end
        round_over, winner_id = self.mode.check_round_end(self.world, self.config)
        if round_over:
            self.world.round_over = True
            self.world.round_winner_id = winner_id
            self.mode.on_round_end(self.world, self.config, winner_id)
            self.emit_event("round_ended", round=self.world.round_index, winner_id=winner_id)
            if self.world.round_index >= self.world.total_rounds:
                self.world.match_over = True
                self.emit_event("match_ended", winner_id=winner_id)

        standings = self.mode.compute_standings(self.world, self.config)
        event_dicts = [ev.to_dict() for ev in self._step_events]
        snapshot = self.build_state_snapshot(standings, event_dicts) if build_snapshot else {}

        return StepResult(
            tick=self.world.tick,
            round_index=self.world.round_index,
            elapsed=self.world.elapsed,
            time_left=self.world.time_left,
            final_showdown=self.world.final_showdown,
            wall_blink=self.world.wall_blink,
            walls_dissolved=self.world.walls_dissolved,
            round_over=self.world.round_over,
            round_winner_id=self.world.round_winner_id,
            match_over=self.world.match_over,
            events=event_dicts,
            standings=standings,
            state_snapshot=snapshot,
            fatal_shots=self._fatal_shots if build_snapshot else {},
        )

    def get_walls_view(self) -> tuple[WallView, ...]:
        sig = self.get_walls_signature()
        if self._cached_wall_views is None or self._cached_walls_sig != sig:
            self._cached_wall_views = tuple(
                WallView.model_construct(
                    x1=w.x1,
                    y1=w.y1,
                    x2=w.x2,
                    y2=w.y2,
                    wall_type=w.wall_type,
                )
                for w in self.world.walls
            )
            self._cached_walls_sig = sig
        return self._cached_wall_views

    def get_compiled_walls(self) -> CompiledWalls:
        sig = self.get_walls_signature()
        if self._compiled_walls is None or self._compiled_walls_sig != sig:
            self._compiled_walls = compile_walls(self.world.walls)
            self._compiled_walls_sig = sig
        return self._compiled_walls

    def get_walls_signature(self) -> tuple[int, bool, int, int]:
        return (
            self.world.round_index,
            self.world.walls_dissolved,
            len(self.world.walls),
            id(self.world.walls),
        )

    @staticmethod
    def public_loadout(tank: TankState) -> tuple[HeldItemState | None, ActiveWeaponState | None]:
        """参赛脚本观察对手时使用公开道具状态，射手本人、前端与回放使用真实状态。"""
        weapon = tank.active_weapon
        if weapon and weapon.id == "laser" and weapon.charge_timer > 0:
            # 移动中拾取的道具会公开替换旧图标，真实道具只能在蓄力结束后再使用。
            return tank.held_item or weapon.public_item, weapon.public_weapon
        return tank.held_item, weapon

    def get_observation(self, tank_id: str, *, include_walls: bool = True) -> Observation:
        tank = self.world.tanks[tank_id]
        self_weapon = (
            ActiveWeaponView.model_construct(
                id=tank.active_weapon.id,
                remaining_time=round(tank.active_weapon.remaining_time, 4),
                charges=tank.active_weapon.charges,
                charge_timer=round(tank.active_weapon.charge_timer, 4),
                charge_duration=round(tank.active_weapon.charge_duration, 4),
            )
            if tank.active_weapon is not None
            else None
        )
        self_buffs = [
            BuffView.model_construct(id=b.id, stacks=b.stacks, remaining_time=round(b.remaining_time, 4))
            for b in tank.buffs
        ]
        self_held = (
            HeldItemView.model_construct(
                id=tank.held_item.id,
                remaining_time=round(tank.held_item.remaining_time, 4),
                max_duration=round(tank.held_item.max_duration, 4),
            )
            if tank.held_item is not None
            else None
        )
        self_view = SelfTankView.model_construct(
            id=tank.id,
            team_id=tank.team_id,
            x=tank.x,
            y=tank.y,
            angle=tank.angle,
            speed=round(tank.speed, 4),
            hp=tank.hp,
            max_hp=tank.max_hp,
            alive=tank.alive,
            invuln=tank.invuln_timer > 0.0,
            held_item=self_held,
            active_weapon=self_weapon,
            buffs=self_buffs,
            ammo=tank.ammo,
            max_ammo=tank.max_ammo,
            fire_cooldown=tank.fire_cooldown,
            invuln_timer=tank.invuln_timer,
        )

        other_tanks: list[TankView] = []
        for t in self.world.tanks.values():
            if t.id == tank_id:
                continue
            item, weapon = self.public_loadout(t)
            other_tanks.append(
                TankView.model_construct(
                    id=t.id,
                    team_id=t.team_id,
                    x=t.x,
                    y=t.y,
                    angle=t.angle,
                    speed=round(t.speed, 4),
                    hp=t.hp,
                    max_hp=t.max_hp,
                    alive=t.alive,
                    invuln=t.invuln_timer > 0.0,
                    held_item=(
                        HeldItemView.model_construct(
                            id=item.id,
                            remaining_time=round(item.remaining_time, 4),
                            max_duration=round(item.max_duration, 4),
                        )
                        if item is not None
                        else None
                    ),
                    active_weapon=(
                        ActiveWeaponView.model_construct(
                            id=weapon.id,
                            remaining_time=round(weapon.remaining_time, 4),
                            charges=weapon.charges,
                            charge_timer=round(weapon.charge_timer, 4),
                            charge_duration=round(weapon.charge_duration, 4),
                        )
                        if weapon is not None
                        else None
                    ),
                    buffs=[
                        BuffView.model_construct(id=b.id, stacks=b.stacks, remaining_time=round(b.remaining_time, 4))
                        for b in t.buffs
                    ],
                )
            )

        raw_obs = Observation.model_construct(
            self_tank=self_view,
            tanks=other_tanks,
            bullets=[
                BulletView.model_construct(
                    id=b.id,
                    x=b.x,
                    y=b.y,
                    vx=b.vx,
                    vy=b.vy,
                    bounces_left=b.bounces_left,
                    age=b.age,
                    owner_id=b.owner_id,
                )
                for b in self.world.bullets
                if b.alive
            ],
            powerups=[
                PowerUpView.model_construct(
                    id=p.id,
                    item_type=p.item_type,
                    slot=p.slot,
                    x=p.x,
                    y=p.y,
                )
                for p in self.world.powerups
            ],
            walls=self.get_walls_view() if include_walls else (),
            hazard_cells=list(self.world.hazard_cells),
            warning_cells=list(self.world.warning_cells),
            safe_center=self.world.safe_center,
            final_showdown=self.world.final_showdown,
            match=MatchView.model_construct(
                mode_id=self.world.mode_id,
                round_index=self.world.round_index,
                total_rounds=self.world.total_rounds,
                elapsed=self.world.elapsed,
                time_left=self.world.time_left,
                scores={tid: t.score for tid, t in self.world.tanks.items()},
                tick=self.world.tick,
            ),
            map_info=MapInfoView.model_construct(
                cols=self.world.cols,
                rows=self.world.rows,
                cell_size=self.world.cell_size,
            ),
        )
        return self.mode.filter_observation(self.world, tank_id, raw_obs)

    def get_map_info(self) -> dict[str, Any]:
        return {
            "cols": self.world.cols,
            "rows": self.world.rows,
            "cell_size": self.world.cell_size,
            "walls": [
                {
                    "x1": w.x1,
                    "y1": w.y1,
                    "x2": w.x2,
                    "y2": w.y2,
                    "is_inner": w.is_inner,
                    "wall_type": w.wall_type,
                    "hp": w.hp,
                }
                for w in self.world.walls
            ],
            "safe_center": [self.world.safe_center[0], self.world.safe_center[1]],
        }

    def get_scoreboard_schema(self) -> list[dict[str, Any]]:
        return [
            {
                "key": col.key,
                "label": col.label,
                "type": col.type,
                "primary_sort": col.primary_sort,
                "order": col.order,
            }
            for col in self.mode.scoreboard_schema()
        ]

    @staticmethod
    def loadout_snapshot(
        item: HeldItemState | None, weapon: ActiveWeaponState | None,
    ) -> dict[str, Any]:
        return {
            "held_item": (
                {
                    "id": item.id,
                    "remaining_time": round(item.remaining_time, 3),
                    "max_duration": round(item.max_duration, 3),
                }
                if item is not None
                else None
            ),
            "active_weapon": (
                {
                    "id": weapon.id,
                    "remaining_time": round(weapon.remaining_time, 3),
                    "charges": weapon.charges,
                    "burst_remaining": weapon.burst_remaining,
                    "charge_timer": round(weapon.charge_timer, 3),
                    "charge_duration": round(weapon.charge_duration, 3),
                    "aim_points": weapon.aim_points,
                }
                if weapon is not None
                else None
            ),
        }

    def build_state_snapshot(
        self,
        standings: list[dict[str, Any]],
        events: list[dict[str, Any]],
        *,
        paused: bool = False,
        speed: int = 1,
    ) -> dict[str, Any]:
        return {
            "type": "state",
            "tick": self.world.tick,
            "round": self.world.round_index,
            "total_rounds": self.world.total_rounds,
            "elapsed": round(self.world.elapsed, 3),
            "time_left": round(self.world.time_left, 3),
            "paused": paused,
            "speed": speed,
            "final_showdown": self.world.final_showdown,
            "wall_blink": self.world.wall_blink,
            "walls_dissolved": self.world.walls_dissolved,
            "round_over": self.world.round_over,
            "match_over": self.world.match_over,
            "winner_id": self.world.round_winner_id,
            "tanks": [
                {
                    "id": t.id,
                    "name": t.name,
                    "role": t.role,
                    "color": t.color,
                    "team_id": t.team_id,
                    "x": round(t.x, 2),
                    "y": round(t.y, 2),
                    "angle": round(t.angle, 4),
                    "speed": round(t.speed, 2),
                    "hp": t.hp,
                    "max_hp": t.max_hp,
                    "ammo": t.ammo,
                    "max_ammo": t.max_ammo,
                    "alive": t.alive,
                    "invuln": t.invuln_timer > 0.0,
                    "invuln_timer": round(t.invuln_timer, 3),
                    "respawn_timer": round(t.respawn_timer, 3),
                    "hit_flash_timer": round(t.hit_flash_timer, 3),
                    **self.loadout_snapshot(t.held_item, t.active_weapon),
                    "buffs": [
                        {
                            "id": b.id,
                            "stacks": b.stacks,
                            "remaining_time": round(b.remaining_time, 3),
                        }
                        for b in t.buffs
                    ],
                    "kills": t.kills,
                    "deaths": t.deaths,
                    "suicides": t.suicides,
                    "wins": t.wins,
                    "score": round(t.score, 2),
                }
                for t in self.world.tanks.values()
            ],
            "bullets": [
                {
                    "id": b.id,
                    "owner_id": b.owner_id,
                    "x": round(b.x, 2),
                    "y": round(b.y, 2),
                    "vx": round(b.vx, 2),
                    "vy": round(b.vy, 2),
                    "bounces_left": b.bounces_left,
                }
                for b in self.world.bullets
                if b.alive
            ],
            "powerups": [
                {
                    "id": p.id,
                    "item_type": p.item_type,
                    "slot": p.slot,
                    "x": round(p.x, 2),
                    "y": round(p.y, 2),
                }
                for p in self.world.powerups
            ],
            "lasers": [
                {
                    "shooter_id": lf.shooter_id,
                    "points": lf.points,
                    "remaining_time": round(lf.remaining_time, 3),
                    "duration": lf.duration,
                }
                for lf in self._laser_flashes
            ],
            "hazard_cells": [[c, r] for c, r in self.world.hazard_cells],
            "warning_cells": [[c, r] for c, r in self.world.warning_cells],
            "showdown_walls": [
                {
                    "x1": w.x1,
                    "y1": w.y1,
                    "x2": w.x2,
                    "y2": w.y2,
                    "is_inner": w.is_inner,
                    "wall_type": w.wall_type,
                }
                for w in self.world.showdown_walls
            ],
            "events": events,
            "standings": standings,
        }
