from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
import math
from pathlib import Path
from typing import Any


def _wall_coords(wall: Any) -> tuple[float, float, float, float]:
    if isinstance(wall, Mapping):
        return (
            float(wall["x1"]),
            float(wall["y1"]),
            float(wall["x2"]),
            float(wall["y2"]),
        )
    return (float(wall.x1), float(wall.y1), float(wall.x2), float(wall.y2))


def bfs_reachable_cells(
    cols: int,
    rows: int,
    cell_size: float,
    walls: Sequence[Any],
    start: tuple[int, int] = (0, 0),
    blocked_cells: set[tuple[int, int]] | None = None,
) -> set[tuple[int, int]]:
    """Compute BFS reachable cells from raw wall segments only (opaque-box check)."""
    blocked = blocked_cells or set()
    if not (0 <= start[0] < cols and 0 <= start[1] < rows) or start in blocked:
        return set()

    eps = max(1e-5, cell_size * 1e-6)
    vertical_walls: list[tuple[float, float, float]] = []
    horizontal_walls: list[tuple[float, float, float]] = []

    for w in walls:
        x1, y1, x2, y2 = _wall_coords(w)
        if abs(x1 - x2) <= eps and abs(y1 - y2) > eps:
            lo, hi = (y1, y2) if y1 <= y2 else (y2, y1)
            vertical_walls.append(((x1 + x2) * 0.5, lo, hi))
        elif abs(y1 - y2) <= eps and abs(x1 - x2) > eps:
            lo, hi = (x1, x2) if x1 <= x2 else (x2, x1)
            horizontal_walls.append(((y1 + y2) * 0.5, lo, hi))

    def has_vertical_wall(bx: float, my: float) -> bool:
        return any(
            abs(wx - bx) <= eps and wy_lo <= my <= wy_hi
            for wx, wy_lo, wy_hi in vertical_walls
        )

    def has_horizontal_wall(by: float, mx: float) -> bool:
        return any(
            abs(wy - by) <= eps and wx_lo <= mx <= wx_hi
            for wy, wx_lo, wx_hi in horizontal_walls
        )

    visited: set[tuple[int, int]] = {start}
    queue: deque[tuple[int, int]] = deque([start])

    while queue:
        c, r = queue.popleft()
        mx = (c + 0.5) * cell_size
        my = (r + 0.5) * cell_size

        # Right neighbor (c + 1, r)
        if c + 1 < cols and (c + 1, r) not in visited and (c + 1, r) not in blocked:
            if not has_vertical_wall((c + 1) * cell_size, my):
                visited.add((c + 1, r))
                queue.append((c + 1, r))

        # Left neighbor (c - 1, r)
        if c - 1 >= 0 and (c - 1, r) not in visited and (c - 1, r) not in blocked:
            if not has_vertical_wall(c * cell_size, my):
                visited.add((c - 1, r))
                queue.append((c - 1, r))

        # Down neighbor (c, r + 1)
        if r + 1 < rows and (c, r + 1) not in visited and (c, r + 1) not in blocked:
            if not has_horizontal_wall((r + 1) * cell_size, mx):
                visited.add((c, r + 1))
                queue.append((c, r + 1))

        # Up neighbor (c, r - 1)
        if r - 1 >= 0 and (c, r - 1) not in visited and (c, r - 1) not in blocked:
            if not has_horizontal_wall(r * cell_size, mx):
                visited.add((c, r - 1))
                queue.append((c, r - 1))

    return visited


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def assert_valid_observation(obs: Any) -> None:
    from tank_arena_sdk import Observation

    assert isinstance(obs, Observation)
    assert obs.map_info.cols > 0
    assert obs.map_info.rows > 0
    assert math.isfinite(obs.map_info.cell_size) and obs.map_info.cell_size > 0.0
    assert 0 <= obs.safe_center[0] < obs.map_info.cols
    assert 0 <= obs.safe_center[1] < obs.map_info.rows

    st = obs.self_tank
    assert math.isfinite(st.x) and math.isfinite(st.y) and math.isfinite(st.angle)
    assert 0 <= st.hp <= st.max_hp
    assert 0 <= st.ammo <= st.max_ammo
    assert math.isfinite(st.fire_cooldown) and st.fire_cooldown >= 0.0
    assert math.isfinite(st.invuln_timer) and st.invuln_timer >= 0.0

    for t in obs.tanks:
        assert math.isfinite(t.x) and math.isfinite(t.y) and math.isfinite(t.angle)
        assert 0 <= t.hp <= t.max_hp

    for b in obs.bullets:
        assert math.isfinite(b.x) and math.isfinite(b.y)
        assert math.isfinite(b.vx) and math.isfinite(b.vy)
        assert b.bounces_left >= 0
        assert math.isfinite(b.age) and b.age >= 0.0

    for p in obs.powerups:
        assert math.isfinite(p.x) and math.isfinite(p.y)

    for w in obs.walls:
        assert (
            math.isfinite(w.x1)
            and math.isfinite(w.y1)
            and math.isfinite(w.x2)
            and math.isfinite(w.y2)
        )

    m = obs.match
    assert math.isfinite(m.elapsed) and m.elapsed >= 0.0
    assert math.isfinite(m.time_left) and m.time_left >= 0.0
    assert _is_int(m.tick) and m.tick >= 0
    assert _is_int(m.round_index) and m.round_index >= 0
    assert _is_int(m.total_rounds) and m.total_rounds >= 0


