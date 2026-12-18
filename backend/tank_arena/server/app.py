from __future__ import annotations

from contextlib import asynccontextmanager
import json
from pathlib import Path
import secrets
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ValidationError

from tank_arena.controllers import discover_bots, find_repo_root
from tank_arena.core.config import MatchConfig, find_game_config_path, load_match_config
from tank_arena.modes import ModeRegistry
from tank_arena.powerups import PowerUpRegistry
from tank_arena.server.session import MatchSession


class CreateMatchEnvelope(BaseModel):
    config: MatchConfig
    seed: int = 0
    save_replay: bool = True


def create_app(
    repo_root: Path | None = None,
    config_path: Path | str | None = None,
) -> FastAPI:
    root = find_repo_root(repo_root)
    explicit_config_path = Path(config_path) if config_path is not None else None
    sessions: dict[str, MatchSession] = {}

    def _evict_idle_session(mid: str) -> None:
        sess = sessions.get(mid)
        if sess is not None and not sess.clients:
            sessions.pop(mid, None)
            sess.close_bots()

    def _prune_disconnected_sessions() -> None:
        for mid, sess in list(sessions.items()):
            if not sess.clients and (
                sess.ever_connected or sess._bots_closed or sess.engine.world.match_over
            ):
                sessions.pop(mid, None)
                sess.close_bots()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            for sess in list(sessions.values()):
                sess.close_bots()

    app = FastAPI(title="Tank Arena API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.sessions = sessions
    app.state.repo_root = root
    app.state.config_path = explicit_config_path

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/config")
    def get_config() -> dict[str, Any]:
        cfg_file = find_game_config_path(
            repo_root=root, config_path=app.state.config_path
        )
        cfg = load_match_config(repo_root=root, config_path=app.state.config_path)
        return {
            "config": cfg.model_dump(),
            "config_file": str(cfg_file) if cfg_file else None,
        }

    @app.get("/api/modes")
    def list_modes() -> dict[str, Any]:
        return {"modes": ModeRegistry.list_meta()}

    @app.get("/api/powerups")
    def list_powerups() -> dict[str, Any]:
        cfg = load_match_config(repo_root=root, config_path=app.state.config_path)
        return {"powerups": PowerUpRegistry.list_meta(cfg.powerups)}

    @app.get("/api/bots")
    def list_bots() -> dict[str, Any]:
        return {"bots": discover_bots(repo_root=root)}

    @app.post("/api/matches")
    def create_match(body: dict[str, Any]) -> dict[str, Any]:
        try:
            if "config" in body and isinstance(body["config"], dict):
                config_overrides: dict[str, Any] = body["config"]
                raw_seed = body.get("seed")
                fixed_seed = raw_seed is not None
                seed = int(raw_seed) if fixed_seed else secrets.randbelow(2**31 - 1)
                save_replay = bool(body.get("save_replay", True))
            else:
                config_overrides = {
                    k: v for k, v in body.items() if k not in ("seed", "save_replay")
                }
                raw_seed = body.get("seed")
                fixed_seed = isinstance(raw_seed, int) and not isinstance(raw_seed, bool)
                seed = int(raw_seed) if fixed_seed else secrets.randbelow(2**31 - 1)
                save_replay = bool(body.get("save_replay", True))

            cfg = load_match_config(
                config_overrides,
                repo_root=root,
                config_path=app.state.config_path,
            )
            _prune_disconnected_sessions()
            session = MatchSession(
                config=cfg,
                seed=seed,
                repo_root=root,
                save_replay=save_replay,
                fixed_seed=fixed_seed,
                on_idle_cleanup=_evict_idle_session,
            )
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        except (KeyError, FileNotFoundError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        sessions[session.match_id] = session
        return {
            "match_id": session.match_id,
            "ws_url": f"/ws/matches/{session.match_id}",
            "seed": session.seed,
            "config": session.engine.config.model_dump(),
        }

    @app.post("/api/matches/{match_id}/control")
    def control_match(match_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        session = sessions.get(match_id)
        if session is None:
            raise HTTPException(status_code=404, detail=f"Match not found: {match_id}")
        return session.apply_control(payload)

    @app.get("/api/replays")
    def list_replays() -> dict[str, Any]:
        replays_dir = root / "replays"
        items: list[dict[str, Any]] = []
        if replays_dir.is_dir():
            for path in sorted(
                replays_dir.glob("*.replay.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            ):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    mid = data.get("match_id", path.stem.removesuffix(".replay"))
                    frames_path = replays_dir / f"{mid}.frames.json.gz"
                    has_frames = frames_path.is_file()
                    rounds_list = data.get("rounds", [])
                    total_duration = round(
                        sum(float(r.get("duration_sec", 0.0)) for r in rounds_list), 1
                    )
                    cfg = data.get("config", {})
                    map_size = (
                        cfg.get("maze", {}).get("map_size", "medium")
                        if isinstance(cfg, dict)
                        else "medium"
                    )
                    standings = data.get("final_standings", [])
                    winner = standings[0] if standings else None
                    items.append(
                        {
                            "match_id": mid,
                            "created_at": data.get("created_at"),
                            "mode_id": data.get("mode_id"),
                            "map_size": map_size,
                            "rounds": len(rounds_list),
                            "total_duration_sec": total_duration,
                            "participants": [p.get("name") for p in data.get("participants", [])],
                            "participant_count": len(data.get("participants", [])),
                            "winner": (
                                {
                                    "id": winner.get("id"),
                                    "name": winner.get("name"),
                                    "color": winner.get("color", "#52525b"),
                                    "score": winner.get("score"),
                                    "wins": winner.get("wins"),
                                    "kills": winner.get("kills"),
                                    "deaths": winner.get("deaths"),
                                    "net_kills": winner.get("net_kills"),
                                }
                                if isinstance(winner, dict)
                                else None
                            ),
                            "has_frames": has_frames,
                            "frames_size_bytes": frames_path.stat().st_size if has_frames else 0,
                        }
                    )
                except Exception:
                    continue
        return {"replays": items}

    @app.get("/api/replays/{match_id}")
    def get_replay(match_id: str) -> dict[str, Any]:
        path = (root / "replays" / f"{match_id}.replay.json").resolve()
        if not path.is_file() or path.parent != (root / "replays").resolve():
            raise HTTPException(status_code=404, detail=f"Replay not found: {match_id}")
        return json.loads(path.read_text(encoding="utf-8"))

    @app.get("/api/replays/{match_id}/frames")
    def get_replay_frames(match_id: str) -> Response:
        path = (root / "replays" / f"{match_id}.frames.json.gz").resolve()
        if not path.is_file() or path.parent != (root / "replays").resolve():
            raise HTTPException(status_code=404, detail=f"Replay frames not found: {match_id}")
        return Response(
            content=path.read_bytes(),
            media_type="application/json",
            headers={"Content-Encoding": "gzip"},
        )

    @app.delete("/api/replays/{match_id}")
    def delete_replay(match_id: str) -> dict[str, Any]:
        replays_dir = (root / "replays").resolve()
        replay_path = (replays_dir / f"{match_id}.replay.json").resolve()
        frames_path = (replays_dir / f"{match_id}.frames.json.gz").resolve()
        if replay_path.parent != replays_dir or frames_path.parent != replays_dir:
            raise HTTPException(status_code=400, detail="Invalid replay id")

        deleted = False
        if replay_path.is_file():
            replay_path.unlink()
            deleted = True
        if frames_path.is_file():
            frames_path.unlink()
            deleted = True

        if not deleted:
            raise HTTPException(status_code=404, detail=f"Replay not found: {match_id}")
        return {"ok": True, "match_id": match_id}

    @app.websocket("/ws/matches/{match_id}")
    async def match_ws(websocket: WebSocket, match_id: str) -> None:
        session = sessions.get(match_id)
        if session is None:
            await websocket.close(code=4004, reason="Match not found")
            return

        await websocket.accept()
        session.ever_connected = True
        session.clients.add(websocket)
        await websocket.send_json(session.init_frame())
        if session._last_snapshot is not None:
            await websocket.send_json(session._last_snapshot)
        session.ensure_loop()

        try:
            while True:
                msg = await websocket.receive_json()
                if websocket.query_params.get("spectator") == "1" or not isinstance(msg, dict):
                    continue
                msg_type = msg.get("type")
                if msg_type == "input":
                    session.set_human_input(
                        player=str(msg.get("player", "")),
                        move=int(msg.get("move", 0)),
                        turn=int(msg.get("turn", 0)),
                        fire=bool(msg.get("fire", False)),
                        use_item=bool(msg.get("use_item", False)),
                    )
                elif msg_type == "control":
                    session.apply_control(msg)
                    if msg.get("action") == "restart":
                        await session.broadcast(session.init_frame())
                    elif msg.get("action") == "next_round":
                        await session.broadcast(session.round_init_frame())
        except WebSocketDisconnect:
            pass
        finally:
            session.clients.discard(websocket)
            if not session.clients:
                session.schedule_idle_cleanup(delay_sec=30.0)

    return app


app = create_app()
