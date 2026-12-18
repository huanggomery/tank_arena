import type { ArenaEvent, CompactFrameTuple, ShotPoint } from '../types/arena';

export interface FatalShot {
  start: number;
  hit: number;
  points: ShotPoint[];
  bounces: ShotPoint[];
  victim: [number, number];
}

export const FADE_SECONDS = 0.38;

// 旧录像只保存坐标和射手序号。由死亡帧向前寻找消失的同源子弹，
// 用正式赛的枪管长度、命中半径和弹速约束候选位置。
const BARREL = 20;
const HIT_RADIUS = 18;

function legacyPath(
  frames: CompactFrameTuple[], index: number, owner: number,
  [x, y]: [number, number], dt: number,
): ShotPoint[] | null {
  if (index === 0 || owner < 0) return null;
  // 旧版正式赛弹速为 340，决战最高为 510。坐标按 0.1 像素取整。
  const step = (frames[index][3] & 1 ? 510 : 340) * dt + 0.16;
  const current = frames[index][5];
  const points: ShotPoint[] = [];
  for (let j = index - 1; j >= 0; j--) {
    const frame = frames[j];
    const last = j === index - 1;
    let candidates = frame[5].filter(([bx, by, id]) =>
      id === owner && Math.hypot(bx - x, by - y) <= step + (last ? HIT_RADIUS : 0) &&
      (!last || !current.some(([cx, cy, cid]) => cid === owner && Math.hypot(cx - bx, cy - by) <= step)),
    );
    if (candidates.length > 1 && points.length >= 2) {
      // 同一射手的弹道相交时，检查连续两步的速度。0.3 像素涵盖三帧坐标舍入误差。
      const [, nx, ny] = points[points.length - 2];
      candidates = candidates.filter(([bx, by]) => Math.hypot(2 * x - bx - nx, 2 * y - by - ny) < 0.3);
      if (!candidates.length) return null;
    }
    if (candidates.length > 1) return null;
    if (!candidates.length) break;
    [x, y] = candidates[0];
    points.push([frame[0], x, y]);
  }
  const launch = frames[index - points.length][4][owner];
  if (!launch) return null;
  if (!points.length) {
    // 贴身直击可能没有飞行帧，仅在射手当帧消耗弹药且炮口对准目标时标示。
    const previous = frames[index - 1][4][owner];
    if (!previous || previous[4] <= launch[4]) return null;
    const ux = Math.cos(launch[2]), uy = Math.sin(launch[2]);
    const dx = x - launch[0], dy = y - launch[1];
    const lateral = dx * uy - dy * ux;
    if (Math.abs(lateral) > HIT_RADIUS) return null;
    const distance = dx * ux + dy * uy - Math.sqrt(HIT_RADIUS ** 2 - lateral ** 2);
    if (distance < 0 || distance > BARREL + step) return null;
    const tick = frames[index][0];
    return [[tick, launch[0], launch[1]], [tick, launch[0] + distance * ux, launch[1] + distance * uy]];
  }
  if (Math.hypot(x - launch[0], y - launch[1]) > BARREL + step) return null;
  points.reverse();
  // 旧版没有确切碰撞点。沿最后一帧的速度延伸到命中帧，避免连到坦克中心造成假折角。
  const tip = points[points.length - 1];
  const prev = points[points.length - 2] ?? tip;
  points.push([frames[index][0], 2 * tip[1] - prev[1], 2 * tip[2] - prev[2]]);
  return points;
}

function legacyBounces(points: ShotPoint[]): ShotPoint[] {
  const turns: ShotPoint[] = [];
  let lastChange = -2;
  for (let i = 1; i < points.length - 1; i++) {
    const [, x, y] = points[i];
    const [, ax, ay] = points[i - 1];
    const [, bx, by] = points[i + 1];
    if (Math.hypot(2 * x - ax - bx, 2 * y - ay - by) < 1) continue;
    // 一次反弹可能同时改变相邻两帧的位移，只标记一个折点。
    if (i > lastChange + 1) turns.push(points[i]);
    lastChange = i;
  }
  return turns;
}

export function readFatalShot(
  frames: CompactFrameTuple[], index: number, event: ArenaEvent, owner: number, dt: number,
): FatalShot | null {
  if (event.type !== 'tank_killed' || event.source !== 'bullet') return null;
  if (typeof event.victim_x !== 'number' || typeof event.victim_y !== 'number') return null;
  const victim: [number, number] = [event.victim_x, event.victim_y];
  const points = event.bullet_path ?? legacyPath(frames, index, owner, victim, dt);
  if (!points || points.length < 2) return null;
  const hit = frames[index][0];
  // 新录像起点是出膛帧的初始位置，旧录像起点是第一次出现的帧末位置。
  const start = points[0][0] + (event.bullet_path ? 1 : 0);
  if (start > hit || start < frames[0][0]) return null;
  return {
    start, hit, points, victim,
    bounces: event.bullet_path ? points.slice(1, -1) : legacyBounces(points),
  };
}

// 每次直接从回放时间取位置，暂停、倍速、拖动进度条都使用同一条轨迹。
export function shotPosition(points: ShotPoint[], tick: number) {
  const next = points.findIndex(([time]) => time > tick);
  if (next < 0) return { tip: points[points.length - 1], next: points.length };
  if (!next) return { tip: points[0], next };
  const [ta, ax, ay] = points[next - 1];
  const [tb, bx, by] = points[next];
  const t = (tick - ta) / (tb - ta);
  const tip: ShotPoint = [tick, ax + (bx - ax) * t, ay + (by - ay) * t];
  return { tip, next };
}
