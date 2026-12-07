from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import os
from pathlib import Path
import tomllib
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

DEFAULT_CONFIG_FILENAME = "game_config.toml"
CONFIG_ENV_VAR = "TANK_ARENA_CONFIG"
_REPLACE_DICT_KEYS = frozenset({"ffa_placement_points", "custom_items"})


class PhysicsConfig(BaseModel):
    dt: float = Field(default=1.0 / 60.0, gt=0.0)
    cell_size: float = Field(default=100.0, gt=0.0)
    tank_radius: float = Field(default=14.0, gt=0.0)
    bullet_radius: float = Field(default=4.0, gt=0.0)
    barrel_length: float = Field(default=20.0, gt=0.0)
    pickup_radius: float = Field(default=24.0, gt=0.0)
    forward_speed: float = Field(default=150.0, gt=0.0)
    backward_speed: float = Field(default=100.0, gt=0.0)
    acceleration: float = Field(default=900.0, ge=0.0)
    deceleration: float = Field(default=1100.0, ge=0.0)
    turn_speed: float = Field(default=3.4, gt=0.0)
    bullet_speed: float = Field(default=340.0, gt=0.0)
    max_ammo: int = Field(default=7, ge=1)
    fire_cooldown: float = Field(default=0.2, ge=0.0)
    ammo_refill_interval: float = Field(default=0.9, gt=0.0)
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
        "small": (10, 7),
        "medium": (13, 9),
        "large": (16, 11),
    }

    map_size: Literal["small", "medium", "large"] = "large"
    cols: int = Field(default=16, ge=3)
    rows: int = Field(default=11, ge=3)
    loop_ratio: float = Field(default=0.28, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _sync_preset_dimensions(self) -> MazeConfig:
        preset_cols, preset_rows = self.MAZE_PRESETS[self.map_size]
        if "cols" not in self.model_fields_set:
            self.cols = preset_cols
        if "rows" not in self.model_fields_set:
            self.rows = preset_rows
        return self


class ShotgunConfig(BaseModel):
    enabled: bool = True
    duration: float = Field(default=5.0, gt=0.0)
    pellet_count: int = Field(default=3, ge=1)
    spread_angle_deg: float = Field(default=24.0, ge=0.0, le=180.0)


class ShieldConfig(BaseModel):
    enabled: bool = True
    duration: float = Field(default=5.0, gt=0.0)
    max_hits: int = Field(default=1, ge=1)


class LaserConfig(BaseModel):
    enabled: bool = True
    charges: int = Field(default=1, ge=1)
    max_length_cells: float = Field(default=12.0, gt=0.0)
    max_bounces: int = Field(default=5, ge=0)
    flash_duration: float = Field(default=0.25, ge=0.0)
    charge_duration: float = Field(default=0.15, ge=0.0)


class PowerUpConfig(BaseModel):
    enabled: bool = True
    first_spawn_delay: float = Field(default=5.0, ge=0.0)
    spawn_interval: float = Field(default=10.0, gt=0.0)
    max_on_map: int = Field(default=3, ge=0)
    min_spawn_tank_distance_cells: float = Field(default=1.5, ge=0.0)
    inventory_ttl: float = Field(default=20.0, gt=0.0)
    shotgun: ShotgunConfig = Field(default_factory=ShotgunConfig)
    shield: ShieldConfig = Field(default_factory=ShieldConfig)
    laser: LaserConfig = Field(default_factory=LaserConfig)
    custom_items: dict[str, dict[str, Any]] = Field(default_factory=dict)


class ModeConfig(BaseModel):
    DEFAULT_FFA_WAVE_SAFE_RATIOS: ClassVar[tuple[float, ...]] = (0.70, 0.40, 0.20, 0.10)

    mode_id: str = "free_for_all"
    dm_duration_sec: float = Field(default=180.0, ge=5.0, le=3600.0)
    dm_respawn_delay: float = Field(default=2.0, ge=0.0)
    dm_respawn_invuln: float = Field(default=1.5, ge=0.0)
    ffa_num_rounds: int = Field(default=5, ge=1, le=600)
    ffa_round_duration_sec: float = Field(default=120.0, ge=5.0, le=600.0)
    ffa_win_weight: float = 2.0
    ffa_kill_weight: float = 1.0
    ffa_placement_points: dict[int, float] = Field(default_factory=dict)
    ffa_suicide_weight: float = 0.0
    ffa_flood_window_sec: float = 60.0
    ffa_flood_warning_sec: float = 8.0
    ffa_flood_wave_safe_ratios: list[float] = Field(
        default_factory=lambda: [0.70, 0.40, 0.20, 0.10]
    )
    ffa_poison_tick_interval: float = Field(default=0.5, gt=0.0)
    ffa_poison_damage: int = Field(default=1, ge=1)
    ffa_final_showdown_window_sec: float = Field(default=10.0, ge=0.0)
    ffa_final_showdown_blink_sec: float = Field(default=2.0, ge=0.0)
    ffa_final_showdown_bullet_speed_mult: float = Field(default=1.5, gt=0.0)
    ffa_final_showdown_refill_mult: float = Field(default=0.5, gt=0.0)

    @field_validator("ffa_flood_wave_safe_ratios")
    @classmethod
    def _validate_wave_safe_ratios(cls, values: list[float]) -> list[float]:
        if not values:
            return list(cls.DEFAULT_FFA_WAVE_SAFE_RATIOS)
        for v in values:
            if not (0.0 < v <= 1.0):
                raise ValueError(
                    f"ffa_flood_wave_safe_ratios entries must be in (0, 1], got {v}"
                )
        return sorted((float(v) for v in values), reverse=True)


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


def find_game_config_path(
    repo_root: Path | None = None,
    config_path: Path | str | None = None,
) -> Path | None:
    """Locate game_config.toml via explicit path, env var, or repo root search."""
    if config_path is not None:
        explicit = Path(config_path).expanduser().resolve()
        if not explicit.is_file():
            raise FileNotFoundError(f"Game config file not found: {explicit}")
        return explicit

    env_val = os.environ.get(CONFIG_ENV_VAR, "").strip()
    if env_val:
        env_path = Path(env_val).expanduser().resolve()
        if not env_path.is_file():
            raise FileNotFoundError(
                f"Game config file specified by {CONFIG_ENV_VAR} not found: {env_path}"
            )
        return env_path

    if repo_root is not None:
        root_candidate = Path(repo_root).resolve() / DEFAULT_CONFIG_FILENAME
        if root_candidate.is_file():
            return root_candidate
        return None

    cwd = Path.cwd().resolve()
    for parent in (cwd, *cwd.parents):
        candidate = parent / DEFAULT_CONFIG_FILENAME
        if candidate.is_file():
            return candidate

    pkg_candidate = Path(__file__).resolve().parents[3] / DEFAULT_CONFIG_FILENAME
    if pkg_candidate.is_file():
        return pkg_candidate
    return None


def _deep_merge_dicts(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively merge override mapping onto base without mutating inputs."""
    merged: dict[str, Any] = {k: deepcopy(v) for k, v in base.items()}
    for key, val in override.items():
        if (
            key not in _REPLACE_DICT_KEYS
            and isinstance(val, Mapping)
            and isinstance(merged.get(key), Mapping)
        ):
            merged[key] = _deep_merge_dicts(merged[key], val)
        else:
            merged[key] = deepcopy(val)
    return merged


def load_raw_game_config(
    repo_root: Path | None = None,
    config_path: Path | str | None = None,
) -> dict[str, Any]:
    """Load game_config.toml into a raw dict normalized for MatchConfig."""
    path = find_game_config_path(repo_root=repo_root, config_path=config_path)
    if path is None:
        return {}
    with path.open("rb") as fh:
        data = tomllib.load(fh)

    replay_section = data.pop("replay", None)
    if isinstance(replay_section, Mapping):
        for key, val in replay_section.items():
            data.setdefault(key, val)
    return data


def load_match_config(
    overrides: Mapping[str, Any] | MatchConfig | None = None,
    *,
    repo_root: Path | None = None,
    config_path: Path | str | None = None,
) -> MatchConfig:
    """Build a MatchConfig by layering optional overrides onto game_config.toml."""
    if isinstance(overrides, MatchConfig):
        return overrides.model_copy(deep=True)

    base = load_raw_game_config(repo_root=repo_root, config_path=config_path)
    merged = _deep_merge_dicts(base, overrides) if overrides else base
    return MatchConfig.model_validate(merged)
