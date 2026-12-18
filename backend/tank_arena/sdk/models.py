from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Action(BaseModel):
    model_config = ConfigDict(frozen=True)

    move: Literal[-1, 0, 1] = 0
    turn: Literal[-1, 0, 1] = 0
    fire: bool = False
    use_item: bool = False
    interact: bool = False
    skill: int = 0


class HeldItemView(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    remaining_time: float
    max_duration: float = 20.0


class ActiveWeaponView(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    remaining_time: float
    charges: int | None = None
    charge_timer: float = 0.0
    charge_duration: float = 0.0


class BuffView(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    stacks: int
    remaining_time: float


class TankView(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    team_id: str | None = None
    x: float
    y: float
    angle: float
    speed: float = 0.0
    hp: int
    max_hp: int
    alive: bool
    invuln: bool
    held_item: HeldItemView | None = None
    active_weapon: ActiveWeaponView | None = None
    buffs: list[BuffView] = Field(default_factory=list)


class SelfTankView(TankView):
    """本方坦克状态，包含弹药、射击冷却和激光蓄力信息。"""

    @property
    def is_charging_laser(self) -> bool:
        """是否正在蓄力发射激光。蓄力期间仅响应 move 指令。"""
        weapon = self.active_weapon
        return weapon is not None and weapon.id == "laser" and weapon.charge_timer > 0

    model_config = ConfigDict(frozen=True)

    ammo: int
    max_ammo: int
    fire_cooldown: float
    invuln_timer: float


class BulletView(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    x: float
    y: float
    vx: float
    vy: float
    bounces_left: int
    age: float
    owner_id: str


class PowerUpView(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    item_type: str
    slot: Literal["weapon", "buff", "instant"]
    x: float
    y: float


class WallView(BaseModel):
    model_config = ConfigDict(frozen=True)

    x1: float
    y1: float
    x2: float
    y2: float
    wall_type: Literal["solid", "destructible"] = "solid"


class MatchView(BaseModel):
    model_config = ConfigDict(frozen=True)

    mode_id: str
    round_index: int
    total_rounds: int
    elapsed: float
    time_left: float
    scores: dict[str, int | float] = Field(default_factory=dict)
    tick: int


class MapInfoView(BaseModel):
    model_config = ConfigDict(frozen=True)

    cols: int
    rows: int
    cell_size: float


class Observation(BaseModel):
    model_config = ConfigDict(frozen=True)

    self_tank: SelfTankView
    # 激光在对手的公开道具栏中显示至发射、到期、被替换或阵亡。
    tanks: list[TankView]
    bullets: list[BulletView]
    powerups: list[PowerUpView]
    walls: tuple[WallView, ...]
    hazard_cells: list[tuple[int, int]]
    warning_cells: list[tuple[int, int]]
    safe_center: tuple[int, int]
    final_showdown: bool
    match: MatchView
    map_info: MapInfoView
