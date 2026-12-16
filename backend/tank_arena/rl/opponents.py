from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from tank_arena.controllers.loader import load_bot_instance, resolve_builtin, validate_builtin_mode
from tank_arena.sdk.base import BaseBot
from tank_arena.sdk.models import Action, Observation

OpponentSpec = str | BaseBot | type[BaseBot] | Callable[[Observation], Any] | None


class NoopBot(BaseBot):
    """Idle opponent returning empty Action() every tick (useful for testing/curriculum)."""

    name = "NoopBot"

    def act(self, obs: Observation) -> Action:
        return Action()


class CallableOpponentBot(BaseBot):
    """Wraps a plain callable(obs) -> Action | dict as a BaseBot opponent."""

    def __init__(self, fn: Callable[[Observation], Any], name: str | None = None) -> None:
        self._fn = fn
        self.name = name or getattr(fn, "__name__", "CallableOpponent")

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        reset_fn = getattr(self._fn, "on_round_start", None)
        if callable(reset_fn):
            reset_fn(map_info, config)
            return
        alt_reset = getattr(self._fn, "reset", None)
        if callable(alt_reset):
            alt_reset()

    def act(self, obs: Observation) -> Action:
        result = self._fn(obs)
        if isinstance(result, Action):
            return result
        if isinstance(result, Mapping):
            return Action(**result)
        raise TypeError(
            f"Opponent callable {self.name!r} returned {type(result).__name__}; expected Action or dict."
        )


def resolve_opponent(
    spec: OpponentSpec,
    *,
    mode_id: str,
    repo_root: Path | None = None,
) -> BaseBot:
    """Resolve an OpponentSpec into an in-process BaseBot instance (no BotGuard overhead)."""
    if spec is None:
        return NoopBot()
    if isinstance(spec, BaseBot):
        validate_builtin_mode(type(spec), mode_id)
        return spec
    if isinstance(spec, str):
        if spec.lower() in ("noop", "idle", "dummy"):
            return NoopBot()
        return load_bot_instance(spec, mode_id=mode_id, repo_root=repo_root)
    if isinstance(spec, type) and issubclass(spec, BaseBot):
        validate_builtin_mode(spec, mode_id)
        return spec()
    if callable(spec):
        return CallableOpponentBot(spec)
    raise TypeError(
        f"Unsupported opponent spec: {spec!r}. Expected bot_id str, BaseBot, BaseBot subclass, callable, or None."
    )


class OpponentSlot:
    """Manages one opponent slot across episodes without re-importing disk modules.

    - For built-in bot IDs, contestant IDs, and BaseBot subclasses: caches the bot class
      so each episode gets a fresh deterministic instance (preventing RNG/state drift across
      seeded resets) without re-executing module imports from disk.
    - For pre-instantiated BaseBot objects (e.g. RLBotAdapter holding NN weights) or plain
      callables: reuses the exact instance and invokes on_round_start() each round.
    """

    def __init__(
        self,
        spec: OpponentSpec,
        *,
        mode_id: str,
        repo_root: Path | None = None,
    ) -> None:
        self.spec = spec
        self._factory: Callable[[], BaseBot] | None = None
        self._instance: BaseBot

        if spec is None:
            self._factory = NoopBot
            self._instance = NoopBot()
        elif isinstance(spec, BaseBot):
            validate_builtin_mode(type(spec), mode_id)
            self._instance = spec
        elif isinstance(spec, str):
            low = spec.lower()
            if low in ("noop", "idle", "dummy"):
                self._factory = NoopBot
                self._instance = NoopBot()
            else:
                if bot_cls := resolve_builtin(spec, mode_id):
                    self._factory = bot_cls
                    self._instance = bot_cls()
                else:
                    loaded = load_bot_instance(spec, mode_id=mode_id, repo_root=repo_root)
                    loaded_cls = type(loaded)
                    self._instance = loaded
                    try:
                        # Verify zero-arg re-instantiation works; otherwise keep loaded instance
                        loaded_cls()
                        self._factory = loaded_cls
                    except Exception:
                        self._factory = None
        elif isinstance(spec, type) and issubclass(spec, BaseBot):
            validate_builtin_mode(spec, mode_id)
            self._factory = spec
            self._instance = spec()
        elif callable(spec):
            self._instance = CallableOpponentBot(spec)
        else:
            raise TypeError(
                f"Unsupported opponent spec: {spec!r}. "
                "Expected bot_id str, BaseBot, BaseBot subclass, callable, or None."
            )

    @property
    def bot(self) -> BaseBot:
        return self._instance

    def reset_episode(self) -> BaseBot:
        if self._factory is not None:
            self._instance = self._factory()
        return self._instance

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        self._instance.on_round_start(map_info, config)

    def act(self, obs: Observation) -> Action:
        return self._instance.act(obs)
