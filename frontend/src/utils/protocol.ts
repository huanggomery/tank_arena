import type {
  ArenaEvent,
  KillFeedEntry,
  LaserBeamDto,
  ScoreboardColumn,
  StandingDto,
  TankDto,
  WsInitFrame,
  WsRoundInitFrame,
  WsStateFrame,
} from '../types/arena';

export type ParsedServerFrame = WsInitFrame | WsRoundInitFrame | WsStateFrame;

export function parseServerFrame(raw: string): ParsedServerFrame | null {
  try {
    const data: unknown = JSON.parse(raw);
    if (!data || typeof data !== 'object') return null;
    const obj = data as Record<string, unknown>;
    if (obj.type === 'init') {
      if (!obj.map || typeof obj.map !== 'object' || typeof obj.match_id !== 'string') {
        return null;
      }
      return obj as unknown as WsInitFrame;
    }
    if (obj.type === 'round_init') {
      if (!obj.map || typeof obj.map !== 'object') {
        return null;
      }
      return obj as unknown as WsRoundInitFrame;
    }
    if (obj.type === 'state') {
      if (
        typeof obj.tick !== 'number' ||
        !Array.isArray(obj.tanks) ||
        !Array.isArray(obj.bullets)
      ) {
        return null;
      }
      return obj as unknown as WsStateFrame;
    }
    return null;
  } catch {
    return null;
  }
}

export function sortStandings(
  standings: ReadonlyArray<StandingDto>,
  schema: ReadonlyArray<ScoreboardColumn> = [],
): StandingDto[] {
  const copy = [...standings];
  const primary = schema.find((col) => col.primary_sort);

  copy.sort((a, b) => {
    if (primary) {
      const av = a[primary.key];
      const bv = b[primary.key];
      const numA = typeof av === 'number' ? av : Number(av ?? 0);
      const numB = typeof bv === 'number' ? bv : Number(bv ?? 0);
      if (Number.isFinite(numA) && Number.isFinite(numB) && numA !== numB) {
        return primary.order === 'asc' ? numA - numB : numB - numA;
      }
    }
    const netA = typeof a.net_kills === 'number' ? a.net_kills : undefined;
    const netB = typeof b.net_kills === 'number' ? b.net_kills : undefined;
    const scoreA = typeof a.score === 'number' ? a.score : (netA ?? 0);
    const scoreB = typeof b.score === 'number' ? b.score : (netB ?? 0);
    if (scoreA !== scoreB) return scoreB - scoreA;

    const winsA = typeof a.wins === 'number' ? a.wins : 0;
    const winsB = typeof b.wins === 'number' ? b.wins : 0;
    if (winsA !== winsB) return winsB - winsA;

    const killsA = typeof a.kills === 'number' ? a.kills : 0;
    const killsB = typeof b.kills === 'number' ? b.kills : 0;
    if (killsA !== killsB) return killsB - killsA;

    const deathsA = typeof a.deaths === 'number' ? a.deaths : 0;
    const deathsB = typeof b.deaths === 'number' ? b.deaths : 0;
    return deathsA - deathsB;
  });

  return copy;
}

export function formatKillCause(cause?: string): string {
  switch (cause) {
    case 'ricochet':
      return '反弹';
    case 'self_ricochet':
      return '自伤反弹';
    case 'laser':
      return '激光';
    case 'poison':
      return '毒雾';
    case 'direct_hit':
      return '直击';
    default:
      return cause ? cause : '';
  }
}

export function extractKillFeedEntries(
  events: ReadonlyArray<ArenaEvent>,
  tanks: ReadonlyArray<TankDto>,
  nowMs: number,
): KillFeedEntry[] {
  const tankMap = new Map(tanks.map((t) => [t.id, t]));
  const entries: KillFeedEntry[] = [];

  for (let i = 0; i < events.length; i++) {
    const ev = events[i];
    if (ev.type !== 'tank_killed' && ev.type !== 'kill' && ev.type !== 'suicide') {
      continue;
    }
    const victimId = typeof ev.victim_id === 'string' ? ev.victim_id : '';
    const killerId = typeof ev.killer_id === 'string' ? ev.killer_id : '';
    const victim = tankMap.get(victimId);
    const killer = tankMap.get(killerId);
    const isSuicide = !killerId || killerId === victimId || ev.type === 'suicide' || ev.cause === 'self_ricochet';
    const causeLabel = formatKillCause(typeof ev.cause === 'string' ? ev.cause : undefined);

    entries.push({
      id: `${ev.tick ?? 0}_${i}_${victimId}_${killerId}`,
      killerName: killer ? killer.name : killerId || '系统',
      killerColor: killer?.color ?? '#52525b',
      victimName: victim ? victim.name : victimId || '未知',
      victimColor: victim?.color ?? '#52525b',
      causeLabel,
      isSuicide,
      createdAt: nowMs,
    });
  }

  return entries;
}

export function extractLaserFlashesFromEvents(
  events: ReadonlyArray<ArenaEvent>,
  nowMs: number,
): Array<LaserBeamDto & { expiresAt: number; durationMs: number }> {
  const beams: Array<LaserBeamDto & { expiresAt: number; durationMs: number }> = [];
  for (const ev of events) {
    if (ev.type === 'laser_fired' && Array.isArray(ev.points) && ev.points.length >= 2) {
      const durationSec = typeof ev.flash_duration === 'number' ? ev.flash_duration : 0.25;
      const durationMs = Math.max(80, durationSec * 1000);
      beams.push({
        shooter_id: typeof ev.shooter_id === 'string' ? ev.shooter_id : undefined,
        points: ev.points,
        duration: durationSec,
        expiresAt: nowMs + durationMs,
        durationMs,
      });
    }
  }
  return beams;
}
