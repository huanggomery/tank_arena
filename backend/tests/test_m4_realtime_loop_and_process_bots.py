from __future__ import annotations

import asyncio
import statistics
import time
from typing import Any

from tank_arena.controllers import BotProcessCoordinator, ProcessBotGuard
from tank_arena.core.config import MatchConfig, ModeConfig, ParticipantConfig
from tank_arena.core.engine import SimulationEngine
from tank_arena.sdk import Action, BaseBot, Observation
from tank_arena.server.session import MatchSession


class _DummyWebSocket:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def send_json(self, frame: dict[str, Any]) -> None:
        self.frames.append(frame)


# Top-level picklable bots for spawn-based multiprocessing tests
class _CpuBurnBot(BaseBot):
    name = "cpu_burn_bot"

    def __init__(self, burn_ms: float = 10.0) -> None:
        self.burn_ms = burn_ms

    def act(self, obs: Observation) -> Action:
        end = time.perf_counter() + self.burn_ms / 1000.0
        acc = 0
        while time.perf_counter() < end:
            acc += 1
        return Action(move=1, turn=0, fire=False, skill=acc & 1)


def _make_cpu_burn_bot() -> BaseBot:
    return _CpuBurnBot(burn_ms=10.0)


class _WallCountBot(BaseBot):
    name = "wall_count_bot"

    def act(self, obs: Observation) -> Action:
        return Action(move=0, turn=0, fire=False, skill=len(obs.walls))


def _make_wall_count_bot() -> BaseBot:
    return _WallCountBot()


class _HangBot(BaseBot):
    name = "hang_bot"

    def act(self, obs: Observation) -> Action:
        time.sleep(0.5)
        return Action(move=1)


def _make_hang_bot() -> BaseBot:
    return _HangBot()


class _CrashBot(BaseBot):
    name = "crash_bot"

    def act(self, obs: Observation) -> Action:
        raise RuntimeError("worker boom!")


def _make_crash_bot() -> BaseBot:
    return _CrashBot()


class _FastBot(BaseBot):
    name = "fast_bot"

    def act(self, obs: Observation) -> Action:
        return Action(move=1, fire=True)


def _make_fast_bot() -> BaseBot:
    return _FastBot()


def test_realtime_loop_matches_wall_clock_with_step_work() -> None:
    cfg = MatchConfig(
        mode=ModeConfig(mode_id="deathmatch", dm_duration_sec=30.0),
        participants=[
            ParticipantConfig(id="p1", name="P1", role="human_p1"),
            ParticipantConfig(id="p2", name="P2", role="human_p2"),
        ],
    )
    session = MatchSession(cfg, seed=1, save_replay=False, use_process_bots=False)
    orig_step_once = session.step_once

    def slow_step_once() -> tuple[dict[str, Any], dict[str, Any] | None]:
        # Simulate 4ms per-tick CPU work; old sleep(dt) loop would run ~25-35% slow
        time.sleep(0.004)
        return orig_step_once()

    session.step_once = slow_step_once  # type: ignore[method-assign]
    ws = _DummyWebSocket()

    async def _run() -> tuple[float, float]:
        session.clients.add(ws)
        t0 = time.perf_counter()
        session.ensure_loop()
        await asyncio.sleep(1.2)
        real_elapsed = time.perf_counter() - t0
        sim_elapsed = session.engine.world.elapsed
        session.clients.clear()
        if session._task is not None:
            session._task.cancel()
            try:
                await session._task
            except asyncio.CancelledError:
                pass
        return real_elapsed, sim_elapsed

    try:
        real_elapsed, sim_elapsed = asyncio.run(_run())
        assert abs(sim_elapsed - real_elapsed) <= 0.12, (
            f"Expected sim_elapsed ({sim_elapsed:.3f}s) to track real_elapsed ({real_elapsed:.3f}s)"
        )
    finally:
        session.close_bots()


