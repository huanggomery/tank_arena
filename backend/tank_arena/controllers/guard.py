from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
import time
import traceback
from typing import Any

from tank_arena.sdk import Action, BaseBot, Observation


class BotGuard:
    """Wraps a BaseBot with 15ms per-step timeout circuit-breaker and exception isolation."""

    def __init__(
        self,
        bot_id: str,
        bot: BaseBot,
        timeout_ms: float = 15.0,
        max_logged_errors: int = 50,
    ) -> None:
        self.bot_id = bot_id
        self.bot = bot
        self.timeout_sec = max(0.001, float(timeout_ms) / 1000.0)
        self.max_logged_errors = max_logged_errors
        self.timeout_count: int = 0
        self.error_count: int = 0
        self.step_count: int = 0
        self.total_ms: float = 0.0
        self.max_ms: float = 0.0
        self.errors: list[dict[str, Any]] = []
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"bot_{bot_id}")
        self._pending_future: Future[Any] | None = None

    def stats_dict(self) -> dict[str, Any]:
        avg_ms = round(self.total_ms / self.step_count, 3) if self.step_count > 0 else 0.0
        return {
            "timeout_count": self.timeout_count,
            "error_count": self.error_count,
            "step_count": self.step_count,
            "avg_ms": avg_ms,
            "max_ms": round(self.max_ms, 3),
            "errors": self.errors,
        }

    def _record_error(self, kind: str, message: str, tick: int = 0, round_index: int = 1) -> None:
        if len(self.errors) < self.max_logged_errors:
            self.errors.append(
                {
                    "bot_id": self.bot_id,
                    "kind": kind,
                    "round": round_index,
                    "tick": tick,
                    "message": message,
                }
            )

    def _reset_executor(self) -> None:
        # Abandon stuck worker thread without blocking and spin up a clean single-thread executor
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"bot_{self.bot_id}")
        self._pending_future = None

    def on_round_start(
        self,
        map_info: dict[str, Any],
        config: dict[str, Any],
        round_index: int = 1,
    ) -> None:
        try:
            fut = self._executor.submit(self.bot.on_round_start, map_info, config)
            fut.result(timeout=max(self.timeout_sec * 4.0, 0.1))
        except FuturesTimeoutError:
            self.timeout_count += 1
            self._record_error(
                "timeout",
                f"on_round_start exceeded timeout ({self.timeout_sec * 1000:.1f}ms)",
                tick=0,
                round_index=round_index,
            )
            self._reset_executor()
        except Exception as exc:
            self.error_count += 1
            self._record_error(
                "exception",
                f"on_round_start raised {type(exc).__name__}: {exc}",
                tick=0,
                round_index=round_index,
            )

    def act(self, obs: Observation) -> Action:
        tick = obs.match.tick
        round_index = obs.match.round_index

        if self._pending_future is not None:
            if not self._pending_future.done():
                self.timeout_count += 1
                self._record_error(
                    "timeout",
                    f"previous act() still running; circuit-broken at tick {tick}",
                    tick=tick,
                    round_index=round_index,
                )
                return Action()
            self._pending_future = None

        t0 = time.perf_counter()
        fut = self._executor.submit(self.bot.act, obs)
        try:
            result = fut.result(timeout=self.timeout_sec)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.step_count += 1
            self.total_ms += elapsed_ms
            if elapsed_ms > self.max_ms:
                self.max_ms = elapsed_ms
            if elapsed_ms > self.timeout_sec * 1000.0 * 1.5:
                self.timeout_count += 1
                self._record_error(
                    "timeout",
                    f"act() took {elapsed_ms:.1f}ms (> {self.timeout_sec * 1000:.1f}ms)",
                    tick=tick,
                    round_index=round_index,
                )
                return Action()
            if isinstance(result, Action):
                return result
            if isinstance(result, dict):
                return Action(**result)
            raise TypeError(f"Bot act() returned invalid type: {type(result).__name__}")
        except FuturesTimeoutError:
            self._pending_future = fut
            self.timeout_count += 1
            self._record_error(
                "timeout",
                f"act() timed out after {self.timeout_sec * 1000:.1f}ms",
                tick=tick,
                round_index=round_index,
            )
            return Action()
        except Exception as exc:
            self.error_count += 1
            tb = traceback.format_exc(limit=3).strip()
            self._record_error(
                "exception",
                f"act() raised {type(exc).__name__}: {exc} | {tb}",
                tick=tick,
                round_index=round_index,
            )
            return Action()

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
