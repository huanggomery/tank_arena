from __future__ import annotations

import importlib.util
import inspect
import sys
from pathlib import Path
from typing import Any

from tank_arena.bots import BUILTIN_BOTS
from tank_arena.sdk import BaseBot


def find_repo_root(start: Path | None = None) -> Path:
    """Locate the Tank Arena project root containing pyproject.toml."""
    cur = (start or Path.cwd()).resolve()
    for parent in (cur, *cur.parents):
        if (parent / "pyproject.toml").is_file():
            return parent
    # Fallback relative to this file: backend/tank_arena/controllers/loader.py
    return Path(__file__).resolve().parents[3]


def discover_bots(repo_root: Path | None = None) -> list[dict[str, str]]:
    """Discover contestants/<name>/bot.py (concise name '<name>') and built-in baselines."""
    root = find_repo_root(repo_root)
    results: list[dict[str, str]] = []

    contestants_dir = root / "contestants"
    if contestants_dir.is_dir():
        for entry in sorted(contestants_dir.iterdir(), key=lambda p: p.name):
            if not entry.is_dir() or entry.name.startswith(".") or entry.name.startswith("__"):
                continue
            if (entry / "bot.py").is_file():
                results.append(
                    {
                        "id": entry.name,
                        "name": entry.name,
                        "source": "contestant",
                    }
                )

    for bot_id in BUILTIN_BOTS:
        results.append(
            {
                "id": bot_id,
                "name": bot_id,
                "source": "builtin",
            }
        )

    return results


def load_bot_from_file(bot_file: Path, module_tag: str | None = None) -> BaseBot:
    """Dynamically hot-load a BaseBot subclass from a Python file."""
    path = bot_file.resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Bot file not found: {path}")

    tag = module_tag or f"tank_arena_contestant_{path.parent.name}"
    unique_mod = f"{tag}_{abs(hash((str(path), path.stat().st_mtime_ns)))}"
    spec = importlib.util.spec_from_file_location(unique_mod, str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not create module spec for {path}")

    module = importlib.util.module_from_spec(spec)
    # Allow contestant local imports from its own directory
    parent_dir = str(path.parent)
    added_path = False
    if parent_dir not in sys.path:
        sys.path.insert(0, parent_dir)
        added_path = True
    try:
        spec.loader.exec_module(module)
    finally:
        if added_path and parent_dir in sys.path:
            sys.path.remove(parent_dir)

    candidates: list[type[BaseBot]] = []
    for _, obj in inspect.getmembers(module, inspect.isclass):
        if issubclass(obj, BaseBot) and obj is not BaseBot and not inspect.isabstract(obj):
            if obj.__module__ == module.__name__:
                candidates.append(obj)

    if not candidates:
        raise ValueError(f"No concrete BaseBot subclass found in {path}")
    return candidates[0]()


BOT_ALIASES: dict[str, str] = {
    "random": "baseline_random",
    "greedy": "baseline_greedy",
    "bounce": "baseline_bounce",
}


def load_bot_instance(bot_id: str, repo_root: Path | None = None) -> BaseBot:
    """Load a bot instance by id (hot-reloading contestants/<name>/bot.py on every call)."""
    resolved_id = BOT_ALIASES.get(bot_id, bot_id)
    if resolved_id in BUILTIN_BOTS:
        return BUILTIN_BOTS[resolved_id]()

    root = find_repo_root(repo_root)
    contestant_file = root / "contestants" / bot_id / "bot.py"
    if contestant_file.is_file():
        return load_bot_from_file(contestant_file, module_tag=f"contestant_{bot_id}")

    raise KeyError(f"Unknown bot_id: {bot_id!r}")
