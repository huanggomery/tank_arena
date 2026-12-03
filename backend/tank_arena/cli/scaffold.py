from __future__ import annotations

from pathlib import Path
import re

VALID_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")


def _bot_py_template(name: str) -> str:
    class_name = "".join(part.capitalize() for part in re.split(r"[_-]+", name) if part) + "Bot"
    return f'''from __future__ import annotations

import math
from typing import Any

from tank_arena_sdk import Action, BaseBot, Observation


def _wrap_angle(angle: float) -> float:
    return (angle + math.pi) % math.tau - math.pi


class {class_name}(BaseBot):
    """Starter bot for contestant '{name}'."""

    name = "{name}"

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        self._cols = int(map_info.get("cols", 7))
        self._rows = int(map_info.get("rows", 5))
        self._cell_size = float(map_info.get("cell_size", 100.0))

    def act(self, obs: Observation) -> Action:
        me = obs.self_tank
        if not me.alive:
            return Action()

        cs = obs.map_info.cell_size
        my_cell = (
            max(0, min(obs.map_info.cols - 1, int(me.x // cs))),
            max(0, min(obs.map_info.rows - 1, int(me.y // cs))),
        )
        danger = set(obs.hazard_cells) | set(obs.warning_cells)
        if my_cell in danger:
            tx = (obs.safe_center[0] + 0.5) * cs
            ty = (obs.safe_center[1] + 0.5) * cs
            diff = _wrap_angle(math.atan2(ty - me.y, tx - me.x) - me.angle)
            turn = 1 if diff > 0.1 else (-1 if diff < -0.1 else 0)
            return Action(move=1 if abs(diff) < 1.2 else 0, turn=turn, fire=False)  # type: ignore[arg-type]

        enemies = [
            t for t in obs.tanks
            if t.alive and (t.team_id is None or t.team_id != me.team_id)
        ]
        if not enemies:
            return Action()

        target = min(enemies, key=lambda t: math.hypot(t.x - me.x, t.y - me.y))
        diff = _wrap_angle(math.atan2(target.y - me.y, target.x - me.x) - me.angle)
        turn = 1 if diff > 0.08 else (-1 if diff < -0.08 else 0)
        fire = abs(diff) < 0.2 and (me.ammo > 0 or me.active_weapon is not None)
        move = 1 if abs(diff) < 1.1 else 0
        return Action(move=move, turn=turn, fire=fire)  # type: ignore[arg-type]
'''


def _sdk_spec_md(name: str) -> str:
    return f'''# Tank Arena Bot SDK 规范（选手：`{name}`）

## 1. 接口约定
在当前目录的 `bot.py` 中实现 `BaseBot` 子类（保存后新开对局自动热重载）：

```python
from tank_arena_sdk import Action, BaseBot, Observation
```

- `on_round_start(map_info: dict, config: dict) -> None`：每小局开始时调用一次。
- `act(obs: Observation) -> Action`：每逻辑帧（60Hz）调用，单步硬超时上限 **15 ms**；超时或异常会被隔离并记录到回放日志中。

## 2. `Action` 字段
- `move`: `-1`（后退）| `0`（停）| `1`（前进）
- `turn`: `-1`（左转）| `0`（不转）| `1`（右转）
- `fire`: `bool`（尝试开火）
- `interact` / `skill`: 预留扩展字段

## 3. `Observation` 主要只读字段
- `obs.self_tank`: `id, team_id, x, y, angle, hp, max_hp, ammo, max_ammo, fire_cooldown, alive, invuln, invuln_timer, active_weapon, buffs`
- `obs.tanks`: 其他坦克列表（含位置、朝向、HP、武器、护盾等）
- `obs.bullets`: 在飞子弹列表（`id, x, y, vx, vy, bounces_left, age, owner_id`）
- `obs.powerups`: 地图待拾取道具列表（`id, item_type, slot, x, y`）
- `obs.walls`: 当前有效墙体线段（`Sudden Death` 内墙溶解后自动更新）
- `obs.hazard_cells` / `obs.warning_cells` / `obs.safe_center` / `obs.sudden_death`
- `obs.match`: `mode_id, round_index, total_rounds, elapsed, time_left, scores, tick`
- `obs.map_info`: `cols, rows, cell_size`

## 4. 核心规则摘要
- **移动**：前进 `150 px/s`，后退 `100 px/s`，转向 `3.4 rad/s`，固定步长 `1/60 s`。
- **弹药与反弹**：弹匣 `5` 发，开火冷却 `0.2 s`，独立后台逐发自动装填 `1.2 s/发`；子弹速度 `260 px/s`，寿命 `6.0 s` 或最多反弹 `6` 次；反弹后可自伤（可在赛前开关）。
- **道具系统**：
  - `rapid_fire`（`weapon`）：默认 `7.0 s`，1 颗弹药连射 5 发（间隔 `0.06 s`）。
  - `shield`（`buff`，可与武器共存）：抵挡 `3` 次子弹/激光攻击，持续 `7.0 s`，不免疫毒雾。
  - `laser`（`weapon`）：最多保留 `7.0 s`，下次开火瞬发折反射激光（默认最长 `12` 格、最多 `5` 次折反射、穿透、首段不自伤）。
- **大乱斗收官**：最后 `25 s` 开启 BFS 连通毒雾蔓延（预警 `2.5 s` -> 毒雾）；倒计时 `0:00.0` 时若仍有 ≥ 2 存活，强制进入不限时 `SUDDEN DEATH`（内墙闪烁 `2.0 s` 后全溶解直至仅剩 1 人）。

## 5. 本地自测与复盘命令
```bash
# 与公开基线 Bot 跑本地测试局并保存录像
python test_local.py --rounds 3 --mode free_for_all

# 列出历史参赛记录
python review_matches.py --list

# 查看最近一场比赛深度复盘（对阵矩阵、死因诊断、阵亡前 2s 关键帧）
python review_matches.py --latest

# 查看指定小局 0.5s 时间线棋谱
python review_matches.py --latest --round 1 --timeline
```
'''


