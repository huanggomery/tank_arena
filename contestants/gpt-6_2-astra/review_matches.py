#!/usr/bin/env python3
# ==============================================================================
# PLATFORM-PROVIDED FILE — DO NOT EDIT MANUALLY
# Match review & diagnostics tool for contestant 'gpt-6_2-astra'.
# Run `uv run python review_matches.py --help` for full usage details.
# ==============================================================================
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
from typing import Any

CONTESTANT_NAME = "gpt-6_2-astra"
CONTESTANT_DIR = Path(__file__).resolve().parent
SELF_TEST_LOGS_DIR = CONTESTANT_DIR / "self_test_logs"
REPO_ROOT = CONTESTANT_DIR.parents[1]
REPLAYS_DIR = REPO_ROOT / "replays"


def _my_participant_ids(data: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    for p in data.get("participants", []):
        if p.get("bot_id") == CONTESTANT_NAME or p.get("id") == CONTESTANT_NAME:
            ids.append(str(p["id"]))
    return ids


def _load_my_matches(source: str) -> list[tuple[str, Path, dict[str, Any]]]:
    candidates: list[tuple[str, Path]] = []
    if source in ("all", "self_test") and SELF_TEST_LOGS_DIR.is_dir():
        for p in SELF_TEST_LOGS_DIR.glob("*.json"):
            candidates.append(("self_test", p))
    if source in ("all", "replays") and REPLAYS_DIR.is_dir():
        for p in REPLAYS_DIR.glob("*.replay.json"):
            candidates.append(("replay", p))

    candidates.sort(key=lambda item: item[1].stat().st_mtime, reverse=True)
    matches: list[tuple[str, Path, dict[str, Any]]] = []
    for tag, path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if _my_participant_ids(data):
            matches.append((tag, path, data))
    return matches


def _print_list(matches: list[tuple[str, Path, dict[str, Any]]]) -> None:
    if not matches:
        print(f"No matches found for contestant '{CONTESTANT_NAME}'.")
        return
    print(f"=== Matches for {CONTESTANT_NAME} ({len(matches)} total) ===")
    for tag, _, data in matches:
        my_ids = set(_my_participant_ids(data))
        standings = data.get("final_standings", [])
        best_rank = next((i + 1 for i, s in enumerate(standings) if s.get("id") in my_ids), "-")
        my_rows = [s for s in standings if s.get("id") in my_ids]
        tot_w = sum(int(r.get("wins", 0)) for r in my_rows)
        tot_k = sum(int(r.get("kills", 0)) for r in my_rows)
        tot_d = sum(int(r.get("deaths", 0)) for r in my_rows)
        tot_s = sum(int(r.get("suicides", 0)) for r in my_rows)
        bot_err = data.get("bot_errors", {})
        timeouts = sum(int(bot_err.get(pid, {}).get("timeout_count", 0)) for pid in my_ids)
        errs = sum(int(bot_err.get(pid, {}).get("error_count", 0)) for pid in my_ids)
        print(
            f"  [{tag:<9}] {data.get('match_id')} | mode={data.get('mode_id')} | "
            f"seats={len(my_ids)} | rounds={len(data.get('rounds', []))} | "
            f"best=#{best_rank} W={tot_w} K={tot_k} D={tot_d} S={tot_s} "
            f"timeouts={timeouts} errs={errs}"
        )


def _print_match_report(data: dict[str, Any]) -> None:
    my_ids = set(_my_participant_ids(data))
    print(
        f"=== Match Review: {data.get('match_id')} "
        f"(mode={data.get('mode_id')}, rounds={len(data.get('rounds', []))}) ==="
    )
    print("\n[Standings]")
    for idx, row in enumerate(data.get("final_standings", []), start=1):
        marker = " <-- YOU" if row.get("id") in my_ids else ""
        print(
            f"  #{idx} {row.get('id', row.get('name')):<18} score={row.get('score', 0):<6} "
            f"W={row.get('wins', 0)} K={row.get('kills', 0)} "
            f"D={row.get('deaths', 0)} S={row.get('suicides', 0)}{marker}"
        )

    kills_vs: Counter[str] = Counter()
    deaths_by: Counter[str] = Counter()
    death_causes: Counter[str] = Counter()
    my_deaths: list[dict[str, Any]] = []

    for rnd in data.get("rounds", []):
        for d in rnd.get("deaths", []):
            vid = str(d.get("victim_id", ""))
            kid = d.get("killer_id")
            if kid in my_ids and vid != kid:
                kills_vs[vid] += 1
            if vid in my_ids:
                cause = str(d.get("cause", "unknown"))
                if d.get("final_showdown") and cause not in ("poison", "self_ricochet"):
                    cause = f"{cause} (final_showdown)"
                death_causes[cause] += 1
                deaths_by[str(kid or "environment")] += 1
                my_deaths.append(d)

    print("\n[Matchup Matrix]")
    opponents = sorted(set(kills_vs.keys()) | set(deaths_by.keys()))
    if not opponents:
        print("  (no combat exchanges recorded)")
    else:
        for opp in opponents:
            print(f"  vs {opp:<18}: kills={kills_vs[opp]}, deaths={deaths_by[opp]}")

    print("\n[Death Diagnosis]")
    if not death_causes:
        print("  0 deaths!")
    else:
        for cause, cnt in death_causes.most_common():
            print(f"  - {cause}: {cnt}")

    print("\n[Bot Health]")
    bot_errors = data.get("bot_errors", {})
    for pid in sorted(my_ids):
        err = bot_errors.get(pid, {})
        print(
            f"  {pid:<18} avg={err.get('avg_ms', 0.0):>5.2f}ms max={err.get('max_ms', 0.0):>5.2f}ms "
            f"timeouts={err.get('timeout_count', 0)} errors={err.get('error_count', 0)}"
        )
        for item in err.get("errors", [])[:5]:
            print(
                f"    ! R{item.get('round')} T{item.get('tick')} "
                f"[{item.get('kind')}]: {item.get('message')}"
            )

    if my_deaths:
        print("\n[Pre-Death 2.0s Keyframes (up to 3 sample deaths)]")
        for sample in my_deaths[:3]:
            vid = sample.get("victim_id")
            print(
                f"  Death R{sample.get('round')} @ t={sample.get('elapsed')}s "
                f"victim={vid} by={sample.get('killer_id')} cause={sample.get('cause')}"
            )
            for kf in sample.get("pre_death_keyframes", []):
                me_snap = next((t for t in kf.get("tanks", []) if t.get("id") == vid), None)
                if me_snap:
                    print(
                        f"    t={kf['elapsed']:>5.2f}s pos=({me_snap['x']:>5.1f},{me_snap['y']:>5.1f}) "
                        f"ang={me_snap['angle']:>4.2f} hp={me_snap['hp']} ammo={me_snap['ammo']} "
                        f"bullets={len(kf.get('bullets', []))}"
                    )


def _print_timeline(data: dict[str, Any], round_num: int) -> None:
    rounds = data.get("rounds", [])
    target = next((r for r in rounds if r.get("round") == round_num), None)
    if target is None:
        print(f"Round {round_num} not found (available: 1..{len(rounds)})")
        return
    print(
        f"=== Timeline: {data.get('match_id')} Round {round_num} "
        f"(winner={target.get('winner_id')}, duration={target.get('duration_sec')}s) ==="
    )
    for kf in target.get("keyframes", []):
        tank_parts = []
        for t in kf.get("tanks", []):
            state = f"hp={t['hp']},a={t['ammo']}" if t.get("alive") else "DEAD"
            tank_parts.append(f"{t['id']}({t['x']:.0f},{t['y']:.0f},{state})")
        sd_tag = " [FINAL SHOWDOWN]" if kf.get("final_showdown") else ""
        print(
            f"  t={kf['elapsed']:>5.2f}s{sd_tag} | bullets={kf.get('bullet_count', 0)} | "
            + " ; ".join(tank_parts)
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"战报复盘与诊断工具（选手：{CONTESTANT_NAME}）。\n"
            "读取本地自测记录与已保存的对局回放，输出排行榜、对阵矩阵、死因分布、步耗时与阵亡前关键帧。"
        ),
        epilog=(
            "常用示例:\n"
            "  uv run python review_matches.py --list\n"
            "  uv run python review_matches.py --latest\n"
            "  uv run python review_matches.py --latest --round 1 --timeline\n"
            "  uv run python review_matches.py --source self_test --match <match_id>"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--source",
        choices=["all", "self_test", "replays"],
        default="all",
        help="筛选战报来源：all（全部，默认）/ self_test（仅本地自测）/ replays（仅已存录像）",
    )
    parser.add_argument("--list", action="store_true", help="列出历史自测与比赛记录")
    parser.add_argument("--latest", action="store_true", help="查看最近一场完整复盘报告")
    parser.add_argument("--match", type=str, default=None, help="按 match_id 查看指定场次复盘")
    parser.add_argument("--round", type=int, default=None, help="指定小局编号（配合 --timeline 使用，默认 1）")
    parser.add_argument("--timeline", action="store_true", help="输出指定小局的 0.5s 文本战局棋谱")
    args = parser.parse_args()

    matches = _load_my_matches(args.source)
    if args.list or (not args.latest and not args.match):
        _print_list(matches)
        return 0

    selected: dict[str, Any] | None = None
    if args.match:
        selected = next((d for _, _, d in matches if d.get("match_id") == args.match), None)
    elif matches:
        selected = matches[0][2]

    if selected is None:
        print(f"No matching report found for contestant '{CONTESTANT_NAME}'.")
        return 1

    if args.timeline:
        _print_timeline(selected, args.round or 1)
    else:
        _print_match_report(selected)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
