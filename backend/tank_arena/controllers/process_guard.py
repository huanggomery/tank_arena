from __future__ import annotations

import multiprocessing as mp
from multiprocessing.connection import Connection, wait as mp_wait
from pathlib import Path
import time
import traceback
from typing import Any, Callable

from tank_arena.controllers.loader import load_bot_instance
from tank_arena.sdk import Action, BaseBot, Observation
from tank_arena.sdk.models import WallView


def _bot_worker_main(
    conn: Connection,
    bot_source_id: str,
    mode_id: str,
    repo_root_str: str | None,
    bot_factory: Callable[[], BaseBot] | None,
) -> None:
    """Entry point running inside a dedicated child process for a single bot."""
    try:
        if bot_factory is not None:
            bot = bot_factory()
        else:
            root = Path(repo_root_str) if repo_root_str is not None else None
            bot = load_bot_instance(bot_source_id, mode_id=mode_id, repo_root=root)
        conn.send(("ready",))
    except Exception as exc:
        tb = traceback.format_exc(limit=4).strip()
        try:
            conn.send(("init_error", type(exc).__name__, str(exc), tb))
        except Exception:
            pass
        return

    cached_walls: list[WallView] = []

    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            break
        if not isinstance(msg, tuple) or not msg:
            continue

        cmd = msg[0]
        if cmd == "shutdown":
            break

        if cmd == "init_round":
            _, map_info, config, walls_view = msg
            if walls_view is not None:
                cached_walls = walls_view
            t0 = time.perf_counter()
            try:
                bot.on_round_start(map_info, config)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                conn.send(("round_ok", elapsed_ms))
            except Exception as exc:
                tb = traceback.format_exc(limit=3).strip()
                conn.send(("round_error", type(exc).__name__, str(exc), tb))
            continue

        if cmd == "act":
            _, seq, obs_payload, walls_update = msg
            if walls_update is not None:
                cached_walls = walls_update
            obs: Observation = obs_payload
            if cached_walls and not obs.walls:
                obs = obs.model_copy(update={"walls": cached_walls})
            t0 = time.perf_counter()
            try:
                result = bot.act(obs)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                if isinstance(result, Action):
                    action = result
                elif isinstance(result, dict):
                    action = Action(**result)
                else:
                    raise TypeError(f"Bot act() returned invalid type: {type(result).__name__}")
                conn.send(("act_ok", seq, action, elapsed_ms))
            except Exception as exc:
                tb = traceback.format_exc(limit=3).strip()
                conn.send(("act_error", seq, type(exc).__name__, str(exc), tb))
            continue


_STARTUP_EXC_MAP: dict[str, type[Exception]] = {
    "KeyError": KeyError,
    "FileNotFoundError": FileNotFoundError,
    "ValueError": ValueError,
    "TypeError": TypeError,
    "ImportError": ImportError,
}


