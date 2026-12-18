import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type {
  GameModeId,
  KillFeedEntry,
  MapInfo,
  WsStateFrame,
} from '../types/arena';
import type { ActiveExplosion, ActiveLaserFlash } from '../hooks/useArenaSocket';
import {
  cellToCanvasRect,
  computeBoardLayout,
  computeDprSize,
  extractLaserPoint,
  isOuterBoundaryWall,
  worldToCanvas,
} from '../utils/canvasMath';
import { getReadableAccentColor, isLightColor } from '../utils/color';
import { drawReplayShots, type ShotOverlay } from '../utils/drawReplayShots';
import { MiniTankIcon } from './MiniTankIcon';

interface ArenaCanvasProps {
  modeId: GameModeId;
  mapInfo: MapInfo | null;
  stateData: WsStateFrame | null;
  eventLasers: ReadonlyArray<ActiveLaserFlash>;
  explosions: ReadonlyArray<ActiveExplosion>;
  killFeed: ReadonlyArray<KillFeedEntry>;
  onOpenSetup: () => void;
  onShowSummary?: () => void;
  isReplay?: boolean;
  shotOverlay?: ShotOverlay;
}

interface ActiveHitFx {
  startedAt: number;
  durationMs: number;
  prevHp: number;
  sparks: Array<{ angle: number; speed: number; len: number }>;
}

interface ExplosionGeom {
  shards: Array<{
    angle: number;
    speed: number;
    spin: number;
    w: number;
    h: number;
    isTread: boolean;
  }>;
  sparks: Array<{
    angle: number;
    speed: number;
    len: number;
    warm: boolean;
  }>;
}

const EXPLOSION_PLUMES = [
  { dx: 0, dy: 0, r: 0.24, delay: 0.0 },
  { dx: -0.14, dy: -0.09, r: 0.17, delay: 0.03 },
  { dx: 0.15, dy: -0.07, r: 0.16, delay: 0.04 },
  { dx: -0.11, dy: 0.13, r: 0.16, delay: 0.05 },
  { dx: 0.13, dy: 0.12, r: 0.18, delay: 0.02 },
  { dx: 0.02, dy: -0.15, r: 0.14, delay: 0.06 },
] as const;

function hashStringSeed(str: string): number {
  let h = 2166136261 >>> 0;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619) >>> 0;
  }
  return h || 1;
}

function buildExplosionGeom(id: string): ExplosionGeom {
  let s = hashStringSeed(id);
  const rnd = () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 4294967296;
  };
  const shards: ExplosionGeom['shards'] = [];
  for (let i = 0; i < 8; i++) {
    const base = (i / 8) * Math.PI * 2 + (rnd() - 0.5) * 0.45;
    shards.push({
      angle: base,
      speed: 0.46 + rnd() * 0.4,
      spin: (rnd() - 0.5) * 9,
      w: 0.055 + rnd() * 0.042,
      h: 0.03 + rnd() * 0.026,
      isTread: i % 3 === 0,
    });
  }
  const sparks: ExplosionGeom['sparks'] = [];
  for (let i = 0; i < 12; i++) {
    const base = (i / 12) * Math.PI * 2 + (rnd() - 0.5) * 0.3;
    sparks.push({
      angle: base,
      speed: 0.62 + rnd() * 0.5,
      len: 0.08 + rnd() * 0.075,
      warm: i % 2 === 0,
    });
  }
  return { shards, sparks };
}

function buildHitSparks(seed: number): ActiveHitFx['sparks'] {
  let s = seed >>> 0;
  const rnd = () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 4294967296;
  };
  const out: ActiveHitFx['sparks'] = [];
  for (let i = 0; i < 6; i++) {
    const angle = (i / 6) * Math.PI * 2 + (rnd() - 0.5) * 0.55;
    out.push({
      angle,
      speed: 0.28 + rnd() * 0.22,
      len: 0.06 + rnd() * 0.045,
    });
  }
  return out;
}

