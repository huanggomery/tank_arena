from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from tank_arena.core.geometry import CircleTarget, can_laser_hit_target, trace_laser_beam
from tank_arena.core.types import ActiveWeaponState, BuffState

from .base import BasePowerUp, PowerUpRegistry

if TYPE_CHECKING:
    from tank_arena.core.config import PowerUpConfig
    from tank_arena.core.engine import SimulationEngine
    from tank_arena.core.types import TankState, WorldState


class ShotgunPowerUp(BasePowerUp):
    item_id = "shotgun"
    slot = "weapon"
    display_name = "霰弹"

    def is_enabled(self, cfg: PowerUpConfig) -> bool:
        return cfg.shotgun.enabled

    def defaults(self, cfg: PowerUpConfig) -> dict[str, Any]:
        return {
            "enabled": cfg.shotgun.enabled,
            "duration": cfg.shotgun.duration,
            "pellet_count": cfg.shotgun.pellet_count,
            "spread_angle_deg": cfg.shotgun.spread_angle_deg,
        }

    def on_activate(
        self,
        world: WorldState,
        tank: TankState,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> None:
        tank.active_weapon = ActiveWeaponState(
            id=self.item_id,
            remaining_time=cfg.shotgun.duration,
            charges=None,
        )

    def on_fire(
        self,
        world: WorldState,
        tank: TankState,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> bool:
        if tank.ammo <= 0 or tank.fire_cooldown > 0.0:
            return True
        weapon = tank.active_weapon
        if weapon is None or weapon.id != self.item_id:
            return False

        # Consume 1 ammo for the entire fan spread
        tank.ammo -= 1
        tank.fire_cooldown = engine.config.physics.fire_cooldown

        count = max(1, int(cfg.shotgun.pellet_count))
        spread_rad = math.radians(float(cfg.shotgun.spread_angle_deg))
        if count == 1 or spread_rad <= 0.0:
            offsets = [0.0] * count
        else:
            half = spread_rad * 0.5
            step = spread_rad / (count - 1)
            offsets = [-half + i * step for i in range(count)]

        for offset in offsets:
            if not tank.alive:
                break
            engine.spawn_bullet_for_tank(tank, angle_offset=offset)
        return True

    def on_tick(
        self,
        world: WorldState,
        tank: TankState,
        dt: float,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> None:
        weapon = tank.active_weapon
        if weapon is None or weapon.id != self.item_id:
            return

        weapon.remaining_time -= dt
        if weapon.remaining_time <= 0.0:
            self.on_expire(world, tank, engine)
            tank.active_weapon = None

    def on_expire(
        self,
        world: WorldState,
        tank: TankState,
        engine: SimulationEngine,
    ) -> None:
        engine.emit_event("powerup_expired", tank_id=tank.id, item_type=self.item_id)


class ShieldPowerUp(BasePowerUp):
    item_id = "shield"
    slot = "buff"
    display_name = "保护罩"

    def is_enabled(self, cfg: PowerUpConfig) -> bool:
        return cfg.shield.enabled

    def defaults(self, cfg: PowerUpConfig) -> dict[str, Any]:
        return {
            "enabled": cfg.shield.enabled,
            "duration": cfg.shield.duration,
            "max_hits": cfg.shield.max_hits,
        }

    def on_activate(
        self,
        world: WorldState,
        tank: TankState,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> None:
        for buff in tank.buffs:
            if buff.id == self.item_id:
                buff.stacks = cfg.shield.max_hits
                buff.remaining_time = cfg.shield.duration
                return
        tank.buffs.append(
            BuffState(
                id=self.item_id,
                stacks=cfg.shield.max_hits,
                remaining_time=cfg.shield.duration,
            )
        )

    def on_tick(
        self,
        world: WorldState,
        tank: TankState,
        dt: float,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> None:
        kept: list[BuffState] = []
        for buff in tank.buffs:
            if buff.id != self.item_id:
                kept.append(buff)
                continue
            buff.remaining_time -= dt
            if buff.remaining_time > 0.0 and buff.stacks > 0:
                kept.append(buff)
            else:
                self.on_expire(world, tank, engine)
        tank.buffs = kept

    def on_before_damage(
        self,
        world: WorldState,
        tank: TankState,
        source: str,
        attacker_id: str | None,
        engine: SimulationEngine,
    ) -> bool:
        # Shield does NOT block poison fog
        if source == "poison":
            return True
        for buff in tank.buffs:
            if buff.id == self.item_id and buff.stacks > 0:
                buff.stacks -= 1
                engine.emit_event(
                    "shield_blocked",
                    tank_id=tank.id,
                    attacker_id=attacker_id,
                    source=source,
                    remaining_stacks=buff.stacks,
                )
                if buff.stacks <= 0:
                    tank.buffs = [b for b in tank.buffs if b.id != self.item_id]
                    self.on_expire(world, tank, engine)
                return False
        return True

    def on_expire(
        self,
        world: WorldState,
        tank: TankState,
        engine: SimulationEngine,
    ) -> None:
        engine.emit_event("powerup_expired", tank_id=tank.id, item_type=self.item_id)


class LaserPowerUp(BasePowerUp):
    item_id = "laser"
    slot = "weapon"
    display_name = "激光"

    def is_enabled(self, cfg: PowerUpConfig) -> bool:
        return cfg.laser.enabled

    def defaults(self, cfg: PowerUpConfig) -> dict[str, Any]:
        return {
            "enabled": cfg.laser.enabled,
            "charges": cfg.laser.charges,
            "max_length_cells": cfg.laser.max_length_cells,
            "max_bounces": cfg.laser.max_bounces,
            "charge_duration": cfg.laser.charge_duration,
        }

    def _trace_guide_points(
        self,
        world: WorldState,
        tank: TankState,
        cfg: PowerUpConfig,
    ) -> list[list[float]]:
        max_len_px = cfg.laser.max_length_cells * world.cell_size
        trace = trace_laser_beam(
            origin_x=tank.x,
            origin_y=tank.y,
            angle=tank.angle,
            walls=world.walls,
            targets=[],
            max_length=max_len_px,
            max_bounces=cfg.laser.max_bounces,
        )
        return [[round(px, 2), round(py, 2)] for px, py in trace.points]

    def _fire_laser_beam(
        self,
        world: WorldState,
        tank: TankState,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> None:
        weapon = tank.active_weapon
        if not tank.alive or weapon is None or weapon.id != self.item_id:
            return

        phys = engine.config.physics
        targets = [
            CircleTarget(target_id=t.id, x=t.x, y=t.y, radius=phys.tank_radius)
            for t in world.tanks.values()
            if t.alive
        ]
        max_len_px = cfg.laser.max_length_cells * world.cell_size
        trace = trace_laser_beam(
            origin_x=tank.x,
            origin_y=tank.y,
            angle=tank.angle,
            walls=world.walls,
            targets=targets,
            max_length=max_len_px,
            max_bounces=cfg.laser.max_bounces,
        )

        # Apply piercing damage (each target hit at most once per beam; segment 0 never self-damages)
        damaged_ids: set[str] = set()
        for hit in trace.hits:
            if hit.target_id in damaged_ids:
                continue
            if not can_laser_hit_target(
                target_id=hit.target_id,
                shooter_id=tank.id,
                segment_index=hit.segment_index,
                self_damage_enabled=phys.self_damage_enabled,
            ):
                continue
            target_tank = world.tanks.get(hit.target_id)
            if target_tank is None or not target_tank.alive:
                continue
            damaged_ids.add(hit.target_id)
            cause = "self_laser" if hit.target_id == tank.id else "laser"
            engine.apply_damage(
                victim=target_tank,
                attacker_id=tank.id,
                amount=1,
                source="laser",
                cause=cause,
            )

        beam_points = [[round(px, 2), round(py, 2)] for px, py in trace.points]
        engine.register_laser_flash(
            shooter_id=tank.id,
            points=beam_points,
            duration=cfg.laser.flash_duration,
        )
        engine.emit_event(
            "laser_fired",
            shooter_id=tank.id,
            points=beam_points,
            flash_duration=cfg.laser.flash_duration,
            bounces_used=trace.bounces_used,
            total_length=round(trace.total_length, 2),
        )

        tank.fire_cooldown = phys.fire_cooldown
        charges = (weapon.charges if weapon.charges is not None else 1) - 1
        if charges <= 0:
            self.on_expire(world, tank, engine)
            tank.active_weapon = None
        else:
            weapon.charges = charges

    def on_activate(
        self,
        world: WorldState,
        tank: TankState,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> None:
        if tank.invuln_timer > 0.0:
            tank.invuln_timer = 0.0

        charge_dur = cfg.laser.charge_duration
        weapon = ActiveWeaponState(
            id=self.item_id,
            remaining_time=max(charge_dur, 0.0),
            charges=cfg.laser.charges,
            charge_timer=charge_dur if charge_dur > 0.0 else 0.0,
            charge_duration=charge_dur if charge_dur > 0.0 else 0.0,
            charge_just_started=charge_dur > 0.0,
        )
        tank.active_weapon = weapon

        if charge_dur <= 0.0:
            self._fire_laser_beam(world, tank, cfg, engine)
            return

    def on_fire(
        self,
        world: WorldState,
        tank: TankState,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> bool:
        # While laser is charging, suppress normal bullet firing
        weapon = tank.active_weapon
        if weapon is not None and weapon.id == self.item_id and weapon.charge_timer > 0.0:
            return True
        return False

    def on_tick(
        self,
        world: WorldState,
        tank: TankState,
        dt: float,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> None:
        weapon = tank.active_weapon
        if weapon is None or weapon.id != self.item_id:
            return
        if not tank.alive:
            weapon.charge_timer = 0.0
            weapon.charge_duration = 0.0
            weapon.aim_points = []
            weapon.charge_just_started = False
            return

        if weapon.charge_timer > 0.0:
            # 霰弹在每帧移动后计时，背包则在激活前已经扣过首帧。
            if weapon.public_weapon:
                weapon.public_weapon.remaining_time -= dt
                if weapon.public_weapon.remaining_time <= 0.0:
                    weapon.public_weapon = None
            if weapon.charge_just_started:
                weapon.charge_just_started = False
                weapon.aim_points = self._trace_guide_points(world, tank, cfg)
                engine.emit_event(
                    "laser_charging",
                    shooter_id=tank.id,
                    duration=weapon.charge_duration,
                    points=weapon.aim_points,
                )
                return
            if weapon.public_item:
                weapon.public_item.remaining_time -= dt
                if weapon.public_item.remaining_time <= 1e-9:
                    weapon.public_item = None
            weapon.charge_timer -= dt
            weapon.remaining_time = max(0.0, weapon.charge_timer)
            if weapon.charge_timer <= 1e-9:
                weapon.charge_timer = 0.0
                weapon.charge_duration = 0.0
                weapon.aim_points = []
                self._fire_laser_beam(world, tank, cfg, engine)
            else:
                weapon.aim_points = self._trace_guide_points(world, tank, cfg)
            return

        # Safety cleanup if laser active_weapon ever has no active charge
        self.on_expire(world, tank, engine)
        tank.active_weapon = None

    def on_expire(
        self,
        world: WorldState,
        tank: TankState,
        engine: SimulationEngine,
    ) -> None:
        engine.emit_event("powerup_expired", tank_id=tank.id, item_type=self.item_id)


def register_builtin_powerups() -> None:
    PowerUpRegistry.register(ShotgunPowerUp())
    PowerUpRegistry.register(ShieldPowerUp())
    PowerUpRegistry.register(LaserPowerUp())


register_builtin_powerups()
