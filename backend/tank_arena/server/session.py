from __future__ import annotations

import asyncio
from pathlib import Path
import secrets
from typing import Any
import uuid

from tank_arena.controllers import BotGuard, find_repo_root, load_bot_instance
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
    ) -> None:
        self.repo_root = find_repo_root(repo_root)
        self.match_id = match_id or f"live_{uuid.uuid4().hex[:8]}"
        self.seed = seed
        self._fixed_seed = fixed_seed
        self.save_replay = save_replay
        self.engine = SimulationEngine(config, seed=seed)
        self.recorder = ReplayRecorder(self.engine.config, seed=seed, match_id=self.match_id)
        self.paused: bool = False
        self.speed: int = 1
        self.has_human: bool = any(
            p.role in ("human_p1", "human_p2") for p in self.engine.config.participants
        )
        self.human_inputs: dict[str, Action] = {"p1": Action(), "p2": Action()}
        self.guards: dict[str, BotGuard] = {}
        self.clients: set[Any] = set()
        self._task: asyncio.Task[None] | None = None
        self._replay_saved: bool = False
        self._round_pause_ticks: int = 0
        self._last_snapshot: dict[str, Any] | None = None

        self._load_bots()
        self._begin_current_round()

    def _load_bots(self) -> None:
        self.close_bots()
        mode_id = self.engine.config.mode.mode_id
        for p in self.engine.config.participants:
            if p.role == "bot":
                bot_id = p.bot_id or "baseline_novice"
                bot_inst = load_bot_instance(bot_id, mode_id=mode_id, repo_root=self.repo_root)
                self.guards[p.id] = BotGuard(bot_id=p.id, bot=bot_inst, timeout_ms=15.0)

    def _begin_current_round(self) -> None:
        map_info = self.engine.get_map_info()
        cfg_dict = self.engine.config.model_dump()
        self.recorder.begin_round(self.engine.world.round_index, map_info)
        for guard in self.guards.values():
            guard.on_round_start(map_info, cfg_dict, round_index=self.engine.world.round_index)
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
        elif action == "resume":
            self.paused = False
        elif action == "toggle_pause":
            self.paused = not self.paused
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
        elif action == "next_round" and self.engine.world.round_over and not self.engine.world.match_over:
            self._round_pause_ticks = 0
            self.engine.start_next_round()
            self._begin_current_round()

        if "paused" in payload and isinstance(payload["paused"], bool):
            self.paused = payload["paused"]
        if "speed" in payload and payload["speed"] in (1, 2, 4):
            self.speed = 1 if self.has_human else int(payload["speed"])

        return {"ok": True, "paused": self.paused, "speed": self.speed}

    def _collect_actions(self) -> dict[str, Action]:
        actions: dict[str, Action] = {}
        for p in self.engine.config.participants:
            tank = self.engine.world.tanks.get(p.id)
            if tank is None or not tank.alive:
                actions[p.id] = Action()
                continue
            if p.role == "human_p1":
                actions[p.id] = self.human_inputs["p1"]
            elif p.role == "human_p2":
                actions[p.id] = self.human_inputs["p2"]
            else:
                guard = self.guards.get(p.id)
                if guard is not None:
                    obs = self.engine.get_observation(p.id)
                    actions[p.id] = guard.act(obs)
                else:
                    actions[p.id] = Action()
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
        self.recorder.record_step(res)
        if res.match_over:
            self._save_replay_once()

        snap = self.engine.build_state_snapshot(
            res.standings, res.events, paused=self.paused, speed=self.speed
        )
        self._last_snapshot = snap
        return (snap, None)

    def _save_replay_once(self) -> None:
        if self._replay_saved or not self.save_replay:
            return
        self._replay_saved = True
        bot_stats = {tid: g.stats_dict() for tid, g in self.guards.items()}
        self.recorder.set_bot_stats(bot_stats)
        self.recorder.save(self.repo_root / "replays")

    async def broadcast(self, frame: dict[str, Any]) -> None:
        dead: list[Any] = []
        for ws in list(self.clients):
            try:
                await ws.send_json(frame)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    def ensure_loop(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run_loop())

    async def _run_loop(self) -> None:
        dt = self.engine.config.physics.dt
        while self.clients:
            try:
                if self.paused:
                    if self._last_snapshot is not None:
                        self._last_snapshot["paused"] = True
                        self._last_snapshot["speed"] = self.speed
                        await self.broadcast(self._last_snapshot)
                    await asyncio.sleep(0.05)
                    continue

                steps = 1 if (self.has_human or self.engine.world.round_over) else self.speed
                last_state: dict[str, Any] | None = None
                for _ in range(steps):
                    state_frame, r_init = self.step_once()
                    if r_init is not None:
                        await self.broadcast(r_init)
                    last_state = state_frame
                    if self.engine.world.match_over:
                        break

                if last_state is not None:
                    await self.broadcast(last_state)

                if self.engine.world.match_over:
                    await asyncio.sleep(0.1)
                else:
                    await asyncio.sleep(dt)
            except asyncio.CancelledError:
                raise
            except Exception:
                import traceback
                traceback.print_exc()
                await asyncio.sleep(dt)

    def close_bots(self) -> None:
        for g in self.guards.values():
            g.close()
        self.guards.clear()