function isRedOrOrangeColor(hex: string): boolean {
  const clean = hex.trim().replace(/^#/, '');
  if (clean.length !== 6) return false;
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return r >= 180 && g <= 145 && b <= 90;
}

export function ArenaCanvas({
  modeId,
  mapInfo,
  stateData,
  eventLasers,
  explosions,
  killFeed,
  onOpenSetup,
  onShowSummary,
  isReplay = false,
  shotOverlay,
}: ArenaCanvasProps) {
  const stageRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const stageSizeRef = useRef<{ width: number; height: number }>({ width: 0, height: 0 });
  const canvasStyleSizeRef = useRef<{ width: number; height: number }>({ width: 0, height: 0 });
  const rafIdRef = useRef<number>(0);
  const drawFnRef = useRef<(() => void) | null>(null);
  const hitFxRef = useRef<Map<string, ActiveHitFx>>(new Map());
  const prevTankStateRef = useRef<Map<string, { hp: number; flashing: boolean }>>(new Map());
  const lastFrameMetaRef = useRef<{ round: number; tick: number }>({ round: -1, tick: -1 });
  const explosionGeomCacheRef = useRef<Map<string, ExplosionGeom>>(new Map());
  const [roundProgress, setRoundProgress] = useState(100);

  const partitionedWalls = useMemo(() => {
    if (!mapInfo) {
      return { outerWalls: [] as MapInfo['walls'], innerWalls: [] as MapInfo['walls'] };
    }
    const outerWalls: MapInfo['walls'] = [];
    const innerWalls: MapInfo['walls'] = [];
    for (const w of mapInfo.walls) {
      if (isOuterBoundaryWall(w, mapInfo.cols, mapInfo.rows, mapInfo.cell_size)) {
        outerWalls.push(w);
      } else {
        innerWalls.push(w);
      }
    }
    return { outerWalls, innerWalls };
  }, [mapInfo]);

  const renderDataRef = useRef({
    shotOverlay,
    mapInfo,
    stateData,
    eventLasers,
    explosions,
    outerWalls: partitionedWalls.outerWalls,
    innerWalls: partitionedWalls.innerWalls,
  });
  renderDataRef.current = {
    shotOverlay,
    mapInfo,
    stateData,
    eventLasers,
    explosions,
    outerWalls: partitionedWalls.outerWalls,
    innerWalls: partitionedWalls.innerWalls,
  };

  const scheduleDraw = useCallback(() => {
    if (rafIdRef.current !== 0) return;
    rafIdRef.current = window.requestAnimationFrame(() => {
      rafIdRef.current = 0;
      drawFnRef.current?.();
    });
  }, []);

  // Track newly damaged tanks (works seamlessly in both live matches and replay playback)
  useEffect(() => {
    if (!stateData) {
      hitFxRef.current.clear();
      prevTankStateRef.current.clear();
      lastFrameMetaRef.current = { round: -1, tick: -1 };
      return;
    }
    const prevMeta = lastFrameMetaRef.current;
    const resetTracking =
      prevMeta.round !== stateData.round || stateData.tick < prevMeta.tick;
    lastFrameMetaRef.current = { round: stateData.round, tick: stateData.tick };

    if (resetTracking) {
      hitFxRef.current.clear();
      prevTankStateRef.current.clear();
    }

    const nowMs = performance.now();
    for (const t of stateData.tanks) {
      const flashing = (t.hit_flash_timer ?? 0) > 0;
      const prev = prevTankStateRef.current.get(t.id);
      if (t.alive && prev) {
        const hpDropped = t.hp < prev.hp;
        const flashStarted = flashing && !prev.flashing;
        if (hpDropped || flashStarted) {
          hitFxRef.current.set(t.id, {
            startedAt: nowMs,
            durationMs: 320,
            prevHp: hpDropped ? prev.hp : Math.min(t.max_hp, t.hp + 1),
            sparks: buildHitSparks(hashStringSeed(`${t.id}_${stateData.tick}`)),
          });
        }
      }
      prevTankStateRef.current.set(t.id, { hp: t.hp, flashing });
    }
  }, [stateData]);

  const showRoundWinner = Boolean(
    !isReplay && modeId === 'free_for_all' && stateData?.round_over && !stateData?.match_over,
  );
  const roundKey = stateData?.round ?? 0;

  // Smooth 3-second countdown bar for inter-round winner overlay
  useEffect(() => {
    if (!showRoundWinner) {
      setRoundProgress(100);
      return;
    }
    const start = performance.now();
    const duration = 3000;
    let raf = 0;
    const tick = () => {
      const pct = Math.max(0, 100 - ((performance.now() - start) / duration) * 100);
      setRoundProgress(pct);
      if (pct > 0) {
        raf = window.requestAnimationFrame(tick);
      }
    };
    raf = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(raf);
  }, [showRoundWinner, roundKey]);

  // Stable draw routine reading latest props from renderDataRef (never recreates ResizeObserver or leaks RAF)
  useEffect(() => {
    drawFnRef.current = () => {
      const stage = stageRef.current;
      const canvas = canvasRef.current;
      const {
        mapInfo: curMap,
        stateData: curState,
        eventLasers: curLasers,
        shotOverlay: overlay,
        explosions: curExplosions,
        outerWalls,
        innerWalls,
      } = renderDataRef.current;
      if (!stage || !canvas || !curMap) return;

      let stageW = stageSizeRef.current.width;
      let stageH = stageSizeRef.current.height;
      if (stageW <= 0 || stageH <= 0) {
        stageW = stage.clientWidth;
        stageH = stage.clientHeight;
        stageSizeRef.current = { width: stageW, height: stageH };
      }

      const layout = computeBoardLayout(
        stageW,
        stageH,
        curMap.cols,
        curMap.rows,
        curMap.cell_size,
        8,
      );
      if (layout.cellPx <= 0) return;

      const dprSize = computeDprSize(
        layout.canvasWidth,
        layout.canvasHeight,
        window.devicePixelRatio || 1,
      );
      if (
        canvasStyleSizeRef.current.width !== layout.canvasWidth ||
        canvasStyleSizeRef.current.height !== layout.canvasHeight
      ) {
        canvas.style.width = `${layout.canvasWidth}px`;
        canvas.style.height = `${layout.canvasHeight}px`;
        canvasStyleSizeRef.current = {
          width: layout.canvasWidth,
          height: layout.canvasHeight,
        };
      }
      if (canvas.width !== dprSize.pixelWidth || canvas.height !== dprSize.pixelHeight) {
        canvas.width = dprSize.pixelWidth;
        canvas.height = dprSize.pixelHeight;
      }

      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      ctx.setTransform(dprSize.dpr, 0, 0, dprSize.dpr, 0, 0);

      // 1. Soft warm light arena board (clean contrast like reference)
      ctx.fillStyle = '#f3f3f1';
      ctx.fillRect(0, 0, layout.canvasWidth, layout.canvasHeight);

      const cell = layout.cellPx;
      const elapsed = curState?.elapsed ?? 0;

      // 2. BFS Hazard & Warning cells
      if (curState) {
        const pulse = 0.14 + 0.06 * Math.sin(elapsed * 5);
        for (const [c, r] of curState.hazard_cells) {
          const rect = cellToCanvasRect(c, r, layout);
          ctx.fillStyle = 'rgba(239, 68, 68, 0.22)';
          ctx.fillRect(rect.x, rect.y, rect.size, rect.size);
          ctx.strokeStyle = 'rgba(220, 38, 38, 0.25)';
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(rect.x + 4, rect.y + rect.size - 4);
          ctx.lineTo(rect.x + rect.size - 4, rect.y + 4);
          ctx.stroke();
        }
        for (const [c, r] of curState.warning_cells) {
          const rect = cellToCanvasRect(c, r, layout);
          ctx.fillStyle = `rgba(245, 158, 11, ${pulse.toFixed(2)})`;
          ctx.fillRect(rect.x + 2, rect.y + 2, rect.size - 4, rect.size - 4);
          ctx.strokeStyle = 'rgba(217, 119, 6, 0.55)';
          ctx.lineWidth = 1.2;
          ctx.setLineDash([4, 3]);
          ctx.strokeRect(rect.x + 3, rect.y + 3, rect.size - 6, rect.size - 6);
          ctx.setLineDash([]);
        }
      }

      // 3. Maze walls (batched path strokes; handle FINAL SHOWDOWN wall_blink & walls_dissolved)
      const wallsDissolved = curState?.walls_dissolved ?? false;
      const wallBlink = curState?.wall_blink ?? false;
      const blinkHideInner = wallBlink && Math.floor(elapsed * 8) % 2 === 0;

      ctx.save();
      ctx.lineWidth = Math.max(3, cell * 0.055);
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      ctx.strokeStyle = '#2b303a';
      ctx.beginPath();
      for (const w of outerWalls) {
        const [x1, y1] = worldToCanvas(w.x1, w.y1, layout);
        const [x2, y2] = worldToCanvas(w.x2, w.y2, layout);
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
      }
      if (!wallsDissolved && !wallBlink) {
        for (const w of innerWalls) {
          const [x1, y1] = worldToCanvas(w.x1, w.y1, layout);
          const [x2, y2] = worldToCanvas(w.x2, w.y2, layout);
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
        }
      }
      if (wallsDissolved && curState?.showdown_walls && curState.showdown_walls.length > 0) {
        for (const w of curState.showdown_walls) {
          const [x1, y1] = worldToCanvas(w.x1, w.y1, layout);
          const [x2, y2] = worldToCanvas(w.x2, w.y2, layout);
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
        }
      }
      ctx.stroke();

      if (!wallsDissolved && wallBlink && innerWalls.length > 0) {
        ctx.strokeStyle = blinkHideInner ? '#fca5a5' : '#dc2626';
        ctx.beginPath();
        for (const w of innerWalls) {
          const [x1, y1] = worldToCanvas(w.x1, w.y1, layout);
          const [x2, y2] = worldToCanvas(w.x2, w.y2, layout);
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
        }
        ctx.stroke();
      }
      ctx.restore();

      const stateData = curState;
      const eventLasers = curLasers;
      const explosions = curExplosions;

      // 3.5 Subtle death markers on battlefield while tank is dead (FFA & DM respawn window)
      if (stateData) {
        for (const t of stateData.tanks) {
          if (t.alive) continue;
          const [dx, dy] = worldToCanvas(t.x, t.y, layout);
          ctx.save();
          ctx.fillStyle = 'rgba(161, 161, 170, 0.22)';
          ctx.beginPath();
          ctx.arc(dx, dy, cell * 0.15, 0, Math.PI * 2);
          ctx.fill();
          ctx.strokeStyle = 'rgba(113, 113, 122, 0.55)';
          ctx.lineWidth = 1.4;
          const xr = cell * 0.055;
          ctx.beginPath();
          ctx.moveTo(dx - xr, dy - xr);
          ctx.lineTo(dx + xr, dy + xr);
          ctx.moveTo(dx + xr, dy - xr);
          ctx.lineTo(dx - xr, dy + xr);
          ctx.stroke();
          ctx.restore();
        }
      }

      // 4. Compact icon-only power-ups (no text labels)
      if (stateData && stateData.powerups.length > 0) {
        const box = Math.max(15, Math.min(22, cell * 0.21));
        const r = box * 0.5;
        const pulse = 1 + Math.sin(elapsed * 3.8) * 0.04;
        for (const p of stateData.powerups) {
          const [px, py] = worldToCanvas(p.x, p.y, layout);
          const color =
            p.item_type === 'shotgun'
              ? '#ea580c'
              : p.item_type === 'shield'
                ? '#0284c7'
                : p.item_type === 'laser'
                  ? '#db2777'
                  : '#52525b';

          ctx.save();
          ctx.translate(px, py);
          ctx.scale(pulse, pulse);

          ctx.fillStyle = '#ffffff';
          ctx.strokeStyle = color;
          ctx.lineWidth = 1.6;
          ctx.beginPath();
          ctx.roundRect(-r, -r, box, box, 4);
          ctx.fill();
          ctx.stroke();

          ctx.strokeStyle = color;
          ctx.fillStyle = color;
          ctx.lineCap = 'round';
          ctx.lineJoin = 'round';

          if (p.item_type === 'shotgun') {
            ctx.lineWidth = 1.4;
            const originX = -r * 0.52;
            const rays: Array<[number, number]> = [
              [r * 0.42, -r * 0.46],
              [r * 0.54, 0],
              [r * 0.42, r * 0.46],
            ];
            for (const [tx, ty] of rays) {
              ctx.beginPath();
              ctx.moveTo(originX, 0);
              ctx.lineTo(tx - r * 0.14, ty * 0.85);
              ctx.stroke();
              ctx.beginPath();
              ctx.arc(tx, ty, Math.max(1.4, box * 0.08), 0, Math.PI * 2);
              ctx.fill();
            }
          } else if (p.item_type === 'shield') {
            ctx.fillStyle = 'rgba(2, 132, 199, 0.16)';
            ctx.lineWidth = 1.6;
            ctx.beginPath();
            ctx.moveTo(0, -r * 0.56);
            ctx.lineTo(r * 0.48, -r * 0.34);
            ctx.lineTo(r * 0.42, r * 0.16);
            ctx.quadraticCurveTo(r * 0.28, r * 0.46, 0, r * 0.58);
            ctx.quadraticCurveTo(-r * 0.28, r * 0.46, -r * 0.42, r * 0.16);
            ctx.lineTo(-r * 0.48, -r * 0.34);
            ctx.closePath();
            ctx.fill();
            ctx.stroke();
          } else if (p.item_type === 'laser') {
            ctx.lineWidth = 1.7;
            ctx.beginPath();
            ctx.moveTo(-r * 0.54, r * 0.42);
            ctx.lineTo(0, -r * 0.44);
            ctx.lineTo(r * 0.52, r * 0.3);
            ctx.stroke();
            ctx.beginPath();
            ctx.arc(-r * 0.54, r * 0.42, Math.max(1.5, box * 0.085), 0, Math.PI * 2);
            ctx.fill();
            ctx.beginPath();
            ctx.arc(0, -r * 0.44, Math.max(1.5, box * 0.085), 0, Math.PI * 2);
            ctx.fill();
          } else {
            ctx.beginPath();
            ctx.arc(0, 0, r * 0.35, 0, Math.PI * 2);
            ctx.fill();
          }
          ctx.restore();
        }
      }

      // 5. Active Laser Beams & Charging Guide Lines
      const nowMs = performance.now();
      const allBeams: Array<{ points: Array<[number, number]>; alpha: number }> = [];
      const guideByShooter = new Map<string, { points: Array<[number, number]>; progress: number }>();

      if (stateData?.lasers) {
        for (const l of stateData.lasers) {
          if (!l.points || l.points.length < 2) continue;
          const dur = l.duration || 0.25;
          const rem = l.remaining_time ?? dur;
          if (l.kind === 'aim') {
            const progress = dur > 0 ? Math.max(0, Math.min(1, 1 - rem / dur)) : 1;
            guideByShooter.set(l.shooter_id ?? `aim_${guideByShooter.size}`, {
              points: l.points.map(extractLaserPoint),
              progress,
            });
          } else {
            allBeams.push({
              points: l.points.map(extractLaserPoint),
              alpha: Math.max(0.15, Math.min(1, rem / dur)),
            });
          }
        }
      }
      if (stateData?.tanks) {
        for (const t of stateData.tanks) {
          if (!t.alive) continue;
          const aw = t.active_weapon;
          if (
            aw?.id === 'laser' &&
            (aw.charge_timer ?? 0) > 0 &&
            aw.aim_points &&
            aw.aim_points.length >= 2
          ) {
            const dur = aw.charge_duration || 0.25;
            const rem = aw.charge_timer ?? 0;
            const progress = dur > 0 ? Math.max(0, Math.min(1, 1 - rem / dur)) : 1;
            guideByShooter.set(t.id, {
              points: aw.aim_points.map(extractLaserPoint),
              progress,
            });
          }
        }
      }
      for (const l of eventLasers) {
        if (l.expiresAt <= nowMs || l.points.length < 2) continue;
        allBeams.push({
          points: l.points.map(extractLaserPoint),
          alpha: Math.max(0.15, Math.min(1, (l.expiresAt - nowMs) / l.durationMs)),
        });
      }
      for (const guide of guideByShooter.values()) {
        if (guide.points.length < 2) continue;
        ctx.save();
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';

        // 1.5px amber dashed tactical sight (no glow, no bounce decorations)
        ctx.setLineDash([6, 6]);
        ctx.strokeStyle = `rgba(217, 119, 6, ${(0.72 + 0.23 * guide.progress).toFixed(2)})`;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        guide.points.forEach(([wx, wy], i) => {
          const [cx, cy] = worldToCanvas(wx, wy, layout);
          if (i === 0) ctx.moveTo(cx, cy);
          else ctx.lineTo(cx, cy);
        });
        ctx.stroke();
        ctx.setLineDash([]);

        // End crosshair reticle
        const [ex, ey] = worldToCanvas(
          guide.points[guide.points.length - 1][0],
          guide.points[guide.points.length - 1][1],
          layout,
        );
        ctx.strokeStyle = '#d97706';
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(ex, ey, 5.5, 0, Math.PI * 2);
        ctx.moveTo(ex - 9, ey);
        ctx.lineTo(ex - 3, ey);
        ctx.moveTo(ex + 3, ey);
        ctx.lineTo(ex + 9, ey);
        ctx.moveTo(ex, ey - 9);
        ctx.lineTo(ex, ey - 3);
        ctx.moveTo(ex, ey + 3);
        ctx.lineTo(ex, ey + 9);
        ctx.stroke();

        // Muzzle charge seed dot
        const [sx0, sy0] = worldToCanvas(guide.points[0][0], guide.points[0][1], layout);
        const [sx1, sy1] = worldToCanvas(guide.points[1][0], guide.points[1][1], layout);
        const sLen = Math.hypot(sx1 - sx0, sy1 - sy0);
        if (sLen > 1e-3) {
          const ux = (sx1 - sx0) / sLen;
          const uy = (sy1 - sy0) / sLen;
          const mx = sx0 + ux * cell * 0.2;
          const my = sy0 + uy * cell * 0.2;
          ctx.fillStyle = 'rgba(245, 158, 11, 0.35)';
          ctx.beginPath();
          ctx.arc(mx, my, 6.5, 0, Math.PI * 2);
          ctx.fill();
          ctx.fillStyle = '#f59e0b';
          ctx.beginPath();
          ctx.arc(mx, my, 2.8, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      }
      for (const beam of allBeams) {
        if (beam.points.length < 2) continue;
        ctx.save();
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        ctx.beginPath();
        beam.points.forEach(([wx, wy], i) => {
          const [cx, cy] = worldToCanvas(wx, wy, layout);
          if (i === 0) ctx.moveTo(cx, cy);
          else ctx.lineTo(cx, cy);
        });
        // 3-layer high-energy beam: wide magenta halo + solid body + white core
        ctx.strokeStyle = `rgba(219, 39, 119, ${(beam.alpha * 0.28).toFixed(2)})`;
        ctx.lineWidth = 18;
        ctx.stroke();

        ctx.strokeStyle = `rgba(219, 39, 119, ${(beam.alpha * 0.94).toFixed(2)})`;
        ctx.lineWidth = 7;
        ctx.stroke();

        ctx.strokeStyle = `rgba(255, 255, 255, ${(beam.alpha * 0.98).toFixed(2)})`;
        ctx.lineWidth = 2.8;
        ctx.stroke();

        // Muzzle blast ring & core flash
        const [bx0, by0] = worldToCanvas(beam.points[0][0], beam.points[0][1], layout);
        const [bx1, by1] = worldToCanvas(beam.points[1][0], beam.points[1][1], layout);
        const bLen = Math.hypot(bx1 - bx0, by1 - by0);
        if (bLen > 1e-3) {
          const ux = (bx1 - bx0) / bLen;
          const uy = (by1 - by0) / bLen;
          const mx = bx0 + ux * cell * 0.2;
          const my = by0 + uy * cell * 0.2;
          ctx.strokeStyle = `rgba(219, 39, 119, ${(beam.alpha * 0.7).toFixed(2)})`;
          ctx.lineWidth = 2.2;
          ctx.beginPath();
          ctx.arc(mx, my, 12, 0, Math.PI * 2);
          ctx.stroke();
          ctx.fillStyle = `rgba(255, 255, 255, ${beam.alpha.toFixed(2)})`;
          ctx.beginPath();
          ctx.arc(mx, my, 5.5, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      }

      // 6. Bullets
      if (stateData) {
        ctx.save();
        ctx.fillStyle = '#18181b';
        const br = Math.max(3, cell * 0.042);
        for (const b of stateData.bullets) {
          const [bx, by] = worldToCanvas(b.x, b.y, layout);
          ctx.beginPath();
          ctx.arc(bx, by, br, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      }

      // 轨迹盖在普通子弹上方，坦克和爆炸仍位于最上层。
      if (stateData && overlay) drawReplayShots(ctx, layout, stateData.tick, overlay);

      // 7. Tanks
      let hasActiveAnim = false;
      if (stateData) {
        const bodyL = cell * 0.3;
        const bodyW = cell * 0.24;
        for (const t of stateData.tanks) {
          if (!t.alive) continue;
          const [px, py] = worldToCanvas(t.x, t.y, layout);

          const readableColor = getReadableAccentColor(t.color);

          // Invulnerability ring
          if (t.invuln || (t.invuln_timer ?? 0) > 0) {
            ctx.save();
            ctx.strokeStyle = readableColor;
            ctx.globalAlpha = 0.55;
            ctx.lineWidth = 1.6;
            ctx.setLineDash([4, 4]);
            ctx.beginPath();
            ctx.arc(px, py, cell * 0.26, elapsed * 2, elapsed * 2 + Math.PI * 2);
            ctx.stroke();
            ctx.restore();
          }

          // Shield protective ring (solid full ring for 1 hit, segmented arcs for multi-hit)
          const shieldStacks = t.buffs?.find((b) => b.id === 'shield')?.stacks ?? 0;
          if (shieldStacks > 0) {
            const shieldR = cell * 0.27;
            ctx.save();
            ctx.strokeStyle = '#0284c7';
            ctx.lineWidth = 2.6;
            ctx.lineCap = 'round';
            if (shieldStacks === 1) {
              ctx.fillStyle = 'rgba(2, 132, 199, 0.10)';
              ctx.beginPath();
              ctx.arc(px, py, shieldR, 0, Math.PI * 2);
              ctx.fill();
              ctx.stroke();
            } else {
              for (let s = 0; s < shieldStacks; s++) {
                const startA = -Math.PI / 2 + s * ((Math.PI * 2) / shieldStacks) + 0.14;
                const endA = startA + (Math.PI * 2) / shieldStacks - 0.28;
                ctx.beginPath();
                ctx.arc(px, py, shieldR, startA, endA);
                ctx.stroke();
              }
            }
            ctx.restore();
          }

          // Laser charging progress arc (amber) or idle short aim sight
          const chargingGuide = guideByShooter.get(t.id);
          if (chargingGuide) {
            ctx.save();
            ctx.strokeStyle = 'rgba(245, 158, 11, 0.25)';
            ctx.lineWidth = 2.6;
            ctx.beginPath();
            ctx.arc(px, py, cell * 0.24, 0, Math.PI * 2);
            ctx.stroke();

            ctx.strokeStyle = '#f59e0b';
            ctx.lineCap = 'round';
            ctx.lineWidth = 3;
            ctx.beginPath();
            ctx.arc(
              px,
              py,
              cell * 0.24,
              -Math.PI / 2,
              -Math.PI / 2 + Math.PI * 2 * Math.max(0.05, chargingGuide.progress),
            );
            ctx.stroke();
            ctx.restore();
          } else if (t.active_weapon?.id === 'laser') {
            ctx.save();
            ctx.strokeStyle = 'rgba(219, 39, 119, 0.45)';
            ctx.lineWidth = 1.4;
            ctx.setLineDash([4, 3]);
            ctx.beginPath();
            ctx.moveTo(px + Math.cos(t.angle) * bodyL * 0.65, py + Math.sin(t.angle) * bodyL * 0.65);
            ctx.lineTo(px + Math.cos(t.angle) * cell * 0.95, py + Math.sin(t.angle) * cell * 0.95);
            ctx.stroke();
            ctx.restore();
          }

          // Beautified chunky rounded tank sprite (treads + hull + barrel + turret + shadow)
          const hitFx = hitFxRef.current.get(t.id);
          const hitAgeSec = hitFx ? (nowMs - hitFx.startedAt) / 1000 : 99;
          const hitActive = hitFx !== undefined && hitAgeSec >= 0 && hitAgeSec * 1000 < hitFx.durationMs;
          if (hitActive) {
            hasActiveAnim = true;
          } else if (hitFx && hitAgeSec * 1000 >= hitFx.durationMs) {
            hitFxRef.current.delete(t.id);
          }

          const serverFlashing = (t.hit_flash_timer ?? 0) > 0;
          const inFlashWindow = (hitActive && hitAgeSec < 0.2) || serverFlashing;
          const lightTank = isLightColor(t.color);

          let jx = 0;
          let jy = 0;
          if (hitActive && hitAgeSec < 0.16) {
            const decay = 1 - hitAgeSec / 0.16;
            const amp = Math.max(2.0, cell * 0.03) * decay;
            jx = Math.sin(hitAgeSec * 95) * amp;
            jy = Math.cos(hitAgeSec * 115) * amp * 0.7;
          }

          let fillColor = t.color;
          let redOverlayAlpha = 0;
          let strokeColor = t.active_weapon?.id === 'shotgun' ? '#ea580c' : '#1f2937';
          let hullLineWidth = t.active_weapon?.id === 'shotgun' ? 2.2 : 1.6;

          if (inFlashWindow) {
            const p = hitActive ? Math.min(1, hitAgeSec / 0.2) : 0.2;
            if (lightTank) {
              // Light tanks (e.g. white): vivid crimson-red flash + deep red outline
              const alpha = p < 0.45 ? 0.85 : 0.85 * (1 - (p - 0.45) / 0.55);
              fillColor = p < 0.5 ? '#fca5a5' : t.color;
              redOverlayAlpha = alpha * 0.72;
              strokeColor = '#dc2626';
              hullLineWidth = 2.2;
            } else {
              // Colored & red tanks: sharp pure-white flash + dark/red high-contrast outline
              fillColor = p < 0.6 ? '#ffffff' : t.color;
              redOverlayAlpha = p >= 0.6 ? (1 - (p - 0.6) / 0.4) * 0.25 : 0;
              strokeColor = p < 0.6 ? '#18181b' : '#dc2626';
              hullLineWidth = 2.1;
            }
          }

          // Expanding crimson impact ring on hit
          if (hitActive && hitAgeSec < 0.28) {
            const rt = hitAgeSec / 0.28;
            const ease = 1 - (1 - rt) * (1 - rt);
            ctx.save();
            ctx.strokeStyle = `rgba(239, 68, 68, ${(0.82 * (1 - rt)).toFixed(2)})`;
            ctx.lineWidth = Math.max(1.2, 3.0 * (1 - rt));
            ctx.beginPath();
            ctx.arc(px, py, cell * (0.16 + 0.2 * ease), 0, Math.PI * 2);
            ctx.stroke();
            ctx.restore();
          }

          ctx.save();
          ctx.translate(px + jx, py + jy);
          ctx.rotate(t.angle);

          const hl = bodyL * 0.54;
          const hw = bodyW * 0.54;
          const treadH = bodyW * 0.25;

          // Soft ground drop shadow
          ctx.fillStyle = 'rgba(15, 23, 42, 0.14)';
          ctx.beginPath();
          ctx.roundRect(-hl + 1.5, -hw + 2, hl * 2, hw * 2, 4);
          ctx.fill();

          // Thick rounded dark treads
          ctx.fillStyle = '#1f2937';
          ctx.beginPath();
          ctx.roundRect(-hl * 1.04, -hw - treadH * 0.12, hl * 2.08, treadH, treadH * 0.45);
          ctx.fill();
          ctx.beginPath();
          ctx.roundRect(-hl * 1.04, hw - treadH * 0.88, hl * 2.08, treadH, treadH * 0.45);
          ctx.fill();

          // Rounded vibrant armored hull
          const ihw = hw * 0.72;
          ctx.fillStyle = fillColor;
          ctx.strokeStyle = strokeColor;
          ctx.lineWidth = hullLineWidth;
          ctx.beginPath();
          ctx.roundRect(-hl * 0.9, -ihw, hl * 1.8, ihw * 2, 4);
          ctx.fill();
          ctx.stroke();

          // Clean rear indicator line
          ctx.strokeStyle = 'rgba(31, 41, 55, 0.35)';
          ctx.lineWidth = 1.3;
          ctx.lineCap = 'round';
          ctx.beginPath();
          ctx.moveTo(-hl * 0.66, -ihw * 0.48);
          ctx.lineTo(-hl * 0.66, ihw * 0.48);
          ctx.stroke();

          // Long clean cannon barrel
          ctx.fillStyle = fillColor;
          ctx.strokeStyle = strokeColor;
          ctx.lineWidth = Math.max(1.5, hullLineWidth * 0.9);
          ctx.beginPath();
          ctx.roundRect(bodyL * 0.08, -bodyW * 0.13, bodyL * 0.6, bodyW * 0.26, 2);
          ctx.fill();
          ctx.stroke();

          // Crisp circular turret + soft highlight arc
          const tr = bodyW * 0.33;
          ctx.fillStyle = fillColor;
          ctx.beginPath();
          ctx.arc(0, 0, tr, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();

          ctx.strokeStyle = 'rgba(255, 255, 255, 0.48)';
          ctx.lineWidth = 1.3;
          ctx.beginPath();
          ctx.arc(0, 0, tr * 0.62, -Math.PI * 0.75, -Math.PI * 0.15);
          ctx.stroke();

          if (redOverlayAlpha > 0) {
            ctx.fillStyle = `rgba(239, 68, 68, ${redOverlayAlpha.toFixed(3)})`;
            ctx.beginPath();
            ctx.roundRect(-hl * 0.9, -ihw, hl * 1.8, ihw * 2, 4);
            ctx.fill();
            ctx.beginPath();
            ctx.arc(0, 0, tr, 0, Math.PI * 2);
            ctx.fill();
          }
          ctx.restore();

          // Short impact sparks on hit
          if (hitActive && hitFx && hitAgeSec < 0.24) {
            const st = hitAgeSec / 0.24;
            const ease = 1 - (1 - st) * (1 - st);
            ctx.save();
            ctx.lineCap = 'round';
            for (const sp of hitFx.sparks) {
              const dist = cell * (0.12 + sp.speed * ease);
              const len = Math.max(3, cell * sp.len * (1 - st * 0.7));
              const sx = px + Math.cos(sp.angle) * dist;
              const sy = py + Math.sin(sp.angle) * dist;
              ctx.strokeStyle = `rgba(239, 68, 68, ${(0.95 * (1 - st)).toFixed(2)})`;
              ctx.lineWidth = 1.9;
              ctx.beginPath();
              ctx.moveTo(sx, sy);
              ctx.lineTo(sx + Math.cos(sp.angle) * len, sy + Math.sin(sp.angle) * len);
              ctx.stroke();
            }
            ctx.restore();
          }

          // Segmented micro HP bar when max_hp > 1
          let labelOffsetY = bodyL * 0.78;
          if (t.max_hp > 1) {
            const segs = Math.min(t.max_hp, 6);
            const barW = Math.max(26, cell * 0.36);
            const barH = 4;
            const gap = 1.5;
            const segW = (barW - gap * (segs - 1)) / segs;
            const bx = px - barW / 2;
            const by = py - bodyL * 0.88;
            const curFilled = Math.ceil((t.hp / t.max_hp) * segs);
            const prevFilled = hitActive && hitFx
              ? Math.ceil((hitFx.prevHp / t.max_hp) * segs)
              : curFilled;
            const redOrOrange = isRedOrOrangeColor(t.color);

            for (let i = 0; i < segs; i++) {
              const filled = i < curFilled;
              const justLost = hitActive && i >= curFilled && i < prevFilled;
              if (justLost) {
                const fade = Math.max(0, 1 - hitAgeSec / 0.32);
                ctx.fillStyle = redOrOrange
                  ? `rgba(254, 240, 138, ${(0.98 * fade).toFixed(2)})`
                  : `rgba(239, 68, 68, ${(0.95 * fade).toFixed(2)})`;
                ctx.strokeStyle = '#dc2626';
                ctx.lineWidth = 1.0;
              } else {
                ctx.fillStyle = filled ? readableColor : '#e4e4e7';
                ctx.strokeStyle = '#52525b';
                ctx.lineWidth = 0.6;
              }
              ctx.fillRect(bx + i * (segW + gap), by, segW, barH);
              ctx.strokeRect(bx + i * (segW + gap), by, segW, barH);
            }
            labelOffsetY = bodyL * 1.12;
          }

          // Name label
          ctx.save();
          ctx.font = '700 12px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
          ctx.textAlign = 'center';
          ctx.fillStyle = readableColor;
          ctx.fillText(t.name, px, py - labelOffsetY);
          ctx.restore();

          // Held inventory item mini-badge below tank (visible to all)
          if (t.held_item && t.held_item.remaining_time > 0) {
            const itemType = t.held_item.id;
            const badgeColor =
              itemType === 'shotgun'
                ? '#ea580c'
                : itemType === 'shield'
                  ? '#0284c7'
                  : itemType === 'laser'
                    ? '#db2777'
                    : '#52525b';
            const badgeR = Math.max(5.5, Math.min(8, cell * 0.1));
            const bx = px + cell * 0.22;
            const by = py + cell * 0.22;
            ctx.save();
            ctx.translate(bx, by);
            ctx.fillStyle = '#ffffff';
            ctx.strokeStyle = badgeColor;
            ctx.lineWidth = 1.4;
            ctx.beginPath();
            ctx.arc(0, 0, badgeR, 0, Math.PI * 2);
            ctx.fill();
            ctx.stroke();

            ctx.fillStyle = badgeColor;
            ctx.strokeStyle = badgeColor;
            ctx.lineCap = 'round';
            ctx.lineJoin = 'round';
            if (itemType === 'shotgun') {
              ctx.lineWidth = 1.1;
              for (const [tx, ty] of [
                [badgeR * 0.45, -badgeR * 0.42],
                [badgeR * 0.55, 0],
                [badgeR * 0.45, badgeR * 0.42],
              ] as const) {
                ctx.beginPath();
                ctx.moveTo(-badgeR * 0.48, 0);
                ctx.lineTo(tx, ty);
                ctx.stroke();
              }
            } else if (itemType === 'shield') {
              ctx.lineWidth = 1.2;
              ctx.beginPath();
              ctx.moveTo(0, -badgeR * 0.52);
              ctx.lineTo(badgeR * 0.45, -badgeR * 0.25);
              ctx.lineTo(badgeR * 0.35, badgeR * 0.2);
              ctx.lineTo(0, badgeR * 0.52);
              ctx.lineTo(-badgeR * 0.35, badgeR * 0.2);
              ctx.lineTo(-badgeR * 0.45, -badgeR * 0.25);
              ctx.closePath();
              ctx.stroke();
            } else if (itemType === 'laser') {
              ctx.lineWidth = 1.25;
              ctx.beginPath();
              ctx.moveTo(-badgeR * 0.48, badgeR * 0.35);
              ctx.lineTo(0, -badgeR * 0.42);
              ctx.lineTo(badgeR * 0.48, badgeR * 0.28);
              ctx.stroke();
            }
            ctx.restore();
          }
        }
      }

      // 8. Layered Vector Destruction Explosion Effects
      const activeExIds = new Set<string>();
      for (const ex of explosions) {
        const ageMs = nowMs - ex.startedAt;
        if (ageMs < 0 || ageMs >= ex.durationMs) continue;
        hasActiveAnim = true;
        activeExIds.add(ex.id);

        let geom = explosionGeomCacheRef.current.get(ex.id);
        if (!geom) {
          geom = buildExplosionGeom(ex.id);
          explosionGeomCacheRef.current.set(ex.id, geom);
        }

        const [exX, exY] = worldToCanvas(ex.x, ex.y, layout);
        const blastDurMs = Math.min(780, ex.durationMs);
        const t = Math.min(1, ageMs / blastDurMs);
        const totalFrac = ageMs / ex.durationMs;
        const exAccent = getReadableAccentColor(ex.color);

        // 8.1 Ground scorch mark (lingers gently until explosion expires)
        const scorchAlpha = totalFrac < 0.6
          ? 0.24
          : 0.24 * Math.max(0, 1 - (totalFrac - 0.6) / 0.4);
        ctx.save();
        ctx.fillStyle = `rgba(39, 39, 42, ${scorchAlpha.toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(exX, exY, cell * 0.21, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = `rgba(24, 24, 27, ${(scorchAlpha * 0.8).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(exX, exY, cell * 0.11, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();

        if (ageMs < blastDurMs) {
          const easeOut = 1 - Math.pow(1 - t, 3);
          const easeQuad = 1 - (1 - t) * (1 - t);

          // 8.2 Dual crisp shockwave rings (fiery orange inner + faction-readable outer)
          if (t < 0.75) {
            const st = t / 0.75;
            ctx.save();
            ctx.strokeStyle = `rgba(249, 115, 22, ${(0.85 * (1 - st)).toFixed(2)})`;
            ctx.lineWidth = Math.max(1.2, 4.0 * (1 - st));
            ctx.beginPath();
            ctx.arc(exX, exY, cell * (0.11 + 0.42 * (1 - Math.pow(1 - st, 3))), 0, Math.PI * 2);
            ctx.stroke();

            ctx.strokeStyle = exAccent;
            ctx.globalAlpha = 0.55 * (1 - st);
            ctx.lineWidth = Math.max(1.0, 2.2 * (1 - st));
            ctx.beginPath();
            ctx.arc(exX, exY, cell * (0.15 + 0.52 * (1 - (1 - st) * (1 - st))), 0, Math.PI * 2);
            ctx.stroke();
            ctx.restore();
          }

          // 8.3 Multi-lobe fire -> smoke cloud plumes
          ctx.save();
          for (const pl of EXPLOSION_PLUMES) {
            const lt = Math.max(0, Math.min(1, (t - pl.delay) / (1 - pl.delay)));
            if (lt <= 0 || lt >= 1) continue;
            const expand = 1 - Math.pow(1 - lt, 3);
            const drift = 1 + lt * 0.55;
            const plX = exX + pl.dx * cell * drift;
            const plY = exY + pl.dy * cell * drift;
            const radius =
              cell * pl.r * (0.45 + 0.85 * expand) * (1 - Math.max(0, lt - 0.55) * 0.7);

            // Outer smoke cloud
            const smokeAlpha =
              lt < 0.25 ? lt * 2.2 : Math.max(0, 1 - (lt - 0.25) / 0.75) * 0.55;
            ctx.fillStyle = `rgba(63, 63, 70, ${smokeAlpha.toFixed(2)})`;
            ctx.beginPath();
            ctx.arc(plX, plY, radius * 1.15, 0, Math.PI * 2);
            ctx.fill();

            // Mid fiery orange lobe
            if (lt < 0.62) {
              const fireFade = 1 - lt / 0.62;
              ctx.fillStyle = `rgba(249, 115, 22, ${(0.92 * fireFade).toFixed(2)})`;
              ctx.beginPath();
              ctx.arc(plX, plY, radius * (0.92 * (0.4 + 0.6 * fireFade)), 0, Math.PI * 2);
              ctx.fill();
            }

            // Hot yellow-white core
            if (lt < 0.38) {
              const coreFade = 1 - lt / 0.38;
              ctx.fillStyle = `rgba(254, 240, 138, ${(0.95 * coreFade).toFixed(2)})`;
              ctx.beginPath();
              ctx.arc(plX, plY, radius * 0.55 * coreFade, 0, Math.PI * 2);
              ctx.fill();
            }
          }
          ctx.restore();

          // 8.4 High-speed golden/orange spark streaks
          if (t < 0.65) {
            const st = t / 0.65;
            const se = 1 - Math.pow(1 - st, 2.5);
            ctx.save();
            ctx.lineCap = 'round';
            for (const sp of geom.sparks) {
              const dist = cell * sp.speed * se;
              const len = Math.max(3, cell * sp.len * (1 - st * 0.8));
              const sx = exX + Math.cos(sp.angle) * dist;
              const sy = exY + Math.sin(sp.angle) * dist;
              ctx.strokeStyle = sp.warm
                ? `rgba(251, 146, 60, ${(0.95 * (1 - st)).toFixed(2)})`
                : `rgba(250, 204, 21, ${(0.95 * (1 - st)).toFixed(2)})`;
              ctx.lineWidth = Math.max(1.2, 2.3 * (1 - st * 0.5));
              ctx.beginPath();
              ctx.moveTo(sx, sy);
              ctx.lineTo(sx - Math.cos(sp.angle) * len, sy - Math.sin(sp.angle) * len);
              ctx.stroke();
            }
            ctx.restore();
          }

          // 8.5 Spinning armored hull & tread shards (dark stroke keeps white shards crisp)
          ctx.save();
          const shardFade = t < 0.6 ? 1 : Math.max(0, 1 - (t - 0.6) / 0.4);
          ctx.globalAlpha = shardFade;
          for (const sh of geom.shards) {
            const dist = cell * sh.speed * easeOut;
            const sx = exX + Math.cos(sh.angle) * dist;
            const sy = exY + Math.sin(sh.angle) * dist;
            const scale = 1 - t * 0.35;
            const sw = Math.max(2.5, cell * sh.w * scale);
            const shH = Math.max(1.8, cell * sh.h * scale);
            ctx.save();
            ctx.translate(sx, sy);
            ctx.rotate(sh.angle + sh.spin * easeQuad);
            ctx.fillStyle = sh.isTread ? '#1f2937' : ex.color;
            ctx.strokeStyle = '#1f2937';
            ctx.lineWidth = 1.3;
            ctx.beginPath();
            ctx.roundRect(-sw / 2, -shH / 2, sw, shH, 1.2);
            ctx.fill();
            ctx.stroke();
            ctx.restore();
          }
          ctx.restore();

          // 8.6 Instant bright white-hot flash (first 16%)
          if (t < 0.16) {
            const ft = 1 - t / 0.16;
            ctx.save();
            ctx.fillStyle = `rgba(255, 255, 255, ${(0.95 * ft).toFixed(2)})`;
            ctx.beginPath();
            ctx.arc(exX, exY, cell * 0.23 * ft, 0, Math.PI * 2);
            ctx.fill();
            ctx.restore();
          }
        }
      }
      if (explosionGeomCacheRef.current.size > 24) {
        for (const key of explosionGeomCacheRef.current.keys()) {
          if (!activeExIds.has(key)) explosionGeomCacheRef.current.delete(key);
        }
      }

      if (hasActiveAnim) {
        scheduleDraw();
      }
    };
  }, [scheduleDraw]);

  // Single persistent ResizeObserver for the lifetime of the canvas container
  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    const handleResize = () => {
      const w = stage.clientWidth;
      const h = stage.clientHeight;
      if (w !== stageSizeRef.current.width || h !== stageSizeRef.current.height) {
        stageSizeRef.current = { width: w, height: h };
        scheduleDraw();
      }
    };
    handleResize();
    const ro = new ResizeObserver(handleResize);
    ro.observe(stage);
    return () => {
      ro.disconnect();
      if (rafIdRef.current !== 0) {
        window.cancelAnimationFrame(rafIdRef.current);
        rafIdRef.current = 0;
      }
    };
  }, [scheduleDraw]);

  // Reset cached canvas style dimensions whenever canvas unmounts/remounts with a new map
  useEffect(() => {
    if (!mapInfo) {
      canvasStyleSizeRef.current = { width: 0, height: 0 };
      return;
    }
    scheduleDraw();
  }, [mapInfo, stateData, eventLasers, explosions, modeId, shotOverlay, scheduleDraw]);

  return (
    <div
      ref={stageRef}
      className="relative w-full h-full min-h-0 min-w-0 flex items-center justify-center bg-[#f3f3f1] overflow-hidden p-2"
    >
      {mapInfo ? (
        <canvas ref={canvasRef} className="block" />
      ) : (
        <div className="flex flex-col items-center gap-3 text-center px-4">
          <div className="text-lg font-extrabold tracking-[0.12em] text-zinc-800">
            TANK ARENA
          </div>
          <p className="text-xs text-zinc-500 max-w-xs">
            支持同屏双人本地游玩与 AI 脚本自动对战，点击下方按钮配置模式、血量、道具与选手。
          </p>
          <button
            type="button"
            onClick={onOpenSetup}
            className="px-4 py-2 rounded-lg bg-zinc-900 text-white text-xs font-semibold hover:bg-zinc-700 transition-colors"
          >
            新建对局
          </button>
        </div>
      )}

      {/* Kill feed overlay in Deathmatch */}
      {modeId === 'deathmatch' && killFeed.length > 0 && (
        <div className="absolute top-1.5 right-1.5 flex flex-col items-end gap-1 pointer-events-none">
          {killFeed.map((entry) => (
            <div
              key={entry.id}
              className="px-2 py-0.5 rounded bg-white/90 border border-zinc-200 text-xs font-medium text-zinc-800"
            >
              {entry.isSuicide ? (
                <>
                  <span
                    className="font-bold"
                    style={{ color: getReadableAccentColor(entry.victimColor) }}
                  >
                    {entry.victimName}
                  </span>
                  <span className="ml-1 text-zinc-400 font-mono">
                    [{entry.causeLabel || '自毁'}]
                  </span>
                </>
              ) : (
                <>
                  <span
                    className="font-bold"
                    style={{ color: getReadableAccentColor(entry.killerColor) }}
                  >
                    {entry.killerName}
                  </span>
                  <span className="mx-1 text-zinc-400">▸</span>
                  <span
                    className="font-bold"
                    style={{ color: getReadableAccentColor(entry.victimColor) }}
                  >
                    {entry.victimName}
                  </span>
                  {entry.causeLabel && (
                    <span className="ml-1 text-zinc-400 font-mono">
                      [{entry.causeLabel}]
                    </span>
                  )}
                </>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Free-For-All Inter-Round Winner Banner (3s auto-advance, icon + name + status only, no button) */}
      {showRoundWinner && stateData && (() => {
        const winner = stateData.winner_id
          ? stateData.tanks.find((t) => t.id === stateData.winner_id)
          : undefined;
        return (
          <div className="absolute inset-0 z-10 flex items-center justify-center p-4 bg-zinc-950/20 backdrop-blur-[1px] pointer-events-none">
            <div className="bg-white border border-zinc-300 rounded-2xl shadow-xl px-8 py-6 w-full max-w-[340px] text-center space-y-4">
              <div className="text-xs font-mono font-bold tracking-wider text-zinc-400 uppercase">
                ROUND {stateData.round} / {stateData.total_rounds}
              </div>

              {winner ? (
                <div className="flex flex-col items-center gap-2.5">
                  <div
                    className="p-3 rounded-2xl border-2 bg-zinc-50"
                    style={{ borderColor: getReadableAccentColor(winner.color) }}
                  >
                    <MiniTankIcon color={winner.color} size={48} />
                  </div>
                  <div className="space-y-1">
                    <div
                      className="text-xl font-extrabold tracking-tight"
                      style={{ color: getReadableAccentColor(winner.color) }}
                    >
                      {winner.name}
                    </div>
                    <div className="text-3xl font-black tracking-[0.2em] text-zinc-900">
                      存活
                    </div>
                  </div>
                </div>
              ) : (
                <div className="flex flex-col items-center gap-2.5">
                  <div className="w-14 h-14 rounded-2xl bg-zinc-100 border border-zinc-200 flex items-center justify-center text-xl font-black text-zinc-400">
                    =
                  </div>
                  <div className="text-3xl font-black tracking-[0.2em] text-zinc-700">
                    平局
                  </div>
                </div>
              )}

              <div className="pt-1">
                <div className="w-full h-1.5 rounded-full bg-zinc-100 overflow-hidden">
                  <div
                    className="h-full rounded-full"
                    style={{
                      width: `${roundProgress}%`,
                      backgroundColor: winner
                        ? getReadableAccentColor(winner.color)
                        : '#71717a',
                    }}
                  />
                </div>
              </div>
            </div>
          </div>
        );
      })()}

      {/* Compact reopen button when user dismissed Match Summary to inspect battlefield */}
      {!isReplay && stateData?.match_over && onShowSummary && (
        <div className="absolute bottom-3 left-1/2 -translate-x-1/2 px-4 py-1.5 rounded-lg bg-zinc-900/90 text-white text-xs font-semibold flex items-center gap-3 shadow-md">
          <span>比赛已结束</span>
          <button
            type="button"
            onClick={onShowSummary}
            className="px-2.5 py-0.5 rounded bg-white text-zinc-900 font-bold hover:bg-zinc-200"
          >
            查看数据总览
          </button>
        </div>
      )}
    </div>
  );
}
