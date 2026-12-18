from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass
class WallSegment:
    x1: float
    y1: float
    x2: float
    y2: float
    is_inner: bool = False
    wall_type: Literal["solid", "destructible"] = "solid"
    hp: int | None = None


@dataclass
class ActiveWeaponState:
    id: str
    remaining_time: float
    charges: int | None = None
    burst_remaining: int = 0
    burst_timer: float = 0.0
    charge_timer: float = 0.0
    charge_duration: float = 0.0
    aim_points: list[list[float]] = field(default_factory=list)
    charge_just_started: bool = False
    # 仅供对手观察。沿用激活前的道具与霰弹计时，避免通过消失的图标推断激活帧。
    public_item: HeldItemState | None = None
    public_weapon: ActiveWeaponState | None = None


@dataclass
class HeldItemState:
    id: str
    remaining_time: float
    max_duration: float


@dataclass
class BuffState:
    id: str
    stacks: int
    remaining_time: float


@dataclass
class TankState:
    id: str
    name: str
    role: Literal["human_p1", "human_p2", "bot"] = "bot"
    color: str = "#16a34a"
    team_id: str | None = None
    x: float = 0.0
    y: float = 0.0
    angle: float = 0.0
    speed: float = 0.0
    hp: int = 1
    max_hp: int = 1
    ammo: int = 7
    max_ammo: int = 7
    fire_cooldown: float = 0.0
    ammo_refill_timer: float = 0.0
    alive: bool = True
    invuln_timer: float = 0.0
    respawn_timer: float = 0.0
    hit_flash_timer: float = 0.0
    poison_tick_timer: float = 0.0
    held_item: HeldItemState | None = None
    active_weapon: ActiveWeaponState | None = None
    buffs: list[BuffState] = field(default_factory=list)
    kills: int = 0
    deaths: int = 0
    suicides: int = 0
    wins: int = 0
    score: float = 0.0
    last_score_tick: int = 0
    eliminated_order: int | None = None


# 回放弹道顶点按（逻辑帧，横坐标，纵坐标）保存，帧的小数部分表示帧内碰撞时刻。
ShotPoint = tuple[float, float, float]


@dataclass
class BulletState:
    id: str
    owner_id: str
    x: float
    y: float
    vx: float
    vy: float
    bounces_left: int = 6
    bounces_made: int = 0
    age: float = 0.0
    alive: bool = True
    # 只记录出膛点和反弹点，直线段由回放按时间插值。
    trail: list[ShotPoint] = field(default_factory=list)


@dataclass
class PowerUpPickup:
    id: str
    item_type: str
    slot: Literal["weapon", "buff", "instant"]
    x: float
    y: float


@dataclass
class ZoneState:
    id: str
    zone_type: str
    x: float
    y: float
    radius: float
    team_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ObjectiveState:
    id: str
    objective_type: str
    x: float
    y: float
    status: str = "idle"
    progress: float = 0.0
    holder_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ScoreboardColumn:
    key: str
    label: str
    type: Literal["int", "float", "string"]
    primary_sort: bool = False
    order: Literal["desc", "asc"] = "desc"


@dataclass
class GameEvent:
    type: str
    tick: int
    elapsed: float
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "tick": self.tick,
            "elapsed": self.elapsed,
            **self.data,
        }


@dataclass
class WorldState:
    cols: int
    rows: int
    cell_size: float
    walls: list[WallSegment] = field(default_factory=list)
    showdown_walls: list[WallSegment] = field(default_factory=list)
    tanks: dict[str, TankState] = field(default_factory=dict)
    bullets: list[BulletState] = field(default_factory=list)
    powerups: list[PowerUpPickup] = field(default_factory=list)
    hazard_cells: list[tuple[int, int]] = field(default_factory=list)
    warning_cells: list[tuple[int, int]] = field(default_factory=list)
    safe_center: tuple[int, int] = (0, 0)
    bfs_distances: list[list[int]] = field(default_factory=list)
    zones: list[ZoneState] = field(default_factory=list)
    objectives: list[ObjectiveState] = field(default_factory=list)
    mode_id: str = "free_for_all"
    round_index: int = 1
    total_rounds: int = 10
    tick: int = 0
    elapsed: float = 0.0
    time_left: float = 90.0
    final_showdown: bool = False
    wall_blink: bool = False
    wall_blink_timer: float = 0.0
    walls_dissolved: bool = False
    powerup_spawn_timer: float = 0.0
    next_bullet_seq: int = 1
    next_pickup_seq: int = 1
    events: list[GameEvent] = field(default_factory=list)
    round_over: bool = False
    round_winner_id: str | None = None
    match_over: bool = False


@dataclass
class StepResult:
    tick: int
    round_index: int
    elapsed: float
    time_left: float
    final_showdown: bool
    wall_blink: bool
    walls_dissolved: bool
    round_over: bool
    round_winner_id: str | None
    match_over: bool
    events: list[dict[str, Any]]
    standings: list[dict[str, Any]]
    state_snapshot: dict[str, Any]
    # 仅供录像写入器使用，实时快照和选手观测不携带弹道历史。
    fatal_shots: dict[str, list[ShotPoint]] = field(default_factory=dict)

    def snapshot(self) -> dict[str, Any]:
        return self.state_snapshot
