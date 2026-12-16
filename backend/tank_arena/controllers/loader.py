from __future__ import annotations

import importlib.util
import inspect
import sys
from pathlib import Path
from typing import Any

from tank_arena.bots import BUILTIN_BOTS
from tank_arena.sdk import BaseBot

CONTESTANT_REQUIRED_MODES: tuple[str, ...] = ("free_for_all", "deathmatch")


def bot_filename_for_mode(mode_id: str) -> str:
    """Return the strict contestant entrypoint filename for a given mode_id."""
    return f"bot_{mode_id}.py"


def find_repo_root(start: Path | None = None) -> Path:
    """Locate the Tank Arena project root containing pyproject.toml."""
    cur = (start or Path.cwd()).resolve()
    for parent in (cur, *cur.parents):
        if (parent / "pyproject.toml").is_file():
            return parent
    # Fallback relative to this file: backend/tank_arena/controllers/loader.py
    return Path(__file__).resolve().parents[3]


def discover_bots(repo_root: Path | None = None) -> list[dict[str, Any]]:
    """Discover compliant contestants/<name>/ directories and built-in baselines.

    A contestant directory is valid iff it provides all required mode entrypoints
    (bot_free_for_all.py and bot_deathmatch.py).
    """
    root = find_repo_root(repo_root)
    results: list[dict[str, Any]] = []

    contestants_dir = root / "contestants"
    if contestants_dir.is_dir():
        for entry in sorted(contestants_dir.iterdir(), key=lambda p: p.name):
            if not entry.is_dir() or entry.name.startswith(".") or entry.name.startswith("__"):
                continue
            if all((entry / bot_filename_for_mode(m)).is_file() for m in CONTESTANT_REQUIRED_MODES):
                results.append(
                    {
                        "id": entry.name,
                        "name": entry.name,
                        "source": "contestant",
                    }
                )

    for bot_id, bot_cls in BUILTIN_BOTS.items():
        descriptor: dict[str, Any] = {"id": bot_id, "name": bot_cls.name, "source": "builtin"}
        if modes := getattr(bot_cls, "supported_modes", None):
            descriptor["supported_modes"] = list(modes)
        results.append(descriptor)

    return results


def load_bot_from_file(bot_file: Path, module_tag: str | None = None) -> BaseBot:
    """Dynamically hot-load a BaseBot subclass with per-contestant local import isolation."""
    path = bot_file.resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Bot file not found: {path}")

    tag = module_tag or f"tank_arena_contestant_{path.parent.name}_{path.stem}"
    unique_mod = f"{tag}_{abs(hash((str(path), path.stat().st_mtime_ns)))}"
    spec = importlib.util.spec_from_file_location(unique_mod, str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not create module spec for {path}")

    module = importlib.util.module_from_spec(spec)
    parent_path = path.parent
    parent_dir = str(parent_path)

    # Identify local sibling modules/packages inside the contestant directory
    # and isolate sys.modules so multiple contestants cannot cross-contaminate.
    local_mod_names: set[str] = set()
    for item in parent_path.iterdir():
        if item.is_file() and item.suffix == ".py" and item.name != path.name:
            local_mod_names.add(item.stem)
        elif item.is_dir() and (item / "__init__.py").is_file():
            local_mod_names.add(item.name)

    saved_modules: dict[str, Any] = {}
    for mod_name in list(sys.modules.keys()):
        if mod_name.split(".", 1)[0] in local_mod_names:
            saved_modules[mod_name] = sys.modules.pop(mod_name)

    added_path = False
    if parent_dir not in sys.path:
        sys.path.insert(0, parent_dir)
        added_path = True
    try:
        spec.loader.exec_module(module)
    finally:
        if added_path and parent_dir in sys.path:
            sys.path.remove(parent_dir)
        for mod_name in list(sys.modules.keys()):
            if mod_name.split(".", 1)[0] in local_mod_names:
                sys.modules.pop(mod_name, None)
        sys.modules.update(saved_modules)

    candidates: list[type[BaseBot]] = []
    for _, obj in inspect.getmembers(module, inspect.isclass):
        if issubclass(obj, BaseBot) and obj is not BaseBot and not inspect.isabstract(obj):
            if obj.__module__ == module.__name__:
                candidates.append(obj)

    if not candidates:
        raise ValueError(f"No concrete BaseBot subclass found in {path}")
    return candidates[0]()


BOT_ALIASES: dict[str, str] = {
    "novice": "baseline_novice",
    "master": "baseline_master",
    "nova": "baseline_nova",
    "zenith": "baseline_zenith",
    **{cls.name: bot_id for bot_id, cls in BUILTIN_BOTS.items()},
}


def validate_builtin_mode(bot_cls: type[BaseBot], mode_id: str) -> None:
    if bot_cls in BUILTIN_BOTS.values():
        modes = getattr(bot_cls, "supported_modes", None)
        if modes and mode_id not in modes:
            raise ValueError(f"「{bot_cls.name}」仅支持大乱斗，无法参加个人竞技。")


def resolve_builtin(bot_id: str, mode_id: str) -> type[BaseBot] | None:
    """先校验模式，允许对局在启动任何选手进程前检查整份名单。"""
    bot_cls = BUILTIN_BOTS.get(BOT_ALIASES.get(bot_id, bot_id))
    if bot_cls is not None:
        validate_builtin_mode(bot_cls, mode_id)
    return bot_cls


def load_bot_instance(
    bot_id: str,
    *,
    mode_id: str,
    repo_root: Path | None = None,
) -> BaseBot:
    """Load a bot instance by id and game mode (strictly loads contestants/<id>/bot_<mode_id>.py)."""
    if bot_cls := resolve_builtin(bot_id, mode_id):
        return bot_cls()

    root = find_repo_root(repo_root)
    contestant_dir = root / "contestants" / bot_id
    if not contestant_dir.is_dir():
        raise KeyError(f"Unknown bot_id: {bot_id!r}")

    contestant_file = contestant_dir / bot_filename_for_mode(mode_id)
    if not contestant_file.is_file():
        raise FileNotFoundError(
            f"Contestant {bot_id!r} missing mode entrypoint: {contestant_file}"
        )
    return load_bot_from_file(contestant_file, module_tag=f"contestant_{bot_id}_{mode_id}")