def _test_local_py_template(name: str) -> str:
    return f'''#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path
import sys

CONTESTANT_NAME = "{name}"
REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from tank_arena.core.config import ParticipantConfig, load_match_config
from tank_arena.replay import run_headless_match


def main() -> int:
    parser = argparse.ArgumentParser(description=f"Local baseline test for {{CONTESTANT_NAME}}")
    parser.add_argument("--mode", choices=["free_for_all", "deathmatch"], default="free_for_all")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--duration", type=float, default=30.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--no-save", action="store_true", help="Do not write replay JSON")
    args = parser.parse_args()

    config = load_match_config(
        {{
            "mode": {{
                "mode_id": args.mode,
                "ffa_num_rounds": args.rounds,
                "ffa_round_duration_sec": args.duration,
                "dm_duration_sec": args.duration,
            }},
            "participants": [
                ParticipantConfig(id=CONTESTANT_NAME, name=CONTESTANT_NAME, role="bot", color="#dc2626", bot_id=CONTESTANT_NAME).model_dump(),
                ParticipantConfig(id="baseline_random", name="baseline_random", role="bot", color="#16a34a", bot_id="baseline_random").model_dump(),
                ParticipantConfig(id="baseline_greedy", name="baseline_greedy", role="bot", color="#2563eb", bot_id="baseline_greedy").model_dump(),
                ParticipantConfig(id="baseline_bounce", name="baseline_bounce", role="bot", color="#9333ea", bot_id="baseline_bounce").model_dump(),
            ],
        }},
        repo_root=REPO_ROOT,
    )

    result = run_headless_match(
        config=config,
        seed=args.seed,
        repo_root=REPO_ROOT,
        save_replay=not args.no_save,
    )

    print(f"=== Local Test Complete: {{result['match_id']}} ({{args.mode}}, {{result['rounds_played']}} rounds) ===")
    for rank, row in enumerate(result["standings"], start=1):
        print(
            f"  #{{rank}} {{row['name']:<18}} score={{row.get('score', 0):<6}} "
            f"W={{row.get('wins', 0)}} K={{row.get('kills', 0)}} D={{row.get('deaths', 0)}} S={{row.get('suicides', 0)}}"
        )
    my_err = result["bot_errors"].get(CONTESTANT_NAME, {{}})
    print(
        f"Bot diagnostics ({{CONTESTANT_NAME}}): "
        f"timeouts={{my_err.get('timeout_count', 0)}}, errors={{my_err.get('error_count', 0)}}"
    )
    if result["replay_path"]:
        print(f"Replay saved: {{result['replay_path']}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _review_matches_py_template(name: str) -> str:
    return f'''#!/usr/bin/env python3
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from typing import Any