def assert_valid_replay_schema(replay: Mapping[str, Any]) -> None:
    assert isinstance(replay, Mapping), "Replay must be a Mapping"
    required_top = {
        "match_id",
        "created_at",
        "seed",
        "config",
        "participants",
        "standings",
        "scoreboard_schema",
        "rounds",
    }
    missing = required_top - set(replay.keys())
    assert not missing, f"Replay missing top-level keys: {sorted(missing)}"
    assert isinstance(replay["match_id"], str) and replay["match_id"]
    assert isinstance(replay["config"], Mapping), "Replay 'config' must be a Mapping"
    assert isinstance(replay["participants"], list), "Replay 'participants' must be a list"
    assert isinstance(replay["standings"], list), "Replay 'standings' must be a list"
    assert isinstance(replay["scoreboard_schema"], list), (
        "Replay 'scoreboard_schema' must be a list"
    )
    assert isinstance(replay["rounds"], list) and len(replay["rounds"]) >= 1

    for rnd in replay["rounds"]:
        assert isinstance(rnd, Mapping), "Replay round must be a Mapping"
        for key in ("frames", "deaths", "events", "bot_diagnostics"):
            assert key in rnd, f"Replay round missing '{key}'"
        assert isinstance(rnd["frames"], list), "Replay round 'frames' must be a list"
        assert isinstance(rnd["deaths"], list), "Replay round 'deaths' must be a list"
        assert isinstance(rnd["events"], list), "Replay round 'events' must be a list"
        assert isinstance(rnd["bot_diagnostics"], Mapping), (
            "Replay round 'bot_diagnostics' must be a Mapping"
        )


def assert_valid_ws_init(frame: Mapping[str, Any]) -> None:
    assert isinstance(frame, Mapping), "WS init frame must be a Mapping"
    assert frame.get("type") == "init"
    for key in ("match_id", "config", "scoreboard_schema", "participants", "map"):
        assert key in frame, f"WS init frame missing '{key}'"
    assert isinstance(frame["match_id"], str) and frame["match_id"]
    assert isinstance(frame["config"], Mapping), "WS init 'config' must be a Mapping"
    assert isinstance(frame["scoreboard_schema"], list), (
        "WS init 'scoreboard_schema' must be a list"
    )
    assert isinstance(frame["participants"], list), "WS init 'participants' must be a list"

    map_obj = frame["map"]
    assert isinstance(map_obj, Mapping), "WS init 'map' must be a Mapping"
    for key in ("cols", "rows", "cell_size", "walls", "safe_center"):
        assert key in map_obj, f"WS init map missing '{key}'"

    cols = map_obj["cols"]
    rows = map_obj["rows"]
    cell_size = map_obj["cell_size"]
    assert _is_int(cols) and cols > 0, f"WS init map 'cols' must be int > 0, got {cols!r}"
    assert _is_int(rows) and rows > 0, f"WS init map 'rows' must be int > 0, got {rows!r}"
    assert _is_finite_number(cell_size) and float(cell_size) > 0.0, (
        f"WS init map 'cell_size' must be finite > 0, got {cell_size!r}"
    )
    assert isinstance(map_obj["walls"], list), "WS init map 'walls' must be a list"

    safe_center = map_obj["safe_center"]
    assert (
        isinstance(safe_center, Sequence)
        and not isinstance(safe_center, (str, bytes))
        and len(safe_center) == 2
    ), f"WS init map 'safe_center' must be a 2-element sequence, got {safe_center!r}"
    sc_x, sc_y = safe_center[0], safe_center[1]
    assert _is_int(sc_x) and 0 <= sc_x < cols, (
        f"WS init map 'safe_center[0]' out of [0, {cols - 1}]: {sc_x!r}"
    )
    assert _is_int(sc_y) and 0 <= sc_y < rows, (
        f"WS init map 'safe_center[1]' out of [0, {rows - 1}]: {sc_y!r}"
    )


def assert_valid_ws_state(frame: Mapping[str, Any]) -> None:
    assert isinstance(frame, Mapping), "WS state frame must be a Mapping"
    assert frame.get("type") == "state"
    required = (
        "tick",
        "round",
        "total_rounds",
        "elapsed",
        "time_left",
        "paused",
        "speed",
        "final_showdown",
        "wall_blink",
        "walls_dissolved",
        "tanks",
        "bullets",
        "powerups",
        "hazard_cells",
        "warning_cells",
        "events",
        "standings",
    )
    for key in required:
        assert key in frame, f"WS state frame missing '{key}'"

    for key in ("tick", "round", "total_rounds", "speed"):
        assert _is_int(frame[key]), (
            f"WS state '{key}' must be int (not bool), got {frame[key]!r}"
        )
    for key in ("elapsed", "time_left"):
        val = frame[key]
        assert _is_finite_number(val) and float(val) >= 0.0, (
            f"WS state '{key}' must be finite >= 0, got {val!r}"
        )
    for key in ("paused", "final_showdown", "wall_blink", "walls_dissolved"):
        assert isinstance(frame[key], bool), (
            f"WS state '{key}' must be bool, got {frame[key]!r}"
        )
    for key in (
        "tanks",
        "bullets",
        "powerups",
        "hazard_cells",
        "warning_cells",
        "events",
        "standings",
    ):
        assert isinstance(frame[key], list), f"WS state '{key}' must be a list"


def assert_clean_contestants_dir(contestants_dir: Path) -> None:
    assert contestants_dir.exists() and contestants_dir.is_dir()
    entries = {p.name for p in contestants_dir.iterdir()}
    unexpected = entries - {".gitkeep"}
    assert not unexpected, f"contestants/ contains unexpected entries: {sorted(unexpected)}"
