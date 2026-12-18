from __future__ import annotations

import math
from pathlib import Path
import re
from typing import Any, Literal

from tank_arena.controllers.loader import CONTESTANT_REQUIRED_MODES, bot_filename_for_mode
from tank_arena.core.config import MatchConfig, MazeConfig, load_match_config

VALID_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")
ContestantType = Literal["standard", "rl"]
CONTESTANT_TYPES: tuple[str, ...] = ("standard", "rl")

MANAGED_FILES: tuple[str, ...] = (
    "SDK_SPEC.md",
    "game_params.py",
    "arena_physics.py",
    "test_local.py",
    "review_matches.py",
)

RL_GUIDE_FILENAME = "RL_GUIDE.md"
RL_MANAGED_FILES: tuple[str, ...] = (*MANAGED_FILES, RL_GUIDE_FILENAME)

USER_STARTER_FILES: tuple[str, ...] = (
    bot_filename_for_mode("free_for_all"),
    bot_filename_for_mode("deathmatch"),
    "shared.py",
)

RL_USER_STARTER_FILES: tuple[str, ...] = (
    bot_filename_for_mode("free_for_all"),
    bot_filename_for_mode("deathmatch"),
    "shared.py",
    "train.py",
    "checkpoints/.gitkeep",
)


def _camel_prefix(name: str) -> str:
    return "".join(part.capitalize() for part in re.split(r"[_-]+", name) if part)


def _arena_physics_py_content() -> str:
    return '''# ==============================================================================
# PLATFORM-PROVIDED FILE — DO NOT EDIT MANUALLY
# Public physics & collision query interface backed by Tank Arena's native engine.
# ==============================================================================
"""1:1 确定性物理与碰撞判定接口（底层由平台原生 C++ 物理内核驱动）。

本文件直接转发至 `tank_arena_sdk.physics`，保证与正式比赛仿真引擎 1:1 完全一致，
且不暴露底层实现源码。可直接按需导入并调用下列类型与函数。

性能提示：
    1. `obs.walls` 已在引擎侧缓存为不可变元组，直接传 `walls=obs.walls` 即可自动命中
       C++ 预编译缓存（零拷贝、与显式 `compile_walls` 同速）。
    2. 若需对自定义筛选后的墙体列表反复查询，可先调用 `compile_walls(custom_walls)`
       预编译一次后复用。

快速示例：
    >>> from arena_physics import (
    ...     CircleTarget, segment_hits_any_wall, step_bullet_ccd, trace_laser_beam,
    ... )
    >>> # 1. 判断与敌人之间是否有无墙遮挡的直瞄视线（约 0.15 us）
    >>> has_los = not segment_hits_any_wall(me.x, me.y, enemy.x, enemy.y, obs.walls)
    >>> # 2. 预测在飞子弹未来 0.5s 的多跳反弹路径与命中（约 2 us）
    >>> res = step_bullet_ccd(b.x, b.y, b.vx, b.vy, b.bounces_left, obs.walls, dt=0.5)
"""
from __future__ import annotations

# ------------------------------------------------------------------------------
# 1. 数值常量
# ------------------------------------------------------------------------------
#   EPS       = 1e-9  通用浮点容差
#   U_EPS     = 1e-9  线段参数 u 边界容差
#   T_TIE_EPS = 1e-6  多墙面同时碰撞的平局判定容差
#   RAY_NUDGE = 1e-4  反射后沿法线微移距离 (px)，防止重复命中同一墙面
from tank_arena_sdk.physics import (
    EPS,
    RAY_NUDGE,
    T_TIE_EPS,
    U_EPS,
)

# ------------------------------------------------------------------------------
# 2. 数据结构与类型定义（均为不可变 frozen dataclass / 原生类型）
# ------------------------------------------------------------------------------
#   WallLike          : 协议，任意含 (x1, y1, x2, y2) 浮点属性的墙体对象（如 obs.walls 元素）
#   CompiledWalls     : 预编译后的原生高速墙体缓存对象，支持 len(cw)
#   WallsInput        : Sequence[WallLike] | CompiledWalls
#
#   CircleTarget(target_id: str, x: float, y: float, radius: float)
#       用于传入子弹/激光命中检测目标，或坦克间不推动碰撞的静态障碍列表 obstacles
#
#   BulletStepResult:
#       x, y: float                              步进结束（或命中/销毁点）坐标
#       vx, vy: float                            步进结束时的速度向量 (px/s)
#       bounces_left: int                        剩余可反弹次数
#       bounces_this_step: int                   本步内实际发生的反弹次数
#       hit_target_id: str | None                命中的目标 ID（未命中为 None）
#       hit_pos: tuple[float, float] | None      命中或销毁位置坐标
#       destroyed_by_bounce_limit: bool          是否因反弹次数耗尽撞墙销毁
#       path_points: tuple[tuple[float, float], ...]  本步轨迹折点序列（含起点、反弹点、终点）
#
#   MuzzleSpawnResult:
#       x, y: float                              子弹实际出膛（或贴墙反射/瞬发命中）坐标
#       vx, vy: float                            出膛后的速度向量 (px/s)
#       bounces_left: int                        出膛后剩余可反弹次数
#       bounce_count: int                        炮管内贴墙反弹次数
#       hit_target_id: str | None                炮管贴脸瞬发命中的目标 ID
#       hit_pos: tuple[float, float] | None      命中或销毁位置坐标
#       destroyed: bool                          是否在出膛阶段即销毁
#
#   LaserTargetHit:
#       target_id: str                           被激光穿透命中的目标 ID
#       segment_index: int                       命中所在折射段编号（0 为未反弹直段，>=1 为反弹段）
#       x, y: float                              命中点坐标
#       distance_along_beam: float               沿激光束累计传播距离 (px)
#
#   LaserTraceResult:
#       points: tuple[tuple[float, float], ...]  激光折反射路径全部折点
#       hits: tuple[LaserTargetHit, ...]         按传播距离升序排列的全部穿透命中列表
#       total_length: float                      激光实际总长度 (px)
#       bounces_used: int                        激光实际折反射次数
from tank_arena_sdk.physics import (
    BulletStepResult,
    CircleTarget,
    CompiledWalls,
    LaserTargetHit,
    LaserTraceResult,
    MuzzleSpawnResult,
    WallLike,
    WallsInput,
)

# ------------------------------------------------------------------------------
# 3. 核心物理步进、弹道 CCD 与激光追踪
# ------------------------------------------------------------------------------
#   compile_walls(walls: WallsInput) -> CompiledWalls
#       将自定义墙体序列预编译为原生缓存（传 obs.walls 时已自动缓存，无需重复调用）。
#
#   advance_tank_speed(
#       current_speed, move, forward_speed=150.0, backward_speed=100.0,
#       acceleration=900.0, deceleration=1100.0, dt=1/60
#   ) -> float
#       计算带加减速惯性的坦克下一帧有符号线速度 (px/s)。
#
#   resolve_circle_walls(
#       x, y, prev_x, prev_y, radius, walls, arena_width, arena_height,
#       passes=3, obstacles=()
#   ) -> tuple[float, float]
#       圆-墙体与圆-静态障碍坦克碰撞松弛求解（含窄缝防穿模回退）；resolve_circle_obstacles 为其别名。
#
#   step_tank_kinematics_inertial(
#       x, y, angle, current_speed, move, turn, walls, arena_width, arena_height, dt,
#       tank_radius=14.0, forward_speed=150.0, backward_speed=100.0,
#       acceleration=900.0, deceleration=1100.0, turn_speed=3.4,
#       relaxation_passes=3, obstacles=()
#   ) -> tuple[float, float, float, float]
#       1:1 模拟带惯性的坦克单步移动、转向、贴墙滑动与坦克间刚体碰撞，返回 (nx, ny, new_angle, actual_speed)。
#
#   step_tank_kinematics(
#       x, y, angle, move, turn, walls, arena_width, arena_height, dt,
#       tank_radius=14.0, forward_speed=150.0, backward_speed=100.0,
#       turn_speed=3.4, relaxation_passes=3, obstacles=()
#   ) -> tuple[float, float, float]
#       无惯性简化版坦克单步运动模拟，返回 (nx, ny, new_angle)。
#
#   trace_muzzle_spawn(
#       tank_x, tank_y, angle, barrel_length, bullet_speed, max_bounces, walls,
#       targets=(), bullet_radius=4.0, max_substeps=8
#   ) -> MuzzleSpawnResult
#       1:1 模拟开火时沿炮管长度的出膛 CCD、贴墙反射与近身瞬发命中。
#       注意：FINAL SHOWDOWN 阶段需自行将 bullet_speed 乘以 1.5 倍率。
#
#   step_bullet_ccd(
#       x, y, vx, vy, bounces_left, walls, dt,
#       targets=(), bullet_radius=4.0, max_substeps=8, target_filter=None
#   ) -> BulletStepResult
#       1:1 模拟子弹在 dt 内的连续碰撞检测、多段镜面反射（含 T 字墙角遮挡过滤）与目标命中。
#       target_filter 若提供，签名为 (target_id: str, bounces_so_far: int, elapsed_in_step: float) -> bool。
#
#   trace_laser_beam(
#       origin_x, origin_y, angle, walls,
#       targets=(), max_length=1200.0, max_bounces=5, max_substeps_extra=0
#   ) -> LaserTraceResult
#       1:1 模拟零宽度折反射穿透激光束路径与全部命中目标。
from tank_arena_sdk.physics import (
    advance_tank_speed,
    compile_walls,
    resolve_circle_obstacles,
    resolve_circle_walls,
    step_bullet_ccd,
    step_tank_kinematics,
    step_tank_kinematics_inertial,
    trace_laser_beam,
    trace_muzzle_spawn,
)

# ------------------------------------------------------------------------------
# 4. 命中/自伤/拾取/网格规则判定
# ------------------------------------------------------------------------------
#   can_bullet_hit_target(
#       target_id, owner_id, bounces_made, age,
#       self_damage_enabled=True, self_damage_grace=0.15
#   ) -> bool
#       判断子弹是否允许命中指定目标（含反弹或超过自伤保护期后伤及自身的规则）。
#
#   can_laser_hit_target(
#       target_id, shooter_id, segment_index, self_damage_enabled=True
#   ) -> bool
#       判断激光第 segment_index 段是否允许命中目标（第 0 段永不自伤，反弹段可自伤）。
#
#   is_within_pickup_radius(tank_x, tank_y, pickup_x, pickup_y, pickup_radius=24.0) -> bool
#       判断坦克圆心与地面道具距离是否满足拾取条件。
#
#   world_to_cell(x, y, cols, rows, cell_size) -> tuple[int, int]
#       世界像素坐标 (x, y) 映射为合法迷宫格坐标 (col, row)。
#
#   cell_center(col, row, cell_size) -> tuple[float, float]
#       迷宫格 (col, row) 的中心世界像素坐标 (cx, cy)。
from tank_arena_sdk.physics import (
    can_bullet_hit_target,
    can_laser_hit_target,
    cell_center,
    is_within_pickup_radius,
    world_to_cell,
)

# ------------------------------------------------------------------------------
# 5. 基础 2D 几何求交原语
# ------------------------------------------------------------------------------
#   segment_hits_any_wall(x1, y1, x2, y2, walls, eps=1e-4) -> bool
#       高速批量视线/遮挡判定：判断开线段 (x1, y1)->(x2, y2) 是否与 walls 中任意墙体相交。
#
#   closest_point_on_segment(px, py, x1, y1, x2, y2) -> tuple[float, float]
#       返回点 (px, py) 到线段 (x1, y1)-(x2, y2) 的最近点坐标。
#
#   segment_intersection(ax, ay, dx, dy, x1, y1, x2, y2, t_min=0.0) -> tuple[float, float] | None
#       求线段 (a -> a+d) 与墙段 (x1,y1)-(x2,y2) 的参数交点 (t, u)，不相交返回 None。
#
#   segment_circle_intersection(ax, ay, dx, dy, cx, cy, radius) -> float | None
#       求线段 (a -> a+d) 与圆 (cx, cy, radius) 的最早交点参数 t in [0, 1]，不相交返回 None。
from tank_arena_sdk.physics import (
    closest_point_on_segment,
    segment_circle_intersection,
    segment_hits_any_wall,
    segment_intersection,
)

__all__ = [
    "EPS",
    "RAY_NUDGE",
    "T_TIE_EPS",
    "U_EPS",
    "BulletStepResult",
    "CircleTarget",
    "CompiledWalls",
    "LaserTargetHit",
    "LaserTraceResult",
    "MuzzleSpawnResult",
    "WallLike",
    "WallsInput",
    "advance_tank_speed",
    "can_bullet_hit_target",
    "can_laser_hit_target",
    "cell_center",
    "closest_point_on_segment",
    "compile_walls",
    "is_within_pickup_radius",
    "resolve_circle_obstacles",
    "resolve_circle_walls",
    "segment_circle_intersection",
    "segment_hits_any_wall",
    "segment_intersection",
    "step_bullet_ccd",
    "step_tank_kinematics",
    "step_tank_kinematics_inertial",
    "trace_laser_beam",
    "trace_muzzle_spawn",
    "world_to_cell",
]
'''


