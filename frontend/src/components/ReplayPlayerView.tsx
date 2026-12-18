import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { fetchReplayFrames } from '../api/arenaApi';
import type { ActiveExplosion } from '../hooks/useArenaSocket';
import type {
  GameModeId,
  LaserBeamDto,
  MapInfo,
  PowerUpDto,
  ReplayFramesPayload,
  StandingDto,
  TankDto,
  WallSegment,
  WsStateFrame,
} from '../types/arena';
import { formatClock } from '../utils/canvasMath';
import { FADE_SECONDS, readFatalShot, type FatalShot } from '../utils/replayShots';
import { ArenaCanvas } from './ArenaCanvas';
import { Sidebar } from './Sidebar';

interface ReplayPlayerViewProps {
  matchId: string;
  onBackList: () => void;
  onBackHome: () => void;
}

interface ExpandedFrame {
  index: number;
  roundTime: number;
  roundIndex: number;
  totalRounds: number;
  map: MapInfo;
  state: WsStateFrame;
  killEvents: Array<{ victimId: string; x: number; y: number; color: string }>;
}

interface TimelineMarker {
  frameIdx: number;
  pct: number;
  kind: 'kill' | 'final_showdown';
  title: string;
}

interface RoundTimeline {
  round: number;
  winnerId: string | null;
  duration: number;
  frames: ExpandedFrame[];
  markers: TimelineMarker[];
  shotsByTick: Map<number, FatalShot[]>;
}

const SPEED_OPTIONS = [0.5, 1, 2, 4] as const;

