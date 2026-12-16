"""用真实观测和结算顺序检查星弧的资源决策。"""

import math

import pytest

from tank_arena.bots import NovaBot
from tank_arena.core.config import MatchConfig, ParticipantConfig
from tank_arena.core.engine import SimulationEngine
from tank_arena.core.types import BuffState, HeldItemState, PowerUpPickup


@pytest.fixture
def arena() -> SimulationEngine:
    config = MatchConfig(
        participants=[ParticipantConfig(id=i, name=i, role="bot") for i in ("a", "b")]
    )
    engine = SimulationEngine(config, seed=10)
    # 保留边界，去掉会影响视线与移动的随机内墙。
    world = engine.world
    world.walls = [wall for wall in world.walls if not wall.is_inner]
    me, opponent = world.tanks["a"], world.tanks["b"]
    me.x, me.y, me.angle, me.speed = 350, 350, 0, 0
    opponent.x, opponent.y, opponent.angle, opponent.speed = 970, 550, 0, 0
    return engine


@pytest.mark.parametrize("pickup", [False, True])
def test_early_rotation(arena: SimulationEngine, pickup: bool) -> None:
    # 对手和道具都在同一条边上。没有可争资源时应离开边路，有道具时应优先拾取。
    me, opponent = arena.world.tanks["a"], arena.world.tanks["b"]
    me.x, me.y = 150, 150
    opponent.x, opponent.y = 950, 150
    if pickup:
        arena.world.powerups = [PowerUpPickup("next", "shield", "buff", 250, 150)]
    bot = NovaBot()
    for _ in range(40):
        arena.step({"a": bot.act(arena.get_observation("a"))})
    if pickup:
        assert me.held_item is not None and me.held_item.id == "shield"
    else:
        assert me.x > 150 and me.y > 150


@pytest.mark.parametrize("item", ["shield", "shotgun"])
@pytest.mark.parametrize("approaching", [True, False])
def test_use_item_before_replacement(arena: SimulationEngine, item: str, approaching: bool) -> None:
    me = arena.world.tanks["a"]
    me.speed = 150
    me.held_item = HeldItemState(item, 15, 20)
    # 两个落点离车身都是 25 像素，只有前方的会在本帧进入拾取范围。
    x = me.x + (25 if approaching else -25)
    arena.world.powerups = [PowerUpPickup("next", "laser", "weapon", x, me.y)]
    action = NovaBot().act(arena.get_observation("a"))
    arena.step({"a": action})

    assert action.use_item is approaching
    assert me.held_item is not None
    assert me.held_item.id == ("laser" if approaching else item)
    if approaching and item == "shield":
        assert any(buff.id == item and buff.stacks for buff in me.buffs)
    if approaching and item == "shotgun":
        assert me.active_weapon is not None and me.active_weapon.id == item


@pytest.mark.parametrize(("distance", "fire"), [(120, True), (250, False)])
def test_reserve_last_round(arena: SimulationEngine, distance: int, fire: bool) -> None:
    me, opponent = arena.world.tanks["a"], arena.world.tanks["b"]
    me.ammo = 1
    opponent.x, opponent.y = me.x + distance, me.y
    assert NovaBot().act(arena.get_observation("a")).fire is fire


@pytest.mark.parametrize(
    ("remaining", "ammo", "opponent_shield", "advance"),
    [(3, 7, False, True), (0.2, 7, False, False), (3, 0, False, False), (3, 7, True, False)],
)
def test_shield_advantage(
    arena: SimulationEngine, remaining: float, ammo: int, opponent_shield: bool, advance: bool
) -> None:
    me, opponent = arena.world.tanks["a"], arena.world.tanks["b"]
    me.buffs = [BuffState("shield", 1, remaining)]
    me.ammo = ammo
    opponent.x, opponent.y, opponent.angle = me.x + 150, me.y, math.pi
    if opponent_shield:
        opponent.buffs = [BuffState("shield", 1, 3)]
    action = NovaBot().act(arena.get_observation("a"))
    assert (action.move > 0) is advance
