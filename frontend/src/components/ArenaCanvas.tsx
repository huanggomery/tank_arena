import { useEffect, useRef, useState } from 'react';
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
}

const EXPLOSION_DIRS = [
  { angle: 0.15, speed: 0.44, isSquare: true },
  { angle: 0.92, speed: 0.34, isSquare: false },
  { angle: 1.72, speed: 0.46, isSquare: true },
  { angle: 2.48, speed: 0.32, isSquare: false },
  { angle: 3.28, speed: 0.43, isSquare: true },
  { angle: 4.08, speed: 0.36, isSquare: false },
  { angle: 4.86, speed: 0.45, isSquare: true },
  { angle: 5.64, speed: 0.33, isSquare: false },
] as const;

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
}: ArenaCanvasProps) {
  const stageRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [roundProgress, setRoundProgress] = useState(100);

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

  useEffect(() => {
    const stage = stageRef.current;
    const canvas = canvasRef.current;
    if (!stage || !canvas || !mapInfo) return;

    const draw = () => {
      const layout = computeBoardLayout(
        stage.clientWidth,
        stage.clientHeight,
        mapInfo.cols,
        mapInfo.rows,
        mapInfo.cell_size,
        8,
      );
      if (layout.cellPx <= 0) return;

      const dprSize = computeDprSize(
        layout.canvasWidth,
        layout.canvasHeight,
        window.devicePixelRatio || 1,
      );
      canvas.style.width = `${layout.canvasWidth}px`;
      canvas.style.height = `${layout.canvasHeight}px`;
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
      const elapsed = stateData?.elapsed ?? 0;

      // 2. BFS Hazard & Warning cells
      if (stateData) {
        const pulse = 0.14 + 0.06 * Math.sin(elapsed * 5);
        for (const [c, r] of stateData.hazard_cells) {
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
        for (const [c, r] of stateData.warning_cells) {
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

      // 3. Maze walls (handle sudden death wall_blink & walls_dissolved)
      const wallsDissolved = stateData?.walls_dissolved ?? false;
      const wallBlink = stateData?.wall_blink ?? false;
      const blinkHideInner = wallBlink && Math.floor(elapsed * 8) % 2 === 0;

      ctx.save();
      ctx.lineWidth = Math.max(3, cell * 0.055);
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      for (const w of mapInfo.walls) {
        const isOuter = isOuterBoundaryWall(w, mapInfo.cols, mapInfo.rows, mapInfo.cell_size);
        if (!isOuter && wallsDissolved) continue;
        const [x1, y1] = worldToCanvas(w.x1, w.y1, layout);
        const [x2, y2] = worldToCanvas(w.x2, w.y2, layout);

        ctx.strokeStyle = !isOuter && wallBlink ? (blinkHideInner ? '#fca5a5' : '#dc2626') : '#2b303a';
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
      }
      ctx.restore();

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
            p.item_type === 'rapid_fire'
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

          if (p.item_type === 'rapid_fire') {
            ctx.lineWidth = 1.4;
            const shots: Array<[number, number]> = [
              [-0.28, -0.32],
              [0.22, 0.0],
              [-0.28, 0.32],
            ];
            for (const [sx, sy] of shots) {
              const cx = sx * r;
              const cy = sy * r;
              ctx.beginPath();
              ctx.moveTo(cx - r * 0.34, cy);
              ctx.lineTo(cx + r * 0.05, cy);
              ctx.stroke();
              ctx.beginPath();
              ctx.arc(cx + r * 0.22, cy, Math.max(1.4, box * 0.08), 0, Math.PI * 2);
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
          const dur = l.duration || (l.kind === 'aim' ? 0.3 : 0.25);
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
            const dur = aw.charge_duration || 0.3;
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
        ctx.save();
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        ctx.beginPath();
        guide.points.forEach(([wx, wy], i) => {
          const [cx, cy] = worldToCanvas(wx, wy, layout);
          if (i === 0) ctx.moveTo(cx, cy);
          else ctx.lineTo(cx, cy);
        });
        ctx.strokeStyle = `rgba(219, 39, 119, ${(0.14 + 0.16 * guide.progress).toFixed(2)})`;
        ctx.lineWidth = 5;
        ctx.stroke();

        ctx.setLineDash([7, 5]);
        ctx.strokeStyle = `rgba(219, 39, 119, ${(0.6 + 0.35 * guide.progress).toFixed(2)})`;
        ctx.lineWidth = 1.6 + 0.8 * guide.progress;
        ctx.stroke();

        ctx.setLineDash([]);
        ctx.fillStyle = `rgba(219, 39, 119, ${(0.65 + 0.35 * guide.progress).toFixed(2)})`;
        for (let i = 1; i < guide.points.length; i++) {
          const [cx, cy] = worldToCanvas(guide.points[i][0], guide.points[i][1], layout);
          ctx.beginPath();
          ctx.arc(cx, cy, 2.6, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      }
      for (const beam of allBeams) {
        ctx.save();
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        ctx.beginPath();
        beam.points.forEach(([wx, wy], i) => {
          const [cx, cy] = worldToCanvas(wx, wy, layout);
          if (i === 0) ctx.moveTo(cx, cy);
          else ctx.lineTo(cx, cy);
        });
        ctx.strokeStyle = `rgba(219, 39, 119, ${(beam.alpha * 0.28).toFixed(2)})`;
        ctx.lineWidth = 8;
        ctx.stroke();
        ctx.strokeStyle = `rgba(219, 39, 119, ${beam.alpha.toFixed(2)})`;
        ctx.lineWidth = 2.6;
        ctx.stroke();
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

      // 7. Tanks
      if (stateData) {
        const bodyL = cell * 0.3;
        const bodyW = cell * 0.24;
        for (const t of stateData.tanks) {
          if (!t.alive) continue;
          const [px, py] = worldToCanvas(t.x, t.y, layout);

          // Invulnerability ring
          if (t.invuln || (t.invuln_timer ?? 0) > 0) {
            ctx.save();
            ctx.strokeStyle = t.color;
            ctx.globalAlpha = 0.55;
            ctx.lineWidth = 1.6;
            ctx.setLineDash([4, 4]);
            ctx.beginPath();
            ctx.arc(px, py, cell * 0.26, elapsed * 2, elapsed * 2 + Math.PI * 2);
            ctx.stroke();
            ctx.restore();
          }

          // Shield 3-arc ring
          const shieldStacks = t.buffs?.find((b) => b.id === 'shield')?.stacks ?? 0;
          if (shieldStacks > 0) {
            const shieldR = cell * 0.27;
            ctx.save();
            const totalArcs = Math.max(3, shieldStacks);
            for (let s = 0; s < totalArcs; s++) {
              const startA = -Math.PI / 2 + s * ((Math.PI * 2) / totalArcs) + 0.14;
              const endA = startA + (Math.PI * 2) / totalArcs - 0.28;
              ctx.strokeStyle = s < shieldStacks ? '#0284c7' : 'rgba(2, 132, 199, 0.18)';
              ctx.lineWidth = s < shieldStacks ? 2.6 : 1.5;
              ctx.lineCap = 'round';
              ctx.beginPath();
              ctx.arc(px, py, shieldR, startA, endA);
              ctx.stroke();
            }
            ctx.restore();
          }

          // Laser charging progress arc or idle short aim sight
          const chargingGuide = guideByShooter.get(t.id);
          if (chargingGuide) {
            ctx.save();
            ctx.strokeStyle = 'rgba(219, 39, 119, 0.25)';
            ctx.lineWidth = 2.4;
            ctx.beginPath();
            ctx.arc(px, py, cell * 0.24, 0, Math.PI * 2);
            ctx.stroke();

            ctx.strokeStyle = '#db2777';
            ctx.lineCap = 'round';
            ctx.lineWidth = 2.6;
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
          const isFlashing = (t.hit_flash_timer ?? 0) > 0;
          const fillColor = isFlashing ? '#ffffff' : t.color;
          const strokeColor =
            t.active_weapon?.id === 'rapid_fire' ? '#ea580c' : '#1f2937';

          ctx.save();
          ctx.translate(px, py);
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
          ctx.lineWidth = t.active_weapon?.id === 'rapid_fire' ? 2.2 : 1.6;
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
          ctx.lineWidth = 1.5;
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
          ctx.restore();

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
            for (let i = 0; i < segs; i++) {
              const filled = i < Math.ceil((t.hp / t.max_hp) * segs);
              ctx.fillStyle = filled ? t.color : '#e4e4e7';
              ctx.strokeStyle = '#52525b';
              ctx.lineWidth = 0.6;
              ctx.fillRect(bx + i * (segW + gap), by, segW, barH);
              ctx.strokeRect(bx + i * (segW + gap), by, segW, barH);
            }
            labelOffsetY = bodyL * 1.12;
          }

          // Name label
          ctx.save();
          ctx.font = '700 12px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
          ctx.textAlign = 'center';
          ctx.fillStyle = t.color;
          ctx.fillText(t.name, px, py - labelOffsetY);
          ctx.restore();
        }
      }

      // 8. Restrained Minimalist Explosion Effects (shockwave ring + brief core flash + 8 small particles)
      let hasActiveAnim = false;
      for (const ex of explosions) {
        const age = nowMs - ex.startedAt;
        if (age < 0 || age >= ex.durationMs) continue;
        hasActiveAnim = true;
        const t = age / ex.durationMs; // 0..1
        const easeOut = 1 - (1 - t) * (1 - t);
        const fade = Math.max(0, 1 - t);
        const [exX, exY] = worldToCanvas(ex.x, ex.y, layout);

        // Expanding crisp shockwave ring
        ctx.save();
        ctx.strokeStyle = ex.color;
        ctx.globalAlpha = fade * 0.72;
        ctx.lineWidth = Math.max(1.2, 2.8 * (1 - t * 0.7));
        ctx.beginPath();
        ctx.arc(exX, exY, cell * (0.14 + 0.36 * easeOut), 0, Math.PI * 2);
        ctx.stroke();

        // Brief warm core flash during first 35%
        if (t < 0.35) {
          const flashT = 1 - t / 0.35;
          ctx.fillStyle = '#fb923c';
          ctx.globalAlpha = flashT * 0.75;
          ctx.beginPath();
          ctx.arc(exX, exY, cell * 0.17 * flashT, 0, Math.PI * 2);
          ctx.fill();

          ctx.fillStyle = '#ffffff';
          ctx.globalAlpha = flashT * 0.9;
          ctx.beginPath();
          ctx.arc(exX, exY, cell * 0.08 * flashT, 0, Math.PI * 2);
          ctx.fill();
        }

        // 8 small geometric debris particles
        for (const p of EXPLOSION_DIRS) {
          const dist = cell * p.speed * easeOut;
          const px = exX + Math.cos(p.angle) * dist;
          const py = exY + Math.sin(p.angle) * dist;
          const pSize = Math.max(1.8, cell * 0.042 * (1 - t * 0.55));
          ctx.globalAlpha = fade * 0.85;
          ctx.fillStyle = p.isSquare ? ex.color : '#27272a';
          if (p.isSquare) {
            ctx.save();
            ctx.translate(px, py);
            ctx.rotate(p.angle + t * 2.5);
            ctx.fillRect(-pSize / 2, -pSize / 2, pSize, pSize);
            ctx.restore();
          } else {
            ctx.beginPath();
            ctx.arc(px, py, pSize * 0.55, 0, Math.PI * 2);
            ctx.fill();
          }
        }
        ctx.restore();
      }

      if (hasActiveAnim) {
        rafId = window.requestAnimationFrame(draw);
      }
    };

    let rafId = 0;
    draw();
    const ro = new ResizeObserver(() => draw());
    ro.observe(stage);
    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      ro.disconnect();
    };
  }, [mapInfo, stateData, eventLasers, explosions, modeId]);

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
                  <span className="font-bold" style={{ color: entry.victimColor }}>
                    {entry.victimName}
                  </span>
                  <span className="ml-1 text-zinc-400 font-mono">
                    [{entry.causeLabel || '自毁'}]
                  </span>
                </>
              ) : (
                <>
                  <span className="font-bold" style={{ color: entry.killerColor }}>
                    {entry.killerName}
                  </span>
                  <span className="mx-1 text-zinc-400">▸</span>
                  <span className="font-bold" style={{ color: entry.victimColor }}>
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
                    style={{ borderColor: winner.color }}
                  >
                    <MiniTankIcon color={winner.color} size={48} />
                  </div>
                  <div className="space-y-1">
                    <div
                      className="text-xl font-extrabold tracking-tight"
                      style={{ color: winner.color }}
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
                      backgroundColor: winner ? winner.color : '#71717a',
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
