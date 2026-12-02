from __future__ import annotations

from pathlib import Path
from typing import Any

from tank_arena.controllers import BotGuard, find_repo_root, load_bot_instance
from tank_arena.core.config import MatchConfig
from tank_arena.core.engine import SimulationEngine
from tank_arena.sdk import Action

from .recorder import ReplayRecorder


def run_headless_match(
    config: MatchConfig,
    seed: int = 0,
    repo_root: Path | None = None,
    save_replay: bool = True,
    timeout_ms: float = 15.0,
    max_ticks_per_round: int = 20000,
) -> dict[str, Any]:
    """Run a complete headless match across configured bots and optionally save replay."""
    root = find_repo_root(repo_root)
    engine = SimulationEngine(config, seed=seed)
    recorder = ReplayRecorder(engine.config, seed=seed)

    guards: dict[str, BotGuard] = {}
    try:
        for p in engine.config.participants:
            if p.role == "bot":
                bot_id = p.bot_id or "baseline_random"
                bot_inst = load_bot_instance(bot_id, repo_root=root)
                guards[p.id] = BotGuard(bot_id=p.id, bot=bot_inst, timeout_ms=timeout_ms)

        cfg_dict = engine.config.model_dump()
        while True:
            map_info = engine.get_map_info()
            recorder.begin_round(engine.world.round_index, map_info)
            for guard in guards.values():
                guard.on_round_start(map_info, cfg_dict, round_index=engine.world.round_index)

            ticks = 0
            last_step = None
            while ticks < max_ticks_per_round:
                actions: dict[str, Action] = {}
                for tid, guard in guards.items():
                    if engine.world.tanks[tid].alive:
                        obs = engine.get_observation(tid)
                        actions[tid] = guard.act(obs)
                    else:
                        actions[tid] = Action()
                last_step = engine.step(actions)
                recorder.record_step(last_step)
                ticks += 1
                if last_step.round_over:
                    break

            if engine.world.match_over or engine.world.round_index >= engine.world.total_rounds:
                break
            engine.start_next_round()

        bot_stats = {
            tid: {
                "timeout_count": g.timeout_count,
                "error_count": g.error_count,
                "errors": g.errors,
            }
            for tid, g in guards.items()
        }
        recorder.set_bot_stats(bot_stats)
        if not recorder.final_standings:
            recorder.final_standings = engine.mode.compute_standings(engine.world, engine.config)

        replay_path: str | None = None
        if save_replay:
            saved = recorder.save(root / "replays")
            replay_path = str(saved)

        return {
            "match_id": recorder.match_id,
            "replay_path": replay_path,
            "rounds_played": len(recorder.rounds),
            "standings": recorder.final_standings,
            "bot_errors": bot_stats,
        }
    finally:
        for g in guards.values():
            g.close()