function buildRoundTimelines(payload: ReplayFramesPayload): {
  rounds: RoundTimeline[];
  fps: number;
} {
  const fps = payload.dt > 0 ? Math.round(1 / payload.dt) : 60;
  const participants = payload.participants;
  const totalRounds = Math.max(1, payload.rounds.length);
  const rounds: RoundTimeline[] = [];

  for (const r of payload.rounds) {
    const frames: ExpandedFrame[] = [];
    const shotsByTick = new Map<number, FatalShot[]>();
    const rawMarkers: Array<{ frameIdx: number; kind: 'kill' | 'final_showdown'; title: string }> = [];

    let curPowerups: PowerUpDto[] = [];
    let curHazards: Array<[number, number]> = [];
    let curWarnings: Array<[number, number]> = [];
    let curShowdownWalls: WallSegment[] = [];
    let lastRoundElapsed = 0;
    const invTtl = payload.inventory_ttl ?? 20;

    for (const f of r.frames) {
      const [
        tick,
        elapsed,
        timeLeft,
        flags,
        tanksRaw,
        bulletsRaw,
        puRaw,
        hzRaw,
        wnRaw,
        lasersRaw,
        eventsRaw,
      ] = f;

      lastRoundElapsed = elapsed;

      if (puRaw !== null) {
        curPowerups = puRaw.map(([id, itemType, x, y]) => ({
          id,
          item_type: itemType,
          x,
          y,
        }));
      }
      if (hzRaw !== null) curHazards = hzRaw;
      if (wnRaw !== null) curWarnings = wnRaw;

      const tanks: TankDto[] = tanksRaw.map((t, idx) => {
        const p = participants[idx];
        const weaponId = t[6];
        const shieldStacks = t[7];
        const heldId = t[15] ?? null;
        const heldRem = t[16] ?? 0;
        return {
          id: p?.id ?? `p${idx}`,
          name: p?.name ?? `P${idx + 1}`,
          role: p?.role,
          color: p?.color ?? '#52525b',
          x: t[0],
          y: t[1],
          angle: t[2],
          hp: t[3],
          max_hp: payload.tank_max_hp,
          ammo: t[4],
          max_ammo: payload.max_ammo,
          alive: t[5] === 1,
          held_item: heldId ? { id: heldId, remaining_time: heldRem, max_duration: invTtl } : null,
          active_weapon: weaponId ? { id: weaponId, remaining_time: 1 } : null,
          buffs: shieldStacks > 0 ? [{ id: 'shield', stacks: shieldStacks, remaining_time: 1 }] : [],
          kills: t[8],
          deaths: t[9],
          wins: t[10],
          score: t[11],
          hit_flash_timer: t[12] === 1 ? 0.1 : 0,
          invuln: t[13] === 1,
          invuln_timer: t[13] === 1 ? 0.5 : 0,
          suicides: t[14],
        };
      });

      const standings: StandingDto[] = tanks.map((t) => ({
        id: t.id,
        name: t.name,
        role: t.role,
        color: t.color,
        alive: t.alive,
        wins: t.wins ?? 0,
        kills: t.kills ?? 0,
        deaths: t.deaths ?? 0,
        suicides: t.suicides ?? 0,
        net_kills: (t.kills ?? 0) - (t.suicides ?? 0),
        score: t.score ?? 0,
      }));

      const bullets = bulletsRaw.map(([x, y, ownerIdx], bi) => ({
        id: `b_${tick}_${bi}`,
        owner_id: ownerIdx >= 0 ? participants[ownerIdx]?.id : undefined,
        x,
        y,
        vx: 0,
        vy: 0,
      }));

      const lasers: LaserBeamDto[] = lasersRaw
        ? lasersRaw.map(([shooterId, points, remaining, duration, kind]) => ({
            shooter_id: shooterId,
            points,
            remaining_time: remaining,
            duration,
            kind: kind === 'aim' ? 'aim' : 'beam',
          }))
        : [];

      const events = eventsRaw ?? [];
      const killEvents: Array<{ victimId: string; x: number; y: number; color: string }> = [];
      const index = frames.length;

      for (const ev of events) {
        if (ev.type === 'tank_killed') {
          // 每小局只建一次索引。每帧引用同一条轨迹，允许多发致命子弹同时在场。
          const owner = participants.findIndex((p) => p.id === ev.killer_id);
          const shot = readFatalShot(r.frames, index, ev, owner, 1 / fps);
          if (shot) {
            for (let t = shot.start; t < shot.hit + FADE_SECONDS * fps; t++) {
              const shots = shotsByTick.get(t);
              if (shots) shots.push(shot);
              else shotsByTick.set(t, [shot]);
            }
          }
          const vid = String(ev.victim_id ?? '');
          const vt = tanks.find((t) => t.id === vid);
          if (vt) {
            killEvents.push({ victimId: vid, x: vt.x, y: vt.y, color: vt.color });
          }
          rawMarkers.push({ frameIdx: index, kind: 'kill', title: '击杀' });
        } else if (ev.type === 'final_showdown_started') {
          rawMarkers.push({ frameIdx: index, kind: 'final_showdown', title: 'FINAL SHOWDOWN' });
        } else if (ev.type === 'walls_dissolved' && Array.isArray(ev.showdown_walls)) {
          curShowdownWalls = ev.showdown_walls as WallSegment[];
        }
      }

      const finalShowdown = (flags & 1) !== 0;
      const wallBlink = (flags & 2) !== 0;
      const wallsDissolved = (flags & 4) !== 0;
      const roundOver = (flags & 8) !== 0;
      const matchOver = (flags & 16) !== 0;

      const state: WsStateFrame = {
        type: 'state',
        tick,
        round: r.round,
        total_rounds: totalRounds,
        elapsed,
        time_left: timeLeft,
        paused: false,
        speed: 1,
        final_showdown: finalShowdown,
        wall_blink: wallBlink,
        walls_dissolved: wallsDissolved,
        round_over: roundOver,
        match_over: matchOver,
        winner_id: r.winner_id ?? null,
        tanks,
        bullets,
        powerups: curPowerups,
        lasers,
        hazard_cells: curHazards,
        warning_cells: curWarnings,
        showdown_walls: curShowdownWalls,
        events,
        standings,
      };

      frames.push({
        index,
        roundTime: elapsed,
        roundIndex: r.round,
        totalRounds,
        map: r.map,
        state,
        killEvents,
      });
    }

    const maxIdx = Math.max(1, frames.length - 1);
    const markers: TimelineMarker[] = rawMarkers.map((m) => ({
      frameIdx: m.frameIdx,
      pct: (m.frameIdx / maxIdx) * 100,
      kind: m.kind,
      title: m.title,
    }));

    rounds.push({
      round: r.round,
      winnerId: r.winner_id ?? null,
      duration: r.duration_sec > 0 ? r.duration_sec : lastRoundElapsed,
      frames,
      markers,
      shotsByTick,
    });
  }

  return { rounds, fps };
}

