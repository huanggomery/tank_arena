from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from tank_arena.core.config import MatchConfig, ParticipantConfig, load_match_config
from tank_arena.core.engine import DEFAULT_COLORS
from tank_arena.core.types import StepResult, WorldState
from tank_arena.sdk.models import Observation

from .actions import compute_action_availability


def build_rl_match_config(
    config: MatchConfig | Mapping[str, Any] | None = None,
    *,
    mode_id: str | None = None,
    num_agents: int | None = None,
    config_path: Path | str | None = None,
    repo_root: Path | None = None,
) -> MatchConfig:
    """Build a MatchConfig for RL environments with deterministic participant IDs."""
    match_cfg = load_match_config(config, repo_root=repo_root, config_path=config_path)

    if mode_id is not None:
        match_cfg.mode.mode_id = mode_id

    if num_agents is not None:
        if num_agents < 2:
            raise ValueError(f"Tank Arena requires at least 2 agents, got {num_agents}")
        if not match_cfg.participants or len(match_cfg.participants) != num_agents:
            match_cfg.participants = [
                ParticipantConfig(
                    id=f"p{i}",
                    name=f"P{i}",
                    role="bot",
                    color=DEFAULT_COLORS[i % len(DEFAULT_COLORS)],
                )
                for i in range(num_agents)
            ]
    elif not match_cfg.participants:
        match_cfg.participants = [
            ParticipantConfig(
                id=f"p{i}",
                name=f"P{i}",
                role="bot",
                color=DEFAULT_COLORS[i % len(DEFAULT_COLORS)],
            )
            for i in range(2)
        ]
    elif len(match_cfg.participants) < 2:
        raise ValueError(
            f"Tank Arena requires at least 2 participants, got {len(match_cfg.participants)}"
        )

    return match_cfg


def build_agent_info(
    world: WorldState,
    agent_id: str,
    obs: Observation,
    *,
    events: list[dict[str, Any]],
    step_result: StepResult | None = None,
    include_raw_obs: bool = False,
    include_standings: bool = False,
    ticks_elapsed: int = 0,
) -> dict[str, Any]:
    """Construct objective per-agent info dictionary."""
    tank = world.tanks[agent_id]
    info: dict[str, Any] = {
        "tick": world.tick,
        "round": world.round_index,
        "total_rounds": world.total_rounds,
        "elapsed": round(world.elapsed, 4),
        "time_left": round(world.time_left, 4),
        "ticks_elapsed": ticks_elapsed,
        "alive": tank.alive,
        "hp": tank.hp,
        "max_hp": tank.max_hp,
        "ammo": tank.ammo,
        "kills": tank.kills,
        "deaths": tank.deaths,
        "suicides": tank.suicides,
        "wins": tank.wins,
        "score": round(tank.score, 4),
        "final_showdown": world.final_showdown,
        "round_over": world.round_over,
        "match_over": world.match_over,
        "round_winner_id": world.round_winner_id,
        "action_availability": compute_action_availability(obs),
        "events": events,
    }
    if include_raw_obs:
        info["raw_obs"] = obs
    if include_standings and step_result is not None:
        info["standings"] = step_result.standings
    return info


def is_ffa_time_draw(world: WorldState) -> bool:
    """Return True iff a free_for_all round ended in a time-limit draw with >= 2 survivors."""
    if world.mode_id != "free_for_all" or not world.round_over:
        return False
    alive_count = sum(1 for t in world.tanks.values() if t.alive)
    return world.round_winner_id is None and world.time_left <= 0.0 and alive_count >= 2


def render_world_ansi(world: WorldState) -> str:
    """Render a compact ASCII summary of the current maze cell occupancy."""
    cols, rows, cs = world.cols, world.rows, world.cell_size
    grid = [["." for _ in range(cols)] for _ in range(rows)]

    for c, r in world.warning_cells:
        if 0 <= r < rows and 0 <= c < cols:
            grid[r][c] = "~"
    for c, r in world.hazard_cells:
        if 0 <= r < rows and 0 <= c < cols:
            grid[r][c] = "#"
    for pu in world.powerups:
        c = max(0, min(cols - 1, int(pu.x // cs)))
        r = max(0, min(rows - 1, int(pu.y // cs)))
        grid[r][c] = pu.item_type[0].lower()
    for b in world.bullets:
        if not b.alive:
            continue
        c = max(0, min(cols - 1, int(b.x // cs)))
        r = max(0, min(rows - 1, int(b.y // cs)))
        grid[r][c] = "*"
    for idx, tank in enumerate(world.tanks.values()):
        if not tank.alive:
            continue
        c = max(0, min(cols - 1, int(tank.x // cs)))
        r = max(0, min(rows - 1, int(tank.y // cs)))
        grid[r][c] = str(idx) if idx < 10 else "T"

    header = (
        f"Mode={world.mode_id} Round={world.round_index}/{world.total_rounds} "
        f"Tick={world.tick} TimeLeft={world.time_left:.1f}s "
        f"Showdown={world.final_showdown}"
    )
    border = "+" + "-" * cols + "+"
    lines = [header, border]
    for row in grid:
        lines.append("|" + "".join(row) + "|")
    lines.append(border)
    return "\n".join(lines)
