#!/usr/bin/env python3
"""Batch evaluation harness (mirrors test_local.py, loops over many seeds).

Usage examples:
  uv run python dev/batch_eval.py --players 4 --seeds 1-12 --rounds 5
  uv run python dev/batch_eval.py --players 4 --seeds 1-12 --rounds 5 --opponents baseline_novice,baseline_expert,baseline_master
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

CONTESTANT_NAME = "glm-5_4"
CONTESTANT_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = CONTESTANT_DIR.parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

PALETTE = ["#dc2626", "#d97706", "#16a34a", "#2563eb", "#9333ea", "#0891b2", "#db2777", "#4f46e5"]


def run_one(args):
    seed, players, rounds, duration, opponents, save_dir = args[:6]
    seat = args[6] if len(args) > 6 else None
    from tank_arena.core.config import ParticipantConfig, load_match_config
    from tank_arena.replay import run_headless_match

    if opponents:
        bot_ids = [CONTESTANT_NAME, *opponents]
        players = len(bot_ids)
    else:
        bot_ids = [CONTESTANT_NAME] * players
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
    overrides = {"participants": participants, "mode": {"mode_id": "free_for_all", "ffa_num_rounds": rounds}}
    if duration is not None:
        overrides["mode"]["ffa_round_duration_sec"] = duration
    config = load_match_config(overrides, repo_root=REPO_ROOT)
    t0 = time.time()
    result = run_headless_match(config=config, seed=seed, repo_root=REPO_ROOT, save_replay=False)
    data = result["replay_data"]
    my_ids = [p["id"] for p in data["participants"] if p.get("bot_id") == CONTESTANT_NAME]
    if seat and len(my_ids) >= seat:
        my_ids = [my_ids[seat - 1]]
    my_set = set(my_ids)
    rec = {"seed": seed, "rounds": [], "bot_errors": {}, "standings": data["final_standings"], "wall": time.time() - t0}
    for rnd in data["rounds"]:
        rec["rounds"].append({
            "winner": rnd.get("winner_id"),
            "duration": rnd.get("duration_sec"),
            "final": bool(rnd.get("final_showdown")),
            "deaths": [{k: d.get(k) for k in ("victim_id", "killer_id", "cause", "source", "elapsed", "final_showdown")} for d in rnd.get("deaths", [])],
            "events": [e for e in rnd.get("events", []) if e.get("type") == "powerup_picked"],
        })
    for pid, st in data.get("bot_errors", {}).items():
        rec["bot_errors"][pid] = {k: v for k, v in st.items() if k != "errors"}
        errs = st.get("errors", [])
        if errs:
            rec["bot_errors"][pid]["first_error"] = str(errs[0].get("message", ""))[:300]
    if save_dir:
        Path(save_dir).mkdir(parents=True, exist_ok=True)
        (Path(save_dir) / f"ffa_p{players}_s{seed}.json").write_text(json.dumps(data, ensure_ascii=False))
    rec["my_ids"] = my_ids
    return rec


def summarize(recs, label):
    n_rounds = 0
    draws = 0
    my_wins = 0
    my_kills = 0
    my_deaths = Counter()
    my_deaths_fs = Counter()
    other_deaths = Counter()
    final_rounds = 0
    durs = []
    first_death_my = []
    kills_per_round = []
    for rec in recs:
        my = set(rec["my_ids"])
        for rnd in rec["rounds"]:
            n_rounds += 1
            if rnd["winner"] is None:
                draws += 1
            elif rnd["winner"] in my:
                my_wins += 1
            if rnd["final"]:
                final_rounds += 1
            durs.append(rnd["duration"])
            k = 0
            for d in rnd["deaths"]:
                if d["killer_id"] in my and d["killer_id"] != d["victim_id"]:
                    my_kills += 1
                    k += 1
                if d["victim_id"] in my:
                    cause = d["cause"]
                    my_deaths[cause] += 1
                    if d["final_showdown"]:
                        my_deaths_fs[cause] += 1
                else:
                    other_deaths[d["cause"]] += 1
            kills_per_round.append(len(rnd["deaths"]))
    tot_ms = 0.0
    tot_steps = 0
    max_ms = 0.0
    timeouts = 0
    errors = 0
    err_msgs = Counter()
    for rec in recs:
        for pid, st in rec["bot_errors"].items():
            if pid in rec["my_ids"]:
                tot_ms += st.get("avg_ms", 0.0) * st.get("step_count", 0)
                tot_steps += st.get("step_count", 0)
                max_ms = max(max_ms, st.get("max_ms", 0.0))
                timeouts += st.get("timeout_count", 0)
                errors += st.get("error_count", 0)
                if st.get("first_error"):
                    err_msgs[st["first_error"][:160]] += 1
    n_my = len(recs[0]["my_ids"]) if recs else 1
    print(f"=== {label}: {len(recs)} matches, {n_rounds} rounds, my seats/match={n_my} ===")
    per_seat_rounds = n_rounds * n_my
    print(f"  my wins={my_wins} ({100.0 * my_wins / max(1, per_seat_rounds):.1f}% of my seat-rounds; "
          f"mirror parity={100.0 / n_my:.1f}%) | draws={draws}/{n_rounds} | my kills={my_kills} ({100.0 * my_kills / max(1, per_seat_rounds):.2f}/seat-round)"
          f" | my deaths={sum(my_deaths.values())} ({100.0 * sum(my_deaths.values()) / max(1, per_seat_rounds):.1f}% of seat-rounds)")
    print(f"  my death causes: {dict(my_deaths)}  (in final showdown: {dict(my_deaths_fs)})")
    print(f"  other death causes: {dict(other_deaths)}")
    print(f"  rounds reaching final showdown: {final_rounds}/{n_rounds} | avg kills/round={sum(kills_per_round) / max(1, n_rounds):.2f} | avg duration={sum(durs) / max(1, len(durs)):.1f}s")
    print(f"  timing: avg={tot_ms / max(1, tot_steps):.3f}ms max={max_ms:.2f}ms timeouts={timeouts} errors={errors}")
    for m, c in err_msgs.most_common(3):
        print(f"    ! {c}x {m}")


def parse_seeds(s):
    out = []
    for part in s.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-")
            out.extend(range(int(a), int(b) + 1))
        elif part:
            out.append(int(part))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--players", type=int, default=4)
    ap.add_argument("--seeds", default="1-6")
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--duration", type=float, default=120)
    ap.add_argument("--opponents", default=None)
    ap.add_argument("--save-dir", default=None)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--label", default="run")
    ap.add_argument("--seat", type=int, default=None, help="only this seat (1-based) counts as 'me'")
    a = ap.parse_args()
    seeds = parse_seeds(a.seeds)
    opponents = [o.strip() for o in a.opponents.split(",")] if a.opponents else None
    jobs = [(s, a.players, a.rounds, a.duration, opponents, a.save_dir, a.seat) for s in seeds]
    t0 = time.time()
    if a.workers > 1:
        with ProcessPoolExecutor(max_workers=a.workers) as ex:
            recs = list(ex.map(run_one, jobs))
    else:
        recs = [run_one(j) for j in jobs]
    summarize(recs, a.label)
    print(f"  wall time {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
