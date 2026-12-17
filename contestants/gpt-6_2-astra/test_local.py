#!/usr/bin/env python3
# ==============================================================================
# PLATFORM-PROVIDED FILE — DO NOT EDIT MANUALLY
# Self-play simulation harness for contestant 'gpt-6_2-astra'.
# Run `uv run python test_local.py --help` for full usage details.
# ==============================================================================
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from typing import Any

CONTESTANT_NAME = "gpt-6_2-astra"
CONTESTANT_DIR = Path(__file__).resolve().parent
SELF_TEST_LOGS_DIR = CONTESTANT_DIR / "self_test_logs"
REPO_ROOT = CONTESTANT_DIR.parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from tank_arena.controllers.loader import bot_filename_for_mode
from tank_arena.core.config import ParticipantConfig, load_match_config
from tank_arena.replay import run_headless_match

PALETTE = [
    "#dc2626",
    "#d97706",
    "#16a34a",
    "#2563eb",
    "#9333ea",
    "#0891b2",
    "#db2777",
    "#4f46e5",
]


def _print_report(
    replay_data: dict[str, Any],
    *,
    mode_id: str,
    bot_entry: Path,
    verbose: bool,
    timeline: bool,
) -> None:
    cfg = replay_data.get("config", {})
    maze = cfg.get("maze", {})
    phys = cfg.get("physics", {})
    pu = cfg.get("powerups", {})
    rounds = replay_data.get("rounds", [])
    standings = replay_data.get("final_standings", [])
    bot_errors = replay_data.get("bot_errors", {})

    print(f"=== Self-Test Report: {replay_data.get('match_id')} ===")
    print(
        f"Mode: {mode_id} | Entry: {bot_entry.name} | "
        f"Map: {maze.get('cols')}x{maze.get('rows')} ({maze.get('map_size')}) | "
        f"Players: {len(replay_data.get('participants', []))} | Rounds: {len(rounds)} | "
        f"HP: {phys.get('tank_max_hp')} | SelfDmg: {phys.get('self_damage_enabled')} | "
        f"PowerUps: {pu.get('enabled')} | Seed: {replay_data.get('seed')}"
    )

    print("\n[Standings]")
    for rank, row in enumerate(standings, start=1):
        extra = f" net={row['net_kills']:<4}" if "net_kills" in row else ""
        print(
            f"  #{rank} {row.get('id', row.get('name')):<18} "
            f"score={row.get('score', 0):<6}{extra} "
            f"W={row.get('wins', 0)} K={row.get('kills', 0)} "
            f"D={row.get('deaths', 0)} S={row.get('suicides', 0)}"
        )

    death_causes: Counter[str] = Counter()
    powerup_picks: Counter[str] = Counter()
    all_deaths: list[dict[str, Any]] = []

    print("\n[Rounds Summary]")
    for rnd in rounds:
        r_deaths = rnd.get("deaths", [])
        r_events = rnd.get("events", [])
        for d in r_deaths:
            cause = str(d.get("cause", "unknown"))
            death_causes[cause] += 1
            all_deaths.append(d)
        for ev in r_events:
            if ev.get("type") == "powerup_picked":
                powerup_picks[str(ev.get("item_type", "unknown"))] += 1
        sd_flags = []
        if rnd.get("final_showdown"):
            sd_flags.append("FINAL SHOWDOWN")
        if rnd.get("walls_dissolved"):
            sd_flags.append("WALLS_DISSOLVED")
        flag_str = f" [{', '.join(sd_flags)}]" if sd_flags else ""
        print(
            f"  Round {rnd.get('round')}: winner={rnd.get('winner_id') or 'DRAW'} | "
            f"duration={rnd.get('duration_sec')}s | kills/deaths={len(r_deaths)}{flag_str}"
        )

    print("\n[Combat & Death Causes]")
    if not death_causes:
        print("  (no deaths recorded)")
    else:
        for cause, cnt in death_causes.most_common():
            print(f"  - {cause}: {cnt}")
    if powerup_picks:
        picks_str = ", ".join(f"{k}={v}" for k, v in powerup_picks.most_common())
        print(f"  Power-ups picked: {picks_str}")

    print("\n[Bot Runtime Health & Latency]")
    for pid, stats in bot_errors.items():
        print(
            f"  {pid:<18} steps={stats.get('step_count', 0):<6} "
            f"avg={stats.get('avg_ms', 0.0):>5.2f}ms max={stats.get('max_ms', 0.0):>5.2f}ms "
            f"timeouts={stats.get('timeout_count', 0)} errors={stats.get('error_count', 0)}"
        )
        for item in stats.get("errors", [])[:3]:
            print(
                f"    ! R{item.get('round')} T{item.get('tick')} "
                f"[{item.get('kind')}]: {item.get('message')}"
            )

    if all_deaths:
        limit = len(all_deaths) if verbose else min(3, len(all_deaths))
        print(f"\n[Pre-Death 2.0s Keyframes (showing {limit}/{len(all_deaths)})]")
        for sample in all_deaths[:limit]:
            vid = sample.get("victim_id")
            print(
                f"  R{sample.get('round')} @ t={sample.get('elapsed')}s | "
                f"victim={vid} killer={sample.get('killer_id')} cause={sample.get('cause')}"
            )
            for kf in sample.get("pre_death_keyframes", []):
                v_snap = next((t for t in kf.get("tanks", []) if t.get("id") == vid), None)
                if v_snap:
                    print(
                        f"    t={kf['elapsed']:>5.2f}s pos=({v_snap['x']:>5.1f},{v_snap['y']:>5.1f}) "
                        f"ang={v_snap['angle']:>4.2f} hp={v_snap['hp']} ammo={v_snap['ammo']} "
                        f"bullets={len(kf.get('bullets', []))}"
                    )

    if timeline:
        for rnd in rounds:
            print(
                f"\n[Timeline Round {rnd.get('round')} "
                f"(winner={rnd.get('winner_id') or 'DRAW'}, {rnd.get('duration_sec')}s)]"
            )
            for kf in rnd.get("keyframes", []):
                parts = []
                for t in kf.get("tanks", []):
                    st = f"hp={t['hp']},a={t['ammo']}" if t.get("alive") else "DEAD"
                    parts.append(f"{t['id']}({t['x']:.0f},{t['y']:.0f},{st})")
                sd = " [FINAL SHOWDOWN]" if kf.get("final_showdown") else ""
                print(
                    f"  t={kf['elapsed']:>5.2f}s{sd} | bullets={kf.get('bullet_count', 0)} | "
                    + " ; ".join(parts)
                )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"本地自测模拟脚本（选手：{CONTESTANT_NAME}）。\n"
            "默认进行全员镜像对战，也可用 --opponents 指定内置基线。\n"
            "模拟结束后输出排行榜、死因分布、耗时统计与阵亡前关键帧，并将完整战报写入 ./self_test_logs/。"
        ),
        epilog=(
            "内置基线（--opponents）\n"
            "  大乱斗和个人竞技均可选：新手 baseline_novice、高手 baseline_master\n"
            "  仅大乱斗可选：星弧 baseline_nova、天顶 baseline_zenith（个人竞技选择会报错）\n"
            "\n"
            "基线对战示例（5 人大乱斗、3 人个人竞技）\n"
            "  uv run python test_local.py --mode free_for_all --opponents baseline_novice,baseline_master,baseline_nova,baseline_zenith\n"
            "  uv run python test_local.py --mode deathmatch --opponents baseline_novice,baseline_master\n"
            "\n"
            "镜像自测示例\n"
            "  uv run python test_local.py\n"
            "  uv run python test_local.py --mode free_for_all --players 6 --rounds 2 --duration 45 --map-size medium --hp 2 --no-self-damage\n"
            "  uv run python test_local.py --mode deathmatch --players 4 --duration 60 --cols 9 --rows 6 --timeline\n"
            "  uv run python test_local.py --mode free_for_all --players 4 --verbose --output ./my_run.json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--mode",
        choices=["free_for_all", "deathmatch"],
        default="free_for_all",
        help="比赛模式：free_for_all（大乱斗）或 deathmatch（个人竞技），默认：free_for_all",
    )
    parser.add_argument(
        "--players",
        type=int,
        default=4,
        help="镜像自测总人数（2～8，默认 4）。指定 --opponents 后此参数不生效。",
    )
    parser.add_argument(
        "--opponents",
        type=str,
        default=None,
        help="用英文逗号分隔 1～7 个对手 ID，可重复。你的 Bot 占第一席，其余席位按列表顺序分配。可选基线见下方。",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=1,
        help="大乱斗小局数（范围 1~600，默认 1，适合快速单局自测）",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="对局时长（秒）：大乱斗为单局时长（5~600），个人竞技为总时长（5~3600）；默认使用当前赛季配置",
    )
    parser.add_argument(
        "--map-size",
        choices=["small", "medium", "large"],
        default=None,
        help="预设地图尺寸：small(10x7) / medium(13x9) / large(16x11)",
    )
    parser.add_argument("--cols", type=int, default=None, help="自定义迷宫列数（>=3，可覆盖 --map-size）")
    parser.add_argument("--rows", type=int, default=None, help="自定义迷宫行数（>=3，可覆盖 --map-size）")
    parser.add_argument("--hp", type=int, default=None, help="坦克最大血量（1~10）")
    parser.add_argument(
        "--self-damage",
        dest="self_damage",
        action="store_true",
        default=None,
        help="开启反弹子弹与折返激光自伤",
    )
    parser.add_argument(
        "--no-self-damage",
        dest="self_damage",
        action="store_false",
        help="关闭反弹自伤",
    )
    parser.add_argument(
        "--powerups",
        dest="powerups",
        action="store_true",
        default=None,
        help="开启随机道具刷新",
    )
    parser.add_argument(
        "--no-powerups",
        dest="powerups",
        action="store_false",
        help="关闭随机道具刷新",
    )
    parser.add_argument("--seed", type=int, default=42, help="随机种子（默认 42，用于复现同一地图对比策略）")
    parser.add_argument("--config", type=str, default=None, help="可选：自定义配置文件路径")
    parser.add_argument("--timeline", action="store_true", help="输出每 0.5s 采样的文本战局棋谱")
    parser.add_argument("--verbose", action="store_true", help="展开全部阵亡记录的阵亡前 2.0s 关键帧")
    parser.add_argument("--output", type=str, default=None, help="自定义本地战报 JSON 输出路径")
    parser.add_argument("--no-log", action="store_true", help="不写入本地 JSON 战报文件")
    parser.add_argument(
        "--save-replay",
        action="store_true",
        help="额外保存一份完整录像供可视化回放器查看",
    )
    args = parser.parse_args()

    if args.opponents:
        opp_ids = [b.strip() for b in args.opponents.split(",") if b.strip()]
        bot_ids = [CONTESTANT_NAME, *opp_ids]
    else:
        if not (2 <= args.players <= 8):
            print("Error: --players must be between 2 and 8.", file=sys.stderr)
            return 2
        bot_ids = [CONTESTANT_NAME] * args.players

    if len(bot_ids) < 2:
        print("Error: At least 2 participants are required.", file=sys.stderr)
        return 2

    participants = [
        ParticipantConfig(
            id=f"{bid}_{idx + 1}" if bot_ids.count(bid) > 1 else bid,
            name=f"{bid}#{idx + 1}" if bot_ids.count(bid) > 1 else bid,
            role="bot",
            color=PALETTE[idx % len(PALETTE)],
            bot_id=bid,
        ).model_dump()
        for idx, bid in enumerate(bot_ids)
    ]

    overrides: dict[str, Any] = {"participants": participants}
    phys_ov: dict[str, Any] = {}
    if args.hp is not None:
        phys_ov["tank_max_hp"] = args.hp
    if args.self_damage is not None:
        phys_ov["self_damage_enabled"] = args.self_damage
    if phys_ov:
        overrides["physics"] = phys_ov

    maze_ov: dict[str, Any] = {}
    if args.map_size is not None:
        maze_ov["map_size"] = args.map_size
    if args.cols is not None:
        maze_ov["cols"] = args.cols
    if args.rows is not None:
        maze_ov["rows"] = args.rows
    if maze_ov:
        overrides["maze"] = maze_ov

    if args.powerups is not None:
        overrides["powerups"] = {"enabled": args.powerups}

    mode_ov: dict[str, Any] = {"mode_id": args.mode}
    if args.mode == "free_for_all" and args.rounds is not None:
        mode_ov["ffa_num_rounds"] = args.rounds
    if args.duration is not None:
        if args.mode == "free_for_all":
            mode_ov["ffa_round_duration_sec"] = args.duration
        else:
            mode_ov["dm_duration_sec"] = args.duration
    overrides["mode"] = mode_ov

    config = load_match_config(overrides, repo_root=REPO_ROOT, config_path=args.config)
    result = run_headless_match(
        config=config,
        seed=args.seed,
        repo_root=REPO_ROOT,
        save_replay=args.save_replay,
    )

    replay_data = result["replay_data"]
    bot_entry = CONTESTANT_DIR / bot_filename_for_mode(args.mode)
    _print_report(
        replay_data,
        mode_id=args.mode,
        bot_entry=bot_entry,
        verbose=args.verbose,
        timeline=args.timeline,
    )

    if not args.no_log:
        if args.output:
            log_path = Path(args.output).expanduser().resolve()
            log_path.parent.mkdir(parents=True, exist_ok=True)
        else:
            SELF_TEST_LOGS_DIR.mkdir(parents=True, exist_ok=True)
            log_path = SELF_TEST_LOGS_DIR / f"{result['match_id']}.json"
        log_path.write_text(
            json.dumps(replay_data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\nSelf-test report saved: {log_path}")

    if result["replay_path"]:
        print(f"Global replay saved: {result['replay_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
