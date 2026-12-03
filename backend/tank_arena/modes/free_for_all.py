from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from tank_arena.core.types import ScoreboardColumn

from .base import BaseGameMode, ModeRegistry

if TYPE_CHECKING:
    from tank_arena.core.config import MatchConfig
    from tank_arena.core.engine import SimulationEngine
    from tank_arena.core.maze import MazeData
    from tank_arena.core.types import TankState, WorldState


@ModeRegistry.register
class FreeForAllMode(BaseGameMode):
    mode_id = "free_for_all"
    display_name = "Free-For-All"
    description = "多小局存活制，综合积分排名，末段 BFS 连通缩圈与强制加时破壁"

    def __init__(self) -> None:
        self._elim_counter: int = 0
        self._placement_points: dict[str, float] = {}
        self._safe_core_dist: int = 0
        self._wave_thresholds: list[int] = []
        self._sudden_death_elapsed: float = 0.0
        self._round_finalized: bool = False

    def scoreboard_schema(self) -> list[ScoreboardColumn]:
        return [
            ScoreboardColumn(key="score", label="PTS", type="float", primary_sort=True, order="desc"),
            ScoreboardColumn(key="wins", label="W", type="int", primary_sort=False, order="desc"),
            ScoreboardColumn(key="kills", label="K", type="int", primary_sort=False, order="desc"),
        ]

    def on_match_start(self, world: WorldState, config: MatchConfig) -> None:
        world.total_rounds = config.mode.ffa_num_rounds
        self._placement_points = {tid: 0.0 for tid in world.tanks}

    def on_round_start(
        self,
        world: WorldState,
        config: MatchConfig,
        maze: MazeData,
    ) -> None:
        world.time_left = config.mode.ffa_round_duration_sec
        world.sudden_death = False
        world.wall_blink = False
        world.wall_blink_timer = 0.0
        world.walls_dissolved = False
        world.hazard_cells = []
        world.warning_cells = []
        self._elim_counter = 0
        self._sudden_death_elapsed = 0.0
        self._round_finalized = False

        for tid in world.tanks:
            self._placement_points.setdefault(tid, 0.0)
            world.tanks[tid].eliminated_order = None

        # Compute final safe core BFS threshold from the last entry in ffa_flood_wave_safe_ratios
        ratios = config.mode.ffa_flood_wave_safe_ratios or list(
            config.mode.DEFAULT_FFA_WAVE_SAFE_RATIOS
        )
        final_ratio = ratios[-1]
        total_cells = maze.cols * maze.rows
        min_core_cells = max(1, math.ceil(total_cells * final_ratio))
        self._safe_core_dist = maze.max_bfs_dist
        for d in range(maze.max_bfs_dist + 1):
            count = sum(1 for dist in maze.bfs_dist.values() if dist <= d)
            if count >= min_core_cells:
                self._safe_core_dist = d
                break
        self._wave_thresholds = self._build_wave_thresholds(maze, ratios)

    def _build_wave_thresholds(
        self,
        maze: MazeData,
        ratios: list[float],
    ) -> list[int]:
        """Map ffa_flood_wave_safe_ratios to strictly decreasing BFS distance cutoffs."""
        if maze.max_bfs_dist <= self._safe_core_dist:
            return []

        total_cells = maze.cols * maze.rows
        cells_within = [
            sum(1 for dist in maze.bfs_dist.values() if dist <= d)
            for d in range(maze.max_bfs_dist + 1)
        ]

        thresholds: list[int] = []
        final_ratio = ratios[-1]
        candidates = range(self._safe_core_dist, maze.max_bfs_dist)

        for ratio in ratios:
            if ratio <= final_ratio + 1e-9:
                chosen_d = self._safe_core_dist
            else:
                target_cells = total_cells * ratio
                chosen_d = min(
                    candidates,
                    key=lambda d: (abs(cells_within[d] - target_cells), d),
                )
            if not thresholds or chosen_d < thresholds[-1]:
                thresholds.append(chosen_d)

        if not thresholds or thresholds[-1] > self._safe_core_dist:
            thresholds.append(self._safe_core_dist)
        return thresholds

    def _wave_index_for_dist(self, dist: int) -> int | None:
        if dist <= self._safe_core_dist:
            return None
        for idx, threshold in enumerate(self._wave_thresholds):
            if dist > threshold:
                return idx
        return None

    def _recompute_score(self, tank: TankState, config: MatchConfig) -> None:
        mc = config.mode
        placement = self._placement_points.get(tank.id, 0.0)
        tank.score = (
            mc.ffa_win_weight * tank.wins
            + mc.ffa_kill_weight * tank.kills
            + placement
            - mc.ffa_suicide_weight * tank.suicides
        )

    def on_tank_killed(
        self,
        world: WorldState,
        config: MatchConfig,
        victim: TankState,
        killer_id: str | None,
        cause: str,
    ) -> None:
        victim.deaths += 1
        victim.respawn_timer = 0.0
        victim.active_weapon = None
        victim.buffs = []

        self._elim_counter += 1
        victim.eliminated_order = self._elim_counter

        if killer_id is None or killer_id == victim.id:
            if cause != "poison":
                victim.suicides += 1
            self._recompute_score(victim, config)
            victim.last_score_tick = world.tick
        else:
            killer = world.tanks.get(killer_id)
            if killer is not None:
                killer.kills += 1
                self._recompute_score(killer, config)
                killer.last_score_tick = world.tick

    def _update_bfs_flood(
        self,
        world: WorldState,
        config: MatchConfig,
        maze: MazeData,
        dt: float,
        engine: SimulationEngine,
    ) -> None:
        mc = config.mode
        window = mc.ffa_flood_window_sec
        if not world.sudden_death and world.time_left > window:
            world.hazard_cells = []
            world.warning_cells = []
            return

        flood_elapsed = window if world.sudden_death else max(0.0, window - world.time_left)
        total_waves = len(self._wave_thresholds)
        if total_waves <= 0:
            world.hazard_cells = []
            world.warning_cells = []
            return

        warn_sec = mc.ffa_flood_warning_sec
        usable_span = max(0.1, window - warn_sec)
        wave_step = usable_span / total_waves

        hazards: list[tuple[int, int]] = []
        warnings: list[tuple[int, int]] = []

        for (c, r), dist in sorted(maze.bfs_dist.items()):
            wave_idx = self._wave_index_for_dist(dist)
            if wave_idx is None:
                continue
            warn_start = wave_idx * wave_step
            hazard_start = warn_start + warn_sec
            if flood_elapsed >= hazard_start:
                hazards.append((c, r))
            elif flood_elapsed >= warn_start:
                warnings.append((c, r))

        world.hazard_cells = hazards
        world.warning_cells = warnings

        if hazards:
            hazard_set = set(hazards)
            for tank in world.tanks.values():
                if not tank.alive:
                    continue
                cell = maze.world_to_cell(tank.x, tank.y)
                if cell in hazard_set:
                    tank.poison_tick_timer += dt
                    if tank.poison_tick_timer >= mc.ffa_poison_tick_interval:
                        tank.poison_tick_timer -= mc.ffa_poison_tick_interval
                        engine.apply_damage(
                            victim=tank,
                            attacker_id=None,
                            amount=mc.ffa_poison_damage,
                            source="poison",
                            cause="poison",
                        )
                else:
                    tank.poison_tick_timer = 0.0

    def on_tick(
        self,
        world: WorldState,
        config: MatchConfig,
        maze: MazeData,
        dt: float,
        engine: SimulationEngine,
    ) -> None:
        self._update_bfs_flood(world, config, maze, dt, engine)

        alive_count = sum(1 for t in world.tanks.values() if t.alive)
        if alive_count < 2:
            return

        # Forced Sudden Death when countdown reaches 0:00.0 with >= 2 survivors
        if not world.sudden_death and world.time_left <= 0.0:
            world.sudden_death = True
            world.time_left = 0.0
            world.wall_blink = True
            world.wall_blink_timer = config.mode.ffa_sudden_death_blink_sec
            self._sudden_death_elapsed = 0.0
            engine.emit_event("sudden_death_started", tick=world.tick)
            if world.wall_blink_timer <= 0.0 and not world.walls_dissolved:
                world.walls = [w for w in world.walls if not w.is_inner]
                world.wall_blink = False
                world.walls_dissolved = True
                engine.emit_event("walls_dissolved", tick=world.tick)
            return

        if world.sudden_death:
            self._sudden_death_elapsed += dt
            if world.wall_blink and not world.walls_dissolved:
                world.wall_blink_timer = max(0.0, world.wall_blink_timer - dt)
                if world.wall_blink_timer <= 0.0:
                    world.walls = [w for w in world.walls if not w.is_inner]
                    world.wall_blink = False
                    world.walls_dissolved = True
                    engine.emit_event("walls_dissolved", tick=world.tick)

    def check_round_end(
        self,
        world: WorldState,
        config: MatchConfig,
    ) -> tuple[bool, str | None]:
        alive = [t for t in world.tanks.values() if t.alive]
        if len(alive) == 1:
            return (True, alive[0].id)
        if len(alive) == 0:
            return (True, None)
        if (
            world.sudden_death
            and config.mode.ffa_sudden_death_max_sec > 0.0
            and self._sudden_death_elapsed >= config.mode.ffa_sudden_death_max_sec
        ):
            return (True, None)
        return (False, None)

    def on_round_end(
        self,
        world: WorldState,
        config: MatchConfig,
        winner_id: str | None,
    ) -> None:
        if self._round_finalized:
            return
        self._round_finalized = True

        if winner_id is not None and winner_id in world.tanks:
            winner = world.tanks[winner_id]
            winner.wins += 1
            self._recompute_score(winner, config)

        # Award placement points to eliminated tanks by reverse elimination order
        eliminated = [
            t for t in world.tanks.values()
            if t.id != winner_id and t.eliminated_order is not None
        ]
        eliminated.sort(key=lambda t: t.eliminated_order or 0, reverse=True)
        start_rank = 2 if winner_id is not None else 1
        for offset, tank in enumerate(eliminated):
            rank = start_rank + offset
            bonus = config.mode.ffa_placement_points.get(rank, 0.0)
            if bonus:
                self._placement_points[tank.id] = self._placement_points.get(tank.id, 0.0) + bonus
                self._recompute_score(tank, config)

    def compute_standings(
        self,
        world: WorldState,
        config: MatchConfig,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for tank in world.tanks.values():
            rows.append(
                {
                    "id": tank.id,
                    "name": tank.name,
                    "role": tank.role,
                    "color": tank.color,
                    "score": round(tank.score, 2),
                    "wins": tank.wins,
                    "kills": tank.kills,
                    "deaths": tank.deaths,
                    "suicides": tank.suicides,
                    "alive": tank.alive,
                }
            )
        rows.sort(
            key=lambda r: (
                -r["score"],
                -r["wins"],
                -r["kills"],
                r["deaths"],
                r["id"],
            )
        )
        return rows
