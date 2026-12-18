"""以真实物理步进验证致命弹道只写入全帧录像。"""
import math

import pytest

from tank_arena.core.config import load_match_config
from tank_arena.core.engine import SimulationEngine
from tank_arena.core.types import HeldItemState, WallSegment
from tank_arena.replay import ReplayRecorder
from tank_arena.sdk import Action


def arena(hp=1):
    cfg = load_match_config({
        "participants": [{"id": n, "name": n} for n in ("a", "b")],
        "physics": {"tank_max_hp": hp},
    })
    engine = SimulationEngine(cfg, seed=84)
    engine.world.walls = [wall for wall in engine.world.walls if not wall.is_inner]
    a, b = engine.world.tanks.values()
    a.x, a.y, a.angle = 250., 250., 0.
    b.x, b.y = 470., 250.
    return engine, a, b


def record_kill(engine, actions):
    recorder = ReplayRecorder(engine.config, seed=84)
    recorder.begin_round(1, engine.get_map_info())
    for i in range(180):
        step = engine.step(actions if i == 0 else {})
        recorder.record_step(step)
        assert all("bullet_path" not in ev for ev in step.events)
        assert all("bullet_path" not in ev for ev in step.state_snapshot["events"])
        if step.round_over:
            break
    assert step.round_over
    frames = recorder.to_frames_dict()["rounds"][0]["frames"]
    event, = [ev for ev in frames[-1][10] if ev["type"] == "tank_killed"]
    return event, frames


def test_fatal_pellet_has_its_own_muzzle_and_hit_point():
    engine, a, b = arena()
    a.held_item = HeldItemState("shotgun", 10., 20.)
    angle = math.radians(12)
    b.x, b.y = a.x + 220 * math.cos(angle), a.y + 220 * math.sin(angle)
    event, frames = record_kill(engine, {"a": Action(fire=True, use_item=True)})
    assert len(frames[0][5]) == 3
    start, end = event["bullet_path"]
    assert start == pytest.approx([0, a.x + 20 * math.cos(angle), a.y + 20 * math.sin(angle)])
    assert math.dist(end[1:], (b.x, b.y)) == pytest.approx(18.)
    assert frames[-1][0] - 1 < end[0] <= frames[-1][0]


def test_self_ricochet_preserves_subframe_bounce():
    engine, a, _ = arena()
    engine.world.walls.append(WallSegment(351., 150., 351., 350., is_inner=True))
    event, frames = record_kill(engine, {"a": Action(fire=True)})
    assert event["victim_id"] == event["killer_id"] == a.id
    start, bounce, end = event["bullet_path"]
    assert start == [0, 270., 250.]
    assert bounce == pytest.approx([81 / (340 / 60), 351., 250.])
    assert end[1:] == pytest.approx([268., 250.])
    # 按回放插值在碰撞前后逐帧对照记录的真实子弹坐标。
    for frame in frames[:-1]:
        tick = frame[0]
        p, q = (start, bounce) if tick < bounce[0] else (bounce, end)
        x = p[1] + (q[1] - p[1]) * (tick - p[0]) / (q[0] - p[0])
        assert x == pytest.approx(frame[5][0][0], abs=.051)


@pytest.mark.parametrize("distance", [32, 40])
def test_point_blank_kill_without_visible_flight(distance):
    engine, a, b = arena()
    b.x = a.x + distance
    event, frames = record_kill(engine, {"a": Action(fire=True)})
    assert len(frames) == 1 and frames[0][5] == []
    start, end = event["bullet_path"]
    assert start[0] == 0 and end[0] <= 1
    assert end[1:] == pytest.approx([b.x - 18., b.y])


def test_nonfatal_hit_and_laser_do_not_leave_shot_trails():
    engine, a, b = arena(hp=2)
    b.x = a.x + 30.
    step = engine.step({"a": Action(fire=True)})
    assert b.hp == 1 and not step.fatal_shots
    a.held_item = HeldItemState("laser", 10., 20.)
    event, _ = record_kill(engine, {"a": Action(use_item=True)})
    assert event["source"] == "laser" and "bullet_path" not in event
