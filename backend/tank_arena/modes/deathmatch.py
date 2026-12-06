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
class DeathmatchMode(BaseGameMode):
    mode_id = "deathmatch"
    display_name = "Deathmatch"
    description = "限时无限复活，安全出生点+无敌保护，按净击杀数排名"

    def scoreboard_schema(self) -> list[ScoreboardColumn]:
        return [
            ScoreboardColumn(key="net_kills", label="NET", type="int", primary_sort=True, order="desc"),
            ScoreboardColumn(key="kills", label="K", type="int", primary_sort=False, order="desc"),
            ScoreboardColumn(key="deaths", label="D", type="int", primary_sort=False, order="asc"),
        ]

    def on_match_start(self, world: WorldState, config: MatchConfig) -> None:
        world.total_rounds = 1

    def on_round_start(
        self,
        world: WorldState,
        config: MatchConfig,
        maze: MazeData,
    ) -> None:
        world.time_left = config.mode.dm_duration_sec
        world.final_showdown = False
        world.wall_blink = False
        world.walls_dissolved = False
        world.showdown_walls = []
        world.hazard_cells = []
        world.warning_cells = []

    def on_tank_killed(
        self,
        world: WorldState,
        config: MatchConfig,
        victim: TankState,
        killer_id: str | None,
        cause: str,
    ) -> None:
        victim.deaths += 1
        victim.respawn_timer = config.mode.dm_respawn_delay
        victim.speed = 0.0
        victim.held_item = None
        victim.active_weapon = None
        victim.buffs = []

        if killer_id is None or killer_id == victim.id:
            victim.suicides += 1
            victim.score = float(victim.kills - victim.suicides)
            victim.last_score_tick = world.tick
        else:
            killer = world.tanks.get(killer_id)
            if killer is not None:
                killer.kills += 1
                killer.score = float(killer.kills - killer.suicides)
                killer.last_score_tick = world.tick

    def _pick_safest_cell(
        self,
        world: WorldState,
        maze: MazeData,
        exclude_id: str,
    ) -> tuple[float, float]:
        hazards = set(world.hazard_cells)
        best_score = -1.0
        best_pos = maze.cell_center(*maze.safe_center)

        threats: list[tuple[float, float]] = [
            (t.x, t.y)
            for t in world.tanks.values()
            if t.alive and t.id != exclude_id
        ]
        threats.extend((b.x, b.y) for b in world.bullets if b.alive)

        for r in range(maze.rows):
            for c in range(maze.cols):
                if (c, r) in hazards:
                    continue
                cx, cy = maze.cell_center(c, r)
                if not threats:
                    min_dist = 1e9
                else:
                    min_dist = min(math.hypot(cx - tx, cy - ty) for tx, ty in threats)
                if min_dist > best_score:
                    best_score = min_dist
                    best_pos = (cx, cy)
        return best_pos

    def on_tick(
        self,
        world: WorldState,
        config: MatchConfig,
        maze: MazeData,
        dt: float,
        engine: SimulationEngine,
    ) -> None:
        for tank in world.tanks.values():
            if tank.alive:
                continue
            if tank.respawn_timer > 0.0:
                tank.respawn_timer = max(0.0, tank.respawn_timer - dt)
            if tank.respawn_timer <= 0.0:
                rx, ry = self._pick_safest_cell(world, maze, exclude_id=tank.id)
                tank.x = rx
                tank.y = ry
                tank.angle = float(engine.rng.uniform(0.0, math.tau))
                tank.speed = 0.0
                tank.hp = tank.max_hp
                tank.ammo = tank.max_ammo
                tank.fire_cooldown = 0.0
                tank.ammo_refill_timer = 0.0
                tank.hit_flash_timer = 0.0
                tank.poison_tick_timer = 0.0
                tank.alive = True
                tank.invuln_timer = config.mode.dm_respawn_invuln
                tank.held_item = None
                tank.active_weapon = None
                tank.buffs = []
                engine.emit_event("tank_respawned", tank_id=tank.id, x=round(rx, 2), y=round(ry, 2))

    def check_round_end(
        self,
        world: WorldState,
        config: MatchConfig,
    ) -> tuple[bool, str | None]:
        if world.time_left <= 0.0:
            standings = self.compute_standings(world, config)
            winner_id = standings[0]["id"] if standings else None
            return (True, winner_id)
        return (False, None)

    def compute_standings(
        self,
        world: WorldState,
        config: MatchConfig,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for tank in world.tanks.values():
            net_kills = tank.kills - tank.suicides
            rows.append(
                {
                    "id": tank.id,
                    "name": tank.name,
                    "role": tank.role,
                    "color": tank.color,
                    "net_kills": net_kills,
                    "kills": tank.kills,
                    "deaths": tank.deaths,
                    "suicides": tank.suicides,
                    "wins": tank.wins,
                    "score": float(net_kills),
                    "alive": tank.alive,
                    "_last_score_tick": tank.last_score_tick,
                }
            )
        rows.sort(
            key=lambda r: (
                -r["net_kills"],
                r["deaths"],
                r["_last_score_tick"],
                r["id"],
            )
        )
        for r in rows:
            r.pop("_last_score_tick", None)
        return rows