def _game_params_py_template(cfg: MatchConfig) -> str:
    p = cfg.physics
    m = cfg.maze
    pu = cfg.powerups
    md = cfg.mode
    placement_items = ", ".join(
        f"{int(k)}: {float(v)!r}" for k, v in sorted(md.ffa_placement_points.items())
    )
    ratios_tuple = "(" + ", ".join(f"{float(r)!r}" for r in md.ffa_flood_wave_safe_ratios) + ("," if len(md.ffa_flood_wave_safe_ratios) == 1 else "") + ")"
    return f'''# ==============================================================================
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
    dt: float = {p.dt!r}
    cell_size: float = {p.cell_size!r}
    tank_radius: float = {p.tank_radius!r}
    bullet_radius: float = {p.bullet_radius!r}
    barrel_length: float = {p.barrel_length!r}
    pickup_radius: float = {p.pickup_radius!r}
    forward_speed: float = {p.forward_speed!r}
    backward_speed: float = {p.backward_speed!r}
    acceleration: float = {p.acceleration!r}
    deceleration: float = {p.deceleration!r}
    turn_speed: float = {p.turn_speed!r}
    bullet_speed: float = {p.bullet_speed!r}
    max_ammo: int = {p.max_ammo!r}
    fire_cooldown: float = {p.fire_cooldown!r}
    ammo_refill_interval: float = {p.ammo_refill_interval!r}
    bullet_lifetime: float = {p.bullet_lifetime!r}
    bullet_max_bounces: int = {p.bullet_max_bounces!r}
    self_damage_enabled: bool = {p.self_damage_enabled!r}
    self_damage_grace: float = {p.self_damage_grace!r}
    tank_max_hp: int = {p.tank_max_hp!r}
    hit_flash_duration: float = {p.hit_flash_duration!r}
    wall_slide_iterations: int = {p.wall_slide_iterations!r}
    ccd_max_substeps: int = {p.ccd_max_substeps!r}

    # --- Maze ---
    map_size: str = {m.map_size!r}
    cols: int = {m.cols!r}
    rows: int = {m.rows!r}
    loop_ratio: float = {m.loop_ratio!r}

    # --- Power-Ups ---
    powerups_enabled: bool = {pu.enabled!r}
    powerup_first_spawn_delay: float = {pu.first_spawn_delay!r}
    powerup_spawn_interval: float = {pu.spawn_interval!r}
    powerup_max_on_map: int = {pu.max_on_map!r}
    powerup_min_spawn_tank_distance_cells: float = {pu.min_spawn_tank_distance_cells!r}
    powerup_inventory_ttl: float = {pu.inventory_ttl!r}

    shotgun_enabled: bool = {pu.shotgun.enabled!r}
    shotgun_duration: float = {pu.shotgun.duration!r}
    shotgun_pellet_count: int = {pu.shotgun.pellet_count!r}
    shotgun_spread_angle_deg: float = {pu.shotgun.spread_angle_deg!r}

    shield_enabled: bool = {pu.shield.enabled!r}
    shield_duration: float = {pu.shield.duration!r}
    shield_max_hits: int = {pu.shield.max_hits!r}

    laser_enabled: bool = {pu.laser.enabled!r}
    laser_charges: int = {pu.laser.charges!r}
    laser_max_length_cells: float = {pu.laser.max_length_cells!r}
    laser_max_bounces: int = {pu.laser.max_bounces!r}
    laser_flash_duration: float = {pu.laser.flash_duration!r}
    laser_charge_duration: float = {pu.laser.charge_duration!r}

    # --- Mode: Free-For-All ---
    default_mode_id: str = {md.mode_id!r}
    ffa_num_rounds: int = {md.ffa_num_rounds!r}
    ffa_round_duration_sec: float = {md.ffa_round_duration_sec!r}
    ffa_win_weight: float = {md.ffa_win_weight!r}
    ffa_kill_weight: float = {md.ffa_kill_weight!r}
    ffa_suicide_weight: float = {md.ffa_suicide_weight!r}
    ffa_flood_window_sec: float = {md.ffa_flood_window_sec!r}
    ffa_flood_warning_sec: float = {md.ffa_flood_warning_sec!r}
    ffa_flood_wave_safe_ratios: tuple[float, ...] = {ratios_tuple}
    ffa_poison_tick_interval: float = {md.ffa_poison_tick_interval!r}
    ffa_poison_damage: int = {md.ffa_poison_damage!r}
    ffa_final_showdown_window_sec: float = {md.ffa_final_showdown_window_sec!r}
    ffa_final_showdown_blink_sec: float = {md.ffa_final_showdown_blink_sec!r}
    ffa_final_showdown_bullet_speed_mult: float = {md.ffa_final_showdown_bullet_speed_mult!r}
    ffa_final_showdown_refill_mult: float = {md.ffa_final_showdown_refill_mult!r}

    # --- Mode: Deathmatch ---
    dm_duration_sec: float = {md.dm_duration_sec!r}
    dm_respawn_delay: float = {md.dm_respawn_delay!r}
    dm_respawn_invuln: float = {md.dm_respawn_invuln!r}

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
        phys = config.get("physics") or {{}}
        maze = config.get("maze") or {{}}
        pu = config.get("powerups") or {{}}
        sg = pu.get("shotgun") or {{}}
        sh = pu.get("shield") or {{}}
        la = pu.get("laser") or {{}}
        md = config.get("mode") or {{}}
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


FFA_PLACEMENT_POINTS: dict[int, float] = {{{placement_items}}}
DEFAULT_PARAMS = GameParams()
'''


def _shared_py_template(name: str) -> str:
    return f'''from __future__ import annotations

"""Shared utilities for contestant '{name}' across Free-For-All and Deathmatch modes.

This file is owned by the contestant. Feel free to place shared strategy helpers here.
"""

import math


def wrap_angle(angle: float) -> float:
    """Wrap an angle in radians to [-pi, pi)."""
    return (angle + math.pi) % math.tau - math.pi
'''


def _bot_ffa_py_template(name: str) -> str:
    class_name = _camel_prefix(name) + "FreeForAllBot"
    return f'''from __future__ import annotations

import math
from typing import Any

from arena_physics import cell_center, world_to_cell
from game_params import DEFAULT_PARAMS, GameParams
from shared import wrap_angle
from tank_arena_sdk import Action, BaseBot, Observation


class {class_name}(BaseBot):
    """Free-For-All (大乱斗) bot for contestant '{name}'."""

    name = "{name}"

    def __init__(self) -> None:
        self.params: GameParams = DEFAULT_PARAMS

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        self.params = GameParams.from_round_config(config)

    def act(self, obs: Observation) -> Action:
        me = obs.self_tank
        if not me.alive:
            return Action()

        mi = obs.map_info
        my_cell = world_to_cell(me.x, me.y, mi.cols, mi.rows, mi.cell_size)
        danger = set(obs.hazard_cells) | set(obs.warning_cells)
        if my_cell in danger:
            tx, ty = cell_center(obs.safe_center[0], obs.safe_center[1], mi.cell_size)
            diff = wrap_angle(math.atan2(ty - me.y, tx - me.x) - me.angle)
            turn = 1 if diff > 0.1 else (-1 if diff < -0.1 else 0)
            return Action(move=1 if abs(diff) < 1.2 else 0, turn=turn, fire=False)  # type: ignore[arg-type]

        enemies = [
            t for t in obs.tanks
            if t.alive and (t.team_id is None or t.team_id != me.team_id)
        ]
        if not enemies:
            return Action()

        target = min(enemies, key=lambda t: math.hypot(t.x - me.x, t.y - me.y))
        diff = wrap_angle(math.atan2(target.y - me.y, target.x - me.x) - me.angle)
        turn = 1 if diff > 0.08 else (-1 if diff < -0.08 else 0)
        can_fire = me.ammo > 0 and not me.is_charging_laser
        fire = abs(diff) < 0.2 and can_fire and me.fire_cooldown <= 0.0
        move = 1 if abs(diff) < 1.1 else 0
        return Action(move=move, turn=turn, fire=fire)  # type: ignore[arg-type]
'''


def _bot_dm_py_template(name: str) -> str:
    class_name = _camel_prefix(name) + "DeathmatchBot"
    return f'''from __future__ import annotations

import math
from typing import Any

from game_params import DEFAULT_PARAMS, GameParams
from shared import wrap_angle
from tank_arena_sdk import Action, BaseBot, Observation


class {class_name}(BaseBot):
    """Deathmatch (个人竞技) bot for contestant '{name}'."""

    name = "{name}"

    def __init__(self) -> None:
        self.params: GameParams = DEFAULT_PARAMS

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        self.params = GameParams.from_round_config(config)

    def act(self, obs: Observation) -> Action:
        me = obs.self_tank
        if not me.alive:
            return Action()

        enemies = [
            t for t in obs.tanks
            if t.alive and not t.invuln and (t.team_id is None or t.team_id != me.team_id)
        ]
        if not enemies:
            return Action()

        target = min(enemies, key=lambda t: math.hypot(t.x - me.x, t.y - me.y))
        diff = wrap_angle(math.atan2(target.y - me.y, target.x - me.x) - me.angle)
        turn = 1 if diff > 0.08 else (-1 if diff < -0.08 else 0)
        can_fire = me.ammo > 0 and not me.is_charging_laser
        fire = abs(diff) < 0.2 and can_fire and me.fire_cooldown <= 0.0
        move = 1 if abs(diff) < 1.1 else 0
        return Action(move=move, turn=turn, fire=fire)  # type: ignore[arg-type]
'''


