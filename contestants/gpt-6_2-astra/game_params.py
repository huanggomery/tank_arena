# ==============================================================================
# PLATFORM-PROVIDED FILE — DO NOT EDIT MANUALLY
# Default game parameter snapshot for the current arena configuration.
# ==============================================================================
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any


@dataclass(frozen=True)
class GameParams:
    """Snapshot of Tank Arena default parameters.

    Call `GameParams.from_round_config(config)` inside `on_round_start(map_info, config)`
    to pick up any per-match overrides (e.g. HP, map size, self_damage, duration).
    """

    # --- Physics & Collision ---
    dt: float = 0.016666666666666666
    cell_size: float = 100.0
    tank_radius: float = 14.0
    bullet_radius: float = 4.0
    barrel_length: float = 20.0
    pickup_radius: float = 24.0
    forward_speed: float = 150.0
    backward_speed: float = 100.0
    acceleration: float = 900.0
    deceleration: float = 1100.0
    turn_speed: float = 3.4
    bullet_speed: float = 340.0
    max_ammo: int = 7
    fire_cooldown: float = 0.2
    ammo_refill_interval: float = 0.9
    bullet_lifetime: float = 6.0
    bullet_max_bounces: int = 6
    self_damage_enabled: bool = True
    self_damage_grace: float = 0.15
    tank_max_hp: int = 1
    hit_flash_duration: float = 0.12
    wall_slide_iterations: int = 3
    ccd_max_substeps: int = 8

    # --- Maze ---
    map_size: str = 'large'
    cols: int = 16
    rows: int = 11
    loop_ratio: float = 0.28

    # --- Power-Ups ---
    powerups_enabled: bool = True
    powerup_first_spawn_delay: float = 5.0
    powerup_spawn_interval: float = 10.0
    powerup_max_on_map: int = 3
    powerup_min_spawn_tank_distance_cells: float = 1.5
    powerup_inventory_ttl: float = 20.0

    shotgun_enabled: bool = True
    shotgun_duration: float = 5.0
    shotgun_pellet_count: int = 3
    shotgun_spread_angle_deg: float = 24.0

    shield_enabled: bool = True
    shield_duration: float = 5.0
    shield_max_hits: int = 1

    laser_enabled: bool = True
    laser_charges: int = 1
    laser_max_length_cells: float = 12.0
    laser_max_bounces: int = 5
    laser_flash_duration: float = 0.25
    laser_charge_duration: float = 0.25

    # --- Mode: Free-For-All ---
    default_mode_id: str = 'free_for_all'
    ffa_num_rounds: int = 5
    ffa_round_duration_sec: float = 120.0
    ffa_win_weight: float = 2.0
    ffa_kill_weight: float = 1.0
    ffa_suicide_weight: float = 0.0
    ffa_flood_window_sec: float = 60.0
    ffa_flood_warning_sec: float = 8.0
    ffa_flood_wave_safe_ratios: tuple[float, ...] = (0.7, 0.4, 0.2, 0.1)
    ffa_poison_tick_interval: float = 0.5
    ffa_poison_damage: int = 1
    ffa_final_showdown_window_sec: float = 10.0
    ffa_final_showdown_blink_sec: float = 2.0
    ffa_final_showdown_bullet_speed_mult: float = 1.5
    ffa_final_showdown_refill_mult: float = 0.5

    # --- Mode: Deathmatch ---
    dm_duration_sec: float = 180.0
    dm_respawn_delay: float = 2.0
    dm_respawn_invuln: float = 1.5

    @property
    def laser_charge_ticks(self) -> int:
        """激活到发射相隔的逻辑帧数。激活帧先移动，下一帧开始计时。"""
        return math.ceil(max(0.0, self.laser_charge_duration - 1e-9) / self.dt)

    @property
    def bullet_hit_radius(self) -> float:
        """Effective circle hit radius for bullet-vs-tank CCD."""
        return self.tank_radius + self.bullet_radius

    @property
    def tank_min_separation(self) -> float:
        """Minimum center-to-center distance between two alive tanks."""
        return self.tank_radius * 2.0

    @classmethod
    def from_round_config(cls, config: dict[str, Any] | None) -> GameParams:
        """Overlay live match config passed to `on_round_start(map_info, config)`."""
        if not config:
            return DEFAULT_PARAMS
        base = DEFAULT_PARAMS
        phys = config.get("physics") or {}
        maze = config.get("maze") or {}
        pu = config.get("powerups") or {}
        sg = pu.get("shotgun") or {}
        sh = pu.get("shield") or {}
        la = pu.get("laser") or {}
        md = config.get("mode") or {}
        ratios = md.get("ffa_flood_wave_safe_ratios")
        ratios_t = (
            tuple(float(v) for v in ratios)
            if isinstance(ratios, (list, tuple)) and ratios
            else base.ffa_flood_wave_safe_ratios
        )
        return cls(
            dt=float(phys.get("dt", base.dt)),
            cell_size=float(phys.get("cell_size", base.cell_size)),
            tank_radius=float(phys.get("tank_radius", base.tank_radius)),
            bullet_radius=float(phys.get("bullet_radius", base.bullet_radius)),
            barrel_length=float(phys.get("barrel_length", base.barrel_length)),
            pickup_radius=float(phys.get("pickup_radius", base.pickup_radius)),
            forward_speed=float(phys.get("forward_speed", base.forward_speed)),
            backward_speed=float(phys.get("backward_speed", base.backward_speed)),
            acceleration=float(phys.get("acceleration", base.acceleration)),
            deceleration=float(phys.get("deceleration", base.deceleration)),
            turn_speed=float(phys.get("turn_speed", base.turn_speed)),
            bullet_speed=float(phys.get("bullet_speed", base.bullet_speed)),
            max_ammo=int(phys.get("max_ammo", base.max_ammo)),
            fire_cooldown=float(phys.get("fire_cooldown", base.fire_cooldown)),
            ammo_refill_interval=float(phys.get("ammo_refill_interval", base.ammo_refill_interval)),
            bullet_lifetime=float(phys.get("bullet_lifetime", base.bullet_lifetime)),
            bullet_max_bounces=int(phys.get("bullet_max_bounces", base.bullet_max_bounces)),
            self_damage_enabled=bool(phys.get("self_damage_enabled", base.self_damage_enabled)),
            self_damage_grace=float(phys.get("self_damage_grace", base.self_damage_grace)),
            tank_max_hp=int(phys.get("tank_max_hp", base.tank_max_hp)),
            hit_flash_duration=float(phys.get("hit_flash_duration", base.hit_flash_duration)),
            wall_slide_iterations=int(phys.get("wall_slide_iterations", base.wall_slide_iterations)),
            ccd_max_substeps=int(phys.get("ccd_max_substeps", base.ccd_max_substeps)),
            map_size=str(maze.get("map_size", base.map_size)),
            cols=int(maze.get("cols", base.cols)),
            rows=int(maze.get("rows", base.rows)),
            loop_ratio=float(maze.get("loop_ratio", base.loop_ratio)),
            powerups_enabled=bool(pu.get("enabled", base.powerups_enabled)),
            powerup_first_spawn_delay=float(pu.get("first_spawn_delay", base.powerup_first_spawn_delay)),
            powerup_spawn_interval=float(pu.get("spawn_interval", base.powerup_spawn_interval)),
            powerup_max_on_map=int(pu.get("max_on_map", base.powerup_max_on_map)),
            powerup_min_spawn_tank_distance_cells=float(
                pu.get("min_spawn_tank_distance_cells", base.powerup_min_spawn_tank_distance_cells)
            ),
            powerup_inventory_ttl=float(pu.get("inventory_ttl", base.powerup_inventory_ttl)),
            shotgun_enabled=bool(sg.get("enabled", base.shotgun_enabled)),
            shotgun_duration=float(sg.get("duration", base.shotgun_duration)),
            shotgun_pellet_count=int(sg.get("pellet_count", base.shotgun_pellet_count)),
            shotgun_spread_angle_deg=float(sg.get("spread_angle_deg", base.shotgun_spread_angle_deg)),
            shield_enabled=bool(sh.get("enabled", base.shield_enabled)),
            shield_duration=float(sh.get("duration", base.shield_duration)),
            shield_max_hits=int(sh.get("max_hits", base.shield_max_hits)),
            laser_enabled=bool(la.get("enabled", base.laser_enabled)),
            laser_charges=int(la.get("charges", base.laser_charges)),
            laser_max_length_cells=float(la.get("max_length_cells", base.laser_max_length_cells)),
            laser_max_bounces=int(la.get("max_bounces", base.laser_max_bounces)),
            laser_flash_duration=float(la.get("flash_duration", base.laser_flash_duration)),
            laser_charge_duration=float(la.get("charge_duration", base.laser_charge_duration)),
            default_mode_id=str(md.get("mode_id", base.default_mode_id)),
            ffa_num_rounds=int(md.get("ffa_num_rounds", base.ffa_num_rounds)),
            ffa_round_duration_sec=float(md.get("ffa_round_duration_sec", base.ffa_round_duration_sec)),
            ffa_win_weight=float(md.get("ffa_win_weight", base.ffa_win_weight)),
            ffa_kill_weight=float(md.get("ffa_kill_weight", base.ffa_kill_weight)),
            ffa_suicide_weight=float(md.get("ffa_suicide_weight", base.ffa_suicide_weight)),
            ffa_flood_window_sec=float(md.get("ffa_flood_window_sec", base.ffa_flood_window_sec)),
            ffa_flood_warning_sec=float(md.get("ffa_flood_warning_sec", base.ffa_flood_warning_sec)),
            ffa_flood_wave_safe_ratios=ratios_t,
            ffa_poison_tick_interval=float(md.get("ffa_poison_tick_interval", base.ffa_poison_tick_interval)),
            ffa_poison_damage=int(md.get("ffa_poison_damage", base.ffa_poison_damage)),
            ffa_final_showdown_window_sec=float(
                md.get("ffa_final_showdown_window_sec", base.ffa_final_showdown_window_sec)
            ),
            ffa_final_showdown_blink_sec=float(
                md.get("ffa_final_showdown_blink_sec", base.ffa_final_showdown_blink_sec)
            ),
            ffa_final_showdown_bullet_speed_mult=float(
                md.get(
                    "ffa_final_showdown_bullet_speed_mult",
                    base.ffa_final_showdown_bullet_speed_mult,
                )
            ),
            ffa_final_showdown_refill_mult=float(
                md.get(
                    "ffa_final_showdown_refill_mult",
                    base.ffa_final_showdown_refill_mult,
                )
            ),
            dm_duration_sec=float(md.get("dm_duration_sec", base.dm_duration_sec)),
            dm_respawn_delay=float(md.get("dm_respawn_delay", base.dm_respawn_delay)),
            dm_respawn_invuln=float(md.get("dm_respawn_invuln", base.dm_respawn_invuln)),
        )


FFA_PLACEMENT_POINTS: dict[int, float] = {}
DEFAULT_PARAMS = GameParams()
