from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import redirect_stdout
import io
from pathlib import Path
import subprocess
import sys

import pytest

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
BACKEND_DIR = REPO_ROOT / "backend"

for _p in (str(E2E_DIR), str(BACKEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

FEATURE_TARGETS: list[tuple[str, str]] = [
    ("F1", "Git & Workspace Hygiene"),
    ("F2", "Bot SDK Contracts (tank_arena_sdk)"),
    ("F3", "60 Hz Core Config, Types & RL Boundary"),
    ("F4", "Tactical Loop Maze Generator & BFS"),
    ("F5", "Tank Movement & Wall Sliding"),
    ("F6", "Swept Segment CCD & Laser Raycast"),
    ("F7", "Ammo, Cooldown & Self-Damage Rules"),
    ("F8", "Configurable HP & Hit Feedback"),
    ("F9", "Pluggable Power-Up System"),
    ("F10", "rapid_fire (weapon)"),
    ("F11", "shield (buff)"),
    ("F12", "laser (weapon)"),
    ("F13", "Pluggable Mode Registry & Hooks"),
    ("F14", "deathmatch Mode"),
    ("F15", "free_for_all Mode & Scoring"),
    ("F16", "BFS Connected Poison Flood"),
    ("F17", "FINAL SHOWDOWN Wall Dissolution"),
    ("F18", "Deterministic SimulationCore & Replay"),
    ("F19", "Public Baseline Bots"),
    ("F20", "Bot Discovery, Hot-Reload & 15 ms Guard"),
    ("F21", "arena-cli & Contestant Toolkit"),
    ("F22", "FastAPI + WebSocket Backend"),
    ("F23", "One-Screen Web Canvas Frontend"),
]

TIER_TARGETS: dict[str, int] = {
    "tier1": 115,
    "tier2": 115,
    "tier3": 23,
    "tier4": 12,
}


def _normalize_feature_id(raw: object) -> str | None:
    text = str(raw).strip().upper()
    if not text:
        return None
    if text.startswith("F") and text[1:].isdigit():
        return f"F{int(text[1:])}"
    if text.isdigit():
        return f"F{int(text)}"
    return text


class SummaryPlugin:
    def __init__(self) -> None:
        self.total_collected = 0
        self.tier_counts: dict[str, int] = {
            "tier1": 0,
            "tier2": 0,
            "tier3": 0,
            "tier4": 0,
        }
        self.feature_tier_counts: dict[str, dict[str, int]] = defaultdict(
            lambda: {"tier1": 0, "tier2": 0, "tier3": 0, "tier4": 0, "total": 0}
        )

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        self.total_collected = 0
        for tier in self.tier_counts:
            self.tier_counts[tier] = 0
        self.feature_tier_counts.clear()

        items = session.items
        self.total_collected = len(items)
        for item in items:
            item_tiers = [
                tier
                for tier in ("tier1", "tier2", "tier3", "tier4")
                if item.get_closest_marker(tier) is not None
            ]
            for tier in item_tiers:
                self.tier_counts[tier] += 1

            seen_features: set[str] = set()
            for marker in item.iter_markers(name="feature"):
                for arg in marker.args:
                    fid = _normalize_feature_id(arg)
                    if fid:
                        seen_features.add(fid)

            for fid in seen_features:
                bucket = self.feature_tier_counts[fid]
                bucket["total"] += 1
                for tier in item_tiers:
                    bucket[tier] += 1


def _run_summary(pytest_args: list[str]) -> int:
    plugin = SummaryPlugin()
    capture = io.StringIO()
    collect_cmd = [str(E2E_DIR), "--collect-only", "-q", *pytest_args]
    with redirect_stdout(capture):
        rc = pytest.main(collect_cmd, plugins=[plugin])

    if rc not in (0, 5):
        sys.stdout.write(capture.getvalue())
        return int(rc)

    print("E2E Test Collection Summary (TEST_INFRA.md Targets)")
    print("=" * 72)
    print(f"{'Tier':<10} {'Collected':>10} {'Target':>10} {'Status':>12}")
    print("-" * 72)
    for tier, target in TIER_TARGETS.items():
        count = plugin.tier_counts[tier]
        status = "MET" if count >= target else f"PENDING ({count}/{target})"
        print(f"{tier:<10} {count:>10} {f'>={target}':>10} {status:>12}")
    total_target = sum(TIER_TARGETS.values())
    total_status = (
        "MET"
        if plugin.total_collected >= total_target
        else f"PENDING ({plugin.total_collected}/{total_target})"
    )
    print("-" * 72)
    print(f"{'TOTAL':<10} {plugin.total_collected:>10} {f'>={total_target}':>10} {total_status:>12}")
    print()
    print(f"{'Feature':<8} {'Description':<40} {'T1':>4} {'T2':>4} {'T3':>4} {'T4':>4} {'All':>5}")
    print("-" * 72)
    for fid, desc in FEATURE_TARGETS:
        counts = plugin.feature_tier_counts[fid]
        short_desc = desc if len(desc) <= 39 else desc[:36] + "..."
        print(
            f"{fid:<8} {short_desc:<40} "
            f"{counts['tier1']:>4} {counts['tier2']:>4} "
            f"{counts['tier3']:>4} {counts['tier4']:>4} {counts['total']:>5}"
        )
    return 0


def _build_pytest_args(tier: str, extra_args: list[str]) -> list[str]:
    if tier == "all":
        return list(extra_args)

    tier_expr = f"tier{tier}"
    filtered_args: list[str] = []
    user_marker_exprs: list[str] = []
    i = 0
    while i < len(extra_args):
        arg = extra_args[i]
        if arg == "-m":
            if i + 1 < len(extra_args):
                user_marker_exprs.append(extra_args[i + 1])
                i += 2
                continue
            filtered_args.append(arg)
        elif arg.startswith("-m="):
            user_marker_exprs.append(arg[3:])
        elif arg.startswith("-m") and len(arg) > 2:
            user_marker_exprs.append(arg[2:])
        else:
            filtered_args.append(arg)
        i += 1

    non_empty = [expr for expr in user_marker_exprs if expr.strip()]
    if non_empty:
        if len(non_empty) == 1:
            marker_expr = f"{tier_expr} and ({non_empty[0]})"
        else:
            combined_user = " and ".join(f"({expr})" for expr in non_empty)
            marker_expr = f"{tier_expr} and ({combined_user})"
    else:
        marker_expr = tier_expr

    filtered_args.extend(["-m", marker_expr])
    return filtered_args


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Unified opaque-box E2E test runner for Tank Arena"
    )
    parser.add_argument(
        "--tier",
        choices=["1", "2", "3", "4", "all"],
        default="all",
        help="Select E2E test tier to collect or run (default: all)",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="Collect tests via pytest and print per-tier / per-feature coverage summary",
    )
    args, extra_args = parser.parse_known_args(argv)

    if extra_args and extra_args[0] == "--":
        extra_args = extra_args[1:]

    pytest_args = _build_pytest_args(args.tier, extra_args)

    if args.summary:
        return _run_summary(pytest_args)

    cmd = [sys.executable, "-m", "pytest", str(E2E_DIR), *pytest_args]
    proc = subprocess.run(cmd, cwd=str(REPO_ROOT), check=False)
    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