def _sdk_spec_md(name: str, cfg: MatchConfig) -> str:
    p = cfg.physics
    m = cfg.maze
    pu = cfg.powerups
    md = cfg.mode
    hz = round(1.0 / p.dt) if p.dt > 0 else 60
    charge_ticks = math.ceil(max(0.0, pu.laser.charge_duration - 1e-9) / p.dt)
    # 将动作与发射时序放在一起，瞬发配置直接说明结算顺序。
    if pu.laser.charge_duration > 0:
        laser_effect = f"锁定当前朝向，蓄力 `{pu.laser.charge_duration:g} s` 后自动发射穿透光束"
        laser_timing = (
            "从激活帧到发射帧，坦克朝向固定，只响应 `move` 指令。前进、刹车和后退遵循惯性与碰撞规则。"
            "途中可拾取道具，阵亡会中断蓄力。从发射后的下一帧起可转向和使用道具，普通射击受冷却时间限制。\n"
            f"   - 第 `N` 帧激活时，光束在第 `N + {charge_ticks}` 帧移动后发射。"
            f"预测发射位置时，从激活帧起共模拟 `{charge_ticks + 1}` 次移动。"
            "用 `GameParams.from_round_config(config).laser_charge_ticks` 读取蓄力帧数。"
        )
    else:
        laser_effect = "沿当前朝向立即发射穿透光束"
        laser_timing = "光束在激活帧移动前发射。"
    score_terms = [f"{md.ffa_win_weight:g} × 胜场", f"{md.ffa_kill_weight:g} × 击杀"]
    if md.ffa_placement_points:
        placement_str = " / ".join(
            f"第 {rank} 名 +{pts:g}" for rank, pts in sorted(md.ffa_placement_points.items())
        )
        score_terms.append(f"名次加分（{placement_str}）")
    score_formula = " + ".join(score_terms)
    if md.ffa_suicide_weight > 0:
        score_formula += f" - {md.ffa_suicide_weight:g} × 自杀"
    score_notes: list[str] = []
    if not md.ffa_placement_points:
        score_notes.append("无名次加分")
    if md.ffa_suicide_weight == 0:
        score_notes.append("无自杀扣分")
    score_note_suffix = f"（{'，'.join(score_notes)}）" if score_notes else ""
    ratios_str = ", ".join(f"{r:.0%}" for r in md.ffa_flood_wave_safe_ratios)
    self_dmg_str = "开启" if p.self_damage_enabled else "关闭"
    pu_enabled_str = "开启" if pu.enabled else "关闭"
    small_c, small_r = MazeConfig.MAZE_PRESETS["small"]
    med_c, med_r = MazeConfig.MAZE_PRESETS["medium"]
    large_c, large_r = MazeConfig.MAZE_PRESETS["large"]
    large_w = int(large_c * p.cell_size)
    large_h = int(large_r * p.cell_size)
    fs_warn_at = md.ffa_final_showdown_window_sec + md.ffa_final_showdown_blink_sec

    return f'''# Tank Arena 参赛指南与开发规范（选手：`{name}`）

> 本文档面向所有**人类参赛者**与 **AI 参赛者**，完整介绍 Tank Arena 的游戏规则、**正式比赛固定赛制配置**、参赛任务、开发接口、核心物理判定以及本地自测工具。本文档由平台配置自动生成，请勿手动修改。

---

## 一、游戏介绍

**Tank Arena** 是一款 2D 俯视角迷宫坦克实时对战竞技场，支持 `2 ~ 8` 名玩家（AI 或人类）在同一张随机生成的连通迷宫中以 `{hz} Hz` 固定逻辑帧进行实时对抗。坦克可在迷宫通道中移动、转向、利用墙面反射发射弹道子弹，并争夺地图上随机刷新的强力道具。

### 1.1 两种正式比赛模式

1. **大乱斗（`free_for_all`）——多小局存活淘汰制**
   - 正式赛固定为 **`5` 个小局**、单局时长 **`120 s`**（每小局重新生成迷宫并分散出生），阵亡后本小局不再复活，最后存活者赢得该小局。
   - **综合积分与排名**：
     - 积分公式：`{score_formula}`{score_note_suffix}
     - 排名优先级：`总积分 ↓` → `胜场 ↓` → `击杀 ↓` → `死亡 ↑`
   - **末段缩圈与 FINAL SHOWDOWN 最终决战**：
     - 小局倒计时进入最后 `{md.ffa_flood_window_sec:g} s` 时，开启逐波随机连通缩圈（保留安全区比例依次为 `{ratios_str}`；每波先黄框预警 `{md.ffa_flood_warning_sec:g} s`，再转为毒雾区；停留在毒雾格内每 `{md.ffa_poison_tick_interval:g} s` 扣除 `{md.ffa_poison_damage}` HP，离开毒雾区后计时清零）。
     - 倒计时剩余 `{fs_warn_at:g} s` 且仍有 `>= 2` 名坦克存活时，全部内墙提前闪烁 `{md.ffa_final_showdown_blink_sec:g} s` 预警；倒计时进入最后 `{md.ffa_final_showdown_window_sec:g} s` 时内墙全部溶解、同时沿安全区外边界生成实体反射围墙，并激活 `FINAL SHOWDOWN` 决战狂暴（子弹速度 `×{md.ffa_final_showdown_bullet_speed_mult:g}`、装填间隔 `×{md.ffa_final_showdown_refill_mult:g}`）；**不增加额外时长**，倒计时归零若仍未决出唯一存活者则本小局平局。

2. **个人竞技（`deathmatch`）——限时无限复活混战**
   - 正式赛固定总时长 **`180 s`**，坦克阵亡后等待 `{md.dm_respawn_delay:g} s` 会在距离存活敌人与在飞子弹最远的安全格子复活，并获得 `{md.dm_respawn_invuln:g} s` 复活无敌保护（**开火会立即取消无敌**）。
   - **计分与排名**：
     - 核心指标：`净击杀 = 击杀 - 自杀`
     - 排名优先级：`净击杀 ↓` → `死亡 ↑` → `更早达成该分数 ↑`

### 1.2 随机道具系统（1 格道具栏 + 主动按键触发）
地图定时刷新随机道具（正式赛固定**开启**，当前配置默认**{pu_enabled_str}**；被毒圈覆盖的地面道具会立即清除并在安全区内重新刷新）。拾取道具后**暂不立即生效**，而是存入坦克的 **1 格道具栏**（全场可见，新拾取会替换已有道具，道具栏内最多保留 `{pu.inventory_ttl:g} s`），在需要时通过 `Action(use_item=True)` 主动触发：
- **霰弹 `shotgun`**（`weapon`，{"启用" if pu.shotgun.enabled else "禁用"}）：触发后持续 `{pu.shotgun.duration:g} s`，期间每次开火消耗 1 发弹药发射 `{pu.shotgun.pellet_count}` 发扇形散射子弹（总扇角 `{pu.shotgun.spread_angle_deg:g}°`）。
- **激光 `laser`**（`weapon`，{"启用" if pu.laser.enabled else "禁用"}）触发后{laser_effect}，射程 `{pu.laser.max_length_cells:g}` 格，最多反弹 `{pu.laser.max_bounces}` 次。
- **保护罩 `shield`**（`buff`，{"启用" if pu.shield.enabled else "禁用"}）：触发后持续 `{pu.shield.duration:g} s`，可抵挡 `{pu.shield.max_hits}` 次子弹或激光攻击（**不抵挡毒圈伤害**）。

---

## 二、参赛任务说明

### 2.1 你的目标
在当前工作目录内，为选手 `{name}` 设计并实现面向正式比赛规则的高胜率、低自伤、高鲁棒性坦克对战 AI：
- 在 `bot_free_for_all.py` 中实现**大乱斗模式**专用策略（侧重 1 HP 一击必杀下的生存、大图长距离避毒缩圈、残局博弈、反弹安全控场与道具争夺）。
- 在 `bot_deathmatch.py` 中实现**个人竞技模式**专用策略（侧重 180 s 大图快节奏高频击杀、道具控图、规避无敌目标、复活无敌期抢位与严控自杀扣分）。
- 如两种模式存在通用模块（如自研寻路、弹道规划、状态跟踪），可放在 `shared.py` 或自行新建模块中复用。

### 2.2 参赛规则与约束
1. **严格独立工作区**：请仅在当前工作目录内阅读文件与编写代码，不要访问或依赖当前目录之外的任何文件；请勿修改平台提供的托管文件（`SDK_SPEC.md`、`game_params.py`、`arena_physics.py`、`test_local.py`、`review_matches.py`）。
2. **严格模式入口约定**：评测系统会根据对局模式自动加载对应的模式入口文件（`free_for_all` → `bot_free_for_all.py`，`deathmatch` → `bot_deathmatch.py`），两个入口文件均须包含可实例化的 `BaseBot` 子类。
3. **实时耗时硬限制**：`act(obs)` 每逻辑帧调用一次，单步硬超时上限为 **15 ms**。超时或抛出未捕获异常会被沙箱熔断（当帧返回空动作 `Action()`）并记入健康诊断报告。
4. **面向固定赛制优化 & 适配不固定人数**：Tank Arena 正式比赛的核心规则是固定的（详见第四节 4.1：**大图 `{large_c}×{large_r}`、开启道具、血量 `1 HP`、开启反弹自伤、个人竞技 `180 s`、大乱斗 `5` 局 × `120 s`**），但**参战选手数量不固定（`2 ~ 8` 人）**。请针对这套固定赛制深度优化策略，同时确保算法对不同参战人数具备良好适应性；仍建议在 `on_round_start(map_info, config)` 中通过 `GameParams.from_round_config(config)` 读取实时配置，以便兼容本地各类自测场景。

### 2.3 推荐开发与迭代闭环
1. 阅读本文档，重点结合第四节**正式比赛固定赛制规则**以及 `arena_physics.py`、`game_params.py` 掌握精确物理判定。
2. 分别编写 `bot_free_for_all.py` 与 `bot_deathmatch.py`（共享逻辑可放 `shared.py`）。
3. 使用 `test_local.py` 在正式赛配置（大图 `{large_c}×{large_r}`、1 HP、开启自伤与道具）下，覆盖不同参战人数（如 2 / 4 / 6 / 8 人）进行镜像自测，或通过 `--opponents` 与内置基线对战（见第五节）。
4. 通过终端战报与 `review_matches.py` 分析死因分布、单步耗时和阵亡前关键帧，持续迭代优化。

---

## 三、开发指南

### 3.1 当前目录结构
```text
./
├── bot_free_for_all.py  # 【你来编写】大乱斗 (free_for_all) 策略入口
├── bot_deathmatch.py    # 【你来编写】个人竞技 (deathmatch) 策略入口
├── shared.py            # 【你来编写】双模式可复用的自定义公共模块
├── SDK_SPEC.md          # 【平台提供】本参赛指南与规范（只读）
├── game_params.py       # 【平台提供】默认参数快照与实时配置解析（只读）
├── arena_physics.py     # 【平台提供】与引擎 1:1 对齐的底层物理与判定函数（只读）
├── test_local.py        # 【平台提供】本地镜像与基线对战自测脚本（只读）
├── review_matches.py    # 【平台提供】本地战报复盘与棋谱分析脚本（只读）
└── self_test_logs/      # 【自动生成】本地自测输出的结构化战报 JSON
```
> 提示：修改 `bot_free_for_all.py` / `bot_deathmatch.py` / `shared.py` 保存后，新开对局会自动热重载，且不同参赛者之间的本地同名模块相互隔离。

### 3.2 SDK 接口约定

```python
from tank_arena_sdk import Action, BaseBot, Observation
from game_params import DEFAULT_PARAMS, GameParams
```

- `on_round_start(map_info: dict, config: dict) -> None`：每小局开始前调用一次。推荐写法：`self.params = GameParams.from_round_config(config)`。
- `act(obs: Observation) -> Action`：每逻辑帧返回当前帧动作（只读 `obs`，不可修改）。

**`Action` 字段**
- `move`: `-1`（后退）| `0`（刹车）| `1`（前进）
- `turn`: `-1`（左转）| `0`（不转）| `1`（右转）
- `fire`: `bool`（尝试开火）
- `use_item`: `bool`（主动触发道具栏中的物品）
- `interact` / `skill`: 预留扩展字段（默认 `False` / `0`）

**`Observation` 主要只读字段**
- `obs.self_tank`: `id, team_id, x, y, angle, speed, hp, max_hp, ammo, max_ammo, fire_cooldown, alive, invuln, invuln_timer, held_item, active_weapon, buffs`
  - `obs.self_tank.is_charging_laser` 表示自身是否正在蓄力。蓄力时，`obs.self_tank.active_weapon.charge_timer` 为剩余秒数。
- `obs.tanks`: 其他坦克列表（含 `id, team_id, x, y, angle, speed, hp, max_hp, alive, invuln, held_item, active_weapon, buffs`）。
  - `held_item` 显示对手持有的道具及剩余时间。激光显示至发射、到期、被新道具替换或坦克阵亡。
  - `active_weapon` 显示对手的霰弹效果及剩余时间。SDK 仅向使用者提供激光蓄力状态。
- `obs.bullets`: 在飞子弹列表（`id, x, y, vx, vy, bounces_left, age, owner_id`）
- `obs.powerups`: 地图待拾取道具列表（`id, item_type, slot, x, y`）
- `obs.walls`: 当前有效墙体线段列表（`x1, y1, x2, y2, wall_type`；`FINAL SHOWDOWN` 内墙溶解后会实时更新）
- `obs.hazard_cells` / `obs.warning_cells` / `obs.safe_center` / `obs.final_showdown`: 大乱斗毒雾格列表、预警格列表、安全中心格坐标 `(col, row)`、是否已进入 `FINAL SHOWDOWN` 阶段
- `obs.match`: `mode_id, round_index, total_rounds, elapsed, time_left, scores, tick`
- `obs.map_info`: `cols, rows, cell_size`

### 3.3 核心物理引擎与碰撞/击杀判定机制

> 本节所述规则与当前目录中的 `arena_physics.py` **1:1 完全一致**。所有底层几何细节均可直接调用 `arena_physics.py` 校验，避免文字理解偏差。

1. **坐标系与网格**
   - 左上角 `(0, 0)`，`+x` 向右、`+y` 向下；场地像素宽高为 `(cols * cell_size, rows * cell_size)`。
   - 朝向角 `angle ∈ [0, 2π)`：`0` 指向 `+x`，顺时针递增，单位方向向量为 `(cos(angle), sin(angle))`。
   - 世界坐标到格子：`col = clamp(int(x // cell_size), 0, cols - 1)`，`row = clamp(int(y // cell_size), 0, rows - 1)`；格中心为 `((col + 0.5) * cell_size, (row + 0.5) * cell_size)`。
2. **坦克碰撞体积与移动（`step_tank_kinematics`）**
   - 坦克为半径 `tank_radius`（默认 `{p.tank_radius:g} px`）的圆；墙体为零厚度线段。
   - 每帧先旋转 `angle = (angle + turn * turn_speed * dt) % 2π`，再沿新朝向推进，随后进行 `{p.wall_slide_iterations}` 轮碰撞松弛（支持贴墙滑动）。
   - **坦克间刚体碰撞（不可推动）**：任意两辆存活坦克最小中心距为 `2 * tank_radius`（默认 `{p.tank_radius * 2:g} px`）；碰撞时**仅推离当前移动方，绝不推动其他坦克**（斜向擦碰可沿圆弧滑动绕行）；若被墙体与其他坦克夹在窄缝（`< 2 * tank_radius`）中松弛后仍重叠，引擎会回退本次位移（保留转向）防止穿模或穿墙；已阵亡坦克不产生碰撞体积。
3. **枪口出膛判定（`trace_muzzle_spawn`）**
   - 开火时先从坦克圆心沿 `angle` 追踪 `barrel_length`（默认 `{p.barrel_length:g} px`）的连续射线（CCD）：
     - 若炮管路径内直接命中其他存活坦克（半径 `tank_radius + bullet_radius` 且无墙遮挡），**当帧即时结算伤害**（不生成飞行子弹）；
     - 若炮管贴墙，子弹会在炮管内镜面反射出膛并消耗 1 次 `bounces_left`——**贴墙直面开火极易立刻反弹自伤**。
4. **子弹 CCD 与命中/自伤判定（`step_bullet_ccd`）**
   - 每帧最多 `{p.ccd_max_substeps}` 次子步连续碰撞检测，杜绝高速穿墙。
   - **有效命中半径** = `tank_radius + bullet_radius`（默认 `{p.tank_radius + p.bullet_radius:g} px`），且要求命中点到目标圆心连线不被墙体阻挡（防隔墙擦边）。
   - 撞墙做镜面反射（含 T 字路口平墙遮挡过滤与法线去重，反射点沿法线微移 `1e-4 px`）；`bounces_left == 0` 再次撞墙或 `age >= bullet_lifetime` 时子弹销毁。
   - **自伤条件（`can_bullet_hit_target`）**：仅当 `self_damage_enabled = True` 时生效；满足 `累计反弹次数 > 0` 或 `飞行时间 age >= {p.self_damage_grace:g} s` 后即可命中发射者。
5. **激光判定（`trace_laser_beam`）**
   - {laser_timing}
   - 光束从坦克中心沿炮口方向射出，遇墙发生镜面反射。光束宽度为零，命中半径为 `tank_radius`，命中点与目标中心之间须无遮挡。
   - 一束激光可穿透多个目标，每个目标最多受到一次伤害。开启自伤时，反弹后的光束可命中发射者（`can_laser_hit_target`，`segment_index > 0`）。
6. **伤害、无敌、护盾与道具拾取**
   - 结算优先级：① 复活无敌（`invuln_timer > 0` 免疫子弹/激光，开火立即解除，**不防毒圈**）→ ② 护盾（`shield` 拦截子弹/激光并消耗 1 层，**不防毒圈**）→ ③ 扣减 HP，归 0 阵亡并清空武器与增益。
   - 道具拾取（`is_within_pickup_radius`）：存活坦克圆心与道具中心欧氏距离 `<= pickup_radius`（默认 `{p.pickup_radius:g} px`）即拾取。

### 3.4 `arena_physics.py` 1:1 引擎函数速查
`arena_physics.py`（底层由平台原生 C++ 物理内核驱动）仅暴露与物理引擎 1:1 对齐的底层判定接口（不含寻路、瞄准或决策逻辑），所有墙体参数均可直接传入 `obs.walls`，或先调用 `compile_walls(obs.walls)` 预编译后复用以获得极致查询性能：

| 函数 | 用途 |
|---|---|
| `compile_walls(walls) -> CompiledWalls` | 将 `obs.walls` 预编译为原生高速墙体缓存（推荐每小局以及进入 `final_showdown` 时构建一次并复用） |
| `segment_hits_any_wall(x1, y1, x2, y2, walls, eps=1e-4) -> bool` | 高速批量视线/遮挡判定：判断开线段 `(x1,y1)->(x2,y2)` 是否与任意墙体相交 |
| `step_tank_kinematics_inertial(x, y, angle, current_speed, move, turn, walls, arena_width, arena_height, dt, ..., obstacles=())` | 精确模拟坦克带线速度惯性的单步转向、移动、贴墙滑动与坦克间不推动碰撞 |
| `step_tank_kinematics(x, y, angle, move, turn, walls, arena_width, arena_height, dt, ..., obstacles=())` | 精确模拟无惯性坦克单步转向、移动与贴墙滑动 |
| `resolve_circle_walls(x, y, prev_x, prev_y, radius, walls, arena_width, arena_height, passes=3, obstacles=())` | 底层圆-墙体与圆-静态障碍坦克碰撞松弛求解（含夹角防穿模） |
| `trace_muzzle_spawn(tank_x, tank_y, angle, barrel_length, bullet_speed, max_bounces, walls, targets=(), bullet_radius=4.0, max_substeps=8)` | 精确模拟开火时的枪口出膛 CCD、贴墙反弹与近身瞬发命中 |
| `step_bullet_ccd(x, y, vx, vy, bounces_left, walls, dt, targets=(), bullet_radius=4.0, max_substeps=8, target_filter=None)` | 精确模拟子弹在 `dt` 内的连续碰撞、多段反射与命中检测 |
| `trace_laser_beam(origin_x, origin_y, angle, walls, targets=(), max_length=1200.0, max_bounces=5)` | 计算激光反弹路径与穿透命中列表 |
| `can_bullet_hit_target(target_id, owner_id, bounces_made, age, self_damage_enabled, self_damage_grace)` | 精确判断子弹是否满足命中/自伤条件 |
| `can_laser_hit_target(target_id, shooter_id, segment_index, self_damage_enabled)` | 精确判断激光段是否满足命中/自伤条件 |
| `is_within_pickup_radius(tank_x, tank_y, pickup_x, pickup_y, pickup_radius)` | 精确判断道具拾取距离 |
| `world_to_cell(x, y, cols, rows, cell_size)` / `cell_center(col, row, cell_size)` | 精确的世界坐标与迷宫格坐标转换 |
| `closest_point_on_segment` / `segment_intersection` / `segment_circle_intersection` | 底层线段与圆求交几何基元 |

> **注意（Final Showdown 倍率）**：大乱斗进入 `final_showdown` 阶段时，引擎会将新发射子弹的速度乘以 `ffa_final_showdown_bullet_speed_mult`（默认 `{md.ffa_final_showdown_bullet_speed_mult:g}`）。本地调用 `trace_muzzle_spawn` 或预测未发射弹道的 `step_bullet_ccd` 时，需自行传入倍率后的 `bullet_speed` / `(vx, vy)`（场上已存在的子弹可直接读取 `bullet.vx, bullet.vy`）。

---

## 四、正式比赛规则与游戏参数

### 4.1 Tank Arena 正式比赛固定赛制配置（请重点针对优化）

Tank Arena 正式比赛的规则参数**全部固定**，仅**参战选手数量不固定**。请直接针对以下正式赛配置进行策略设计与性能优化：

| 比赛项 | 正式赛配置 | 说明与策略优化要点 |
|---|---|---|
| **地图尺寸** | **固定大图 `large`（`{large_c} × {large_r}`）** | 个人竞技与大乱斗均使用扩展后的新大图（共 `{large_c * large_r}` 格，`{large_w} × {large_h} px`）；注意大图下的寻路耗时（单帧 `<= 15 ms`）、路线规划与提前转点 |
| **随机道具** | **固定开启**（`powerups.enabled = True`） | 霰弹 / 激光 / 保护罩均启用（1 格道具栏保留 `{pu.inventory_ttl:g} s`，按 `use_item` 主动触发）；大图交战周期长，合理控图与择机释放道具收益显著 |
| **坦克血量** | **固定 `1 HP`（一击必杀）** | 零容错率，任何单次子弹、激光或毒伤均直接阵亡；走位躲弹与护盾（可挡 `{pu.shield.max_hits}` 次）价值极高 |
| **反弹自伤** | **固定开启**（`self_damage_enabled = True`） | 严防贴墙开火及狭道高反弹自伤弹道；发射激光时须检查反弹段不折返命中自身 |
| **个人竞技时长** | **固定 `180 s`** | 单场 3 分钟无限复活混战，按净击杀（击杀 - 自杀）排名；兼顾高频高效击杀与零自杀 |
| **大乱斗赛制** | **固定 `5` 个小局，单局 `120 s`** | 每局最后 `{md.ffa_flood_window_sec:g} s` 缩圈（每波黄框预警 **`{md.ffa_flood_warning_sec:g} s`**），剩余 `{fs_warn_at:g} s` 内墙提前闪烁 `{md.ffa_final_showdown_blink_sec:g} s` 预警，最后 `{md.ffa_final_showdown_window_sec:g} s` 溶解内墙正式进入 `FINAL SHOWDOWN`；在大图上预警时间更充裕，但仍需规划连通撤离路线避免被堵死 |
| **参战选手数量** | **不固定（`2 ~ 8` 人）** | 赛场人数随分组动态变化：人多时防范多线夹击、把握混战收割时机；人少时强化 1v1 控图、反弹压制与残局博弈 |

> 提示：尽管正式赛规则固定，仍建议通过 `GameParams.from_round_config(config)` 和 `obs.map_info` / `obs.tanks` 动态读取运行时参数，以便兼容不同人数的正式分组与本地自定义测试。

### 4.2 平台当前默认配置与可选参数范围（供本地自测参考）

| 参数 | 配置字段路径 | 当前默认值 | 平台支持范围 / 预设 |
|---|---|---|---|
| **游戏模式** | `mode.mode_id` | `{md.mode_id}` | `free_for_all`（大乱斗） / `deathmatch`（个人竞技） |
| **参战玩家数** | `len(participants)` | — | `2 ~ 8` 人（正式赛不固定） |
| **地图尺寸** | `maze.map_size` (`cols × rows`) | `{m.map_size}` (`{m.cols}×{m.rows}`) | `small` (`{small_c}×{small_r}`) / `medium` (`{med_c}×{med_r}`) / `large` (`{large_c}×{large_r}`)；自定义支持 `cols >= 3, rows >= 3` |
| **坦克最大血量** | `physics.tank_max_hp` | `{p.tank_max_hp}` HP | `1 ~ 10` HP（正式赛固定 `1` HP） |
| **反弹自伤开关** | `physics.self_damage_enabled` | `{p.self_damage_enabled}`（{self_dmg_str}） | `True` / `False`（正式赛固定 `True`） |
| **大乱斗小局数** | `mode.ffa_num_rounds` | `{md.ffa_num_rounds}` 局 | `1 ~ 600` 局（正式赛固定 `5` 局） |
| **大乱斗单局时长** | `mode.ffa_round_duration_sec` | `{md.ffa_round_duration_sec:g} s` | `5 ~ 600 s`（正式赛固定 `120 s`） |
| **个人竞技总时长** | `mode.dm_duration_sec` | `{md.dm_duration_sec:g} s` | `5 ~ 3600 s`（正式赛固定 `180 s`） |
| **随机道具总开关** | `powerups.enabled` | `{pu.enabled}`（{pu_enabled_str}） | `True` / `False`（正式赛固定 `True`） |

### 4.3 当前赛季物理、道具与模式完整参数快照
以下数值已同步写入当前目录的 `game_params.py`（`DEFAULT_PARAMS`）：
- **移动与步长**：前进 `{p.forward_speed:g} px/s`，后退 `{p.backward_speed:g} px/s`，加速度 `{p.acceleration:g} px/s²`，减速度 `{p.deceleration:g} px/s²`，转向 `{p.turn_speed:g} rad/s`，步长 `1/{hz} s`。
- **尺寸与碰撞**：`cell_size = {p.cell_size:g} px`，`tank_radius = {p.tank_radius:g} px`，`bullet_radius = {p.bullet_radius:g} px`，`barrel_length = {p.barrel_length:g} px`，`pickup_radius = {p.pickup_radius:g} px`。
- **弹药与子弹**：弹匣 `{p.max_ammo}` 发，开火冷却 `{p.fire_cooldown:g} s`，后台逐发自动装填 `{p.ammo_refill_interval:g} s/发`；弹速 `{p.bullet_speed:g} px/s`，寿命 `{p.bullet_lifetime:g} s`，最大反弹 `{p.bullet_max_bounces}` 次；出膛自伤保护 `{p.self_damage_grace:g} s`。
- **迷宫环路比例**：`loop_ratio = {m.loop_ratio:g}`（范围 `0.0 ~ 1.0`）。
- **道具刷新与道具栏**：首次刷新 `{pu.first_spawn_delay:g} s`，刷新间隔 `{pu.spawn_interval:g} s`，场上上限 `{pu.max_on_map}` 个，刷新点距存活坦克最小 `{pu.min_spawn_tank_distance_cells:g}` 格，1 格道具栏最长保留 `{pu.inventory_ttl:g} s`。
  - `shotgun`：触发后持续 `{pu.shotgun.duration:g} s`，单发扇形 `{pu.shotgun.pellet_count}` 发，总扇角 `{pu.shotgun.spread_angle_deg:g}°`。
  - `shield`：触发后持续 `{pu.shield.duration:g} s`，抵挡 `{pu.shield.max_hits}` 次。
  - `laser` 蓄力 `{pu.laser.charge_duration:g} s`（`{charge_ticks}` 帧），射程 `{pu.laser.max_length_cells:g}` 格，最多反弹 `{pu.laser.max_bounces}` 次。
- **大乱斗缩圈与 FINAL SHOWDOWN**：最后 `{md.ffa_flood_window_sec:g} s` 缩圈，安全区波次比例 `{ratios_str}`，预警 `{md.ffa_flood_warning_sec:g} s`，毒伤间隔 `{md.ffa_poison_tick_interval:g} s` / 每次 `{md.ffa_poison_damage}` HP；剩余 `{fs_warn_at:g} s` 时内墙提前闪烁 `{md.ffa_final_showdown_blink_sec:g} s` 预警，最后 `{md.ffa_final_showdown_window_sec:g} s` 溶解内墙并沿安全区外边界生成实心围墙，同时进入 `FINAL SHOWDOWN` 狂暴（弹速 `×{md.ffa_final_showdown_bullet_speed_mult:g}`、装填间隔 `×{md.ffa_final_showdown_refill_mult:g}`，不增加额外时长）。
- **个人竞技复活**：复活延迟 `{md.dm_respawn_delay:g} s`，复活无敌 `{md.dm_respawn_invuln:g} s`。

---

## 五、本地自测与复盘工具

当前目录内置了两个实用脚本 `test_local.py` 与 `review_matches.py`，支持丰富的自定义参数。**强烈建议先运行 `--help` 查看全部可用参数说明**：

```bash
# 查看完整参数帮助
uv run python test_local.py --help
uv run python review_matches.py --help
```

两种自测默认使用当前赛季配置（大图 `{large_c}×{large_r}`、开启道具、1 HP、开启反弹自伤）。脚本输出排行榜、死因统计、步耗时与阵亡前关键帧，默认将完整战报保存到 `./self_test_logs/`。

### 与内置基线对战（`test_local.py --opponents`）

| 基线 | 对手 ID | 实力定位 | 支持模式 |
| --- | --- | --- | --- |
| 新手 | `baseline_novice` | 入门水平，以直线射击和近距离闪避为主。 | 大乱斗、个人竞技 |
| 高手 | `baseline_master` | 进阶水平，能预判弹道，利用反弹射击绕过掩体。 | 大乱斗、个人竞技 |
| 星弧 | `baseline_nova` | 具备大乱斗争冠实力，擅长在混战中抢占有利位置、争夺道具。 | 仅大乱斗 |
| 天顶 | `baseline_zenith` | 大乱斗顶尖水平，善于预判对手走位，抓住短暂破绽得分。 | 仅大乱斗 |

用英文逗号分隔 1～7 个对手 ID，可重复填写。你的 Bot 占第一席，其余席位按列表顺序分配。指定 `--opponents` 后，`--players` 不生效。

```bash
# 5 人大乱斗，你的 Bot 与全部 4 个基线同场竞技
uv run python test_local.py --mode free_for_all --opponents baseline_novice,baseline_master,baseline_nova,baseline_zenith

# 3 人个人竞技，你的 Bot 对战新手和高手
uv run python test_local.py --mode deathmatch --opponents baseline_novice,baseline_master
```

### 镜像自测（`test_local.py --players`）

不指定 `--opponents` 时，全部席位都使用你的参赛程序。`--players` 设置总人数，默认为 4 人。

```bash
# 1. 快速跑 1 小局正式赛默认配置的大乱斗镜像自测（4 人，大图 16x11，120s）
uv run python test_local.py

# 2. 按正式赛完整 5 局赛制测试不同人数（例如 6 人大乱斗）
uv run python test_local.py --mode free_for_all --players 6 --rounds 5 --duration 120 --map-size large

# 3. 个人竞技正式赛配置（大图 16x11，180s），并打印 0.5s 战局棋谱
uv run python test_local.py --mode deathmatch --players 4 --duration 180 --map-size large --timeline
```

### 常用复盘命令（`review_matches.py`）
```bash
# 列出历史自测与比赛记录
uv run python review_matches.py --list

# 查看最近一场深度复盘（排名、对阵矩阵、死因诊断、耗时健康度、阵亡前 2s 关键帧）
uv run python review_matches.py --latest

# 查看指定小局的 0.5s 文本战局棋谱
uv run python review_matches.py --latest --round 1 --timeline
```
'''