CONTESTANT_NAME = "{name}"
REPO_ROOT = Path(__file__).resolve().parents[2]
REPLAYS_DIR = REPO_ROOT / "replays"


def _load_my_replays() -> list[tuple[Path, dict[str, Any]]]:
    if not REPLAYS_DIR.is_dir():
        return []
    matches: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted(REPLAYS_DIR.glob("*.replay.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        participants = data.get("participants", [])
        if any(p.get("bot_id") == CONTESTANT_NAME or p.get("id") == CONTESTANT_NAME or p.get("name") == CONTESTANT_NAME for p in participants):
            matches.append((path, data))
    return matches


def _find_my_id(data: dict[str, Any]) -> str:
    for p in data.get("participants", []):
        if p.get("bot_id") == CONTESTANT_NAME or p.get("id") == CONTESTANT_NAME or p.get("name") == CONTESTANT_NAME:
            return str(p["id"])
    return CONTESTANT_NAME


def _print_list(matches: list[tuple[Path, dict[str, Any]]]) -> None:
    if not matches:
        print(f"No replays found for contestant '{{CONTESTANT_NAME}}' in {{REPLAYS_DIR}}")
        return
    print(f"=== Matches for {{CONTESTANT_NAME}} ({{len(matches)}} total) ===")
    for _, data in matches:
        my_id = _find_my_id(data)
        standings = data.get("final_standings", [])
        rank = next((i + 1 for i, s in enumerate(standings) if s.get("id") == my_id), "-")
        me = next((s for s in standings if s.get("id") == my_id), {{}})
        err = data.get("bot_errors", {{}}).get(my_id, {{}})
        print(
            f"  {{data.get('match_id')}} | mode={{data.get('mode_id')}} | rounds={{len(data.get('rounds', []))}} | "
            f"rank=#{{rank}} score={{me.get('score', 0)}} W={{me.get('wins', 0)}} K={{me.get('kills', 0)}} "
            f"D={{me.get('deaths', 0)}} S={{me.get('suicides', 0)}} "
            f"timeouts={{err.get('timeout_count', 0)}} errs={{err.get('error_count', 0)}}"
        )


def _print_match_report(data: dict[str, Any]) -> None:
    my_id = _find_my_id(data)
    print(f"=== Match Review: {{data.get('match_id')}} (mode={{data.get('mode_id')}}, rounds={{len(data.get('rounds', []))}}) ===")
    print("\\n[Standings]")
    for idx, row in enumerate(data.get("final_standings", []), start=1):
        marker = " <-- YOU" if row.get("id") == my_id else ""
        print(
            f"  #{{idx}} {{row.get('name', row.get('id')):<16}} score={{row.get('score', 0):<6}} "
            f"W={{row.get('wins', 0)}} K={{row.get('kills', 0)}} D={{row.get('deaths', 0)}} S={{row.get('suicides', 0)}}{{marker}}"
        )

    # Matchup matrix & death diagnosis
    kills_vs: Counter[str] = Counter()
    deaths_by: Counter[str] = Counter()
    death_causes: Counter[str] = Counter()
    my_deaths: list[dict[str, Any]] = []

    for rnd in data.get("rounds", []):
        for d in rnd.get("deaths", []):
            vid = d.get("victim_id")
            kid = d.get("killer_id")
            if kid == my_id and vid != my_id:
                kills_vs[str(vid)] += 1
            if vid == my_id:
                cause = str(d.get("cause", "unknown"))
                if d.get("sudden_death") and cause not in ("poison", "self_ricochet"):
                    cause = f"{{cause}} (sudden_death)"
                death_causes[cause] += 1
                deaths_by[str(kid or "environment")] += 1
                my_deaths.append(d)

    print("\\n[Matchup Matrix (Kills / Deaths vs Opponents)]")
    opponents = sorted(set(kills_vs.keys()) | set(deaths_by.keys()))
    if not opponents:
        print("  (no combat exchanges recorded)")
    else:
        for opp in opponents:
            print(f"  vs {{opp:<16}}: kills={{kills_vs[opp]}}, deaths={{deaths_by[opp]}}")

    print("\\n[Death Diagnosis]")
    if not death_causes:
        print("  0 deaths!")
    else:
        for cause, cnt in death_causes.most_common():
            print(f"  - {{cause}}: {{cnt}}")

    err = data.get("bot_errors", {{}}).get(my_id, {{}})
    print(f"\\n[Bot Health] timeouts={{err.get('timeout_count', 0)}}, errors={{err.get('error_count', 0)}}")
    for item in err.get("errors", [])[:5]:
        print(f"  ! R{{item.get('round')}} T{{item.get('tick')}} [{{item.get('kind')}}]: {{item.get('message')}}")

    if my_deaths:
        print("\\n[Pre-Death 2.0s Keyframes (up to 3 sample deaths)]")
        for sample in my_deaths[:3]:
            print(
                f"  Death R{{sample.get('round')}} @ t={{sample.get('elapsed')}}s "
                f"by={{sample.get('killer_id')}} cause={{sample.get('cause')}}"
            )
            for kf in sample.get("pre_death_keyframes", []):
                me_snap = next((t for t in kf.get("tanks", []) if t.get("id") == my_id), None)
                if me_snap:
                    print(
                        f"    t={{kf['elapsed']:>5.2f}}s pos=({{me_snap['x']:>5.1f}},{{me_snap['y']:>5.1f}}) "
                        f"ang={{me_snap['angle']:>4.2f}} hp={{me_snap['hp']}} ammo={{me_snap['ammo']}} "
                        f"bullets={{len(kf.get('bullets', []))}}"
                    )


def _print_timeline(data: dict[str, Any], round_num: int) -> None:
    rounds = data.get("rounds", [])
    target = next((r for r in rounds if r.get("round") == round_num), None)
    if target is None:
        print(f"Round {{round_num}} not found (available: 1..{{len(rounds)}})")
        return
    print(f"=== Timeline: {{data.get('match_id')}} Round {{round_num}} (winner={{target.get('winner_id')}}, duration={{target.get('duration_sec')}}s) ===")
    for kf in target.get("keyframes", []):
        tank_parts = []
        for t in kf.get("tanks", []):
            state = f"hp={{t['hp']}},a={{t['ammo']}}" if t.get("alive") else "DEAD"
            tank_parts.append(f"{{t['id']}}({{t['x']:.0f}},{{t['y']:.0f}},{{state}})")
        sd_tag = " [SUDDEN]" if kf.get("sudden_death") else ""
        print(f"  t={{kf['elapsed']:>5.2f}}s{{sd_tag}} | bullets={{kf.get('bullet_count', 0)}} | " + " ; ".join(tank_parts))


def main() -> int:
    parser = argparse.ArgumentParser(description=f"Review historical matches for {{CONTESTANT_NAME}}")
    parser.add_argument("--list", action="store_true", help="List recent matches")
    parser.add_argument("--latest", action="store_true", help="Review latest match")
    parser.add_argument("--match", type=str, default=None, help="Review specific match_id")
    parser.add_argument("--round", type=int, default=None, help="Round index for timeline view")
    parser.add_argument("--timeline", action="store_true", help="Show 0.5s text timeline for --round")
    args = parser.parse_args()

    matches = _load_my_replays()
    if args.list or (not args.latest and not args.match):
        _print_list(matches)
        return 0

    selected: dict[str, Any] | None = None
    if args.match:
        selected = next((d for _, d in matches if d.get("match_id") == args.match), None)
    elif matches:
        selected = matches[0][1]

    if selected is None:
        print(f"No matching replay found for contestant '{{CONTESTANT_NAME}}'.")
        return 1

    if args.timeline:
        _print_timeline(selected, args.round or 1)
    else:
        _print_match_report(selected)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def init_contestant(name: str, repo_root: Path, force: bool = False) -> Path:
    if not VALID_NAME_RE.match(name):
        raise ValueError(
            f"Invalid contestant name {name!r}: must match ^[A-Za-z0-9][A-Za-z0-9_-]{{0,47}}$"
        )
    target_dir = repo_root / "contestants" / name
    if target_dir.exists() and not force:
        raise FileExistsError(f"Contestant directory already exists: {target_dir}")

    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "bot.py").write_text(_bot_py_template(name), encoding="utf-8")
    (target_dir / "SDK_SPEC.md").write_text(_sdk_spec_md(name), encoding="utf-8")
    (target_dir / "test_local.py").write_text(_test_local_py_template(name), encoding="utf-8")
    (target_dir / "review_matches.py").write_text(_review_matches_py_template(name), encoding="utf-8")
    return target_dir