def test_realtime_loop_pause_resume_no_jump_and_speed_multiplier() -> None:
    cfg = MatchConfig(
        mode=ModeConfig(mode_id="deathmatch", dm_duration_sec=60.0),
        participants=[
            ParticipantConfig(id="b1", name="B1", role="bot", bot_id="baseline_novice"),
            ParticipantConfig(id="b2", name="B2", role="bot", bot_id="baseline_novice"),
        ],
    )
    session = MatchSession(cfg, seed=2, save_replay=False, use_process_bots=False)
    ws = _DummyWebSocket()

    async def _run() -> tuple[float, float, float]:
        session.clients.add(ws)
        session.ensure_loop()
        await asyncio.sleep(0.35)
        session.apply_control({"action": "pause"})
        await asyncio.sleep(0.05)
        elapsed_at_pause = session.engine.world.elapsed

        # Stay paused for 0.35s, then resume briefly
        await asyncio.sleep(0.35)
        assert abs(session.engine.world.elapsed - elapsed_at_pause) < 0.05

        session.apply_control({"action": "resume"})
        await asyncio.sleep(0.1)
        elapsed_after_resume = session.engine.world.elapsed

        # Test 2x spectator speed over 0.6s real time (~1.2s sim time)
        session.apply_control({"speed": 2})
        e0 = session.engine.world.elapsed
        await asyncio.sleep(0.6)
        delta_2x = session.engine.world.elapsed - e0

        session.clients.clear()
        if session._task is not None:
            session._task.cancel()
            try:
                await session._task
            except asyncio.CancelledError:
                pass
        return elapsed_at_pause, elapsed_after_resume, delta_2x

    try:
        elapsed_at_pause, elapsed_after_resume, delta_2x = asyncio.run(_run())
        # Resuming after 0.35s pause + 0.1s run must not jump by 0.35s
        assert (elapsed_after_resume - elapsed_at_pause) < 0.25
        # 2x speed over 0.6s should advance roughly 1.2s (allow generous CI margin 0.9s..1.5s)
        assert 0.9 <= delta_2x <= 1.5, f"Expected ~1.2s at 2x speed, got {delta_2x:.3f}s"
    finally:
        session.close_bots()


def test_realtime_loop_merges_events_during_catchup() -> None:
    cfg = MatchConfig(
        mode=ModeConfig(mode_id="deathmatch", dm_duration_sec=30.0),
        participants=[
            ParticipantConfig(id="p1", name="P1", role="human_p1"),
            ParticipantConfig(id="p2", name="P2", role="human_p2"),
        ],
    )
    session = MatchSession(cfg, seed=3, save_replay=False, use_process_bots=False)
    ws = _DummyWebSocket()
    step_counter = {"n": 0}
    orig_step_once = session.step_once

    def injected_step_once() -> tuple[dict[str, Any], dict[str, Any] | None]:
        step_counter["n"] += 1
        n = step_counter["n"]
        if n == 1:
            # Induce a 55ms hiccup on step 1 so the next iteration runs >= 3 catch-up steps
            time.sleep(0.055)
        snap, r_init = orig_step_once()
        snap = {**snap, "events": [{"type": "synthetic_event", "seq": n}]}
        return snap, r_init

    session.step_once = injected_step_once  # type: ignore[method-assign]

    async def _run() -> list[dict[str, Any]]:
        session.clients.add(ws)
        session.ensure_loop()
        await asyncio.sleep(0.25)
        session.clients.clear()
        if session._task is not None:
            session._task.cancel()
            try:
                await session._task
            except asyncio.CancelledError:
                pass
        return ws.frames

    try:
        frames = asyncio.run(_run())
        seen_seqs = [
            ev["seq"]
            for frame in frames
            for ev in frame.get("events", [])
            if ev.get("type") == "synthetic_event"
        ]
        assert len(seen_seqs) >= 4
        # No synthetic events dropped during catch-up
        assert seen_seqs == list(range(1, len(seen_seqs) + 1))
    finally:
        session.close_bots()