def _test_local_py_template(name: str, cfg: MatchConfig) -> str:
    return f'''#!/usr/bin/env python3
# ==============================================================================
# PLATFORM-PROVIDED FILE — DO NOT EDIT MANUALLY
# Self-play simulation harness for contestant '{name}'.
# Run `uv run python test_local.py --help` for full usage details.
# ==============================================================================
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from typing import Any

CONTESTANT_NAME = "{name}"
CONTESTANT_DIR = Path(__file__).resolve().parent
SELF_TEST_LOGS_DIR = CONTESTANT_DIR / "self_test_logs"
REPO_ROOT = CONTESTANT_DIR.parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from tank_arena.controllers.loader import bot_filename_for_mode
from tank_arena.core.config import ParticipantConfig, load_match_config
from tank_arena.replay import run_headless_match

PALETTE = [
    "#dc2626",
    "#d97706",
    "#16a34a",
    "#2563eb",
    "#9333ea",
    "#0891b2",
    "#db2777",
    "#4f46e5",
]


def _print_report(
    replay_data: dict[str, Any],
    *,
    mode_id: str,
    bot_entry: Path,
    verbose: bool,
    timeline: bool,
) -> None:
    cfg = replay_data.get("config", {{}})
    maze = cfg.get("maze", {{}})
    phys = cfg.get("physics", {{}})
    pu = cfg.get("powerups", {{}})
    rounds = replay_data.get("rounds", [])
    standings = replay_data.get("final_standings", [])
    bot_errors = replay_data.get("bot_errors", {{}})

    print(f"=== Self-Test Report: {{replay_data.get('match_id')}} ===")
    print(
        f"Mode: {{mode_id}} | Entry: {{bot_entry.name}} | "
        f"Map: {{maze.get('cols')}}x{{maze.get('rows')}} ({{maze.get('map_size')}}) | "
        f"Players: {{len(replay_data.get('participants', []))}} | Rounds: {{len(rounds)}} | "
        f"HP: {{phys.get('tank_max_hp')}} | SelfDmg: {{phys.get('self_damage_enabled')}} | "
        f"PowerUps: {{pu.get('enabled')}} | Seed: {{replay_data.get('seed')}}"
    )

    print("\\n[Standings]")
    for rank, row in enumerate(standings, start=1):
        extra = f" net={{row['net_kills']:<4}}" if "net_kills" in row else ""
        print(
            f"  #{{rank}} {{row.get('id', row.get('name')):<18}} "
            f"score={{row.get('score', 0):<6}}{{extra}} "
            f"W={{row.get('wins', 0)}} K={{row.get('kills', 0)}} "
            f"D={{row.get('deaths', 0)}} S={{row.get('suicides', 0)}}"
        )

    death_causes: Counter[str] = Counter()
    powerup_picks: Counter[str] = Counter()
    all_deaths: list[dict[str, Any]] = []

    print("\\n[Rounds Summary]")
    for rnd in rounds:
        r_deaths = rnd.get("deaths", [])
        r_events = rnd.get("events", [])
        for d in r_deaths:
            cause = str(d.get("cause", "unknown"))
            death_causes[cause] += 1
            all_deaths.append(d)
        for ev in r_events:
            if ev.get("type") == "powerup_picked":
                powerup_picks[str(ev.get("item_type", "unknown"))] += 1
        sd_flags = []
        if rnd.get("final_showdown"):
            sd_flags.append("FINAL SHOWDOWN")
        if rnd.get("walls_dissolved"):
            sd_flags.append("WALLS_DISSOLVED")
        flag_str = f" [{{', '.join(sd_flags)}}]" if sd_flags else ""
        print(
            f"  Round {{rnd.get('round')}}: winner={{rnd.get('winner_id') or 'DRAW'}} | "
            f"duration={{rnd.get('duration_sec')}}s | kills/deaths={{len(r_deaths)}}{{flag_str}}"
        )

    print("\\n[Combat & Death Causes]")
    if not death_causes:
        print("  (no deaths recorded)")
    else:
        for cause, cnt in death_causes.most_common():
            print(f"  - {{cause}}: {{cnt}}")
    if powerup_picks:
        picks_str = ", ".join(f"{{k}}={{v}}" for k, v in powerup_picks.most_common())
        print(f"  Power-ups picked: {{picks_str}}")

    print("\\n[Bot Runtime Health & Latency]")
    for pid, stats in bot_errors.items():
        print(
            f"  {{pid:<18}} steps={{stats.get('step_count', 0):<6}} "
            f"avg={{stats.get('avg_ms', 0.0):>5.2f}}ms max={{stats.get('max_ms', 0.0):>5.2f}}ms "
            f"timeouts={{stats.get('timeout_count', 0)}} errors={{stats.get('error_count', 0)}}"
        )
        for item in stats.get("errors", [])[:3]:
            print(
                f"    ! R{{item.get('round')}} T{{item.get('tick')}} "
                f"[{{item.get('kind')}}]: {{item.get('message')}}"
            )

    if all_deaths:
        limit = len(all_deaths) if verbose else min(3, len(all_deaths))
        print(f"\\n[Pre-Death 2.0s Keyframes (showing {{limit}}/{{len(all_deaths)}})]")
        for sample in all_deaths[:limit]:
            vid = sample.get("victim_id")
            print(
                f"  R{{sample.get('round')}} @ t={{sample.get('elapsed')}}s | "
                f"victim={{vid}} killer={{sample.get('killer_id')}} cause={{sample.get('cause')}}"
            )
            for kf in sample.get("pre_death_keyframes", []):
                v_snap = next((t for t in kf.get("tanks", []) if t.get("id") == vid), None)
                if v_snap:
                    print(
                        f"    t={{kf['elapsed']:>5.2f}}s pos=({{v_snap['x']:>5.1f}},{{v_snap['y']:>5.1f}}) "
                        f"ang={{v_snap['angle']:>4.2f}} hp={{v_snap['hp']}} ammo={{v_snap['ammo']}} "
                        f"bullets={{len(kf.get('bullets', []))}}"
                    )

    if timeline:
        for rnd in rounds:
            print(
                f"\\n[Timeline Round {{rnd.get('round')}} "
                f"(winner={{rnd.get('winner_id') or 'DRAW'}}, {{rnd.get('duration_sec')}}s)]"
            )
            for kf in rnd.get("keyframes", []):
                parts = []
                for t in kf.get("tanks", []):
                    st = f"hp={{t['hp']}},a={{t['ammo']}}" if t.get("alive") else "DEAD"
                    parts.append(f"{{t['id']}}({{t['x']:.0f}},{{t['y']:.0f}},{{st}})")
                sd = " [FINAL SHOWDOWN]" if kf.get("final_showdown") else ""
                print(
                    f"  t={{kf['elapsed']:>5.2f}}s{{sd}} | bullets={{kf.get('bullet_count', 0)}} | "
                    + " ; ".join(parts)
                )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"本地自测模拟脚本（选手：{{CONTESTANT_NAME}}）。\\n"
            "默认进行全员镜像对战，也可用 --opponents 指定内置基线。\\n"
            "模拟结束后输出排行榜、死因分布、耗时统计与阵亡前关键帧，并将完整战报写入 ./self_test_logs/。"
        ),
        epilog=(
            "内置基线（--opponents）\\n"
            "  大乱斗和个人竞技均可选：新手 baseline_novice、高手 baseline_master\\n"
            "  仅大乱斗可选：星弧 baseline_nova、天顶 baseline_zenith（个人竞技选择会报错）\\n"
            "\\n"
            "基线对战示例（5 人大乱斗、3 人个人竞技）\\n"
            "  uv run python test_local.py --mode free_for_all --opponents baseline_novice,baseline_master,baseline_nova,baseline_zenith\\n"
            "  uv run python test_local.py --mode deathmatch --opponents baseline_novice,baseline_master\\n"
            "\\n"
            "镜像自测示例\\n"
            "  uv run python test_local.py\\n"
            "  uv run python test_local.py --mode free_for_all --players 6 --rounds 2 --duration 45 --map-size medium --hp 2 --no-self-damage\\n"
            "  uv run python test_local.py --mode deathmatch --players 4 --duration 60 --cols 9 --rows 6 --timeline\\n"
            "  uv run python test_local.py --mode free_for_all --players 4 --verbose --output ./my_run.json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--mode",
        choices=["free_for_all", "deathmatch"],
        default="{cfg.mode.mode_id}",
        help="比赛模式：free_for_all（大乱斗）或 deathmatch（个人竞技），默认：{cfg.mode.mode_id}",
    )
    parser.add_argument(
        "--players",
        type=int,
        default=4,
        help="镜像自测总人数（2～8，默认 4）。指定 --opponents 后此参数不生效。",
    )
    parser.add_argument(
        "--opponents",
        type=str,
        default=None,
        help="用英文逗号分隔 1～7 个对手 ID，可重复。你的 Bot 占第一席，其余席位按列表顺序分配。可选基线见下方。",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=1,
        help="大乱斗小局数（范围 1~600，默认 1，适合快速单局自测）",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="对局时长（秒）：大乱斗为单局时长（5~600），个人竞技为总时长（5~3600）；默认使用当前赛季配置",
    )
    parser.add_argument(
        "--map-size",
        choices=["small", "medium", "large"],
        default=None,
        help="预设地图尺寸：small(10x7) / medium(13x9) / large(16x11)",
    )
    parser.add_argument("--cols", type=int, default=None, help="自定义迷宫列数（>=3，可覆盖 --map-size）")
    parser.add_argument("--rows", type=int, default=None, help="自定义迷宫行数（>=3，可覆盖 --map-size）")
    parser.add_argument("--hp", type=int, default=None, help="坦克最大血量（1~10）")
    parser.add_argument(
        "--self-damage",
        dest="self_damage",
        action="store_true",
        default=None,
        help="开启反弹子弹与折返激光自伤",
    )
    parser.add_argument(
        "--no-self-damage",
        dest="self_damage",
        action="store_false",
        help="关闭反弹自伤",
    )
    parser.add_argument(
        "--powerups",
        dest="powerups",
        action="store_true",
        default=None,
        help="开启随机道具刷新",
    )
    parser.add_argument(
        "--no-powerups",
        dest="powerups",
        action="store_false",
        help="关闭随机道具刷新",
    )
    parser.add_argument("--seed", type=int, default=42, help="随机种子（默认 42，用于复现同一地图对比策略）")
    parser.add_argument("--config", type=str, default=None, help="可选：自定义配置文件路径")
    parser.add_argument("--timeline", action="store_true", help="输出每 0.5s 采样的文本战局棋谱")
    parser.add_argument("--verbose", action="store_true", help="展开全部阵亡记录的阵亡前 2.0s 关键帧")
    parser.add_argument("--output", type=str, default=None, help="自定义本地战报 JSON 输出路径")
    parser.add_argument("--no-log", action="store_true", help="不写入本地 JSON 战报文件")
    parser.add_argument(
        "--save-replay",
        action="store_true",
        help="额外保存一份完整录像供可视化回放器查看",
    )
    args = parser.parse_args()

    if args.opponents:
        opp_ids = [b.strip() for b in args.opponents.split(",") if b.strip()]
        bot_ids = [CONTESTANT_NAME, *opp_ids]
    else:
        if not (2 <= args.players <= 8):
            print("Error: --players must be between 2 and 8.", file=sys.stderr)
            return 2
        bot_ids = [CONTESTANT_NAME] * args.players

    if len(bot_ids) < 2:
        print("Error: At least 2 participants are required.", file=sys.stderr)
        return 2

    participants = [
        ParticipantConfig(
            id=f"{{bid}}_{{idx + 1}}" if bot_ids.count(bid) > 1 else bid,
            name=f"{{bid}}#{{idx + 1}}" if bot_ids.count(bid) > 1 else bid,
            role="bot",
            color=PALETTE[idx % len(PALETTE)],
            bot_id=bid,
        ).model_dump()
        for idx, bid in enumerate(bot_ids)
    ]

    overrides: dict[str, Any] = {{"participants": participants}}
    phys_ov: dict[str, Any] = {{}}
    if args.hp is not None:
        phys_ov["tank_max_hp"] = args.hp
    if args.self_damage is not None:
        phys_ov["self_damage_enabled"] = args.self_damage
    if phys_ov:
        overrides["physics"] = phys_ov

    maze_ov: dict[str, Any] = {{}}
    if args.map_size is not None:
        maze_ov["map_size"] = args.map_size
    if args.cols is not None:
        maze_ov["cols"] = args.cols
    if args.rows is not None:
        maze_ov["rows"] = args.rows
    if maze_ov:
        overrides["maze"] = maze_ov

    if args.powerups is not None:
        overrides["powerups"] = {{"enabled": args.powerups}}

    mode_ov: dict[str, Any] = {{"mode_id": args.mode}}
    if args.mode == "free_for_all" and args.rounds is not None:
        mode_ov["ffa_num_rounds"] = args.rounds
    if args.duration is not None:
        if args.mode == "free_for_all":
            mode_ov["ffa_round_duration_sec"] = args.duration
        else:
            mode_ov["dm_duration_sec"] = args.duration
    overrides["mode"] = mode_ov

    config = load_match_config(overrides, repo_root=REPO_ROOT, config_path=args.config)
    result = run_headless_match(
        config=config,
        seed=args.seed,
        repo_root=REPO_ROOT,
        save_replay=args.save_replay,
    )

    replay_data = result["replay_data"]
    bot_entry = CONTESTANT_DIR / bot_filename_for_mode(args.mode)
    _print_report(
        replay_data,
        mode_id=args.mode,
        bot_entry=bot_entry,
        verbose=args.verbose,
        timeline=args.timeline,
    )

    if not args.no_log:
        if args.output:
            log_path = Path(args.output).expanduser().resolve()
            log_path.parent.mkdir(parents=True, exist_ok=True)
        else:
            SELF_TEST_LOGS_DIR.mkdir(parents=True, exist_ok=True)
            log_path = SELF_TEST_LOGS_DIR / f"{{result['match_id']}}.json"
        log_path.write_text(
            json.dumps(replay_data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\\nSelf-test report saved: {{log_path}}")

    if result["replay_path"]:
        print(f"Global replay saved: {{result['replay_path']}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _review_matches_py_template(name: str) -> str:
    return f'''#!/usr/bin/env python3
