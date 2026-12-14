"""用 SDK 的观测和原生物理复现大乱斗的激光决策。"""

import math
import unittest
from time import perf_counter

import test_local  # 使用平台自测入口初始化本地 SDK 路径。
from tank_arena_sdk import (
    ActiveWeaponView, BuffView, BulletView, HeldItemView, MapInfoView, MatchView,
    Observation, PowerUpView, SelfTankView, TankView, WallView,
)

from bot_free_for_all import Gpt62AstraFreeForAllBot
from ffa_geometry import Arena
from game_params import DEFAULT_PARAMS
from laser_tactics import LaserAim


def scene(*, own=None, enemy=None, walls=(), bullets=(), powerups=()):
    tank = dict(team_id=None, y=250, angle=0, speed=0, hp=1, max_hp=1, alive=True, invuln=False)
    me = dict(tank, id="我方", x=150, ammo=7, max_ammo=7, fire_cooldown=0, invuln_timer=0,
              held_item=HeldItemView(id="laser", remaining_time=15))
    foe = dict(tank, id="对方", x=400)
    return Observation(
        self_tank=SelfTankView(**(me | (own or {}))), tanks=[TankView(**(foe | (enemy or {})))],
        bullets=list(bullets), powerups=list(powerups), walls=walls, hazard_cells=[], warning_cells=[],
        safe_center=(8, 5), final_showdown=False, map_info=MapInfoView(cols=16, rows=11, cell_size=100),
        match=MatchView(mode_id="free_for_all", round_index=1, total_rounds=1, elapsed=10, time_left=110, tick=601),
    )


class LaserTest(unittest.TestCase):
    def test_round_config_changes_decision(self):
        obs = scene(enemy=dict(angle=math.pi / 2))
        bot = Gpt62AstraFreeForAllBot()
        for duration, expected in ((0.15, True), (0.21, False)):
            with self.subTest(duration=duration):
                bot.on_round_start({}, {"powerups": {"laser": {"charge_duration": duration}}})
                self.assertEqual(bot.act(obs).use_item, expected)

    def test_self_reflection_and_protection(self):
        wall = WallView(x1=500, x2=500, y1=0, y2=500)
        self.assertTrue(Gpt62AstraFreeForAllBot().act(scene()).use_item)
        for obs in (scene(walls=(wall,)), scene(enemy=dict(invuln=True)),
                    scene(enemy=dict(buffs=[BuffView(id="shield", stacks=1, remaining_time=3)]))):
            self.assertFalse(Gpt62AstraFreeForAllBot().act(obs).use_item)

    def test_lock_exposure(self):
        bullet = BulletView(id="来弹", owner_id="对方", x=150, y=180, vx=0, vy=340,
                            bounces_left=6, age=0.1)
        for obs in (scene(bullets=[bullet]), scene(enemy=dict(x=220, angle=math.pi))):
            self.assertFalse(Gpt62AstraFreeForAllBot().act(obs).use_item)

    def test_charge_must_fit_match_clock(self):
        obs = scene().model_copy(update={"final_showdown": True})
        for remaining, expected in ((1.0, True), (0.05, False)):
            with self.subTest(remaining=remaining):
                match = obs.match.model_copy(update={"time_left": remaining})
                action = Gpt62AstraFreeForAllBot().act(obs.model_copy(update={"match": match}))
                self.assertEqual(action.use_item, expected)

    def test_inertial_dodge_against_reflected_beam(self):
        # 第一段向右下方前进，碰右墙后向左下方反射，扫过我方起始位置。
        wall = WallView(x1=500, x2=500, y1=0, y2=600)
        foe = dict(x=400, y=200, angle=math.pi / 4,
                   active_weapon=ActiveWeaponView(id="laser", remaining_time=1, charge_timer=.21))
        obs = scene(own=dict(x=420, y=380, angle=math.pi / 4, speed=0, held_item=None),
                    enemy=foe, walls=(wall,))
        bot = Gpt62AstraFreeForAllBot()
        arena = Arena(obs.map_info, obs.walls, DEFAULT_PARAMS)
        pose = (420, 380, math.pi / 4, 0)
        # 每帧重进正式策略入口，直到第 13 帧由同一条锁定反射段结算。
        for frame in range(13):
            active = obs.tanks[0].active_weapon.model_copy(update={"charge_timer": .21-frame/60})
            obs = obs.model_copy(update={
                "self_tank": obs.self_tank.model_copy(update=dict(zip(("x", "y", "angle", "speed"), pose))),
                "tanks": [obs.tanks[0].model_copy(update={"active_weapon": active})],
                "match": obs.match.model_copy(update={"tick": 601+frame}),
            })
            action = bot.act(obs)
            pose = arena.step(pose, action.move, action.turn, DEFAULT_PARAMS.dt)
        # 反射段在本位置满足 x+y=800，停在起点会被直接命中。
        self.assertGreater(abs(pose[0] + pose[1] - 800) / math.sqrt(2), DEFAULT_PARAMS.tank_radius)

    def test_shield_when_too_late_to_dodge(self):
        obs = scene(own=dict(held_item=HeldItemView(id="shield", remaining_time=10), angle=math.pi / 2),
                    enemy=dict(angle=math.pi, active_weapon=ActiveWeaponView(
                        id="laser", remaining_time=1, charge_timer=.01)))
        self.assertTrue(Gpt62AstraFreeForAllBot().act(obs).use_item)

    def test_shoot_through_bank(self):
        # 敌车在反射段上，车身沿反射段行驶，首段与敌车间距足够大。
        wall = WallView(x1=500, x2=500, y1=0, y2=600)
        obs = scene(own=dict(x=400, y=200, angle=math.pi / 4),
                    enemy=dict(x=420, y=380, angle=3 * math.pi / 4), walls=(wall,))
        self.assertTrue(Gpt62AstraFreeForAllBot().act(obs).use_item)

    def test_moving_target_aims_ahead(self):
        obs = scene(enemy=dict(angle=math.pi / 2, speed=150))
        arena = Arena(obs.map_info, obs.walls, DEFAULT_PARAMS)
        aim = LaserAim(arena, obs.self_tank, obs.tanks)
        self.assertEqual(aim.frames, 14)
        _, y = aim.aim_point(obs.tanks[0], perf_counter() + 1)
        self.assertGreater(y, obs.tanks[0].y)

    def test_prefers_nearby_shield_to_laser(self):
        # 放在同一格内，使两件道具的选路代价相同，检查选择与枚举顺序无关。
        items = [PowerUpView(id=tag, item_type=tag, slot=slot, x=x, y=250)
                 for tag, slot, x in (("laser", "weapon", 250), ("shield", "buff", 270))]
        for order in (items, items[::-1]):
            obs = scene(own=dict(held_item=None), enemy=dict(x=1350), powerups=order)
            bot = Gpt62AstraFreeForAllBot()
            bot.act(obs)
            self.assertEqual(bot.goal, (270, 250))


if __name__ == "__main__":
    unittest.main()
