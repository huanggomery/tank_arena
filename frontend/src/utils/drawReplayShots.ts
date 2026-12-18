import type { ShotPoint } from '../types/arena';
import { worldToCanvas, type BoardLayout } from './canvasMath';
import { FADE_SECONDS, shotPosition, type FatalShot } from './replayShots';

export interface ShotOverlay {
  shots: FatalShot[];
  future: boolean;
  dt: number;
}

export function drawReplayShots(
  ctx: CanvasRenderingContext2D, layout: BoardLayout, tick: number, overlay: ShotOverlay,
) {
  const unit = Math.max(0.8, layout.cellPx / 75);
  const project = ([, x, y]: ShotPoint) => worldToCanvas(x, y, layout);
  const disk = (
    x: number, y: number, radius: number, fill: string | CanvasGradient, stroke?: string, width = 1,
  ) => {
    ctx.beginPath();
    ctx.arc(x, y, radius * unit, 0, Math.PI * 2);
    ctx.fillStyle = fill;
    ctx.fill();
    if (stroke) {
      ctx.strokeStyle = stroke;
      ctx.lineWidth = width * unit;
      ctx.stroke();
    }
  };

  ctx.save();
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  for (const shot of overlay.shots) {
    const tail = (tick - shot.hit) * overlay.dt;
    const age = (tick - shot.start) * overlay.dt;
    if (age < 0 || tail >= FADE_SECONDS) continue;
    const { tip, next } = shotPosition(shot.points, tick);
    const [x, y] = project(tip);
    ctx.globalAlpha = Math.min(1, (FADE_SECONDS - tail) / 0.32);

    // 两段都从弹头起笔，未来路径关闭时连尚未经过的反弹点也一起隐藏。
    ctx.beginPath();
    ctx.moveTo(x, y);
    for (let i = next - 1; i >= 0; i--) ctx.lineTo(...project(shot.points[i]));
    ctx.lineWidth = 1.35 * unit;
    ctx.strokeStyle = 'rgba(244,79,32,.9)';
    ctx.stroke();
    if (overlay.future && next < shot.points.length) {
      ctx.beginPath();
      ctx.moveTo(x, y);
      for (let i = next; i < shot.points.length; i++) ctx.lineTo(...project(shot.points[i]));
      ctx.lineWidth = 1.1 * unit;
      ctx.strokeStyle = 'rgba(244,79,32,.46)';
      ctx.stroke();
    }
    if (age > 0.02) disk(...project(shot.points[0]), 1.85, '#f45121');
    for (const point of shot.bounces) {
      const future = point[0] > tick;
      if (future && !overlay.future) continue;
      const [u, v] = project(point);
      if (Math.hypot(u - x, v - y) < 14 * unit && tail < 0) continue;
      ctx.save();
      ctx.translate(u, v);
      ctx.rotate(Math.PI / 4);
      const h = 2.8 * unit;
      ctx.fillStyle = future ? '#ff986e' : '#f24b1d';
      ctx.fillRect(-h, -h, 2 * h, 2 * h);
      ctx.strokeStyle = 'white';
      ctx.lineWidth = unit;
      ctx.strokeRect(-h, -h, 2 * h, 2 * h);
      ctx.restore();
    }

    // 枪口直接击杀没有独立飞行帧，命中当帧也要点亮弹头。
    if (tail < 0 || age === 0) {
      const halo = ctx.createRadialGradient(x, y, 1, x, y, 30 * unit);
      halo.addColorStop(0, 'rgba(255,106,0,.56)');
      halo.addColorStop(1, 'rgba(255,99,0,0)');
      disk(x, y, 30, halo);
      const radius = 13 + Math.cos(age * 15.6);
      disk(x, y, radius, 'transparent', 'rgba(255,255,255,.96)', 4.6);
      disk(x, y, radius, 'transparent', '#fd4c1b', 2.3);
      disk(x, y, 7.5, '#de3210', 'white', 2.1);
      disk(x, y, 4.1, '#ffbc1b');
      disk(x, y, 2.1, '#fff9dd');
      if (age < 0.2) {
        disk(x, y, 15 + age * 96, 'transparent', `rgba(255,66,13,${(1 - age / 0.2) * 0.82})`, 2.4);
      }
    } else {
      disk(...worldToCanvas(...shot.victim, layout), 12 + tail * 87, 'transparent', '#f45121', 2.4);
    }
  }
  ctx.restore();
}