# ==============================================================================
# PLATFORM-PROVIDED FILE — DO NOT EDIT MANUALLY
# Match review & diagnostics tool for contestant '{name}'.
# Run `uv run python review_matches.py --help` for full usage details.
# ==============================================================================
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
from typing import Any

CONTESTANT_NAME = "{name}"
CONTESTANT_DIR = Path(__file__).resolve().parent
SELF_TEST_LOGS_DIR = CONTESTANT_DIR / "self_test_logs"
REPO_ROOT = CONTESTANT_DIR.parents[1]
REPLAYS_DIR = REPO_ROOT / "replays"


def _my_participant_ids(data: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    for p in data.get("participants", []):
        if p.get("bot_id") == CONTESTANT_NAME or p.get("id") == CONTESTANT_NAME:
            ids.append(str(p["id"]))
    return ids


def _load_my_matches(source: str) -> list[tuple[str, Path, dict[str, Any]]]:
    candidates: list[tuple[str, Path]] = []
    if source in ("all", "self_test") and SELF_TEST_LOGS_DIR.is_dir():
        for p in SELF_TEST_LOGS_DIR.glob("*.json"):
            candidates.append(("self_test", p))
    if source in ("all", "replays") and REPLAYS_DIR.is_dir():
        for p in REPLAYS_DIR.glob("*.replay.json"):
            candidates.append(("replay", p))

    candidates.sort(key=lambda item: item[1].stat().st_mtime, reverse=True)
    matches: list[tuple[str, Path, dict[str, Any]]] = []
    for tag, path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if _my_participant_ids(data):
            matches.append((tag, path, data))
    return matches


def _print_list(matches: list[tuple[str, Path, dict[str, Any]]]) -> None:
    if not matches:
        print(f"No matches found for contestant '{{CONTESTANT_NAME}}'.")
        return
    print(f"=== Matches for {{CONTESTANT_NAME}} ({{len(matches)}} total) ===")
    for tag, _, data in matches:
        my_ids = set(_my_participant_ids(data))
        standings = data.get("final_standings", [])
        best_rank = next((i + 1 for i, s in enumerate(standings) if s.get("id") in my_ids), "-")
        my_rows = [s for s in standings if s.get("id") in my_ids]
        tot_w = sum(int(r.get("wins", 0)) for r in my_rows)
        tot_k = sum(int(r.get("kills", 0)) for r in my_rows)
        tot_d = sum(int(r.get("deaths", 0)) for r in my_rows)
        tot_s = sum(int(r.get("suicides", 0)) for r in my_rows)
        bot_err = data.get("bot_errors", {{}})
        timeouts = sum(int(bot_err.get(pid, {{}}).get("timeout_count", 0)) for pid in my_ids)
        errs = sum(int(bot_err.get(pid, {{}}).get("error_count", 0)) for pid in my_ids)
        print(
            f"  [{{tag:<9}}] {{data.get('match_id')}} | mode={{data.get('mode_id')}} | "
            f"seats={{len(my_ids)}} | rounds={{len(data.get('rounds', []))}} | "
            f"best=#{{best_rank}} W={{tot_w}} K={{tot_k}} D={{tot_d}} S={{tot_s}} "
            f"timeouts={{timeouts}} errs={{errs}}"
        )


def _print_match_report(data: dict[str, Any]) -> None:
    my_ids = set(_my_participant_ids(data))
    print(
        f"=== Match Review: {{data.get('match_id')}} "
        f"(mode={{data.get('mode_id')}}, rounds={{len(data.get('rounds', []))}}) ==="
    )
    print("\\n[Standings]")
    for idx, row in enumerate(data.get("final_standings", []), start=1):
        marker = " <-- YOU" if row.get("id") in my_ids else ""
        print(
            f"  #{{idx}} {{row.get('id', row.get('name')):<18}} score={{row.get('score', 0):<6}} "
            f"W={{row.get('wins', 0)}} K={{row.get('kills', 0)}} "
            f"D={{row.get('deaths', 0)}} S={{row.get('suicides', 0)}}{{marker}}"
        )

    kills_vs: Counter[str] = Counter()
    deaths_by: Counter[str] = Counter()
    death_causes: Counter[str] = Counter()
    my_deaths: list[dict[str, Any]] = []

    for rnd in data.get("rounds", []):
        for d in rnd.get("deaths", []):
            vid = str(d.get("victim_id", ""))
            kid = d.get("killer_id")
            if kid in my_ids and vid != kid:
                kills_vs[vid] += 1
            if vid in my_ids:
                cause = str(d.get("cause", "unknown"))
                if d.get("final_showdown") and cause not in ("poison", "self_ricochet"):
                    cause = f"{{cause}} (final_showdown)"
                death_causes[cause] += 1
                deaths_by[str(kid or "environment")] += 1
                my_deaths.append(d)

    print("\\n[Matchup Matrix]")
    opponents = sorted(set(kills_vs.keys()) | set(deaths_by.keys()))
    if not opponents:
        print("  (no combat exchanges recorded)")
    else:
        for opp in opponents:
            print(f"  vs {{opp:<18}}: kills={{kills_vs[opp]}}, deaths={{deaths_by[opp]}}")

    print("\\n[Death Diagnosis]")
    if not death_causes:
        print("  0 deaths!")
    else:
        for cause, cnt in death_causes.most_common():
            print(f"  - {{cause}}: {{cnt}}")

    print("\\n[Bot Health]")
    bot_errors = data.get("bot_errors", {{}})
    for pid in sorted(my_ids):
        err = bot_errors.get(pid, {{}})
        print(
            f"  {{pid:<18}} avg={{err.get('avg_ms', 0.0):>5.2f}}ms max={{err.get('max_ms', 0.0):>5.2f}}ms "
            f"timeouts={{err.get('timeout_count', 0)}} errors={{err.get('error_count', 0)}}"
        )
        for item in err.get("errors", [])[:5]:
            print(
                f"    ! R{{item.get('round')}} T{{item.get('tick')}} "
                f"[{{item.get('kind')}}]: {{item.get('message')}}"
            )

    if my_deaths:
        print("\\n[Pre-Death 2.0s Keyframes (up to 3 sample deaths)]")
        for sample in my_deaths[:3]:
            vid = sample.get("victim_id")
            print(
                f"  Death R{{sample.get('round')}} @ t={{sample.get('elapsed')}}s "
                f"victim={{vid}} by={{sample.get('killer_id')}} cause={{sample.get('cause')}}"
            )
            for kf in sample.get("pre_death_keyframes", []):
                me_snap = next((t for t in kf.get("tanks", []) if t.get("id") == vid), None)
                if me_snap:
                    print(
                        f"    t={{kf['elapsed']:>5.2f}}s pos=({{me_snap['x']:>5.1f}},{{me_snap['y']:>5.1f}}) "
                        f"ang={{me_snap['angle']:>4.2f}} hp={{me_snap['hp']}} ammo={{me_snap['ammo']}} "
                        f"bullets={{len(kf.get('bullets', []))}}"
                    )


def _print_timeline(data: dict[str, Any], round_num: int) -> None:
    rounds = data.get("rounds", [])
    target = next((r for r in rounds if r.get("round") == round_num), None)
    if target is None:
        print(f"Round {{round_num}} not found (available: 1..{{len(rounds)}})")
        return
    print(
        f"=== Timeline: {{data.get('match_id')}} Round {{round_num}} "
        f"(winner={{target.get('winner_id')}}, duration={{target.get('duration_sec')}}s) ==="
    )
    for kf in target.get("keyframes", []):
        tank_parts = []
        for t in kf.get("tanks", []):
            state = f"hp={{t['hp']}},a={{t['ammo']}}" if t.get("alive") else "DEAD"
            tank_parts.append(f"{{t['id']}}({{t['x']:.0f}},{{t['y']:.0f}},{{state}})")
        sd_tag = " [FINAL SHOWDOWN]" if kf.get("final_showdown") else ""
        print(
            f"  t={{kf['elapsed']:>5.2f}}s{{sd_tag}} | bullets={{kf.get('bullet_count', 0)}} | "
            + " ; ".join(tank_parts)
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"战报复盘与诊断工具（选手：{{CONTESTANT_NAME}}）。\\n"
            "读取本地自测记录与已保存的对局回放，输出排行榜、对阵矩阵、死因分布、步耗时与阵亡前关键帧。"
        ),
        epilog=(
            "常用示例:\\n"
            "  uv run python review_matches.py --list\\n"
            "  uv run python review_matches.py --latest\\n"
            "  uv run python review_matches.py --latest --round 1 --timeline\\n"
            "  uv run python review_matches.py --source self_test --match <match_id>"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--source",
        choices=["all", "self_test", "replays"],
        default="all",
        help="筛选战报来源：all（全部，默认）/ self_test（仅本地自测）/ replays（仅已存录像）",
    )
    parser.add_argument("--list", action="store_true", help="列出历史自测与比赛记录")
    parser.add_argument("--latest", action="store_true", help="查看最近一场完整复盘报告")
    parser.add_argument("--match", type=str, default=None, help="按 match_id 查看指定场次复盘")
    parser.add_argument("--round", type=int, default=None, help="指定小局编号（配合 --timeline 使用，默认 1）")
    parser.add_argument("--timeline", action="store_true", help="输出指定小局的 0.5s 文本战局棋谱")
    args = parser.parse_args()

    matches = _load_my_matches(args.source)
    if args.list or (not args.latest and not args.match):
        _print_list(matches)
        return 0

    selected: dict[str, Any] | None = None
    if args.match:
        selected = next((d for _, _, d in matches if d.get("match_id") == args.match), None)
    elif matches:
        selected = matches[0][2]

    if selected is None:
        print(f"No matching report found for contestant '{{CONTESTANT_NAME}}'.")
        return 1

    if args.timeline:
        _print_timeline(selected, args.round or 1)
    else:
        _print_match_report(selected)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _rl_guide_md(name: str, cfg: MatchConfig) -> str:
    large_c, large_r = MazeConfig.MAZE_PRESETS["large"]
    md = cfg.mode
    return f"""# Tank Arena RL 参赛者开发与训练指南（选手：`{name}`）

> 本文档由平台自动生成与同步（请勿手动修改），与 `SDK_SPEC.md` 互补：
> - **游戏规则、正式赛固定赛制、SDK 只读模型与底层物理判定**请先阅读 `SDK_SPEC.md`；
> - **本文档专注介绍 RL 训练环境接口、模仿学习接入、部署加载约束与 15ms 实战延迟优化**，不限定任何具体的观测编码、奖励函数、网络结构或强化学习算法。

---

## 一、目录分工与参赛约束

### 1.1 工作区目录结构
```text
./
├── bot_free_for_all.py    # 【你来编写】大乱斗 (free_for_all) 实战入口（基于 RLBotAdapter）
├── bot_deathmatch.py      # 【你来编写】个人竞技 (deathmatch) 实战入口（基于 RLBotAdapter）
├── shared.py              # 【你来编写】自定义 ObservationEncoder、RewardFn、推理策略与权重加载
├── train.py               # 【你来编写】训练 / 模仿学习入口脚本（写入权重到 checkpoints/）
├── checkpoints/           # 【你的产出】训练好的模型权重目录（.npz / .pt / .onnx 等自选）
├── SDK_SPEC.md            # 【平台托管】游戏规则、赛制参数、SDK 与物理引擎规范（只读）
├── RL_GUIDE.md            # 【平台托管】本 RL 开发指南（只读）
├── game_params.py         # 【平台托管】赛季参数快照与配置解析（只读）
├── arena_physics.py       # 【平台托管】1:1 底层物理与判定函数（只读）
├── test_local.py          # 【平台托管】本地自测与 15ms 延迟诊断工具（只读）
├── review_matches.py      # 【平台托管】战报复盘与 0.5s 棋谱分析脚本（只读）
└── self_test_logs/        # 【自动生成】本地自测战报目录
```

### 1.2 公平性与加载器规范（必读）
1. **公平训练边界**：
   - **允许**：使用自博弈（Self-Play / 历史权重快照）以及平台内置基线（`noop`、`baseline_novice`、`baseline_master`，大乱斗还可用 `baseline_nova` 和 `baseline_zenith`）作为陪练或模仿学习示范来源。
   - **禁止**：读取、导入或采集 `contestants/` 目录下其他参赛者的代码与对战轨迹。
2. **平台热加载器 3 条铁律**：
   - `bot_free_for_all.py` 和 `bot_deathmatch.py` 中**必须直接定义** `BaseBot`（或 `RLBotAdapter`）的具体子类，不能仅导入或赋别名；
   - 同目录模块（如 `from shared import ...`）**必须在文件顶层导入**，禁止在 `act()` 内延迟导入（加载器执行完模块后会恢复隔离的 `sys.path` 与 `sys.modules`）；
   - 权重路径**必须**基于 `Path(__file__).resolve().parent / "checkpoints"` 解析，切勿依赖当前工作目录 `cwd`。

---

## 二、`tank_arena.rl` 环境接口速查

### 2.1 安装环境依赖
运行训练或环境脚本前，确保已安装平台的 RL 可选依赖（`gymnasium` + `pettingzoo`）：
```bash
uv sync --extra rl
```
深度学习框架（PyTorch / JAX / MLX / ONNX Runtime 等）完全由选手按需选用。

### 2.2 纯客观、完全可自定义原则
`tank_arena.rl` **不内置主观默认观测编码和奖励塑形**：
- `obs_encoder=None` 时，环境直接返回与普通参赛者完全一致的只读 `Observation`（空间为 `RawObservationSpace`）；传入自定义 `ObservationEncoder` 后，环境的 `observation_space` 自动委托给编码器，可直接通过 Gymnasium `check_env` / PettingZoo `parallel_api_test` 并接入任意标准 RL 库。
- `reward_fn=None` 时，环境每步返回中性 `0.0`，并通过 `RewardContext` 与 `info` 提供完整客观事件与状态；传入自定义 `reward_fn(ctx: RewardContext) -> float` 即可实现任意稀疏或稠密奖励。

### 2.3 核心组件一览

| 组件 | 用途 | 关键参数 / 方法 |
|---|---|---|
| `TankArenaGymEnv` | 单智能体 `Gymnasium Env` | `mode_id`, `opponents=(...)`, `obs_encoder`, `reward_fn`, `action_adapter`, `frame_skip`, `single_round`, `max_steps`, `include_raw_obs_in_info`；支持 `set_opponents(...)` 随时热切换对手池 |
| `TankArenaParallelEnv` | 多智能体 `PettingZoo ParallelEnv` | `mode_id`, `num_agents`, `obs_encoder` / `reward_fn` / `action_adapter`（支持全体共享或 `{{agent_id: ...}}` 异构字典）, `frame_skip`, `single_round`, `max_steps` |
| `BaseObservationEncoder` / `CallableObservationEncoder` | 自定义观测编码协议 | 实现 `observation_space`、`encode(obs: Observation)` 及可选每局 `reset(map_info, config)`（推荐在此缓存静态迷宫图/墙体） |
| `RewardContext` & `BaseRewardCalculator` | 自定义奖励协议 | 每步传入 `agent_id`, `prev_obs`, `action`, `next_obs`, `events`（已跨 `frame_skip` 聚合）, `step_result`, `terminated`, `truncated`, `ticks_elapsed`, `round_over`, `match_over`, `round_winner_id` |
| `ActionAdapter` | 客观动作空间映射 | `"multi_discrete"`（默认 `MultiDiscrete([3, 3, 2, 2])`）、`"discrete"`（`Discrete(36)`）、`"raw"`（原生 `Action`）或自定义子类；`info["action_availability"]` 提供 `alive / is_charging / can_move / can_turn / can_fire / can_use_item` 客观掩码。激光蓄力时，四个动作标志中仅 `can_move` 为真 |
| `RLBotAdapter(BaseBot)` | 零偏差实战部署桥接 | 复用训练时的 `obs_encoder`、`action_adapter`、`frame_skip`，支持 `__init__` 内 `warmup_obs` 预热与 `on_round_start()` 状态重置（含调用 `policy.reset()`） |
| `iter_bot_transitions` / `collect_bot_rollouts` | 基线示范轨迹采集 | 进程内高速驱动内置基线，自动管理 `on_round_start`、`frame_skip` 与 `action_adapter.encode`，流式产出 `Transition` |

### 2.4 回合结束语义（`terminated` vs `truncated`）
- **`free_for_all`**：阵亡、分出唯一胜者或同归于尽 → `terminated=True`；倒计时归零且仍剩 `>= 2` 人存活（平局）→ `truncated=True`。单智能体 `GymEnv` 在 `single_round=True` 下本方阵亡即刻终止回合。
- **`deathmatch`**：阵亡后自动复活，不触发 `terminated`；仅当倒计时归零时 `terminated=True`。
- 达到人工设置的 `max_steps` 上限时，统一标记 `terminated=False, truncated=True`。

---

## 三、模仿学习（BC / DAgger）→ 强化学习微调指南

> **注意**：`replays/*.replay.json` 与 `*.frames.json.gz` 仅保存视觉状态帧，**不包含逐帧 `Action`**，不能直接用于行为克隆（BC）。请通过 `tank_arena.rl` 实时驱动内置基线采集客观示范轨迹。

### 3.1 离线行为克隆（BC）/ Offline RL 轨迹采集
```python
from tank_arena.rl import iter_bot_transitions
from shared import ACTION_ADAPTER, FRAME_SKIP, ContestantObsEncoder, make_reward_fn

encoder = ContestantObsEncoder()
for tr in iter_bot_transitions(
    bots=("baseline_master", "baseline_nova", "baseline_zenith", "baseline_novice"),
    mode_id="free_for_all",
    episodes=20,
    obs_encoder=encoder,
    reward_fn=make_reward_fn("free_for_all"),
    action_adapter=ACTION_ADAPTER,
    frame_skip=FRAME_SKIP,
    record_agents=("p0", "p1"),  # 可只采集高位基线席位
    seed=42,
):
    # tr.obs: 编码后的观测 | tr.action: 与 RL 动作空间对齐的专家标签 | tr.raw_action: 原生 Action
    # tr.reward / tr.next_obs / tr.terminated / tr.truncated / tr.info
    ...
```

### 3.2 在线 DAgger（学生采样 + 专家实时纠偏）
- 在 `TankArenaGymEnv(..., include_raw_obs_in_info=True)` 中运行当前学生策略；
- 每步通过 `teacher = resolve_opponent("baseline_master", mode_id=...)`（并在每次 `reset()` 后调用 `teacher.on_round_start(env.engine.get_map_info(), env.engine.config.model_dump())`）对 `info["raw_obs"]` 标注专家动作：`label = action_adapter.encode(teacher.act(info["raw_obs"]))`。

> **关键对齐建议**：若后续 RL 微调采用 `frame_skip = k`，建议在采集 BC 示范时使用相同的 `frame_skip = k`，保证模仿学习与强化学习阶段的转移步长一致。

---

## 四、15ms 实战超时与硬件加速实践建议

1. **训练 vs 实战隔离**：`TankArenaGymEnv` / `TankArenaParallelEnv` 直接驱动 `SimulationEngine`，**不经过 `BotGuard`，训练阶段无 15ms 限制**；正式比赛与 `test_local.py` 会启用 `15 ms` 单帧熔断。
2. **在 `__init__()` 完成权重加载与预热**：`load_bot_from_file()` 实例化 Bot 在 `BotGuard` 计时之外执行，务必通过 `RLBotAdapter(..., warmup_obs=...)` 在初始化阶段完成一次前向预热（避免 PyTorch / MPS / ONNX 首帧编译导致第 1 帧超时）。
3. **推理设备与运行时选择（`batch_size = 1`）**：
   - **轻量 MLP / GRU**：优先导出为纯 NumPy 权重（`.npz`）或单线程 CPU（`torch.set_num_threads(1)` / ONNX Runtime 单线程），单步通常 `< 0.5 ms` 且无多线程调度抖动；
   - **较大 CNN / Attention**：可用 GPU（如 Apple Silicon `mps` 或 CUDA）加速，但务必在 `__init__()` 做足预热；
   - **训练阶段**：可用 CPU 多进程并行采样环境 + GPU（`mps` / `cuda`）进行批量梯度更新。
4. **特征提取提速**：迷宫墙体与网格邻接表在单局内（`FINAL SHOWDOWN` 前）基本静态，建议在 `encoder.reset(map_info, config)` 中预计算并按 `obs.final_showdown` 刷新，避免每帧纯 Python 重复遍历墙体。

---

## 五、面向正式赛制的设计要点与验证闭环

- **固定赛制与泛化**：正式赛固定大图 `{large_c}×{large_r}`、1 HP、开自伤与道具（大乱斗 `{md.ffa_num_rounds}` 局×`{md.ffa_round_duration_sec:g}s`，个人竞技 `{md.dm_duration_sec:g}s`），但**参战人数在 `2~8` 人间变化且迷宫每局随机生成**。建议观测表征与人数解耦（如自车坐标系 + 局部/拓扑特征 + 定长掩码实体或空间网格），并在训练中覆盖多人数配置。
- **双模式目标差异**：`free_for_all` 侧重 `2×胜场 + 1×击杀`、生存与缩圈避毒；`deathmatch` 侧重 `净击杀 = 击杀 - 自杀`、无限复活快节奏交战。建议分别为两个模式设计奖励与保存权重（如 `checkpoints/free_for_all_policy.*` 与 `checkpoints/deathmatch_policy.*`）。
- **本地验证与延迟体检**：
  ```bash
  # 1. 对抗平台内置基线，直接检验胜率、死因与 15ms 真实耗时（关注 Bot Runtime Health & Latency）
  uv run python test_local.py --mode free_for_all --opponents baseline_novice,baseline_master,baseline_nova,baseline_zenith --rounds 3
  uv run python test_local.py --mode deathmatch --opponents baseline_novice,baseline_master --duration 60

  # 2. 复盘最近一场战报与关键帧
  uv run python review_matches.py --latest
  uv run python review_matches.py --latest --round 1 --timeline
  ```
"""


def _rl_shared_py_template(name: str) -> str:
    return f'''from __future__ import annotations

"""Shared RL components for contestant '{name}'.

Customize freely:
  1. Replace `ContestantObsEncoder` with your own feature / grid / graph encoder.
  2. Replace `ffa_reward_fn` / `dm_reward_fn` with your own reward shaping.
  3. Replace `load_policy` to load your trained weights from `CHECKPOINTS_DIR`.
"""

from collections.abc import Callable
import math
from pathlib import Path
from typing import Any

from gymnasium import spaces
import numpy as np

from tank_arena.rl import BaseObservationEncoder, RewardContext, RewardFn
from tank_arena_sdk import Observation

CHECKPOINTS_DIR = Path(__file__).resolve().parent / "checkpoints"

# Keep these aligned between training (train.py) and live deployment (bot_*.py)
ACTION_ADAPTER: str = "multi_discrete"  # "multi_discrete" | "discrete" | "raw"
FRAME_SKIP: int = 1


class ContestantObsEncoder(BaseObservationEncoder):
    """Minimal placeholder observation encoder — replace with your own representation."""

    def __init__(self) -> None:
        # TODO: Update observation_space to match your custom feature vector / dict / grid
        self._space = spaces.Box(low=-1e4, high=1e4, shape=(4,), dtype=np.float32)

    @property
    def observation_space(self) -> spaces.Space[Any]:
        return self._space

    def reset(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        """Invoked once per round; ideal place to cache static maze adjacency or walls."""
        pass

    def encode(self, obs: Observation) -> np.ndarray:
        st = obs.self_tank
        # TODO: Replace this minimal smoke-test placeholder with your custom features
        return np.array(
            [
                st.x,
                st.y,
                math.cos(st.angle),
                math.sin(st.angle),
            ],
            dtype=np.float32,
        )


def ffa_reward_fn(ctx: RewardContext) -> float:
    """Custom reward function for Free-For-All.

    Inspect `ctx.events` (e.g. 'tank_killed', 'tank_hit', 'powerup_picked',
    'shield_blocked', 'round_ended'), `ctx.prev_obs`, `ctx.next_obs`,
    `ctx.round_winner_id`, `ctx.terminated`, `ctx.truncated`.
    """
    # TODO: Implement your Free-For-All reward shaping
    return 0.0


def dm_reward_fn(ctx: RewardContext) -> float:
    """Custom reward function for Deathmatch."""
    # TODO: Implement your Deathmatch reward shaping
    return 0.0


def make_reward_fn(mode_id: str) -> RewardFn:
    if mode_id == "deathmatch":
        return dm_reward_fn
    return ffa_reward_fn


def make_warmup_obs() -> np.ndarray:
    """Dummy observation passed to RLBotAdapter(warmup_obs=...) inside __init__()."""
    space = ContestantObsEncoder().observation_space
    if isinstance(space, spaces.Box):
        return np.zeros(space.shape, dtype=space.dtype)
    return space.sample()


def checkpoint_path(mode_id: str, suffix: str = ".npz") -> Path:
    return CHECKPOINTS_DIR / f"{{mode_id}}_policy{{suffix}}"


def load_policy(mode_id: str) -> Callable[[Any], Any]:
    """Load your trained policy for `mode_id` (falls back to idle policy before training)."""
    ckpt = checkpoint_path(mode_id)
    if ckpt.is_file():
        # TODO: Load your trained weights (e.g. np.load(ckpt), torch.load, onnxruntime)
        # and return a fast single-step inference callable: encoded_obs -> encoded_action
        pass

    # Safe no-op fallback so the bot loads and passes `test_local.py` prior to training
    noop_action = (
        0 if ACTION_ADAPTER == "discrete" else np.array([1, 1, 0, 0], dtype=np.int64)
    )

    def _fallback_policy(_encoded_obs: Any) -> Any:
        return noop_action

    return _fallback_policy
'''


def _rl_bot_ffa_py_template(name: str) -> str:
    cls_prefix = _camel_prefix(name)
    return f'''from __future__ import annotations

"""Free-For-All (大乱斗) RL bot entrypoint for contestant '{name}'.

Loaded directly by Tank Arena's hot-reloader and guarded by a 15ms per-step timeout.
All local imports must stay at module top level and the BaseBot/RLBotAdapter subclass
must be defined directly in this module.
"""

from shared import (
    ACTION_ADAPTER,
    FRAME_SKIP,
    ContestantObsEncoder,
    load_policy,
    make_warmup_obs,
)
from tank_arena.rl import RLBotAdapter


class {cls_prefix}RLFFABot(RLBotAdapter):
    name = "{name}"

    def __init__(self) -> None:
        super().__init__(
            policy=load_policy("free_for_all"),
            obs_encoder=ContestantObsEncoder(),
            action_adapter=ACTION_ADAPTER,
            frame_skip=FRAME_SKIP,
            name="{name}",
            warmup_obs=make_warmup_obs(),
        )
'''


def _rl_bot_dm_py_template(name: str) -> str:
    cls_prefix = _camel_prefix(name)
    return f'''from __future__ import annotations

"""Deathmatch (个人竞技) RL bot entrypoint for contestant '{name}'.

Loaded directly by Tank Arena's hot-reloader and guarded by a 15ms per-step timeout.
All local imports must stay at module top level and the BaseBot/RLBotAdapter subclass
must be defined directly in this module.
"""

from shared import (
    ACTION_ADAPTER,
    FRAME_SKIP,
    ContestantObsEncoder,
    load_policy,
    make_warmup_obs,
)
from tank_arena.rl import RLBotAdapter


class {cls_prefix}RLDMBot(RLBotAdapter):
    name = "{name}"

    def __init__(self) -> None:
        super().__init__(
            policy=load_policy("deathmatch"),
            obs_encoder=ContestantObsEncoder(),
            action_adapter=ACTION_ADAPTER,
            frame_skip=FRAME_SKIP,
            name="{name}",
            warmup_obs=make_warmup_obs(),
        )
'''


def _rl_train_py_template(name: str) -> str:
    return f'''from __future__ import annotations

"""RL / Imitation Learning training entrypoint starter for contestant '{name}'.

Examples:
  uv run python train.py --mode free_for_all --env gym --episodes 2 --max-steps 60
  uv run python train.py --mode free_for_all --env parallel --players 4 --episodes 2 --max-steps 60
  uv run python train.py --mode free_for_all --collect-bc-episodes 2 --max-steps 60
"""

import argparse

from shared import (
    ACTION_ADAPTER,
    CHECKPOINTS_DIR,
    FRAME_SKIP,
    ContestantObsEncoder,
    make_reward_fn,
)
from tank_arena.rl import (
    TankArenaGymEnv,
    TankArenaParallelEnv,
    iter_bot_transitions,
)


def _run_gym_smoke(mode_id: str, episodes: int, max_steps: int | None, seed: int) -> None:
    env = TankArenaGymEnv(
        mode_id=mode_id,
        opponents=("baseline_novice",),
        obs_encoder=ContestantObsEncoder(),
        reward_fn=make_reward_fn(mode_id),
        action_adapter=ACTION_ADAPTER,
        frame_skip=FRAME_SKIP,
        max_steps=max_steps,
    )
    try:
        for ep in range(episodes):
            obs, info = env.reset(seed=seed + ep)
            total_reward = 0.0
            steps = 0
            while True:
                # TODO: Replace random sampling with your RL policy & training update loop
                action = env.action_space.sample()
                obs, reward, terminated, truncated, info = env.step(action)
                total_reward += reward
                steps += 1
                if terminated or truncated:
                    break
            print(
                f"[Gym {{mode_id}}] ep={{ep + 1}}/{{episodes}} steps={{steps}} "
                f"return={{total_reward:.3f}} winner={{info.get('round_winner_id')}}"
            )
    finally:
        env.close()


def _run_parallel_smoke(
    mode_id: str,
    players: int,
    episodes: int,
    max_steps: int | None,
    seed: int,
) -> None:
    env = TankArenaParallelEnv(
        mode_id=mode_id,
        num_agents=players,
        obs_encoder=ContestantObsEncoder(),
        reward_fn=make_reward_fn(mode_id),
        action_adapter=ACTION_ADAPTER,
        frame_skip=FRAME_SKIP,
        max_steps=max_steps,
    )
    try:
        for ep in range(episodes):
            obs_dict, _ = env.reset(seed=seed + ep)
            steps = 0
            while env.agents:
                # TODO: Replace random sampling with your multi-agent / self-play policy
                actions = {{a: env.action_space(a).sample() for a in env.agents}}
                obs_dict, rewards, terms, truncs, infos = env.step(actions)
                steps += 1
            print(f"[Parallel {{mode_id}}] ep={{ep + 1}}/{{episodes}} players={{players}} steps={{steps}}")
    finally:
        env.close()


def _run_bc_collection_smoke(
    mode_id: str,
    episodes: int,
    max_steps: int | None,
    seed: int,
) -> None:
    count = 0
    for tr in iter_bot_transitions(
        bots=("baseline_master", "baseline_novice"),
        mode_id=mode_id,
        episodes=episodes,
        obs_encoder=ContestantObsEncoder(),
        reward_fn=make_reward_fn(mode_id),
        action_adapter=ACTION_ADAPTER,
        frame_skip=FRAME_SKIP,
        max_steps=max_steps,
        record_agents=("p0",),
        seed=seed,
    ):
        # TODO: Store (tr.obs, tr.action, ...) into your BC / Offline RL dataset
        count += 1
    print(f"[BC Collect {{mode_id}}] collected {{count}} transitions across {{episodes}} episode(s)")


def main() -> int:
    parser = argparse.ArgumentParser(description="RL training starter for contestant '{name}'")
    parser.add_argument("--mode", choices=["free_for_all", "deathmatch"], default="free_for_all")
    parser.add_argument("--env", choices=["gym", "parallel"], default="gym")
    parser.add_argument("--players", type=int, default=4, help="Player count for --env parallel")
    parser.add_argument("--episodes", type=int, default=1)
    parser.add_argument("--max-steps", type=int, default=120)
    parser.add_argument(
        "--collect-bc-episodes",
        type=int,
        default=0,
        help="Optional: collect baseline demonstration transitions for imitation learning",
    )
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    CHECKPOINTS_DIR.mkdir(parents=True, exist_ok=True)

    if args.collect_bc_episodes > 0:
        _run_bc_collection_smoke(args.mode, args.collect_bc_episodes, args.max_steps, args.seed)
        return 0

    if args.env == "parallel":
        _run_parallel_smoke(args.mode, args.players, args.episodes, args.max_steps, args.seed)
    else:
        _run_gym_smoke(args.mode, args.episodes, args.max_steps, args.seed)

    # TODO: Export your trained weights to `CHECKPOINTS_DIR / f"{{args.mode}}_policy.npz"` (or .pt/.onnx)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _is_rl_contestant_dir(target_dir: Path) -> bool:
    return (target_dir / RL_GUIDE_FILENAME).is_file()


def _write_managed_files(
    target_dir: Path,
    name: str,
    cfg: MatchConfig,
    *,
    is_rl: bool = False,
    dry_run: bool = False,
) -> list[str]:
    rendered: dict[str, str] = {
        "SDK_SPEC.md": _sdk_spec_md(name, cfg),
        "game_params.py": _game_params_py_template(cfg),
        "arena_physics.py": _arena_physics_py_content(),
        "test_local.py": _test_local_py_template(name, cfg),
        "review_matches.py": _review_matches_py_template(name),
    }
    if is_rl:
        rendered[RL_GUIDE_FILENAME] = _rl_guide_md(name, cfg)
    if not dry_run:
        for filename, content in rendered.items():
            (target_dir / filename).write_text(content, encoding="utf-8")
    return list(rendered.keys())


def init_contestant(
    name: str,
    repo_root: Path,
    force: bool = False,
    config_path: Path | str | None = None,
    contestant_type: ContestantType = "standard",
) -> Path:
    if not VALID_NAME_RE.match(name):
        raise ValueError(
            f"Invalid contestant name {name!r}: must match ^[A-Za-z0-9][A-Za-z0-9_-]{{0,47}}$"
        )
    if contestant_type not in CONTESTANT_TYPES:
        raise ValueError(
            f"Invalid contestant_type {contestant_type!r}: expected one of {CONTESTANT_TYPES}"
        )
    target_dir = repo_root / "contestants" / name
    if target_dir.exists() and not force:
        raise FileExistsError(f"Contestant directory already exists: {target_dir}")

    cfg = load_match_config(repo_root=repo_root, config_path=config_path)
    target_dir.mkdir(parents=True, exist_ok=True)

    is_rl = contestant_type == "rl"
    if is_rl:
        (target_dir / bot_filename_for_mode("free_for_all")).write_text(
            _rl_bot_ffa_py_template(name), encoding="utf-8"
        )
        (target_dir / bot_filename_for_mode("deathmatch")).write_text(
            _rl_bot_dm_py_template(name), encoding="utf-8"
        )
        (target_dir / "shared.py").write_text(_rl_shared_py_template(name), encoding="utf-8")
        (target_dir / "train.py").write_text(_rl_train_py_template(name), encoding="utf-8")
        ckpt_dir = target_dir / "checkpoints"
        ckpt_dir.mkdir(parents=True, exist_ok=True)
        (ckpt_dir / ".gitkeep").write_text("", encoding="utf-8")
    else:
        # Contestant-owned starter strategy files
        (target_dir / bot_filename_for_mode("free_for_all")).write_text(
            _bot_ffa_py_template(name), encoding="utf-8"
        )
        (target_dir / bot_filename_for_mode("deathmatch")).write_text(
            _bot_dm_py_template(name), encoding="utf-8"
        )
        (target_dir / "shared.py").write_text(_shared_py_template(name), encoding="utf-8")

    # Platform-managed synced files
    _write_managed_files(target_dir, name, cfg, is_rl=is_rl, dry_run=False)
    return target_dir


def sync_contestants(
    repo_root: Path,
    *,
    names: list[str] | None = None,
    config_path: Path | str | None = None,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """Sync platform-managed files for contestants from latest game_config.toml.

    Never modifies contestant-owned strategy files (bot_free_for_all.py,
    bot_deathmatch.py, shared.py, train.py, checkpoints/) or self_test_logs/.
    Automatically syncs RL_GUIDE.md for RL contestants.
    """
    contestants_dir = repo_root / "contestants"
    if not contestants_dir.is_dir():
        return []

    cfg = load_match_config(repo_root=repo_root, config_path=config_path)

    targets: list[Path] = []
    if names:
        for raw_name in names:
            clean = raw_name.strip()
            if not clean:
                continue
            cand = contestants_dir / clean
            if not cand.is_dir():
                raise FileNotFoundError(f"Contestant directory not found: {cand}")
            targets.append(cand)
    else:
        for entry in sorted(contestants_dir.iterdir(), key=lambda p: p.name):
            if not entry.is_dir() or entry.name.startswith(".") or entry.name.startswith("__"):
                continue
            targets.append(entry)

    results: list[dict[str, Any]] = []
    for target_dir in targets:
        is_rl = _is_rl_contestant_dir(target_dir)
        updated = _write_managed_files(
            target_dir,
            target_dir.name,
            cfg,
            is_rl=is_rl,
            dry_run=dry_run,
        )
        missing_modes = [
            bot_filename_for_mode(m)
            for m in CONTESTANT_REQUIRED_MODES
            if not (target_dir / bot_filename_for_mode(m)).is_file()
        ]
        results.append(
            {
                "name": target_dir.name,
                "path": str(target_dir),
                "contestant_type": "rl" if is_rl else "standard",
                "updated_files": updated,
                "missing_mode_files": missing_modes,
                "dry_run": dry_run,
            }
        )
    return results