class ProcessBotGuard:
    """Runs a single bot in a persistent child process with wall caching and hard-kill recovery."""

    def __init__(
        self,
        bot_id: str,
        *,
        bot_source_id: str = "baseline_novice",
        mode_id: str = "free_for_all",
        repo_root: Path | None = None,
        timeout_ms: float = 15.0,
        max_logged_errors: int = 50,
        bot_factory: Callable[[], BaseBot] | None = None,
        max_consecutive_timeouts: int = 2,
    ) -> None:
        self.bot_id = bot_id
        self.bot_source_id = bot_source_id
        self.mode_id = mode_id
        self.repo_root = repo_root
        self.timeout_sec = max(0.001, float(timeout_ms) / 1000.0)
        self.max_logged_errors = max_logged_errors
        self._bot_factory = bot_factory
        self._max_consecutive_timeouts = max(1, int(max_consecutive_timeouts))

        self.timeout_count: int = 0
        self.error_count: int = 0
        self.step_count: int = 0
        self.total_ms: float = 0.0
        self.max_ms: float = 0.0
        self.errors: list[dict[str, Any]] = []

        self._ctx = mp.get_context("spawn")
        self._proc: Any = None
        self._conn: Connection | None = None
        self._seq: int = 0
        self._in_flight_seq: int | None = None
        self._in_flight_tick: int = 0
        self._in_flight_round: int = 1
        self._consecutive_timeouts: int = 0
        self._needs_reinit: bool = False
        self._respawn_state: str = "idle"  # "idle" | "spawning" | "init_round"
        self._respawn_started_at: float = 0.0
        self._last_round_args: tuple[dict[str, Any], dict[str, Any], int] | None = None
        self._last_walls: list[WallView] | None = None

    @property
    def conn(self) -> Connection | None:
        return self._conn

    @property
    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.is_alive()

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

    def spawn_async(self) -> None:
        """Spawn the worker process without waiting for its ready handshake yet."""
        if self.is_alive and self._conn is not None:
            return
        self._terminate_process()
        parent_conn, child_conn = self._ctx.Pipe(duplex=True)
        proc = self._ctx.Process(
            target=_bot_worker_main,
            args=(
                child_conn,
                self.bot_source_id,
                self.mode_id,
                str(self.repo_root) if self.repo_root is not None else None,
                self._bot_factory,
            ),
            daemon=True,
            name=f"bot_proc_{self.bot_id}",
        )
        proc.start()
        child_conn.close()
        self._proc = proc
        self._conn = parent_conn
        self._in_flight_seq = None
        self._consecutive_timeouts = 0

    def wait_ready(self, timeout_sec: float = 10.0) -> None:
        """Wait for the spawned worker to finish loading the bot."""
        if self._conn is None:
            raise RuntimeError(f"Worker for {self.bot_id} not spawned")
        if not self._conn.poll(timeout_sec):
            self._terminate_process()
            raise TimeoutError(f"Bot worker {self.bot_id!r} failed to start within {timeout_sec:.1f}s")
        try:
            msg = self._conn.recv()
        except (EOFError, OSError) as exc:
            self._terminate_process()
            raise RuntimeError(f"Bot worker {self.bot_id!r} crashed during startup") from exc

        if isinstance(msg, tuple) and msg:
            if msg[0] == "ready":
                return
            if msg[0] == "init_error":
                _, exc_name, exc_msg, _tb = msg
                self._terminate_process()
                exc_cls = _STARTUP_EXC_MAP.get(exc_name, RuntimeError)
                raise exc_cls(exc_msg)
        self._terminate_process()
        raise RuntimeError(f"Unexpected startup message from bot worker {self.bot_id!r}: {msg!r}")

    def start(self, timeout_sec: float = 10.0) -> None:
        self.spawn_async()
        self.wait_ready(timeout_sec=timeout_sec)

    def _terminate_process(self) -> None:
        conn = self._conn
        proc = self._proc
        self._conn = None
        self._proc = None
        self._in_flight_seq = None
        self._consecutive_timeouts = 0
        self._respawn_state = "idle"
        self._respawn_started_at = 0.0

        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

        if proc is not None:
            try:
                if proc.is_alive():
                    proc.terminate()
                    proc.join(timeout=0.2)
                if proc.is_alive():
                    proc.kill()
                    proc.join(timeout=0.2)
            except Exception:
                pass

    def _respawn(self) -> bool:
        """Kill any stuck worker and spin up a fresh process, replaying round init if known."""
        self._terminate_process()
        try:
            self.start(timeout_sec=5.0)
            if self._last_round_args is not None:
                map_info, config, round_index = self._last_round_args
                self.send_round_start(map_info, config, round_index=round_index, walls=self._last_walls)
                self.collect_round_start(timeout_sec=max(self.timeout_sec * 4.0, 0.2), round_index=round_index)
            self._needs_reinit = False
            self._respawn_state = "idle"
            return True
        except Exception as exc:
            self.error_count += 1
            self._record_error(
                "exception",
                f"worker respawn failed: {type(exc).__name__}: {exc}",
                tick=self._in_flight_tick,
                round_index=self._in_flight_round,
            )
            return False

    def _poll_nonblocking_respawn(self, *, tick: int, round_index: int) -> bool:
        """Advance worker respawn without blocking the simulation loop.

        Returns True once the fresh worker is ready and initialized for the current round.
        """
        now = time.perf_counter()

        if self._respawn_state == "idle":
            try:
                self.spawn_async()
                self._respawn_state = "spawning"
                self._respawn_started_at = now
            except Exception as exc:
                self.error_count += 1
                self._record_error(
                    "exception",
                    f"worker respawn spawn failed: {type(exc).__name__}: {exc}",
                    tick=tick,
                    round_index=round_index,
                )
                self._terminate_process()
            return False

        if self._respawn_state == "spawning":
            if self._conn is None or not self.is_alive:
                self._terminate_process()
                return False
            try:
                if not self._conn.poll(0.0):
                    if now - self._respawn_started_at > 5.0:
                        self.timeout_count += 1
                        self._record_error(
                            "timeout",
                            "worker respawn timed out waiting for ready",
                            tick=tick,
                            round_index=round_index,
                        )
                        self._terminate_process()
                    return False
                msg = self._conn.recv()
            except (EOFError, OSError) as exc:
                self.error_count += 1
                self._record_error(
                    "exception",
                    f"worker crashed during respawn startup: {exc}",
                    tick=tick,
                    round_index=round_index,
                )
                self._terminate_process()
                return False

            if isinstance(msg, tuple) and msg and msg[0] == "ready":
                if self._last_round_args is not None:
                    map_info, config, saved_round = self._last_round_args
                    try:
                        self._conn.send(("init_round", map_info, config, self._last_walls))
                        self._respawn_state = "init_round"
                        self._respawn_started_at = now
                    except (EOFError, OSError) as exc:
                        self.error_count += 1
                        self._record_error(
                            "exception",
                            f"worker respawn init_round send failed: {exc}",
                            tick=tick,
                            round_index=saved_round,
                        )
                        self._terminate_process()
                        return False
                else:
                    self._respawn_state = "idle"
                    self._needs_reinit = False
                    return True
            else:
                detail = msg[2] if isinstance(msg, tuple) and len(msg) >= 3 else repr(msg)
                self.error_count += 1
                self._record_error(
                    "exception",
                    f"worker respawn startup error: {detail}",
                    tick=tick,
                    round_index=round_index,
                )
                self._terminate_process()
                return False

        if self._respawn_state == "init_round":
            if self._conn is None or not self.is_alive:
                self._terminate_process()
                return False
            saved_round = self._last_round_args[2] if self._last_round_args is not None else round_index
            try:
                if not self._conn.poll(0.0):
                    if now - self._respawn_started_at > max(self.timeout_sec * 4.0, 0.5):
                        self.timeout_count += 1
                        self._record_error(
                            "timeout",
                            "worker respawn on_round_start timed out",
                            tick=tick,
                            round_index=saved_round,
                        )
                        self._terminate_process()
                    return False
                msg = self._conn.recv()
                self.handle_round_reply(msg, round_index=saved_round)
                self._respawn_state = "idle"
                self._needs_reinit = False
                return True
            except (EOFError, OSError) as exc:
                self.error_count += 1
                self._record_error(
                    "exception",
                    f"worker crashed during respawn on_round_start: {exc}",
                    tick=tick,
                    round_index=saved_round,
                )
                self._terminate_process()
                return False

        return False

    def _drain_stale_replies(self) -> None:
        """Non-blockingly drain any late replies from timed-out ticks."""
        if self._conn is None:
            return
        while True:
            try:
                if not self._conn.poll(0.0):
                    break
                msg = self._conn.recv()
            except (EOFError, OSError):
                self._terminate_process()
                self._needs_reinit = True
                break
            if isinstance(msg, tuple) and len(msg) >= 2 and msg[0] in ("act_ok", "act_error"):
                if msg[1] == self._in_flight_seq:
                    self._in_flight_seq = None
                    self._consecutive_timeouts = 0

    def send_round_start(
        self,
        map_info: dict[str, Any],
        config: dict[str, Any],
        *,
        round_index: int = 1,
        walls: list[WallView] | None = None,
    ) -> bool:
        self._last_round_args = (map_info, config, round_index)
        if walls is not None:
            self._last_walls = walls
        if (
            self._respawn_state != "idle"
            or not self.is_alive
            or self._conn is None
            or self._in_flight_seq is not None
        ):
            self._terminate_process()
            try:
                self.start(timeout_sec=5.0)
            except Exception as exc:
                self.error_count += 1
                self._record_error(
                    "exception",
                    f"on_round_start worker start failed: {type(exc).__name__}: {exc}",
                    tick=0,
                    round_index=round_index,
                )
                return False
            self._needs_reinit = False
        self._drain_stale_replies()
        try:
            assert self._conn is not None
            self._conn.send(("init_round", map_info, config, self._last_walls))
            return True
        except (EOFError, OSError) as exc:
            self.error_count += 1
            self._record_error(
                "exception",
                f"on_round_start IPC send failed: {exc}",
                tick=0,
                round_index=round_index,
            )
            self._terminate_process()
            return False

    def handle_round_reply(self, msg: Any, round_index: int = 1) -> None:
        if isinstance(msg, tuple) and msg:
            if msg[0] == "round_ok":
                return
            if msg[0] == "round_error":
                _, exc_name, exc_msg, tb = msg
                self.error_count += 1
                self._record_error(
                    "exception",
                    f"on_round_start raised {exc_name}: {exc_msg} | {tb}",
                    tick=0,
                    round_index=round_index,
                )
                return

    def collect_round_start(self, *, timeout_sec: float, round_index: int = 1) -> None:
        if self._conn is None:
            return
        if not self._conn.poll(timeout_sec):
            self.timeout_count += 1
            self._record_error(
                "timeout",
                f"on_round_start exceeded timeout ({timeout_sec * 1000:.1f}ms)",
                tick=0,
                round_index=round_index,
            )
            self._terminate_process()
            self._needs_reinit = True
            return
        try:
            msg = self._conn.recv()
            self.handle_round_reply(msg, round_index=round_index)
        except (EOFError, OSError):
            self.error_count += 1
            self._record_error(
                "exception",
                "worker crashed during on_round_start",
                tick=0,
                round_index=round_index,
            )
            self._terminate_process()
            self._needs_reinit = True

    def on_round_start(
        self,
        map_info: dict[str, Any],
        config: dict[str, Any],
        round_index: int = 1,
        walls: list[WallView] | None = None,
    ) -> None:
        if self.send_round_start(map_info, config, round_index=round_index, walls=walls):
            self.collect_round_start(
                timeout_sec=max(self.timeout_sec * 4.0, 0.2),
                round_index=round_index,
            )

    def send_act(
        self,
        obs: Observation,
        *,
        walls_update: list[WallView] | None = None,
        nonblocking_respawn: bool = False,
    ) -> bool:
        """Send an act request to the worker. Returns False if circuit-broken for this tick."""
        tick = obs.match.tick
        round_index = obs.match.round_index
        if walls_update is not None:
            self._last_walls = walls_update

        if self._needs_reinit or self._respawn_state != "idle" or not self.is_alive or self._conn is None:
            if nonblocking_respawn:
                if not self._poll_nonblocking_respawn(tick=tick, round_index=round_index):
                    return False
            else:
                if not self._respawn():
                    return False

        self._drain_stale_replies()

        if self._in_flight_seq is not None:
            self._consecutive_timeouts += 1
            self.timeout_count += 1
            self._record_error(
                "timeout",
                f"previous act() still running; circuit-broken at tick {tick}",
                tick=tick,
                round_index=round_index,
            )
            if self._consecutive_timeouts >= self._max_consecutive_timeouts:
                # Hard-kill stuck worker and schedule clean respawn on next tick
                self._terminate_process()
                self._needs_reinit = True
            return False

        self._seq += 1
        seq = self._seq
        self._in_flight_seq = seq
        self._in_flight_tick = tick
        self._in_flight_round = round_index
        try:
            assert self._conn is not None
            self._conn.send(("act", seq, obs, walls_update))
            return True
        except (EOFError, OSError) as exc:
            self._in_flight_seq = None
            self.error_count += 1
            self._record_error(
                "exception",
                f"act() IPC send failed: {exc}",
                tick=tick,
                round_index=round_index,
            )
            self._terminate_process()
            self._needs_reinit = True
            return False

    def consume_ready_reply(self) -> tuple[bool, Action]:
        """Read available messages from the pipe until the current in-flight seq arrives.

        Returns (completed, action).
        """
        if self._conn is None or self._in_flight_seq is None:
            return (True, Action())

        target_seq = self._in_flight_seq
        while True:
            try:
                if not self._conn.poll(0.0):
                    return (False, Action())
                msg = self._conn.recv()
            except (EOFError, OSError):
                self._in_flight_seq = None
                self.error_count += 1
                self._record_error(
                    "exception",
                    "worker crashed during act()",
                    tick=self._in_flight_tick,
                    round_index=self._in_flight_round,
                )
                self._terminate_process()
                self._needs_reinit = True
                return (True, Action())

            if not isinstance(msg, tuple) or len(msg) < 2:
                continue
            kind = msg[0]
            seq = msg[1]
            if seq != target_seq:
                continue

            self._in_flight_seq = None
            self._consecutive_timeouts = 0

            if kind == "act_ok":
                _, _, action, elapsed_ms = msg
                self.step_count += 1
                self.total_ms += elapsed_ms
                if elapsed_ms > self.max_ms:
                    self.max_ms = elapsed_ms
                if elapsed_ms > self.timeout_sec * 1000.0 * 1.5:
                    self.timeout_count += 1
                    self._record_error(
                        "timeout",
                        f"act() took {elapsed_ms:.1f}ms (> {self.timeout_sec * 1000:.1f}ms)",
                        tick=self._in_flight_tick,
                        round_index=self._in_flight_round,
                    )
                    return (True, Action())
                return (True, action)

            if kind == "act_error":
                _, _, exc_name, exc_msg, tb = msg
                self.error_count += 1
                self._record_error(
                    "exception",
                    f"act() raised {exc_name}: {exc_msg} | {tb}",
                    tick=self._in_flight_tick,
                    round_index=self._in_flight_round,
                )
                return (True, Action())

            return (True, Action())

    def mark_timeout(self) -> None:
        self._consecutive_timeouts += 1
        self.timeout_count += 1
        self._record_error(
            "timeout",
            f"act() timed out after {self.timeout_sec * 1000:.1f}ms",
            tick=self._in_flight_tick,
            round_index=self._in_flight_round,
        )
        if self._consecutive_timeouts >= self._max_consecutive_timeouts:
            self._terminate_process()
            self._needs_reinit = True

    def act(self, obs: Observation, *, walls_update: list[WallView] | None = None) -> Action:
        """Single-bot blocking convenience wrapper (matches BotGuard.act signature)."""
        if not self.send_act(obs, walls_update=walls_update):
            return Action()
        deadline = time.perf_counter() + self.timeout_sec
        while self._conn is not None and self._in_flight_seq is not None:
            remaining = deadline - time.perf_counter()
            if remaining <= 0.0:
                self.mark_timeout()
                return Action()
            if self._conn.poll(remaining):
                done, action = self.consume_ready_reply()
                if done:
                    return action
            else:
                self.mark_timeout()
                return Action()
        return Action()

    def close(self) -> None:
        conn = self._conn
        proc = self._proc
        if conn is not None and proc is not None and proc.is_alive():
            try:
                conn.send(("shutdown",))
                proc.join(timeout=0.3)
            except Exception:
                pass
        self._terminate_process()


