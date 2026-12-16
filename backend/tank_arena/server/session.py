from __future__ import annotations

import asyncio
from pathlib import Path
import secrets
import time
from typing import Any, Callable
import uuid

from tank_arena.controllers import (
    BotGuard,
    BotProcessCoordinator,
    ProcessBotGuard,
    find_repo_root,
    load_bot_instance,
)
from tank_arena.controllers.loader import resolve_builtin
from tank_arena.core.config import MatchConfig
from tank_arena.core.engine import SimulationEngine
from tank_arena.replay import ReplayRecorder
from tank_arena.sdk import Action


class MatchSession:
    """Manages a live interactive/spectator match session for WebSocket clients."""

    def __init__(
        self,
        config: MatchConfig,
        seed: int = 0,
        repo_root: Path | None = None,
        match_id: str | None = None,
        save_replay: bool = True,
        fixed_seed: bool = False,
        use_process_bots: bool = True,
        on_idle_cleanup: Callable[[str], None] | None = None,
    ) -> None:
        self.repo_root = find_repo_root(repo_root)
        self.match_id = match_id or f"live_{uuid.uuid4().hex[:8]}"
        self.seed = seed
        self._fixed_seed = fixed_seed
        self.save_replay = save_replay
        self.use_process_bots = use_process_bots
        self._on_idle_cleanup = on_idle_cleanup
        self.engine = SimulationEngine(config, seed=seed)
        self.recorder = ReplayRecorder(self.engine.config, seed=seed, match_id=self.match_id)
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self.paused: bool = False
        self.speed: int = 1
        self.has_human: bool = any(
            p.role in ("human_p1", "human_p2") for p in self.engine.config.participants
        )
        self.human_inputs: dict[str, Action] = {"p1": Action(), "p2": Action()}
        self.guards: dict[str, BotGuard] = {}
        self.bot_coordinator: BotProcessCoordinator | None = None
        self._bots_closed: bool = False
        self._last_walls_sig: tuple[int, bool, int, int] | None = None
        self.clients: set[Any] = set()
        self.ever_connected: bool = False
        self._task: asyncio.Task[None] | None = None
        self._idle_cleanup_task: asyncio.Task[None] | None = None
        self._clock_reset_requested: bool = False
        self._replay_saved: bool = False
        self._round_pause_ticks: int = 0
        self._last_snapshot: dict[str, Any] | None = None

        self._load_bots()
        self._begin_current_round()

    def _load_bots(self) -> None:
        self.close_bots()
        mode_id = self.engine.config.mode.mode_id
        if self.use_process_bots:
            proc_guards: dict[str, ProcessBotGuard] = {}
            for p in self.engine.config.participants:
                if p.role == "bot":
                    bot_id = p.bot_id or "baseline_novice"
                    # 在统一启动进程前拦截模式错误，避免错误阵容启动其他选手。
                    resolve_builtin(bot_id, mode_id)
                    proc_guards[p.id] = ProcessBotGuard(
                        bot_id=p.id,
                        bot_source_id=bot_id,
                        mode_id=mode_id,
                        repo_root=self.repo_root,
                        timeout_ms=15.0,
                    )
            coordinator = BotProcessCoordinator(proc_guards)
            try:
                coordinator.start_all()
            except Exception:
                coordinator.close_all()
                raise
            self.bot_coordinator = coordinator
        else:
            for p in self.engine.config.participants:
                if p.role == "bot":
                    bot_id = p.bot_id or "baseline_novice"
                    bot_inst = load_bot_instance(bot_id, mode_id=mode_id, repo_root=self.repo_root)
                    self.guards[p.id] = BotGuard(bot_id=p.id, bot=bot_inst, timeout_ms=15.0)
        self._bots_closed = False

    def _init_bots_for_current_round(self, map_info: dict[str, Any], cfg_dict: dict[str, Any]) -> None:
        if self.bot_coordinator is not None:
            walls_view = self.engine.get_walls_view()
            self._last_walls_sig = self.engine.get_walls_signature()
            self.bot_coordinator.on_round_start_all(
                map_info,
                cfg_dict,
                round_index=self.engine.world.round_index,
                walls=walls_view,
            )
        else:
            for guard in self.guards.values():
                guard.on_round_start(map_info, cfg_dict, round_index=self.engine.world.round_index)

    def _begin_current_round(self) -> None:
        map_info = self.engine.get_map_info()
        cfg_dict = self.engine.config.model_dump()
        if self.save_replay:
            self.recorder.begin_round(self.engine.world.round_index, map_info)
        self._init_bots_for_current_round(map_info, cfg_dict)
        standings = self.engine.mode.compute_standings(self.engine.world, self.engine.config)
        self._last_snapshot = self.engine.build_state_snapshot(
            standings, [], paused=self.paused, speed=self.speed
        )

    def init_frame(self) -> dict[str, Any]:
        return {
            "type": "init",
            "match_id": self.match_id,
            "config": self.engine.config.model_dump(),
            "scoreboard_schema": self.engine.get_scoreboard_schema(),
            "participants": [p.model_dump() for p in self.engine.config.participants],
            "map": self.engine.get_map_info(),
        }

    def round_init_frame(self) -> dict[str, Any]:
        return {
            "type": "round_init",
            "match_id": self.match_id,
            "round": self.engine.world.round_index,
            "total_rounds": self.engine.world.total_rounds,
            "map": self.engine.get_map_info(),
        }

    def set_human_input(
        self,
        player: str,
        move: int,
        turn: int,
        fire: bool,
        use_item: bool = False,
    ) -> None:
        if player not in ("p1", "p2"):
            return
        m = max(-1, min(1, int(move)))
        t = max(-1, min(1, int(turn)))
        self.human_inputs[player] = Action(
            move=m,
            turn=t,
            fire=bool(fire),
            use_item=bool(use_item),
        )  # type: ignore[arg-type]

    def apply_control(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = payload.get("action")
        if action == "pause":
            self.paused = True
            self._clock_reset_requested = True
        elif action == "resume":
            self.paused = False
            self._clock_reset_requested = True
        elif action == "toggle_pause":
            self.paused = not self.paused
            self._clock_reset_requested = True
        elif action == "restart":
            if not self._fixed_seed:
                self.seed = secrets.randbelow(2**31 - 1)
            self.engine.reset(seed=self.seed)
            self.recorder = ReplayRecorder(self.engine.config, seed=self.seed, match_id=self.match_id)
            self._replay_saved = False
            self._round_pause_ticks = 0
            self._load_bots()
            self._begin_current_round()
            self.paused = False
            self._clock_reset_requested = True
        elif action == "next_round" and self.engine.world.round_over and not self.engine.world.match_over:
            self._round_pause_ticks = 0
            self.engine.start_next_round()
            self._begin_current_round()
            self._clock_reset_requested = True

        if "paused" in payload and isinstance(payload["paused"], bool):
            self.paused = payload["paused"]
            self._clock_reset_requested = True
        if "speed" in payload and payload["speed"] in (1, 2, 4):
            self.speed = 1 if self.has_human else int(payload["speed"])

        return {"ok": True, "paused": self.paused, "speed": self.speed}

    def _collect_actions(self) -> dict[str, Action]:
        actions: dict[str, Action] = {}
        bot_obs: dict[str, Any] = {}

        for p in self.engine.config.participants:
            tank = self.engine.world.tanks.get(p.id)
            if tank is None or not tank.alive:
                actions[p.id] = Action()
                continue
            if p.role == "human_p1":
                actions[p.id] = self.human_inputs["p1"]
            elif p.role == "human_p2":
                actions[p.id] = self.human_inputs["p2"]
            elif self.bot_coordinator is not None:
                bot_obs[p.id] = self.engine.get_observation(p.id, include_walls=False)
            else:
                guard = self.guards.get(p.id)
                if guard is not None:
                    obs = self.engine.get_observation(p.id)
                    actions[p.id] = guard.act(obs)
                else:
                    actions[p.id] = Action()

        if self.bot_coordinator is not None and bot_obs:
            walls_sig = self.engine.get_walls_signature()
            walls_update = None
            if walls_sig != self._last_walls_sig:
                walls_update = self.engine.get_walls_view()
                self._last_walls_sig = walls_sig
            bot_actions = self.bot_coordinator.collect_actions(
                bot_obs,
                walls_update=walls_update,
            )
            actions.update(bot_actions)

        return actions

    def step_once(self) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Advance simulation by 1 tick; returns (state_frame, optional_round_init_frame)."""
        if self.engine.world.round_over:
            if not self.engine.world.match_over:
                self._round_pause_ticks += 1
                if self._round_pause_ticks >= 180:  # 3.0s at 60Hz before next round
                    self._round_pause_ticks = 0
                    self.engine.start_next_round()
                    self._begin_current_round()
                    return (self._last_snapshot or {}, self.round_init_frame())
            else:
                self._save_replay_once()
            standings = self.engine.mode.compute_standings(self.engine.world, self.engine.config)
            snap = self.engine.build_state_snapshot(
                standings, [], paused=self.paused, speed=self.speed
            )
            self._last_snapshot = snap
            return (snap, None)

        actions = self._collect_actions()
        res = self.engine.step(actions)
        if self.save_replay:
            self.recorder.record_step(res)
        if res.match_over:
            self._save_replay_once()

        snap = {**res.state_snapshot, "paused": self.paused, "speed": self.speed}
        self._last_snapshot = snap
        return (snap, None)

    def _save_replay_once(self) -> None:
        if self._replay_saved or not self.save_replay:
            return
        self._replay_saved = True
        if self.bot_coordinator is not None:
            bot_stats = self.bot_coordinator.stats_dict_all()
        else:
            bot_stats = {tid: g.stats_dict() for tid, g in self.guards.items()}
        recorder = self.recorder
        recorder.set_bot_stats(bot_stats)
        replays_dir = self.repo_root / "replays"

        def _save_and_release() -> None:
            try:
                recorder.save(replays_dir)
            finally:
                recorder.clear_frames()

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            _save_and_release()
            return

        task = loop.create_task(asyncio.to_thread(_save_and_release))
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def broadcast(self, frame: dict[str, Any]) -> None:
        dead: list[Any] = []
        for ws in list(self.clients):
            try:
                await ws.send_json(frame)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    def cancel_idle_cleanup(self) -> None:
        if self._idle_cleanup_task is not None and not self._idle_cleanup_task.done():
            self._idle_cleanup_task.cancel()
        self._idle_cleanup_task = None

    def schedule_idle_cleanup(self, delay_sec: float = 30.0) -> None:
        self.cancel_idle_cleanup()
        if self.clients:
            return
        if self.engine.world.match_over or delay_sec <= 0.0:
            self.close_bots()
            if self._on_idle_cleanup is not None:
                self._on_idle_cleanup(self.match_id)
            return

        async def _cleanup() -> None:
            try:
                await asyncio.sleep(delay_sec)
                if not self.clients:
                    self.close_bots()
                    if self._on_idle_cleanup is not None:
                        self._on_idle_cleanup(self.match_id)
            except asyncio.CancelledError:
                pass

        self._idle_cleanup_task = asyncio.create_task(_cleanup())

    def ensure_loop(self) -> None:
        self.cancel_idle_cleanup()
        if self._bots_closed and not self.engine.world.match_over:
            self._load_bots()
            self._init_bots_for_current_round(
                self.engine.get_map_info(),
                self.engine.config.model_dump(),
            )
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run_loop())

    async def _run_loop(self) -> None:
        dt = self.engine.config.physics.dt
        last_time = time.perf_counter()
        accumulator = 0.0

        while self.clients:
            try:
                if self.paused:
                    last_time = time.perf_counter()
                    accumulator = 0.0
                    self._clock_reset_requested = False
                    if self._last_snapshot is not None:
                        self._last_snapshot["paused"] = True
                        self._last_snapshot["speed"] = self.speed
                        await self.broadcast(self._last_snapshot)
                    await asyncio.sleep(0.05)
                    continue

                if self.engine.world.match_over:
                    last_time = time.perf_counter()
                    accumulator = 0.0
                    self._clock_reset_requested = False
                    state_frame, _ = self.step_once()
                    await self.broadcast(state_frame)
                    await asyncio.sleep(0.1)
                    continue

                now = time.perf_counter()
                if self._clock_reset_requested:
                    self._clock_reset_requested = False
                    last_time = now
                    accumulator = 0.0
                    frame_dt = dt
                else:
                    frame_dt = min(max(0.0, now - last_time), 0.1)
                    last_time = now

                effective_speed = 1 if (self.has_human or self.engine.world.round_over) else self.speed
                accumulator += frame_dt * effective_speed

                max_steps = max(1, 4 * effective_speed)
                steps_run = 0
                last_state: dict[str, Any] | None = None
                merged_events: list[dict[str, Any]] = []
                step_loop_start = time.perf_counter()
                step_budget_sec = 0.025

                while accumulator >= dt and steps_run < max_steps:
                    state_frame, r_init = self.step_once()
                    accumulator -= dt
                    steps_run += 1
                    if r_init is not None:
                        await self.broadcast(r_init)
                        merged_events.clear()
                    ev = state_frame.get("events")
                    if ev:
                        merged_events.extend(ev)
                    last_state = state_frame
                    if self.engine.world.match_over:
                        accumulator = 0.0
                        break
                    if (time.perf_counter() - step_loop_start) >= step_budget_sec:
                        break

                max_backlog = dt * max_steps
                if accumulator > max_backlog:
                    accumulator = max_backlog

                if last_state is not None:
                    if len(merged_events) > len(last_state.get("events", [])):
                        last_state = {**last_state, "events": merged_events}
                    await self.broadcast(last_state)

                if self.engine.world.match_over:
                    await asyncio.sleep(0.1)
                else:
                    # Account for time spent executing steps & broadcasting when sleeping
                    after_work = time.perf_counter()
                    work_dt = min(max(0.0, after_work - last_time), 0.1)
                    last_time = after_work
                    accumulator += work_dt * effective_speed
                    remaining = (dt - accumulator) / effective_speed
                    if remaining > 0.001:
                        await asyncio.sleep(remaining)
                    else:
                        await asyncio.sleep(0)
            except asyncio.CancelledError:
                raise
            except Exception:
                import traceback
                traceback.print_exc()
                last_time = time.perf_counter()
                accumulator = 0.0
                await asyncio.sleep(dt)

    def close_bots(self) -> None:
        self.cancel_idle_cleanup()
        if self.bot_coordinator is not None:
            self.bot_coordinator.close_all()
            self.bot_coordinator = None
        for g in self.guards.values():
            g.close()
        self.guards.clear()
        self._last_walls_sig = None
        self._bots_closed = True