def test_process_bots_parallel_cpu_speedup() -> None:
    cfg = MatchConfig(
        participants=[
            ParticipantConfig(id=f"p{i}", name=f"P{i}", role="bot") for i in range(4)
        ]
    )
    eng = SimulationEngine(cfg, seed=10)
    guards = {
        f"p{i}": ProcessBotGuard(
            bot_id=f"p{i}",
            timeout_ms=25.0,
            bot_factory=_make_cpu_burn_bot,
        )
        for i in range(4)
    }
    coord = BotProcessCoordinator(guards)
    try:
        coord.start_all()
        coord.on_round_start_all(
            eng.get_map_info(),
            eng.config.model_dump(),
            round_index=1,
            walls=eng.get_walls_view(),
        )
        obs_map = {f"p{i}": eng.get_observation(f"p{i}", include_walls=False) for i in range(4)}

        # Warmup 2 ticks
        for _ in range(2):
            coord.collect_actions(obs_map)

        tick_ms: list[float] = []
        for _ in range(10):
            t0 = time.perf_counter()
            actions = coord.collect_actions(obs_map)
            tick_ms.append((time.perf_counter() - t0) * 1000.0)
            assert all(a.move == 1 for a in actions.values())

        med = statistics.median(tick_ms)
        # 4 bots x 10ms = 40ms serial; parallel should be close to ~11-15ms (assert < 24ms)
        assert med < 24.0, f"Expected parallel median < 24ms (vs 40ms serial), got {med:.2f}ms"
    finally:
        coord.close_all()
        assert all(not g.is_alive for g in guards.values())


def test_process_bots_wall_cache_syncs_on_round_and_final_showdown() -> None:
    cfg = MatchConfig(
        mode=ModeConfig(
            mode_id="free_for_all",
            ffa_num_rounds=1,
            ffa_round_duration_sec=12.0,
            ffa_flood_window_sec=11.0,
            ffa_poison_tick_interval=100.0,
            ffa_final_showdown_window_sec=10.0,
            ffa_final_showdown_blink_sec=1.0,
        ),
        participants=[
            ParticipantConfig(id="p1", name="P1", role="bot"),
            ParticipantConfig(id="p2", name="P2", role="bot"),
        ],
    )
    eng = SimulationEngine(cfg, seed=5)
    guards = {
        "p1": ProcessBotGuard(bot_id="p1", timeout_ms=25.0, bot_factory=_make_wall_count_bot),
        "p2": ProcessBotGuard(bot_id="p2", timeout_ms=25.0, bot_factory=_make_wall_count_bot),
    }
    coord = BotProcessCoordinator(guards)
    try:
        coord.start_all()
        initial_walls = eng.get_walls_view()
        last_sig = eng.get_walls_signature()
        coord.on_round_start_all(
            eng.get_map_info(),
            eng.config.model_dump(),
            round_index=1,
            walls=initial_walls,
        )

        # Normal tick with include_walls=False should still deliver full cached walls to bot
        obs_map = {tid: eng.get_observation(tid, include_walls=False) for tid in ("p1", "p2")}
        assert len(obs_map["p1"].walls) == 0
        acts = coord.collect_actions(obs_map, walls_update=None)
        assert acts["p1"].skill == len(initial_walls)
        assert acts["p2"].skill == len(initial_walls)

        # Advance engine past FINAL SHOWDOWN so inner walls dissolve
        for _ in range(180):
            eng.step({"p1": Action(), "p2": Action()})
            if eng.world.walls_dissolved:
                break
        assert eng.world.walls_dissolved is True

        new_sig = eng.get_walls_signature()
        assert new_sig != last_sig
        new_walls = eng.get_walls_view()
        assert len(new_walls) != len(initial_walls)

        obs_map = {tid: eng.get_observation(tid, include_walls=False) for tid in ("p1", "p2")}
        acts = coord.collect_actions(obs_map, walls_update=new_walls)
        assert acts["p1"].skill == len(new_walls)
        assert acts["p2"].skill == len(new_walls)

        # Subsequent tick without walls_update keeps using the updated cache
        acts2 = coord.collect_actions(obs_map, walls_update=None)
        assert acts2["p1"].skill == len(new_walls)
    finally:
        coord.close_all()


