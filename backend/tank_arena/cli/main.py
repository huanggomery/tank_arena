from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
from typing import Any

from tank_arena.cli.scaffold import (
    CONTESTANT_TYPES,
    MANAGED_FILES,
    RL_MANAGED_FILES,
    RL_USER_STARTER_FILES,
    USER_STARTER_FILES,
    init_contestant,
    sync_contestants,
)
from tank_arena.controllers import find_repo_root
from tank_arena.core.config import CONFIG_ENV_VAR, ParticipantConfig, load_match_config
from tank_arena.replay import run_headless_match

PALETTE = ["#dc2626", "#d97706", "#16a34a", "#2563eb", "#9333ea", "#0891b2"]


def _cmd_init_contestant(args: argparse.Namespace) -> int:
    root = find_repo_root(Path(args.repo_root) if args.repo_root else None)
    contestant_type = args.type
    target = init_contestant(
        args.name,
        repo_root=root,
        force=args.force,
        config_path=args.config,
        contestant_type=contestant_type,
    )
    starter_files = RL_USER_STARTER_FILES if contestant_type == "rl" else USER_STARTER_FILES
    managed_files = RL_MANAGED_FILES if contestant_type == "rl" else MANAGED_FILES
    print(f"Initialized {contestant_type} contestant workspace: {target}")
    print(f"Strategy files (yours):   {', '.join(starter_files)}")
    print(f"Managed files (synced):   {', '.join(managed_files)}")
    return 0


def _cmd_sync_contestants(args: argparse.Namespace) -> int:
    root = find_repo_root(Path(args.repo_root) if args.repo_root else None)
    names = [n.strip() for n in args.names.split(",") if n.strip()] if args.names else None
    results = sync_contestants(
        repo_root=root,
        names=names,
        config_path=args.config,
        dry_run=args.dry_run,
    )
    if not results:
        print("No contestant directories found under contestants/.")
        return 0
    action = "Would sync" if args.dry_run else "Synced"
    for item in results:
        print(f"{action} '{item['name']}': {', '.join(item['updated_files'])}")
        if item["missing_mode_files"]:
            print(
                f"  Warning: '{item['name']}' is missing required mode files: "
                f"{', '.join(item['missing_mode_files'])}"
            )
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    root = find_repo_root(Path(args.repo_root) if args.repo_root else None)
    bot_ids = [b.strip() for b in args.bots.split(",") if b.strip()]
    if len(bot_ids) < 2:
        print("Error: --bots requires at least 2 comma-separated bot IDs.", file=sys.stderr)
        return 2

    participants = [
        ParticipantConfig(
            id=f"{bid}_{idx + 1}" if bot_ids.count(bid) > 1 else bid,
            name=bid,
            role="bot",
            color=PALETTE[idx % len(PALETTE)],
            bot_id=bid,
        )
        for idx, bid in enumerate(bot_ids)
    ]

    overrides: dict[str, Any] = {
        "participants": [p.model_dump() for p in participants],
    }
    if args.hp is not None:
        overrides["physics"] = {"tank_max_hp": args.hp}
    if args.map_size is not None:
        overrides["maze"] = {"map_size": args.map_size}
    mode_overrides: dict[str, Any] = {}
    if args.mode is not None:
        mode_overrides["mode_id"] = args.mode
    if args.rounds is not None:
        mode_overrides["ffa_num_rounds"] = args.rounds
    if args.duration is not None:
        mode_overrides["ffa_round_duration_sec"] = args.duration
        mode_overrides["dm_duration_sec"] = args.duration
    if mode_overrides:
        overrides["mode"] = mode_overrides

    config = load_match_config(overrides, repo_root=root, config_path=args.config)

    result = run_headless_match(
        config=config,
        seed=args.seed,
        repo_root=root,
        save_replay=not args.no_save,
    )
    print(f"Match {result['match_id']} finished ({result['rounds_played']} rounds).")
    for idx, row in enumerate(result["standings"], start=1):
        print(
            f"  #{idx} {row['name']:<18} score={row.get('score', 0):<6} "
            f"W={row.get('wins', 0)} K={row.get('kills', 0)} D={row.get('deaths', 0)} S={row.get('suicides', 0)}"
        )
    if result["replay_path"]:
        print(f"Replay saved: {result['replay_path']}")
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    if args.config:
        os.environ[CONFIG_ENV_VAR] = str(Path(args.config).expanduser().resolve())

    uvicorn.run(
        "tank_arena.server.app:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        access_log=not args.no_access_log,
        log_level=args.log_level,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="arena-cli", description="Tank Arena CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser(
        "init-contestant",
        help="Create an isolated dual-mode contestant workspace under contestants/<name>",
    )
    p_init.add_argument("name", help="Contestant name (e.g. claude_bot)")
    p_init.add_argument(
        "--type",
        choices=list(CONTESTANT_TYPES),
        default="standard",
        help="Contestant template type: standard (default) or rl (reinforcement learning)",
    )
    p_init.add_argument("--force", action="store_true", help="Overwrite if directory exists")
    p_init.add_argument("--repo-root", default=None, help="Override repository root path")
    p_init.add_argument("--config", default=None, help="Override game_config.toml path")
    p_init.set_defaults(func=_cmd_init_contestant)

    p_sync = sub.add_parser(
        "sync-contestants",
        help="Sync managed files (SDK_SPEC.md, game_params.py, arena_physics.py, test_local.py, review_matches.py) from game_config.toml",
    )
    p_sync.add_argument(
        "--names",
        default=None,
        help="Optional comma-separated contestant names to sync (default: all)",
    )
    p_sync.add_argument("--config", default=None, help="Override game_config.toml path")
    p_sync.add_argument("--repo-root", default=None, help="Override repository root path")
    p_sync.add_argument("--dry-run", action="store_true", help="Preview updates without writing files")
    p_sync.set_defaults(func=_cmd_sync_contestants)

    p_run = sub.add_parser("run", help="Run a headless match and write replay JSON")
    p_run.add_argument("--mode", choices=["free_for_all", "deathmatch"], default=None)
    p_run.add_argument("--map-size", choices=["small", "medium", "large"], default=None)
    p_run.add_argument("--rounds", type=int, default=None)
    p_run.add_argument("--duration", type=float, default=None)
    p_run.add_argument("--hp", type=int, default=None)
    p_run.add_argument("--seed", type=int, default=42)
    p_run.add_argument("--bots", default="baseline_novice,baseline_expert,baseline_master")
    p_run.add_argument("--no-save", action="store_true")
    p_run.add_argument("--repo-root", default=None)
    p_run.add_argument("--config", default=None, help="Override game_config.toml path")
    p_run.set_defaults(func=_cmd_run)

    p_serve = sub.add_parser("serve", help="Start FastAPI real-time server")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument("--reload", action="store_true")
    p_serve.add_argument("--no-access-log", action="store_true", help="Disable HTTP access logs")
    p_serve.add_argument(
        "--log-level",
        choices=["critical", "error", "warning", "info", "debug"],
        default="info",
    )
    p_serve.add_argument("--config", default=None, help="Override game_config.toml path")
    p_serve.set_defaults(func=_cmd_serve)

    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
