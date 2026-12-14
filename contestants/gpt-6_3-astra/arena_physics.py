# ==============================================================================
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
