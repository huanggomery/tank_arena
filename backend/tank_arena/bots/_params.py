from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any


def wrap_angle(a: float) -> float:
    return (a + math.pi) % math.tau - math.pi


class FastWall:
    """Lightweight WallLike with __slots__ and precomputed vector geometry."""

    __slots__ = (
        "x1",
        "y1",
        "x2",
        "y2",
        "wx",
        "wy",
        "len_sq",
        "inv_len_sq",
        "min_x",
        "max_x",
        "min_y",
        "max_y",
    )

    def __init__(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.x1 = float(x1)
        self.y1 = float(y1)
        self.x2 = float(x2)
        self.y2 = float(y2)
        self.wx = self.x2 - self.x1
        self.wy = self.y2 - self.y1
        self.len_sq = self.wx * self.wx + self.wy * self.wy
        self.inv_len_sq = (1.0 / self.len_sq) if self.len_sq > 1e-9 else 0.0
        self.min_x = self.x1 if self.x1 < self.x2 else self.x2
        self.max_x = self.x2 if self.x1 < self.x2 else self.x1
        self.min_y = self.y1 if self.y1 < self.y2 else self.y2
        self.max_y = self.y2 if self.y1 < self.y2 else self.y1


@dataclass(frozen=True)
class BotParams:
    """Runtime match parameters parsed from on_round_start(map_info, config)."""

    dt: float = 1.0 / 60.0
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
    wall_slide_iterations: int = 3
    ccd_max_substeps: int = 8

    # Power-ups
    powerups_enabled: bool = True
    inventory_ttl: float = 20.0
    shotgun_duration: float = 5.0
    shotgun_pellet_count: int = 3
    shotgun_spread_angle_deg: float = 24.0
    shield_duration: float = 5.0
    shield_max_hits: int = 1
    laser_max_length_cells: float = 12.0
    laser_max_bounces: int = 5
    laser_charge_duration: float = 0.15

    # Mode
    mode_id: str = "free_for_all"
    ffa_flood_window_sec: float = 60.0
    ffa_flood_warning_sec: float = 8.0
    ffa_poison_tick_interval: float = 0.5
    ffa_final_showdown_window_sec: float = 10.0
    ffa_final_showdown_blink_sec: float = 2.0
    ffa_final_showdown_bullet_speed_mult: float = 1.5
    ffa_final_showdown_refill_mult: float = 0.5
    dm_respawn_invuln: float = 1.5

    @property
    def bullet_hit_radius(self) -> float:
        return self.tank_radius + self.bullet_radius

    @classmethod
    def from_round_config(cls, config: dict[str, Any] | None) -> BotParams:
        if not config:
            return cls()
        base = cls()
        phys = config.get("physics") or {}
        pu = config.get("powerups") or {}
        sg = pu.get("shotgun") or {}
        sh = pu.get("shield") or {}
        la = pu.get("laser") or {}
        md = config.get("mode") or {}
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
            wall_slide_iterations=int(phys.get("wall_slide_iterations", base.wall_slide_iterations)),
            ccd_max_substeps=int(phys.get("ccd_max_substeps", base.ccd_max_substeps)),
            powerups_enabled=bool(pu.get("enabled", base.powerups_enabled)),
            inventory_ttl=float(pu.get("inventory_ttl", base.inventory_ttl)),
            shotgun_duration=float(sg.get("duration", base.shotgun_duration)),
            shotgun_pellet_count=int(sg.get("pellet_count", base.shotgun_pellet_count)),
            shotgun_spread_angle_deg=float(sg.get("spread_angle_deg", base.shotgun_spread_angle_deg)),
            shield_duration=float(sh.get("duration", base.shield_duration)),
            shield_max_hits=int(sh.get("max_hits", base.shield_max_hits)),
            laser_max_length_cells=float(la.get("max_length_cells", base.laser_max_length_cells)),
            laser_max_bounces=int(la.get("max_bounces", base.laser_max_bounces)),
            laser_charge_duration=float(la.get("charge_duration", base.laser_charge_duration)),
            mode_id=str(md.get("mode_id", base.mode_id)),
            ffa_flood_window_sec=float(md.get("ffa_flood_window_sec", base.ffa_flood_window_sec)),
            ffa_flood_warning_sec=float(md.get("ffa_flood_warning_sec", base.ffa_flood_warning_sec)),
            ffa_poison_tick_interval=float(md.get("ffa_poison_tick_interval", base.ffa_poison_tick_interval)),
            ffa_final_showdown_window_sec=float(md.get("ffa_final_showdown_window_sec", base.ffa_final_showdown_window_sec)),
            ffa_final_showdown_blink_sec=float(md.get("ffa_final_showdown_blink_sec", base.ffa_final_showdown_blink_sec)),
            ffa_final_showdown_bullet_speed_mult=float(
                md.get("ffa_final_showdown_bullet_speed_mult", base.ffa_final_showdown_bullet_speed_mult)
            ),
            ffa_final_showdown_refill_mult=float(
                md.get("ffa_final_showdown_refill_mult", base.ffa_final_showdown_refill_mult)
            ),
            dm_respawn_invuln=float(md.get("dm_respawn_invuln", base.dm_respawn_invuln)),
        )
