import { describe, expect, it } from 'vitest';
import type { ArenaEvent, CompactFrameTuple, CompactTankTuple, ShotPoint } from '../types/arena';
import { readFatalShot, shotPosition } from './replayShots';

function frame(tick: number, bullets: CompactFrameTuple[5] = [], ammo = 6): CompactFrameTuple {
  const tank: CompactTankTuple = [100, 100, 0, 1, ammo, 1, null, 0, 0, 0, 0, 0, 0, 0, 0];
  return [tick, tick / 60, 45, 0, [tank], bullets, null, null, null, null, null];
}

const kill: ArenaEvent = { type: 'tank_killed', source: 'bullet', victim_x: 150, victim_y: 100 };

describe('致命子弹的回放轨迹', () => {
  it('使用击杀事件的帧内折点，前后拖动得到相同位置', () => {
    const points: ShotPoint[] = [[10, 120, 100], [11.5, 135, 100], [13.5, 119, 112]];
    const frames = [frame(11), frame(12), frame(13), frame(14)];
    const shot = readFatalShot(frames, 3, { ...kill, bullet_path: points }, 0, 1 / 60);
    expect(shot).toMatchObject({ start: 11, hit: 14, bounces: [points[1]] });
    expect(shotPosition(points, 12)).toEqual({ tip: [12, 131, 103], next: 2 });
    expect(shotPosition(points, 14).tip).toEqual(points[2]);
    expect(shotPosition(points, 11)).toEqual({ tip: [11, 130, 100], next: 1 });
  });

  it('同帧击杀可以没有飞行帧，独立于其他同源子弹', () => {
    const shot = readFatalShot([frame(1, [[125, 110, 0]])], 0, {
      ...kill, bullet_path: [[0, 100, 100], [1, 114, 100]],
    }, 0, 1 / 60);
    expect(shot).toMatchObject({ start: 1, hit: 1, bounces: [] });
  });

  it('旧录像只回溯命中时消失的同源子弹', () => {
    const frames = [
      frame(1), frame(2, [[125.6, 100, 0]]),
      frame(3, [[131.3, 100, 0], [145, 110, 0], [131.3, 101, 1]]),
      frame(4, [[150.7, 110, 0]]),
    ];
    const shot = readFatalShot(frames, 3, kill, 0, 1 / 60);
    expect(shot?.start).toBe(2);
    expect(shot?.points[1]).toEqual([3, 131.3, 100]);
    frames[3][5] = [];
    expect(readFatalShot(frames, 3, kill, 0, 1 / 60)).toBeNull();
  });

  it('旧录像近身击杀要求射手当帧开火且炮口朝向目标', () => {
    const frames = [frame(1, [], 7), frame(2)];
    const event = { ...kill, victim_x: 130 };
    expect(readFatalShot(frames, 1, event, 0, 1 / 60)?.start).toBe(2);
    expect(readFatalShot(frames, 1, { ...event, victim_x: 70 }, 0, 1 / 60)).toBeNull();
    frames[0][4][0][4] = 6;
    expect(readFatalShot(frames, 1, event, 0, 1 / 60)).toBeNull();
  });

  it.each(['laser', 'poison'])('排除 %s 击杀', (source) => {
    const frames = [frame(1, [[131, 100, 0]]), frame(2)];
    expect(readFatalShot(frames, 1, { ...kill, source }, 0, 1 / 60)).toBeNull();
  });
});
