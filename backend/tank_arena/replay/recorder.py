from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
from typing import Any
import uuid
import zlib

from tank_arena.core.config import MatchConfig
from tank_arena.core.types import StepResult


def _compact_tank_snapshot(t: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": t["id"],
        "name": t["name"],
        "x": t["x"],
        "y": t["y"],
        "angle": t["angle"],
        "speed": t.get("speed", 0.0),
        "hp": t["hp"],
        "ammo": t.get("ammo", 0),
        "alive": t["alive"],
        "held_item": t["held_item"]["id"] if t.get("held_item") else None,
        "weapon": t["active_weapon"]["id"] if t.get("active_weapon") else None,
        "shield": next((b["stacks"] for b in t.get("buffs", []) if b["id"] == "shield"), 0),
    }


def _round_points(points: list[list[float]]) -> list[list[float]]:
    return [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in points]


class ReplayRecorder:
    """Records match history, 0.5s timeline keyframes, 2.0s pre-death slices, and gzip-compressed 60Hz full frames."""

    def __init__(self, config: MatchConfig, seed: int, match_id: str | None = None) -> None:
        self.match_id = match_id or f"match_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        self.created_at = datetime.now(timezone.utc).isoformat()
        self.config = config
        self.seed = seed
        self.rounds: list[dict[str, Any]] = []
        self._frame_rounds_gz: list[bytes] = []
        self._cur_round: dict[str, Any] | None = None
        self._cur_frame_round_meta: dict[str, Any] | None = None
        self._cur_frame_round_frames: list[str] = []
        self._participant_order: list[str] = [p.id for p in config.participants]
        self._participant_idx: dict[str, int] = {
            p.id: i for i, p in enumerate(config.participants)
        }
        self._prev_powerups_key: str = ""
        self._prev_hazards_key: str = ""
        self._prev_warnings_key: str = ""
        self._last_keyframe_time: float = -1e9
        self._last_pre_death_time: float = -1e9
        max_pre_frames = max(
            2,
            int(round(config.pre_death_window_sec / config.pre_death_keyframe_interval)) + 2,
        )
        self._pre_death_ring: deque[dict[str, Any]] = deque(maxlen=max_pre_frames)
        self.bot_errors: dict[str, dict[str, Any]] = {}
        self.final_standings: list[dict[str, Any]] = []

    def begin_round(self, round_index: int, map_info: dict[str, Any]) -> None:
        self._cur_round = {
            "round": round_index,
            "map_info": {
                "cols": map_info["cols"],
                "rows": map_info["rows"],
                "cell_size": map_info["cell_size"],
                "safe_center": map_info["safe_center"],
            },
            "winner_id": None,
            "duration_sec": 0.0,
            "final_showdown": False,
            "walls_dissolved": False,
            "keyframes": [],
            "events": [],
            "deaths": [],
        }
        self._cur_frame_round_meta = {
            "round": round_index,
            "map": map_info,
        }
        self._cur_frame_round_frames = []
        self._prev_powerups_key = ""
        self._prev_hazards_key = ""
        self._prev_warnings_key = ""
        self._last_keyframe_time = -1e9
        self._last_pre_death_time = -1e9
        self._pre_death_ring.clear()

    def _encode_full_frame(self, step: StepResult) -> list[Any]:
        snap = step.state_snapshot
        flags = (
            (1 if step.final_showdown else 0)
            | (2 if snap.get("wall_blink") else 0)
            | (4 if step.walls_dissolved else 0)
            | (8 if step.round_over else 0)
            | (16 if step.match_over else 0)
        )

        tank_by_id = {t["id"]: t for t in snap["tanks"]}
        tanks_arr: list[list[Any]] = []
        for pid in self._participant_order:
            t = tank_by_id.get(pid)
            if t is None:
                tanks_arr.append([0.0, 0.0, 0.0, 0, 0, 0, None, 0, 0, 0, 0, 0.0, 0, 0, 0, None, 0.0])
                continue
            weapon_id = t["active_weapon"]["id"] if t.get("active_weapon") else None
            shield_stacks = next(
                (int(b["stacks"]) for b in t.get("buffs", []) if b["id"] == "shield"),
                0,
            )
            held = t.get("held_item")
            held_id = held["id"] if isinstance(held, dict) else None
            held_rem = round(float(held.get("remaining_time", 0.0)), 1) if isinstance(held, dict) else 0.0
            tanks_arr.append(
                [
                    round(float(t["x"]), 1),
                    round(float(t["y"]), 1),
                    round(float(t["angle"]), 3),
                    int(t["hp"]),
                    int(t.get("ammo", 0)),
                    1 if t["alive"] else 0,
                    weapon_id,
                    shield_stacks,
                    int(t.get("kills", 0)),
                    int(t.get("deaths", 0)),
                    int(t.get("wins", 0)),
                    round(float(t.get("score", 0.0)), 1),
                    1 if float(t.get("hit_flash_timer", 0.0)) > 0.0 else 0,
                    1 if float(t.get("invuln_timer", 0.0)) > 0.0 else 0,
                    int(t.get("suicides", 0)),
                    held_id,
                    held_rem,
                ]
            )

        bullets_arr = [
            [
                round(float(b["x"]), 1),
                round(float(b["y"]), 1),
                self._participant_idx.get(b.get("owner_id", ""), -1),
            ]
            for b in snap.get("bullets", [])
        ]

        # Delta-encode slow-changing arena layers (null when unchanged from previous frame)
        pu_list = [
            [p["id"], p["item_type"], round(float(p["x"]), 1), round(float(p["y"]), 1)]
            for p in snap.get("powerups", [])
        ]
        pu_key = json.dumps(pu_list, separators=(",", ":"))
        pu_out: list[Any] | None = None if pu_key == self._prev_powerups_key else pu_list
        self._prev_powerups_key = pu_key

        hz_list = snap.get("hazard_cells", [])
        hz_key = json.dumps(hz_list, separators=(",", ":"))
        hz_out: list[Any] | None = None if hz_key == self._prev_hazards_key else hz_list
        self._prev_hazards_key = hz_key

        wn_list = snap.get("warning_cells", [])
        wn_key = json.dumps(wn_list, separators=(",", ":"))
        wn_out: list[Any] | None = None if wn_key == self._prev_warnings_key else wn_list
        self._prev_warnings_key = wn_key

        lasers_raw = snap.get("lasers", [])
        laser_entries: list[list[Any]] = [
            [
                lf["shooter_id"],
                _round_points(lf["points"]),
                round(float(lf["remaining_time"]), 3),
                round(float(lf["duration"]), 3),
            ]
            for lf in lasers_raw
        ]
        for t in snap.get("tanks", []):
            if not t.get("alive"):
                continue
            aw = t.get("active_weapon")
            if (
                isinstance(aw, dict)
                and float(aw.get("charge_timer", 0.0)) > 0.0
                and isinstance(aw.get("aim_points"), list)
                and len(aw["aim_points"]) >= 2
            ):
                laser_entries.append(
                    [
                        t["id"],
                        _round_points(aw["aim_points"]),
                        round(float(aw["charge_timer"]), 3),
                        round(float(aw.get("charge_duration", self.config.powerups.laser.charge_duration)), 3),
                        "aim",
                    ]
                )
        lasers_out: list[Any] | None = laser_entries if laser_entries else None

        # 仅给全帧录像中的击杀事件附加弹道。旧版播放器可以忽略这个可选字段。
        vis_events = [
            {**ev, "bullet_path": step.fatal_shots[ev["victim_id"]]}
            if ev.get("type") == "tank_killed" and ev.get("victim_id") in step.fatal_shots
            else ev
            for ev in step.events
            if ev.get("type")
            in {
                "tank_killed",
                "laser_fired",
                "powerup_picked",
                "powerup_activated",
                "final_showdown_started",
                "walls_dissolved",
                "round_ended",
            }
        ]
        events_out: list[dict[str, Any]] | None = vis_events if vis_events else None

        return [
            step.tick,
            round(step.elapsed, 3),
            round(step.time_left, 2),
            flags,
            tanks_arr,
            bullets_arr,
            pu_out,
            hz_out,
            wn_out,
            lasers_out,
            events_out,
        ]

    def record_step(self, step: StepResult) -> None:
        if self._cur_round is None:
            return
        snap = step.state_snapshot
        elapsed = step.elapsed

        if self._cur_frame_round_meta is not None:
            self._cur_frame_round_frames.append(
                json.dumps(
                    self._encode_full_frame(step),
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )

        # Maintain rolling 2.0s pre-death ring buffer sampled every 0.25s
        if elapsed - self._last_pre_death_time >= self.config.pre_death_keyframe_interval - 1e-6:
            self._last_pre_death_time = elapsed
            self._pre_death_ring.append(
                {
                    "tick": step.tick,
                    "elapsed": round(elapsed, 3),
                    "final_showdown": step.final_showdown,
                    "tanks": [_compact_tank_snapshot(t) for t in snap["tanks"]],
                    "bullets": [
                        {"id": b["id"], "owner_id": b["owner_id"], "x": b["x"], "y": b["y"], "vx": b["vx"], "vy": b["vy"]}
                        for b in snap["bullets"]
                    ],
                }
            )

        # Sample timeline keyframes every 0.5s
        if elapsed - self._last_keyframe_time >= self.config.replay_keyframe_interval - 1e-6 or step.round_over:
            self._last_keyframe_time = elapsed
            self._cur_round["keyframes"].append(
                {
                    "tick": step.tick,
                    "elapsed": round(elapsed, 3),
                    "time_left": round(step.time_left, 3),
                    "final_showdown": step.final_showdown,
                    "walls_dissolved": step.walls_dissolved,
                    "tanks": [_compact_tank_snapshot(t) for t in snap["tanks"]],
                    "bullet_count": len(snap["bullets"]),
                    "powerups": snap["powerups"],
                    "hazard_count": len(snap["hazard_cells"]),
                }
            )

        # Record notable events & death diagnosis slices
        for ev in step.events:
            ev_type = ev.get("type")
            if ev_type in {
                "tank_killed",
                "laser_fired",
                "powerup_picked",
                "powerup_activated",
                "final_showdown_started",
                "walls_dissolved",
                "round_ended",
            }:
                self._cur_round["events"].append(ev)

            if ev_type == "tank_killed":
                cutoff = elapsed - self.config.pre_death_window_sec
                pre_frames = [f for f in self._pre_death_ring if f["elapsed"] >= cutoff - 1e-6]
                self._cur_round["deaths"].append(
                    {
                        "round": step.round_index,
                        "tick": step.tick,
                        "elapsed": round(elapsed, 3),
                        "victim_id": ev.get("victim_id"),
                        "killer_id": ev.get("killer_id"),
                        "cause": ev.get("cause", "unknown"),
                        "source": ev.get("source", "unknown"),
                        "final_showdown": step.final_showdown,
                        "pre_death_keyframes": pre_frames,
                    }
                )

        if step.round_over:
            self._cur_round["winner_id"] = step.round_winner_id
            self._cur_round["duration_sec"] = round(elapsed, 3)
            self._cur_round["final_showdown"] = step.final_showdown
            self._cur_round["walls_dissolved"] = step.walls_dissolved
            self.rounds.append(self._cur_round)
            self._cur_round = None
            if self._cur_frame_round_meta is not None:
                round_header = json.dumps(
                    {
                        "round": self._cur_frame_round_meta["round"],
                        "map": self._cur_frame_round_meta["map"],
                        "winner_id": step.round_winner_id,
                        "duration_sec": round(elapsed, 3),
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                round_json = (
                    f'{round_header[:-1]},"frames":[{",".join(self._cur_frame_round_frames)}]}}'
                )
                self._frame_rounds_gz.append(
                    zlib.compress(round_json.encode("utf-8"), level=3)
                )
                self._cur_frame_round_meta = None
                self._cur_frame_round_frames = []
            self.final_standings = step.standings

    def set_bot_stats(self, bot_stats: dict[str, dict[str, Any]]) -> None:
        self.bot_errors = bot_stats

    def clear_frames(self) -> None:
        """Release buffered full-frame bytes after saving to disk."""
        self._frame_rounds_gz.clear()
        self._cur_frame_round_meta = None
        self._cur_frame_round_frames = []

    def to_dict(self) -> dict[str, Any]:
        return {
            "match_id": self.match_id,
            "created_at": self.created_at,
            "seed": self.seed,
            "mode_id": self.config.mode.mode_id,
            "config": self.config.model_dump(),
            "participants": [p.model_dump() for p in self.config.participants],
            "rounds": self.rounds,
            "bot_errors": self.bot_errors,
            "final_standings": self.final_standings,
            "has_frames": len(self._frame_rounds_gz) > 0,
        }

    def _frames_envelope_meta(self) -> dict[str, Any]:
        return {
            "version": 2,
            "match_id": self.match_id,
            "created_at": self.created_at,
            "mode_id": self.config.mode.mode_id,
            "dt": self.config.physics.dt,
            "tank_max_hp": self.config.physics.tank_max_hp,
            "max_ammo": self.config.physics.max_ammo,
            "inventory_ttl": self.config.powerups.inventory_ttl,
            "participants": [p.model_dump() for p in self.config.participants],
            "final_standings": self.final_standings,
        }

    def to_frames_dict(self) -> dict[str, Any]:
        payload = self._frames_envelope_meta()
        payload["rounds"] = [
            json.loads(zlib.decompress(chunk).decode("utf-8"))
            for chunk in self._frame_rounds_gz
        ]
        return payload

    def save(self, replays_dir: Path) -> Path:
        replays_dir.mkdir(parents=True, exist_ok=True)
        out_path = replays_dir / f"{self.match_id}.replay.json"
        out_path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        if self._frame_rounds_gz:
            frames_path = replays_dir / f"{self.match_id}.frames.json.gz"
            header = json.dumps(
                self._frames_envelope_meta(),
                ensure_ascii=False,
                separators=(",", ":"),
            )
            prefix = f'{header[:-1]},"rounds":['.encode("utf-8")
            with gzip.open(frames_path, "wb", compresslevel=3) as f:
                f.write(prefix)
                for idx, chunk in enumerate(self._frame_rounds_gz):
                    if idx > 0:
                        f.write(b",")
                    f.write(zlib.decompress(chunk))
                f.write(b"]}")
        return out_path