class BotProcessCoordinator:
    """Coordinates parallel execution of multiple ProcessBotGuard workers per tick."""

    def __init__(self, guards: dict[str, ProcessBotGuard] | None = None) -> None:
        self.guards: dict[str, ProcessBotGuard] = dict(guards or {})

    def start_all(self, timeout_sec: float = 10.0) -> None:
        """Spawn all bot processes first, then wait for all ready handshakes in parallel."""
        for guard in self.guards.values():
            guard.spawn_async()
        deadline = time.perf_counter() + timeout_sec
        for guard in self.guards.values():
            remaining = max(0.1, deadline - time.perf_counter())
            guard.wait_ready(timeout_sec=remaining)

    def on_round_start_all(
        self,
        map_info: dict[str, Any],
        config: dict[str, Any],
        *,
        round_index: int = 1,
        walls: list[WallView] | None = None,
    ) -> None:
        pending: dict[Connection, ProcessBotGuard] = {}
        max_timeout = 0.2
        for guard in self.guards.values():
            max_timeout = max(max_timeout, guard.timeout_sec * 4.0)
            if guard.send_round_start(map_info, config, round_index=round_index, walls=walls):
                if guard.conn is not None:
                    pending[guard.conn] = guard

        deadline = time.perf_counter() + max_timeout
        while pending:
            remaining = deadline - time.perf_counter()
            if remaining <= 0.0:
                break
            ready_conns = mp_wait(list(pending.keys()), timeout=remaining)
            if not ready_conns:
                break
            for conn in ready_conns:
                guard = pending.pop(conn, None)
                if guard is None:
                    continue
                try:
                    msg = conn.recv()
                    guard.handle_round_reply(msg, round_index=round_index)
                except (EOFError, OSError):
                    guard.error_count += 1
                    guard._record_error(
                        "exception",
                        "worker crashed during on_round_start",
                        tick=0,
                        round_index=round_index,
                    )
                    guard._terminate_process()
                    guard._needs_reinit = True

        for guard in pending.values():
            guard.timeout_count += 1
            guard._record_error(
                "timeout",
                f"on_round_start exceeded timeout ({max_timeout * 1000:.1f}ms)",
                tick=0,
                round_index=round_index,
            )
            guard._terminate_process()
            guard._needs_reinit = True

    def collect_actions(
        self,
        obs_by_tank: dict[str, Observation],
        *,
        walls_update: list[WallView] | None = None,
    ) -> dict[str, Action]:
        """Broadcast observations to all active bots and gather actions under one shared deadline."""
        actions: dict[str, Action] = {tid: Action() for tid in obs_by_tank}
        pending: dict[Connection, tuple[str, ProcessBotGuard]] = {}
        max_timeout = 0.015

        for tid, obs in obs_by_tank.items():
            guard = self.guards.get(tid)
            if guard is None:
                continue
            max_timeout = max(max_timeout, guard.timeout_sec)
            if (
                guard.send_act(
                    obs,
                    walls_update=walls_update,
                    nonblocking_respawn=True,
                )
                and guard.conn is not None
            ):
                pending[guard.conn] = (tid, guard)

        # Start the shared wait deadline AFTER all requests have been dispatched
        # so send/GC/spawn overhead never expires the deadline before polling replies.
        deadline = time.perf_counter() + max_timeout
        while pending:
            remaining = deadline - time.perf_counter()
            if remaining <= 0.0:
                break
            ready_conns = mp_wait(list(pending.keys()), timeout=remaining)
            if not ready_conns:
                break
            for conn in ready_conns:
                entry = pending.get(conn)
                if entry is None:
                    continue
                tid, guard = entry
                done, action = guard.consume_ready_reply()
                if done:
                    actions[tid] = action
                    pending.pop(conn, None)

        # Final non-blocking drain so replies already sitting in pipes are not falsely timed out
        if pending:
            ready_conns = mp_wait(list(pending.keys()), timeout=0.0)
            for conn in ready_conns:
                entry = pending.get(conn)
                if entry is None:
                    continue
                tid, guard = entry
                done, action = guard.consume_ready_reply()
                if done:
                    actions[tid] = action
                    pending.pop(conn, None)

        for tid, guard in pending.values():
            guard.mark_timeout()
            actions[tid] = Action()

        return actions

    def stats_dict_all(self) -> dict[str, dict[str, Any]]:
        return {tid: g.stats_dict() for tid, g in self.guards.items()}

    def close_all(self) -> None:
        # Send shutdown to all live workers first so they exit in parallel
        for guard in self.guards.values():
            if guard.conn is not None and guard.is_alive:
                try:
                    guard.conn.send(("shutdown",))
                except Exception:
                    pass
        deadline = time.perf_counter() + 0.3
        for guard in self.guards.values():
            proc = guard._proc
            if proc is not None and proc.is_alive():
                remaining = max(0.01, deadline - time.perf_counter())
                try:
                    proc.join(timeout=remaining)
                except Exception:
                    pass
            guard._terminate_process()
        self.guards.clear()