def test_process_bot_timeout_kill_recovery_and_exception_isolation() -> None:
    cfg = MatchConfig(
        participants=[
            ParticipantConfig(id="hang", name="Hang", role="bot"),
            ParticipantConfig(id="crash", name="Crash", role="bot"),
            ParticipantConfig(id="fast", name="Fast", role="bot"),
        ]
    )
    eng = SimulationEngine(cfg, seed=7)
    guards = {
        "hang": ProcessBotGuard(
            bot_id="hang",
            timeout_ms=15.0,
            bot_factory=_make_hang_bot,
            max_consecutive_timeouts=2,
        ),
        "crash": ProcessBotGuard(
            bot_id="crash",
            timeout_ms=15.0,
            bot_factory=_make_crash_bot,
        ),
        "fast": ProcessBotGuard(
            bot_id="fast",
            timeout_ms=15.0,
            bot_factory=_make_fast_bot,
        ),
    }
    coord = BotProcessCoordinator(guards)
    try:
        coord.start_all()
        coord.on_round_start_all(
            eng.get_map_info(),
            eng.config.model_dump(),
            round_index=1,
            walls=eng.get_walls_view(),
        )
        obs_map = {tid: eng.get_observation(tid, include_walls=False) for tid in guards}

        # Tick 1: hang times out around 15ms, crash raises, fast succeeds
        t0 = time.perf_counter()
        acts1 = coord.collect_actions(obs_map)
        dt1_ms = (time.perf_counter() - t0) * 1000.0
        assert dt1_ms < 80.0
        assert acts1["hang"] == Action()
        assert acts1["crash"] == Action()
        assert acts1["fast"] == Action(move=1, fire=True)
        assert guards["hang"].timeout_count == 1
        assert guards["crash"].error_count == 1
        assert guards["crash"].is_alive  # Exception does not kill worker

        # Tick 2: hang is still stuck -> circuit-broken immediately and hard-killed
        acts2 = coord.collect_actions(obs_map)
        assert acts2["hang"] == Action()
        assert acts2["fast"] == Action(move=1, fire=True)
        assert guards["hang"].timeout_count >= 2
        assert not guards["hang"].is_alive  # Hard-killed after consecutive timeouts

        # Tick 3..6: non-blocking respawn must NOT stall the tick or cause fast bot to time out
        for _ in range(4):
            ts = time.perf_counter()
            acts_next = coord.collect_actions(obs_map)
            tick_ms = (time.perf_counter() - ts) * 1000.0
            assert tick_ms < 120.0, f"Respawn stalled collect_actions for {tick_ms:.1f}ms"
            assert acts_next["fast"] == Action(move=1, fire=True)
            assert guards["fast"].timeout_count == 0
    finally:
        coord.close_all()
        assert all(not g.is_alive for g in guards.values())


def test_match_session_with_process_bots_e2e_and_cleanup() -> None:
    cfg = MatchConfig(
        mode=ModeConfig(mode_id="free_for_all", ffa_num_rounds=1, ffa_round_duration_sec=15.0),
        participants=[
            ParticipantConfig(id="b1", name="Novice", role="bot", bot_id="baseline_novice"),
            ParticipantConfig(id="b2", name="天顶", role="bot", bot_id="baseline_zenith"),
        ],
    )
    session = MatchSession(cfg, seed=11, save_replay=False, use_process_bots=True)
    try:
        assert session.bot_coordinator is not None
        assert len(session.bot_coordinator.guards) == 2
        assert all(g.is_alive for g in session.bot_coordinator.guards.values())

        for _ in range(10):
            snap, _ = session.step_once()
            assert snap["type"] == "state"

        stats = session.bot_coordinator.stats_dict_all()
        assert stats["b1"]["step_count"] >= 1
        assert stats["b2"]["step_count"] >= 1
        assert stats["b2"]["error_count"] == stats["b2"]["timeout_count"] == 0

        # Restart reloads bots cleanly without leaking old processes
        old_guards = list(session.bot_coordinator.guards.values())
        session.apply_control({"action": "restart"})
        assert all(not g.is_alive for g in old_guards)
        assert session.bot_coordinator is not None
        assert all(g.is_alive for g in session.bot_coordinator.guards.values())
    finally:
        guards_before_close = (
            list(session.bot_coordinator.guards.values())
            if session.bot_coordinator is not None
            else []
        )
        session.close_bots()
        assert session.bot_coordinator is None
        assert all(not g.is_alive for g in guards_before_close)
