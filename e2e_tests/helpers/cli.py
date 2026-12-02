from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import sys

E2E_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = E2E_DIR.parent
FRONTEND_DIR = REPO_ROOT / "frontend"


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str
    args: tuple[str, ...]

    @property
    def combined_output(self) -> str:
        return f"{self.stdout}\n{self.stderr}".strip()


def run_cmd(
    args: Sequence[str],
    cwd: Path | str | None = None,
    timeout: float = 30.0,
    env: Mapping[str, str] | None = None,
) -> CommandResult:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    proc = subprocess.run(
        list(args),
        cwd=str(cwd or REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
        env=merged_env,
        check=False,
    )
    return CommandResult(
        returncode=proc.returncode,
        stdout=proc.stdout,
        stderr=proc.stderr,
        args=tuple(str(a) for a in args),
    )


def run_git(
    *args: str,
    cwd: Path | str | None = None,
    timeout: float = 15.0,
) -> CommandResult:
    return run_cmd(["git", *args], cwd=cwd or REPO_ROOT, timeout=timeout)


def run_arena_cli(
    *args: str,
    cwd: Path | str | None = None,
    timeout: float = 60.0,
    env: Mapping[str, str] | None = None,
) -> CommandResult:
    venv_cli = Path(sys.executable).parent / "arena-cli"
    if venv_cli.exists() and os.access(venv_cli, os.X_OK):
        cmd = [str(venv_cli), *args]
    else:
        cmd = [sys.executable, "-m", "tank_arena.cli.main", *args]
    return run_cmd(cmd, cwd=cwd or REPO_ROOT, timeout=timeout, env=env)


def run_python_script(
    script_path: Path | str,
    *args: str,
    cwd: Path | str | None = None,
    timeout: float = 60.0,
    env: Mapping[str, str] | None = None,
) -> CommandResult:
    return run_cmd(
        [sys.executable, str(script_path), *args],
        cwd=cwd or REPO_ROOT,
        timeout=timeout,
        env=env,
    )


def run_frontend_cmd(
    *args: str,
    cwd: Path | str | None = None,
    timeout: float = 120.0,
    env: Mapping[str, str] | None = None,
) -> CommandResult:
    return run_cmd(list(args), cwd=cwd or FRONTEND_DIR, timeout=timeout, env=env)
