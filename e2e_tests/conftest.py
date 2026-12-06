from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
import shutil
import sys
from typing import Any, Callable
from uuid import uuid4

import pytest

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
BACKEND_DIR = REPO_ROOT / "backend"

for _p in (str(E2E_DIR), str(BACKEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "tier1: E2E Tier 1 feature coverage tests")
    config.addinivalue_line("markers", "tier2: E2E Tier 2 boundary and corner case tests")
    config.addinivalue_line("markers", "tier3: E2E Tier 3 cross-feature pairwise tests")
    config.addinivalue_line("markers", "tier4: E2E Tier 4 real-world workflow tests")
    config.addinivalue_line("markers", "feature(id): Associate test with Feature ID (F1..F23)")


def _remove_path(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=False)
    else:
        path.unlink(missing_ok=True)


@dataclass
class TempContestantFactory:
    contestants_dir: Path
    tracked: list[Path] = field(default_factory=list)

    def create(
        self,
        name: str | None = None,
        files: dict[str, str] | None = None,
    ) -> tuple[str, Path]:
        bot_name = name or f"e2e_tmp_{uuid4().hex[:8]}"
        bot_dir = self.contestants_dir / bot_name
        bot_dir.mkdir(parents=True, exist_ok=True)
        self.tracked.append(bot_dir)

        if files is None:
            from helpers.bots import normal_bot_source

            src = normal_bot_source(bot_name=bot_name)
            file_map = {
                "bot_free_for_all.py": src,
                "bot_deathmatch.py": src,
            }
        else:
            file_map = files

        for rel_path, content in file_map.items():
            target = bot_dir / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")

        return bot_name, bot_dir

    def register(self, name: str) -> Path:
        bot_dir = self.contestants_dir / name
        self.tracked.append(bot_dir)
        return bot_dir


@dataclass
class ReplayTracker:
    replays_dir: Path
    baseline_files: set[Path]

    def new_files(self) -> list[Path]:
        if not self.replays_dir.exists():
            return []
        current = set(self.replays_dir.glob("*.json"))
        return sorted(current - self.baseline_files)


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def backend_dir(repo_root: Path) -> Path:
    return repo_root / "backend"


@pytest.fixture(scope="session")
def contestants_dir(repo_root: Path) -> Path:
    return repo_root / "contestants"


@pytest.fixture(scope="session")
def replays_dir(repo_root: Path) -> Path:
    return repo_root / "replays"


@pytest.fixture(scope="session")
def frontend_dir(repo_root: Path) -> Path:
    return repo_root / "frontend"


@pytest.fixture(scope="session", autouse=True)
def session_contestant_guard(contestants_dir: Path) -> Iterator[None]:
    initial_entries = (
        {p.name for p in contestants_dir.iterdir()} if contestants_dir.exists() else set()
    )
    try:
        yield
    finally:
        if contestants_dir.exists():
            leftovers = [
                p
                for p in contestants_dir.iterdir()
                if p.name != ".gitkeep" and p.name not in initial_entries
            ]
            for entry in leftovers:
                _remove_path(entry)
            if leftovers:
                names = ", ".join(sorted(p.name for p in leftovers))
                raise AssertionError(
                    f"session_contestant_guard detected leftover test contestants: {names}"
                )


@pytest.fixture
def temp_contestant_factory(contestants_dir: Path) -> Iterator[TempContestantFactory]:
    contestants_dir.mkdir(parents=True, exist_ok=True)
    snapshot = {p.name for p in contestants_dir.iterdir()}
    factory = TempContestantFactory(contestants_dir=contestants_dir)
    try:
        yield factory
    finally:
        for tracked_path in reversed(factory.tracked):
            if tracked_path.name != ".gitkeep":
                _remove_path(tracked_path)
        if contestants_dir.exists():
            for entry in list(contestants_dir.iterdir()):
                if entry.name != ".gitkeep" and entry.name not in snapshot:
                    _remove_path(entry)


@pytest.fixture
def replay_tracker(replays_dir: Path) -> Iterator[ReplayTracker]:
    replays_dir.mkdir(parents=True, exist_ok=True)
    snapshot = set(replays_dir.glob("*.json"))
    tracker = ReplayTracker(replays_dir=replays_dir, baseline_files=snapshot)
    try:
        yield tracker
    finally:
        for path in tracker.new_files():
            if path.name != ".gitkeep":
                path.unlink(missing_ok=True)


@pytest.fixture
def api_client_factory() -> Callable[[], Any]:
    def _create_client() -> Any:
        from fastapi.testclient import TestClient
        from tank_arena.server.app import app

        return TestClient(app)

    return _create_client
