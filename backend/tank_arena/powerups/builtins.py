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


class RapidFirePowerUp(BasePowerUp):
    item_id = "rapid_fire"
    slot = "weapon"
    display_name = "速射炮"

    def is_enabled(self, cfg: PowerUpConfig) -> bool:
        return cfg.rapid_fire.enabled

    def defaults(self, cfg: PowerUpConfig) -> dict[str, Any]:
        return {
            "enabled": cfg.rapid_fire.enabled,
            "duration": cfg.rapid_fire.duration,
            "burst_count": cfg.rapid_fire.burst_count,
            "burst_interval": cfg.rapid_fire.burst_interval,
        }

    def on_pickup(
        self,
        world: WorldState,
        tank: TankState,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> None:
        tank.active_weapon = ActiveWeaponState(
            id=self.item_id,
            remaining_time=cfg.rapid_fire.duration,
            charges=None,
            burst_remaining=0,
            burst_timer=0.0,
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

        # Consume only 1 ammo for the entire burst
        tank.ammo -= 1
        engine.spawn_bullet_for_tank(tank)
        remaining_shots = max(0, cfg.rapid_fire.burst_count - 1)
        weapon.burst_remaining = remaining_shots
        weapon.burst_timer = cfg.rapid_fire.burst_interval if remaining_shots > 0 else 0.0
        tank.fire_cooldown = max(
            engine.config.physics.fire_cooldown,
            cfg.rapid_fire.burst_interval * cfg.rapid_fire.burst_count,
        )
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

        if weapon.burst_remaining > 0 and tank.alive:
            weapon.burst_timer -= dt
            while weapon.burst_remaining > 0 and weapon.burst_timer <= 1e-9:
                engine.spawn_bullet_for_tank(tank)
                weapon.burst_remaining -= 1
                if weapon.burst_remaining > 0:
                    weapon.burst_timer += cfg.rapid_fire.burst_interval
                else:
                    weapon.burst_timer = 0.0

        weapon.remaining_time -= dt
        if weapon.remaining_time <= 0.0 and weapon.burst_remaining <= 0:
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

    def on_pickup(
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
            "duration": cfg.laser.duration,
            "charges": cfg.laser.charges,
            "max_length_cells": cfg.laser.max_length_cells,
            "max_bounces": cfg.laser.max_bounces,
            "charge_duration": cfg.laser.charge_duration,
        }

    def on_pickup(
        self,
        world: WorldState,
        tank: TankState,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> None:
        tank.active_weapon = ActiveWeaponState(
            id=self.item_id,
            remaining_time=cfg.laser.duration,
            charges=cfg.laser.charges,
        )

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

    def on_fire(
        self,
        world: WorldState,
        tank: TankState,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> bool:
        if tank.fire_cooldown > 0.0:
            return True
        weapon = tank.active_weapon
        if weapon is None or weapon.id != self.item_id:
            return False
        if weapon.charge_timer > 0.0:
            return True

        if cfg.laser.charge_duration <= 0.0:
            self._fire_laser_beam(world, tank, cfg, engine)
            return True

        weapon.charge_duration = cfg.laser.charge_duration
        weapon.charge_timer = cfg.laser.charge_duration
        weapon.charge_just_started = True
        weapon.aim_points = self._trace_guide_points(world, tank, cfg)
        engine.emit_event(
            "laser_charging",
            shooter_id=tank.id,
            duration=cfg.laser.charge_duration,
            points=weapon.aim_points,
        )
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
        if not tank.alive:
            weapon.charge_timer = 0.0
            weapon.charge_duration = 0.0
            weapon.aim_points = []
            weapon.charge_just_started = False
            return

        if weapon.charge_timer > 0.0:
            if weapon.charge_just_started:
                weapon.charge_just_started = False
                weapon.aim_points = self._trace_guide_points(world, tank, cfg)
                return
            weapon.charge_timer -= dt
            if weapon.charge_timer <= 1e-9:
                weapon.charge_timer = 0.0
                weapon.charge_duration = 0.0
                weapon.aim_points = []
                self._fire_laser_beam(world, tank, cfg, engine)
            else:
                weapon.aim_points = self._trace_guide_points(world, tank, cfg)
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


def register_builtin_powerups() -> None:
    PowerUpRegistry.register(RapidFirePowerUp())
    PowerUpRegistry.register(ShieldPowerUp())
    PowerUpRegistry.register(LaserPowerUp())


register_builtin_powerups()
