from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tank_arena_sdk import Observation


def normal_bot_source(
    class_name: str = "E2ENormalBot",
    bot_name: str = "E2ENormalBot",
    move: int = 1,
    turn: int = 0,
    fire: bool = True,
) -> str:
    return (
        "from tank_arena_sdk import Action, BaseBot, Observation\n\n\n"
        f"class {class_name}(BaseBot):\n"
        f"    name = {bot_name!r}\n\n"
        "    def act(self, obs: Observation) -> Action:\n"
        f"        return Action(move={move}, turn={turn}, fire={fire!r})\n"
    )


def timeout_bot_source(
    class_name: str = "E2ETimeoutBot",
    bot_name: str = "E2ETimeoutBot",
) -> str:
    return (
        "from tank_arena_sdk import Action, BaseBot, Observation\n\n\n"
        f"class {class_name}(BaseBot):\n"
        f"    name = {bot_name!r}\n\n"
        "    def act(self, obs: Observation) -> Action:\n"
        "        while True:\n"
        "            pass\n"
    )


def exception_bot_source(
    class_name: str = "E2ECrashBot",
    bot_name: str = "E2ECrashBot",
    message: str = "e2e intentional bot error",
) -> str:
    return (
        "from tank_arena_sdk import Action, BaseBot, Observation\n\n\n"
        f"class {class_name}(BaseBot):\n"
        f"    name = {bot_name!r}\n\n"
        "    def act(self, obs: Observation) -> Action:\n"
        f"        raise RuntimeError({message!r})\n"
    )


def hot_reload_bot_source(
    version_tag: str,
    move: int = 1,
    turn: int = 0,
    fire: bool = False,
    class_name: str = "E2EHotReloadBot",
    bot_name: str | None = None,
) -> str:
    resolved_name = bot_name or f"E2EHotReloadBot_{version_tag}"
    return (
        "from tank_arena_sdk import Action, BaseBot, Observation\n\n"
        f"VERSION_TAG = {version_tag!r}\n\n\n"
        f"class {class_name}(BaseBot):\n"
        f"    name = {resolved_name!r}\n\n"
        "    def act(self, obs: Observation) -> Action:\n"
        f"        return Action(move={move}, turn={turn}, fire={fire!r})\n"
    )


def make_dummy_observation(
    *,
    self_id: str = "bot_1",
    cols: int = 7,
    rows: int = 5,
    cell_size: float = 100.0,
    mode_id: str = "free_for_all",
    tick: int = 0,
) -> Observation:
    from tank_arena_sdk import (
        MapInfoView,
        MatchView,
        Observation,
        SelfTankView,
        TankView,
    )

    self_tank = SelfTankView(
        id=self_id,
        x=50.0,
        y=50.0,
        angle=0.0,
        hp=1,
        max_hp=1,
        alive=True,
        invuln=False,
        ammo=5,
        max_ammo=5,
        fire_cooldown=0.0,
        invuln_timer=0.0,
    )
    self_as_view = TankView(
        id=self_id,
        x=50.0,
        y=50.0,
        angle=0.0,
        hp=1,
        max_hp=1,
        alive=True,
        invuln=False,
    )
    enemy = TankView(
        id="bot_2",
        x=150.0,
        y=150.0,
        angle=3.14,
        hp=1,
        max_hp=1,
        alive=True,
        invuln=False,
    )
    return Observation(
        self_tank=self_tank,
        tanks=[self_as_view, enemy],
        bullets=[],
        powerups=[],
        walls=[],
        hazard_cells=[],
        warning_cells=[],
        safe_center=(cols // 2, rows // 2),
        final_showdown=False,
        match=MatchView(
            mode_id=mode_id,
            round_index=1,
            total_rounds=10,
            elapsed=0.0,
            time_left=90.0,
            scores={self_id: 0, "bot_2": 0},
            tick=tick,
        ),
        map_info=MapInfoView(cols=cols, rows=rows, cell_size=cell_size),
    )
