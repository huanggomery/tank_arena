"""验证激光的逐帧物理、对战信息边界和完整观战记录。"""
from unittest.mock import AsyncMock

import pytest

from tank_arena.bots import BUILTIN_BOTS
from tank_arena.core.config import load_match_config
from tank_arena.core.engine import SimulationEngine, player_events
from tank_arena.core.types import ActiveWeaponState, HeldItemState, PowerUpPickup
from tank_arena.replay import ReplayRecorder
from tank_arena.sdk import Action
from tank_arena.server.session import MatchSession


def arena():
    cfg = load_match_config({"participants": [{"id": n, "name": n} for n in ("a", "b")]})
    engine = SimulationEngine(cfg, seed=84)
    world = engine.world
    world.walls = [wall for wall in world.walls if not wall.is_inner]
    a, b = world.tanks.values()
    a.x, a.y, a.angle, a.speed = 250., 250., 0., 120.
    b.x, b.y = 700., 550.
    a.held_item = HeldItemState("laser", 13., 20.)
    return engine, a, b


def test_moving_charge_and_replay():
    engine, a, b = arena()
    b.y = a.y
    recorder = ReplayRecorder(engine.config, seed=84)
    recorder.begin_round(1, engine.get_map_info())
    origins = []
    # 激活和发射相隔 15 帧，两端都执行移动且锁定转向。
    for i in range(16):
        step = engine.step({"a": Action(move=1, turn=1, use_item=True, fire=True)})
        recorder.record_step(step)
        assert a.angle == 0 and not engine.world.bullets
        assert a.x > (origins[-1][0] if origins else 250)
        origins.append([a.x, a.y])
        enemy = engine.get_observation("b").tanks[0]
        me = engine.get_observation("a").self_tank
        assert me.is_charging_laser == (i < 15)
        assert enemy.active_weapon is None
        if i < 15:
            assert me.active_weapon.charge_timer == pytest.approx((15 - i) / 60, abs=.0001)
            assert enemy.held_item.remaining_time == pytest.approx(13 - (i + 1) / 60, abs=.0001)
            assert b.alive
        else:
            assert enemy.held_item is None and not b.alive
            shot, = [e for e in player_events(step.events, "b") if e["type"] == "laser_fired"]
            assert shot["points"][0] == pytest.approx(origins[i], abs=.006)

    frames = recorder.to_frames_dict()["rounds"][0]["frames"]
    assert len(frames) == 16
    for i, frame in enumerate(frames):
        beam, = frame[9]
        assert beam[0] == "a" and beam[1][0] == pytest.approx(origins[i], abs=.051)
        if i < 15:
            assert beam[4] == "aim" and beam[3] == .25
        else:
            assert len(beam) == 4


@pytest.mark.parametrize("pickup", [False, True])
def test_public_view_matches_unactivated_laser(pickup):
    # 对照组保持同样的行驶轨迹，只改变激活操作。覆盖原武器到期和新道具替换。
    control, held, _ = arena()
    active, shooter, _ = arena()
    for tank in (held, shooter):
        tank.active_weapon = ActiveWeaponState("shotgun", .1)
        tank.held_item.remaining_time = .2
    for i in range(15):
        if pickup and i == 4:
            for engine in (control, active):
                tank = engine.world.tanks["a"]
                engine.world.powerups.append(PowerUpPickup("p", "shield", "buff", tank.x, tank.y))
        normal = control.step({"a": Action(move=1)})
        charging = active.step({"a": Action(move=1, use_item=i == 0)})
        assert active.get_observation("b") == control.get_observation("b")
        assert player_events(charging.events, "b") == player_events(normal.events, "b")


def test_braking_reverse_and_public_expiry():
    engine, a, _ = arena()
    a.active_weapon = ActiveWeaponState("shotgun", .05)
    a.held_item.remaining_time = .05
    engine.step({"a": Action(use_item=True, move=0)})
    enemy = engine.get_observation("b").tanks[0]
    assert enemy.active_weapon.id == "shotgun" and enemy.held_item.id == "laser"
    assert 0 < a.speed < 120
    for _ in range(10):
        engine.step({"a": Action(move=-1)})
    enemy = engine.get_observation("b").tanks[0]
    assert enemy.held_item is None and enemy.active_weapon is None and a.speed < 0
    assert a.active_weapon.charge_timer > 0


def test_pickup_locked_until_after_shot():
    engine, a, _ = arena()
    engine.world.powerups.append(PowerUpPickup("p", "shield", "buff", a.x, a.y))
    for _ in range(16):
        engine.step({"a": Action(use_item=True, turn=1)})
        assert engine.get_observation("b").tanks[0].held_item.id == "shield"
        assert a.angle == 0
    engine.step({"a": Action(use_item=True, turn=1)})
    assert a.angle > 0 and a.held_item is None and a.buffs


def test_death_interrupts_charge():
    engine, a, _ = arena()
    engine.step({"a": Action(use_item=True)})
    engine.apply_damage(a, "b", 1, "bullet", "direct_hit")
    enemy = engine.get_observation("b").tanks[0]
    assert not enemy.alive and enemy.held_item is None and enemy.active_weapon is None


@pytest.mark.asyncio
@pytest.mark.parametrize("roles", [("human_p1", "human_p2"), ("human_p1", "bot"), ("bot", "bot")])
async def test_frontend_sees_both_guides_while_sdk_hides_opponent(roles):
    cfg = load_match_config({"participants": [
        {"id": name, "name": name, "role": role} for name, role in zip(("a", "b"), roles)
    ]})
    session = MatchSession(cfg, seed=84, save_replay=False, use_process_bots=False)
    try:
        # 普通页面连接在各模式下都能收到两条引导线，无需额外的观战参数。
        client = AsyncMock()
        client.query_params = {}
        session.clients.add(client)
        for tank in session.engine.world.tanks.values():
            tank.held_item = HeldItemState("laser", 10., 20.)
        for tick in range(15):
            actions = {t: Action(move=1, use_item=tick == 0) for t in ("a", "b")}
            frame = session.engine.step(actions).state_snapshot
            await session.broadcast(frame)
            assert client.send_json.await_count == tick + 1
            sent = client.send_json.await_args.args[0]
            assert len(sent["tanks"]) == 2
            for tank in sent["tanks"]:
                weapon = tank["active_weapon"]
                assert weapon["charge_timer"] > 0 and len(weapon["aim_points"]) >= 2
                assert weapon["aim_points"][0] == [tank["x"], tank["y"]]
                obs = session.engine.get_observation(tank["id"])
                assert obs.self_tank.is_charging_laser
                assert obs.tanks[0].active_weapon is None and obs.tanks[0].held_item.id == "laser"
    finally:
        session.close_bots()


@pytest.mark.parametrize("bot_type", BUILTIN_BOTS.values())
def test_baseline_during_charge(bot_type):
    engine, _, _ = arena()
    bot = bot_type()
    bot.on_round_start(engine.get_map_info(), engine.config.model_dump())
    engine.step({"a": Action(move=1, use_item=True)})
    action = bot.act(engine.get_observation("a"))
    assert not (action.turn or action.fire or action.use_item)
