import type {
  BotDescriptor,
  CreateMatchResponse,
  MatchConfigPayload,
  ModeMeta,
  PowerUpMeta,
  ReplayFramesPayload,
  ReplayListItem,
  ServerGameConfig,
  WsControlMessage,
} from '../types/arena';
import { normalizeBotDescriptors } from '../utils/matchConfig';

export const FALLBACK_MODES: ModeMeta[] = [
  { id: 'free_for_all', name: 'Free-For-All', description: '多小局 · 综合分 · BFS 缩圈' },
  { id: 'deathmatch', name: 'Deathmatch', description: '限时 · 无限复活 · 净击杀' },
];

export const FALLBACK_POWERUPS: PowerUpMeta[] = [
  { id: 'shotgun', display_name: '霰弹', slot: 'weapon' },
  { id: 'shield', display_name: '保护罩', slot: 'buff' },
  { id: 'laser', display_name: '激光', slot: 'weapon' },
];

async function readJsonOrThrow<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const text = await res.text();
      if (text) detail = `${detail}: ${text}`;
    } catch {
      // ignore body read error
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export async function fetchGameConfig(signal?: AbortSignal): Promise<ServerGameConfig | null> {
  const res = await fetch('/api/config', { signal });
  const data = await readJsonOrThrow<{ config?: ServerGameConfig }>(res);
  return data.config ?? null;
}

export async function fetchModes(signal?: AbortSignal): Promise<ModeMeta[]> {
  const res = await fetch('/api/modes', { signal });
  const data = await readJsonOrThrow<{ modes?: ModeMeta[] }>(res);
  return Array.isArray(data.modes) && data.modes.length > 0 ? data.modes : FALLBACK_MODES;
}

export async function fetchPowerups(signal?: AbortSignal): Promise<PowerUpMeta[]> {
  const res = await fetch('/api/powerups', { signal });
  const data = await readJsonOrThrow<{ powerups?: PowerUpMeta[] }>(res);
  return Array.isArray(data.powerups) && data.powerups.length > 0
    ? data.powerups
    : FALLBACK_POWERUPS;
}

export async function fetchBots(signal?: AbortSignal): Promise<BotDescriptor[]> {
  const res = await fetch('/api/bots', { signal });
  const data = await readJsonOrThrow<{ bots?: unknown }>(res);
  return normalizeBotDescriptors(data.bots);
}

export async function createMatch(
  config: MatchConfigPayload,
  options?: { seed?: number; saveReplay?: boolean },
): Promise<CreateMatchResponse> {
  const body: Record<string, unknown> = {
    config,
    save_replay: options?.saveReplay ?? true,
  };
  if (options?.seed !== undefined) {
    body.seed = options.seed;
  }
  const res = await fetch('/api/matches', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return readJsonOrThrow<CreateMatchResponse>(res);
}

export async function controlMatch(
  matchId: string,
  payload: { action: string; speed?: 1 | 2 | 4 } | WsControlMessage,
): Promise<void> {
  const res = await fetch(`/api/matches/${encodeURIComponent(matchId)}/control`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  await readJsonOrThrow<unknown>(res);
}

export async function fetchReplays(signal?: AbortSignal): Promise<ReplayListItem[]> {
  const res = await fetch('/api/replays', { signal });
  const data = await readJsonOrThrow<{ replays?: ReplayListItem[] }>(res);
  return Array.isArray(data.replays) ? data.replays : [];
}

export async function fetchReplayFrames(
  matchId: string,
  signal?: AbortSignal,
): Promise<ReplayFramesPayload> {
  const res = await fetch(`/api/replays/${encodeURIComponent(matchId)}/frames`, { signal });
  return readJsonOrThrow<ReplayFramesPayload>(res);
}

export async function deleteReplay(matchId: string): Promise<void> {
  const res = await fetch(`/api/replays/${encodeURIComponent(matchId)}`, {
    method: 'DELETE',
  });
  await readJsonOrThrow<unknown>(res);
}