export function ReplayPlayerView({
  matchId,
  onBackList,
  onBackHome,
}: ReplayPlayerViewProps) {
  const [payload, setPayload] = useState<ReplayFramesPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const [activeRoundIdx, setActiveRoundIdx] = useState(0);
  const [frameIdx, setFrameIdx] = useState(0);
  const [playing, setPlaying] = useState(true);
  const [speed, setSpeed] = useState<number>(1);
  const [highlightShots, setHighlightShots] = useState(true);
  const [showFuture, setShowFuture] = useState(false);
  const [explosions, setExplosions] = useState<ActiveExplosion[]>([]);

  const framePosRef = useRef(0);
  const lastRenderedIdxRef = useRef(0);

  useEffect(() => {
    const ctrl = new AbortController();
    setLoading(true);
    setErrorMessage(null);
    fetchReplayFrames(matchId, ctrl.signal)
      .then((data) => {
        setPayload(data);
        setActiveRoundIdx(0);
        setFrameIdx(0);
        framePosRef.current = 0;
        lastRenderedIdxRef.current = 0;
        setPlaying(true);
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        setErrorMessage(err instanceof Error ? err.message : '加载回放失败');
      })
      .finally(() => setLoading(false));
    return () => ctrl.abort();
  }, [matchId]);

  const parsed = useMemo(() => (payload ? buildRoundTimelines(payload) : null), [payload]);
  const roundCount = parsed?.rounds.length ?? 0;
  const activeRound = parsed?.rounds[activeRoundIdx] ?? null;
  const totalFrames = activeRound?.frames.length ?? 0;

  const selectRound = useCallback(
    (nextRoundIdx: number, autoPlay = true) => {
      if (nextRoundIdx < 0 || nextRoundIdx >= roundCount) return;
      setActiveRoundIdx(nextRoundIdx);
      framePosRef.current = 0;
      lastRenderedIdxRef.current = 0;
      setFrameIdx(0);
      setExplosions([]);
      setPlaying(autoPlay);
    },
    [roundCount],
  );

  const seekTo = useCallback(
    (nextIdx: number) => {
      if (totalFrames <= 0) return;
      const clamped = Math.max(0, Math.min(totalFrames - 1, Math.round(nextIdx)));
      framePosRef.current = clamped;
      lastRenderedIdxRef.current = clamped;
      setFrameIdx(clamped);
      setExplosions([]);
    },
    [totalFrames],
  );

  // Playback animation loop (stops at end of current round; never auto-advances rounds)
  useEffect(() => {
    if (!playing || !parsed || !activeRound || totalFrames <= 1) return;

    let rafId = 0;
    let lastTs = 0;

    const tick = (ts: number) => {
      if (lastTs > 0) {
        const dtSec = Math.min(0.1, (ts - lastTs) / 1000);
        const nextPos = framePosRef.current + dtSec * parsed.fps * speed;
        if (nextPos >= totalFrames - 1) {
          framePosRef.current = totalFrames - 1;
          lastRenderedIdxRef.current = totalFrames - 1;
          setFrameIdx(totalFrames - 1);
          setPlaying(false);
          return;
        }
        framePosRef.current = nextPos;
        const nextInt = Math.floor(nextPos);
        if (nextInt !== lastRenderedIdxRef.current) {
          const prevInt = lastRenderedIdxRef.current;
          const nowMs = performance.now();
          const newExplosions: ActiveExplosion[] = [];
          for (let i = prevInt + 1; i <= nextInt; i++) {
            const ke = activeRound.frames[i]?.killEvents;
            if (ke && ke.length > 0) {
              for (const k of ke) {
                newExplosions.push({
                  id: `rp_ex_${activeRoundIdx}_${i}_${k.victimId}_${nowMs}`,
                  x: k.x,
                  y: k.y,
                  color: k.color,
                  startedAt: nowMs,
                  durationMs: 950,
                });
              }
            }
          }
          if (newExplosions.length > 0) {
            setExplosions((prev) =>
              [...prev.filter((e) => nowMs - e.startedAt < e.durationMs), ...newExplosions].slice(-12),
            );
          }
          lastRenderedIdxRef.current = nextInt;
          setFrameIdx(nextInt);
        }
      }
      lastTs = ts;
      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [playing, speed, parsed, activeRound, activeRoundIdx, totalFrames]);

  // Keyboard shortcuts: Space (play/pause), Left/Right (-5s / +5s)
  useEffect(() => {
    if (!parsed) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement && e.target.type === 'checkbox') return;
      if (e.code === 'Space') {
        e.preventDefault();
        setPlaying((p) => {
          if (!p && framePosRef.current >= totalFrames - 1) {
            framePosRef.current = 0;
            lastRenderedIdxRef.current = 0;
            setFrameIdx(0);
          }
          return !p;
        });
      } else if (e.code === 'ArrowLeft') {
        e.preventDefault();
        seekTo(framePosRef.current - parsed.fps * 5);
      } else if (e.code === 'ArrowRight') {
        e.preventDefault();
        seekTo(framePosRef.current + parsed.fps * 5);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [parsed, totalFrames, seekTo]);

  const currentFrame = activeRound?.frames[frameIdx] ?? null;
  const shots = currentFrame && activeRound?.shotsByTick.get(currentFrame.state.tick);
  const modeId: GameModeId = payload?.mode_id ?? 'free_for_all';
  const isFFA = modeId === 'free_for_all';
  const isRoundEnd = totalFrames > 0 && frameIdx >= totalFrames - 1 && !playing;
  const hasNextRound = activeRoundIdx < roundCount - 1;
  const hasPrevRound = activeRoundIdx > 0;

  return (
    <div className="h-screen w-screen overflow-hidden flex bg-[#f3f3f1] text-zinc-900 select-none">
      {/* Main Column */}
      <div className="flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden">
        {/* Replay TopBar */}
        <header className="shrink-0 h-11 px-3 border-b border-[#d4d4d8] flex items-center justify-between gap-2 bg-white">
          <div className="flex items-center gap-2 min-w-0">
            <button
              type="button"
              onClick={onBackList}
              className="px-2 py-1 rounded border border-[#d4d4d8] text-xs font-semibold text-zinc-700 hover:bg-zinc-100 whitespace-nowrap"
            >
              ← 回放列表
            </button>
            <button
              type="button"
              onClick={onBackHome}
              className="px-2 py-1 rounded border border-zinc-200 text-xs font-medium text-zinc-500 hover:bg-zinc-100 whitespace-nowrap"
            >
              主界面
            </button>
            <span className="px-2 py-0.5 rounded bg-amber-500 text-white font-mono text-xs font-extrabold whitespace-nowrap">
              REPLAY
            </span>
            <span className="text-xs font-bold text-zinc-800 truncate">
              {matchId} · {isFFA ? '大乱斗' : '个人竞技'}
            </span>
          </div>

          {parsed && roundCount > 1 && (
            <div className="flex items-center gap-1 text-xs font-mono shrink-0 overflow-x-auto max-w-[45%]">
              <span className="text-zinc-400">小局:</span>
              {parsed.rounds.map((r, idx) => {
                const active = activeRoundIdx === idx;
                return (
                  <button
                    key={r.round}
                    type="button"
                    onClick={() => selectRound(idx, true)}
                    className={
                      active
                        ? 'px-2 py-0.5 rounded bg-zinc-900 text-white font-bold'
                        : 'px-2 py-0.5 rounded bg-zinc-100 text-zinc-600 hover:bg-zinc-200'
                    }
                  >
                    R{r.round}
                  </button>
                );
              })}
            </div>
          )}
        </header>

        {/* Battlefield Stage */}
        <main className="flex-1 min-h-0 min-w-0 overflow-hidden relative">
          {loading ? (
            <div className="w-full h-full flex items-center justify-center text-xs text-zinc-500">
              正在加载并解压 60Hz 回放数据...
            </div>
          ) : errorMessage ? (
            <div className="w-full h-full flex flex-col items-center justify-center gap-3 p-4 text-center">
              <div className="text-xs text-red-600 font-medium">{errorMessage}</div>
              <button
                type="button"
                onClick={onBackList}
                className="px-3 py-1.5 rounded-lg bg-zinc-900 text-white text-xs font-semibold"
              >
                返回回放列表
              </button>
            </div>
          ) : currentFrame ? (
            <>
              <ArenaCanvas
                modeId={modeId}
                mapInfo={currentFrame.map}
                stateData={currentFrame.state}
                eventLasers={[]}
                explosions={explosions}
                killFeed={[]}
                onOpenSetup={onBackHome}
                isReplay
                shotOverlay={highlightShots && shots && parsed
                  ? { shots, future: showFuture, dt: 1 / parsed.fps }
                  : undefined}
              />
              <div className="absolute top-2.5 left-3 px-2.5 py-1 rounded-md bg-zinc-900/80 text-white font-mono text-xs font-bold flex items-center gap-1.5 pointer-events-none">
                <span
                  className={
                    playing
                      ? 'w-2 h-2 rounded-full bg-amber-400 animate-pulse'
                      : 'w-2 h-2 rounded-full bg-zinc-400'
                  }
                />
                <span>
                  {roundCount > 1 ? `R${currentFrame.roundIndex}/${roundCount} · ` : ''}
                  {playing ? `REPLAY ${speed}x` : isRoundEnd ? '本局结束' : 'PAUSED'} ·{' '}
                  {currentFrame.state.final_showdown
                    ? `FINAL SHOWDOWN · ${formatClock(currentFrame.state.time_left)}`
                    : formatClock(currentFrame.state.time_left)}
                </span>
              </div>

              {/* Manual round advance prompt at the end of a round */}
              {isRoundEnd && roundCount > 1 && (
                <div className="absolute bottom-3 left-1/2 -translate-x-1/2 px-4 py-2 rounded-xl bg-zinc-900/90 text-white text-xs font-semibold flex items-center gap-3 shadow-lg">
                  <span>第 {currentFrame.roundIndex} 小局回放结束</span>
                  <button
                    type="button"
                    onClick={() => {
                      seekTo(0);
                      setPlaying(true);
                    }}
                    className="px-2.5 py-1 rounded-lg bg-zinc-700 hover:bg-zinc-600 text-white font-medium"
                  >
                    重播本局
                  </button>
                  {hasNextRound && (
                    <button
                      type="button"
                      onClick={() => selectRound(activeRoundIdx + 1, true)}
                      className="px-3 py-1 rounded-lg bg-white text-zinc-900 font-bold hover:bg-zinc-200"
                    >
                      下一小局 (R{currentFrame.roundIndex + 1}) →
                    </button>
                  )}
                </div>
              )}
            </>
          ) : (
            <div className="w-full h-full flex items-center justify-center text-xs text-zinc-500">
              该录像暂无可播放帧数据
            </div>
          )}
        </main>

        {/* Transport & Scrubber Footer */}
        <footer className="shrink-0 bg-white border-t border-[#d4d4d8] px-5 py-3 space-y-2">
          <div className="relative pt-1">
            <div className="relative flex items-center">
              <input
                type="range"
                min={0}
                max={Math.max(0, totalFrames - 1)}
                value={frameIdx}
                disabled={totalFrames <= 1}
                onChange={(e) => seekTo(Number(e.target.value))}
                className="w-full accent-zinc-900 cursor-pointer relative z-10"
              />
              {activeRound && activeRound.markers.length > 0 && (
                <div className="absolute inset-x-2 top-1/2 -translate-y-1/2 h-2 pointer-events-none">
                  {activeRound.markers.map((m, idx) => (
                    <span
                      key={`${m.kind}_${m.frameIdx}_${idx}`}
                      style={{ left: `${m.pct}%` }}
                      title={m.title}
                      className={
                        m.kind === 'final_showdown'
                          ? 'absolute -top-0.5 w-1.5 h-3 rounded-full bg-amber-500'
                          : 'absolute -top-0.5 w-1.5 h-3 rounded-full bg-rose-500'
                      }
                    />
                  ))}
                </div>
              )}
            </div>

            <div className="flex items-center justify-between text-xs font-mono text-zinc-400 mt-0.5">
              <span className="text-zinc-800 font-bold tabular-nums">
                {formatClock(currentFrame?.roundTime ?? 0)}
              </span>
              <div className="hidden sm:flex items-center gap-3 text-xs font-sans">
                <span className="inline-flex items-center gap-1">
                  <span className="w-2 h-2 rounded-full bg-rose-500" />
                  击杀
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="w-2 h-2 rounded-full bg-amber-500" />
                  FINAL SHOWDOWN
                </span>
              </div>
              <span className="tabular-nums">{formatClock(activeRound?.duration ?? 0)}</span>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={!parsed}
                onClick={() => parsed && seekTo(framePosRef.current - parsed.fps * 5)}
                className="px-2.5 py-1 rounded-lg border border-[#d4d4d8] text-xs font-mono font-semibold text-zinc-700 hover:bg-zinc-100 disabled:opacity-40"
              >
                -5s
              </button>
              <button
                type="button"
                disabled={!parsed}
                onClick={() => {
                  if (!playing && frameIdx >= totalFrames - 1) {
                    seekTo(0);
                  }
                  setPlaying((p) => !p);
                }}
                className="px-4 py-1 rounded-lg bg-zinc-900 text-white text-xs font-bold hover:bg-zinc-700 min-w-[76px] disabled:opacity-40"
              >
                {playing ? '暂停' : frameIdx >= totalFrames - 1 ? '重播' : '播放'}
              </button>
              <button
                type="button"
                disabled={!parsed}
                onClick={() => parsed && seekTo(framePosRef.current + parsed.fps * 5)}
                className="px-2.5 py-1 rounded-lg border border-[#d4d4d8] text-xs font-mono font-semibold text-zinc-700 hover:bg-zinc-100 disabled:opacity-40"
              >
                +5s
              </button>

              {roundCount > 1 && (
                <div className="hidden sm:flex items-center gap-1 ml-2 pl-2 border-l border-zinc-200">
                  <button
                    type="button"
                    disabled={!hasPrevRound}
                    onClick={() => selectRound(activeRoundIdx - 1, true)}
                    className="px-2 py-1 rounded-lg border border-[#d4d4d8] text-xs font-semibold text-zinc-700 hover:bg-zinc-100 disabled:opacity-35"
                  >
                    ← 上一局
                  </button>
                  <button
                    type="button"
                    disabled={!hasNextRound}
                    onClick={() => selectRound(activeRoundIdx + 1, true)}
                    className="px-2 py-1 rounded-lg border border-[#d4d4d8] text-xs font-semibold text-zinc-700 hover:bg-zinc-100 disabled:opacity-35"
                  >
                    下一局 →
                  </button>
                </div>
              )}
            </div>

            <div className="flex items-center gap-4 text-xs font-semibold text-zinc-700">
              <label className="flex cursor-pointer items-center gap-1.5">
                <input
                  type="checkbox"
                  className="accent-[#ed4718]"
                  checked={highlightShots}
                  onChange={(e) => setHighlightShots(e.target.checked)}
                />
                高亮致命子弹
              </label>
              <label className="flex cursor-pointer items-center gap-1.5 has-disabled:cursor-default has-disabled:opacity-40">
                <input
                  type="checkbox"
                  className="accent-[#ed4718]"
                  disabled={!highlightShots}
                  checked={highlightShots && showFuture}
                  onChange={(e) => setShowFuture(e.target.checked)}
                />
                显示后续路径
              </label>
            </div>
            <div className="flex items-center gap-1 border border-[#d4d4d8] rounded-lg p-0.5 text-xs font-mono">
              {SPEED_OPTIONS.map((opt) => (
                <button
                  key={opt}
                  type="button"
                  onClick={() => setSpeed(opt)}
                  className={
                    speed === opt
                      ? 'px-2 py-0.5 rounded bg-zinc-900 text-white font-bold'
                      : 'px-2 py-0.5 rounded text-zinc-600 hover:bg-zinc-100'
                  }
                >
                  {opt}x
                </button>
              ))}
            </div>
          </div>
        </footer>
      </div>

      {/* Right Dark Ranking Rail synced to Replay Frame */}
      <Sidebar
        modeId={modeId}
        tanks={currentFrame?.state.tanks ?? []}
        standings={currentFrame?.state.standings ?? []}
        scoreboardSchema={[]}
        hasMatch={Boolean(currentFrame)}
      />
    </div>
  );
}
