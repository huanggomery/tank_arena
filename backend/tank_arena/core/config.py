from __future__ import annotations

from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field, model_validator


class PhysicsConfig(BaseModel):
    dt: float = Field(default=1.0 / 60.0, gt=0.0)
    cell_size: float = Field(default=100.0, gt=0.0)
    tank_radius: float = Field(default=14.0, gt=0.0)
    bullet_radius: float = Field(default=4.0, gt=0.0)
    barrel_length: float = Field(default=20.0, gt=0.0)
    pickup_radius: float = Field(default=24.0, gt=0.0)
    forward_speed: float = Field(default=150.0, gt=0.0)
    backward_speed: float = Field(default=100.0, gt=0.0)
    turn_speed: float = Field(default=3.4, gt=0.0)
    bullet_speed: float = Field(default=260.0, gt=0.0)
    max_ammo: int = Field(default=5, ge=1)
    fire_cooldown: float = Field(default=0.2, ge=0.0)
    ammo_refill_interval: float = Field(default=1.2, gt=0.0)
    bullet_lifetime: float = Field(default=6.0, gt=0.0)
    bullet_max_bounces: int = Field(default=6, ge=0)
    self_damage_enabled: bool = True
    self_damage_grace: float = Field(default=0.15, ge=0.0)
    tank_max_hp: int = Field(default=1, ge=1, le=10)
    hit_flash_duration: float = Field(default=0.12, ge=0.0)
    wall_slide_iterations: int = Field(default=3, ge=1)
    ccd_max_substeps: int = Field(default=8, ge=1)


class MazeConfig(BaseModel):
    MAZE_PRESETS: ClassVar[dict[str, tuple[int, int]]] = {
        "small": (7, 5),
        "medium": (10, 7),
        "large": (13, 9),
    }

    map_size: Literal["small", "medium", "large"] = "small"
    cols: int = Field(default=7, ge=3)
    rows: int = Field(default=5, ge=3)
    loop_ratio: float = Field(default=0.28, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _sync_preset_dimensions(self) -> MazeConfig:
        preset_cols, preset_rows = self.MAZE_PRESETS[self.map_size]
        if "cols" not in self.model_fields_set:
            self.cols = preset_cols
        if "rows" not in self.model_fields_set:
            self.rows = preset_rows
        return self


class RapidFireConfig(BaseModel):
    enabled: bool = True
    duration: float = Field(default=7.0, gt=0.0)
    burst_count: int = Field(default=5, ge=1)
    burst_interval: float = Field(default=0.06, gt=0.0)


class ShieldConfig(BaseModel):
    enabled: bool = True
    duration: float = Field(default=7.0, gt=0.0)
    max_hits: int = Field(default=3, ge=1)


class LaserConfig(BaseModel):
    enabled: bool = True
    duration: float = Field(default=7.0, gt=0.0)
    charges: int = Field(default=1, ge=1)
    max_length_cells: float = Field(default=12.0, gt=0.0)
    max_bounces: int = Field(default=5, ge=0)
    flash_duration: float = Field(default=0.25, ge=0.0)


class PowerUpConfig(BaseModel):
    enabled: bool = True
    first_spawn_delay: float = Field(default=5.0, ge=0.0)
    spawn_interval: float = Field(default=10.0, gt=0.0)
    max_on_map: int = Field(default=3, ge=0)
    min_spawn_tank_distance_cells: float = Field(default=1.5, ge=0.0)
    rapid_fire: RapidFireConfig = Field(default_factory=RapidFireConfig)
    shield: ShieldConfig = Field(default_factory=ShieldConfig)
    laser: LaserConfig = Field(default_factory=LaserConfig)
    custom_items: dict[str, dict[str, Any]] = Field(default_factory=dict)


class ModeConfig(BaseModel):
    mode_id: str = "free_for_all"
    dm_duration_sec: float = Field(default=180.0, ge=5.0, le=3600.0)
    dm_respawn_delay: float = Field(default=2.0, ge=0.0)
    dm_respawn_invuln: float = Field(default=1.5, ge=0.0)
    ffa_num_rounds: int = Field(default=10, ge=1, le=600)
    ffa_round_duration_sec: float = Field(default=90.0, ge=5.0, le=600.0)
    ffa_win_weight: float = 5.0
    ffa_kill_weight: float = 2.0
    ffa_placement_points: dict[int, float] = Field(default_factory=lambda: {2: 2.0, 3: 1.0})
    ffa_suicide_weight: float = 1.0
    ffa_flood_window_sec: float = 25.0
    ffa_flood_warning_sec: float = 2.5
    ffa_safe_core_ratio: float = Field(default=0.30, gt=0.0, le=1.0)
    ffa_poison_tick_interval: float = Field(default=0.5, gt=0.0)
    ffa_poison_damage: int = Field(default=1, ge=1)
    ffa_sudden_death_blink_sec: float = Field(default=2.0, ge=0.0)
    ffa_sudden_death_max_sec: float = Field(default=120.0, ge=0.0)


class ParticipantConfig(BaseModel):
    id: str
    name: str
    role: Literal["human_p1", "human_p2", "bot"] = "bot"
    color: str = "#16a34a"
    team_id: str | None = None
    bot_id: str | None = None


class MatchConfig(BaseModel):
    physics: PhysicsConfig = Field(default_factory=PhysicsConfig)
    maze: MazeConfig = Field(default_factory=MazeConfig)
    powerups: PowerUpConfig = Field(default_factory=PowerUpConfig)
    mode: ModeConfig = Field(default_factory=ModeConfig)
    participants: list[ParticipantConfig] = Field(default_factory=list)
    replay_keyframe_interval: float = Field(default=0.5, gt=0.0)
    pre_death_window_sec: float = Field(default=2.0, ge=0.0)
    pre_death_keyframe_interval: float = Field(default=0.25, gt=0.0)
