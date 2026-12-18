"""星弧和天顶共用 SDK 观测格式，各自维护独立的小局状态。"""

from math import ceil
from typing import Any, Callable

from tank_arena.sdk import Action, BaseBot, Observation

from ._params import BotParams

_ITEM = {"shield": 1, "laser": 2, "shotgun": 3}


class _FreeForAllBot(BaseBot):
    supported_modes = ("free_for_all",)
    _solver: str
    _min_fan_time = 0.0

    def __init__(self) -> None:
        self.on_round_start({}, {})

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        from . import _ffa

        # 切换小局时整体替换状态，地形缓存和对手编号随原来的决策器一起释放。
        params = BotParams.from_round_config(config)
        ticks = ceil(params.laser_charge_duration / params.dt - 1e-9)
        self._round = _Round(getattr(_ffa, self._solver)(ticks), self._min_fan_time)

    def act(self, obs: Observation) -> Action:
        return self._round.act(obs)


class NovaBot(_FreeForAllBot):
    name = "星弧"
    _solver = "nova"


class ZenithBot(_FreeForAllBot):
    name = "天顶"
    _solver = "zenith"
    _min_fan_time = 1e-6


class _Round:
    def __init__(
        self,
        decide: Callable[[list[float]], tuple[int, int, int, int]],
        min_fan_time: float,
    ) -> None:
        self._decide = decide
        self._min_fan_time = min_fan_time
        self._ids: dict[str, int] = {}
        self._stage: bool | None = None

    def act(self, obs: Observation) -> Action:
        me = obs.self_tank
        if not me.alive:
            return Action()
        tanks = [me] + [other for other in obs.tanks if other.alive]
        if len(tanks) == 1:
            return Action()

        # 地图只在开局和进入最终决战时重建。即使第一帧遇到意外，也会在下次调用重新传入。
        walls = obs.walls if self._stage != obs.final_showdown else ()
        row = [
            obs.match.tick, obs.match.time_left, obs.map_info.cols, obs.map_info.rows,
            obs.final_showdown, me.ammo, me.fire_cooldown,
            len(walls), len(tanks), len(obs.bullets), len(obs.powerups),
            len(obs.hazard_cells), len(obs.warning_cells),
        ]
        for wall in walls:
            row.extend((wall.x1, wall.y1, wall.x2, wall.y2))
        for tank in tanks:
            # 编号只关联连续观测和弹体归属，先传本方，再传仍存活的对手。
            slot = self._ids.setdefault(tank.id, len(self._ids))
            item, active = tank.held_item, tank.active_weapon
            shield = max(
                (buff.remaining_time for buff in tank.buffs if buff.id == "shield" and buff.stacks),
                default=0,
            )
            row.extend((
                slot, tank.x, tank.y, tank.angle, tank.speed,
                _ITEM.get(item.id, 0) if item else 0,
                item.remaining_time if item else 0,
                active.charge_timer if active else 0,
                # 天顶在时长舍入为零时仍检查本帧覆盖，星弧沿用观测值。
                max(self._min_fan_time, active.remaining_time) if active and active.id == "shotgun" else 0,
                shield, obs.match.scores.get(tank.id, 0),
            ))
        for ball in obs.bullets:
            row.extend((
                self._ids.get(ball.owner_id, -1), ball.x, ball.y,
                ball.vx, ball.vy, ball.bounces_left, ball.age,
            ))
        for item in obs.powerups:
            row.extend((item.x, item.y, _ITEM.get(item.item_type, 0)))
        for cells in (obs.hazard_cells, obs.warning_cells):
            for x, y in cells:
                row.extend((x, y))

        move, turn, fire, use = self._decide(row)
        self._stage = obs.final_showdown
        return Action(move=move, turn=turn, fire=bool(fire), use_item=bool(use))
