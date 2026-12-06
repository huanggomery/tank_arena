import {
  MAX_PLAYERS,
  MIN_PLAYERS,
  TANK_PALETTE,
  type BotDescriptor,
  type GameModeId,
  type MapSize,
  type MatchConfigPayload,
  type ParticipantConfig,
  type ParticipantRole,
  type ServerGameConfig,
} from '../types/arena';

export interface SeatDraft {
  uid: string;
  selection: string; // 'human_p1' | 'human_p2' | `bot:${botId}`
  color: string;
}

export interface MatchFormDraft {
  modeId: GameModeId;
  mapSize: MapSize;
  tankMaxHp: number;
  selfDamageEnabled: boolean;
  ffaNumRounds: number;
  ffaRoundDurationSec: number;
  dmDurationSec: number;
  seats: SeatDraft[];
}

export const FALLBACK_BOTS: BotDescriptor[] = [
  { id: 'baseline_novice', name: '新手', source: 'builtin' },
  { id: 'baseline_expert', name: '专家', source: 'builtin' },
  { id: 'baseline_master', name: '大师', source: 'builtin' },
];

export function stripBotDisplayName(rawName: string): string {
  const trimmed = rawName.trim();
  if (!trimmed) return 'bot';
  const match = trimmed.match(/^contestants\/([^/]+)(?:\/bot\.py)?$/);
  if (match && match[1]) {
    return match[1];
  }
  const parts = trimmed.split('/').filter(Boolean);
  if (parts.length > 1) {
    if (parts[parts.length - 1] === 'bot.py' && parts.length >= 2) {
      return parts[parts.length - 2];
    }
    return parts[parts.length - 1];
  }
  return trimmed;
}

export function normalizeBotDescriptors(rawBots: unknown): BotDescriptor[] {
  if (!Array.isArray(rawBots)) return [...FALLBACK_BOTS];
  const seen = new Set<string>();
  const out: BotDescriptor[] = [];
  for (const item of rawBots) {
    if (!item || typeof item !== 'object') continue;
    const obj = item as Record<string, unknown>;
    const id = typeof obj.id === 'string' && obj.id.trim() ? obj.id.trim() : '';
    if (!id || seen.has(id)) continue;
    seen.add(id);
    const rawName = typeof obj.name === 'string' && obj.name.trim() ? obj.name : id;
    const source = typeof obj.source === 'string' ? obj.source : 'builtin';
    out.push({
      id,
      name: stripBotDisplayName(rawName),
      source,
    });
  }
  return out.length > 0 ? out : [...FALLBACK_BOTS];
}

export function clampNumber(value: number, min: number, max: number, fallback: number): number {
  if (!Number.isFinite(value)) return fallback;
  return Math.min(max, Math.max(min, value));
}

export function clampInt(value: number, min: number, max: number, fallback: number): number {
  return Math.round(clampNumber(value, min, max, fallback));
}

export function createDefaultMatchForm(
  bots: BotDescriptor[] = FALLBACK_BOTS,
  serverConfig?: ServerGameConfig | null,
): MatchFormDraft {
  const safeBots = bots.length > 0 ? bots : FALLBACK_BOTS;
  const contestants = safeBots.filter((b) => b.source === 'contestant');
  const pool = contestants.length > 0 ? [...contestants, ...safeBots] : safeBots;
  const pickBot = (idx: number): string => {
    const chosen = pool[idx % pool.length] ?? safeBots[0];
    return `bot:${chosen.id}`;
  };

  return {
    modeId: serverConfig?.mode?.mode_id ?? 'free_for_all',
    mapSize: serverConfig?.maze?.map_size ?? 'small',
    tankMaxHp: clampInt(serverConfig?.physics?.tank_max_hp ?? 1, 1, 10, 1),
    selfDamageEnabled: serverConfig?.physics?.self_damage_enabled ?? true,
    ffaNumRounds: clampInt(serverConfig?.mode?.ffa_num_rounds ?? 10, 1, 600, 10),
    ffaRoundDurationSec: clampNumber(serverConfig?.mode?.ffa_round_duration_sec ?? 90, 5, 600, 90),
    dmDurationSec: clampNumber(serverConfig?.mode?.dm_duration_sec ?? 180, 5, 3600, 180),
    seats: [
      { uid: 'seat_1', selection: 'human_p1', color: TANK_PALETTE[0] },
      { uid: 'seat_2', selection: 'human_p2', color: TANK_PALETTE[1] },
      { uid: 'seat_3', selection: pickBot(0), color: TANK_PALETTE[2] },
      { uid: 'seat_4', selection: pickBot(1), color: TANK_PALETTE[3] },
      { uid: 'seat_5', selection: pickBot(2), color: TANK_PALETTE[4] },
    ],
  };
}

export function updateSeatSelectionUnique(
  seats: SeatDraft[],
  seatIndex: number,
  nextSelection: string,
  fallbackBotId = 'baseline_novice',
): SeatDraft[] {
  const updated = seats.map((s) => ({ ...s }));
  const target = updated[seatIndex];
  if (!target) return updated;

  if (nextSelection === 'human_p1' || nextSelection === 'human_p2') {
    const prevSelection = target.selection;
    const conflictIndex = updated.findIndex(
      (s, i) => i !== seatIndex && s.selection === nextSelection,
    );
    if (conflictIndex >= 0) {
      updated[conflictIndex].selection =
        prevSelection.startsWith('bot:') || prevSelection === 'human_p1' || prevSelection === 'human_p2'
          ? prevSelection
          : `bot:${fallbackBotId}`;
    }
  }

  target.selection = nextSelection;
  return updated;
}

export function addSeatToDraft(
  seats: SeatDraft[],
  bots: ReadonlyArray<BotDescriptor> = FALLBACK_BOTS,
): SeatDraft[] {
  if (seats.length >= MAX_PLAYERS) return seats;
  const usedColors = new Set(seats.map((s) => s.color));
  const nextColor =
    TANK_PALETTE.find((c) => !usedColors.has(c)) ??
    TANK_PALETTE[seats.length % TANK_PALETTE.length];
  const safeBots = bots.length > 0 ? bots : FALLBACK_BOTS;
  const chosenBot = safeBots[seats.length % safeBots.length] ?? safeBots[0];
  const uid = `seat_${Date.now()}_${seats.length + 1}`;
  return [
    ...seats,
    {
      uid,
      selection: `bot:${chosenBot.id}`,
      color: nextColor,
    },
  ];
}

export function removeSeatFromDraft(seats: SeatDraft[], seatIndex: number): SeatDraft[] {
  if (seats.length <= MIN_PLAYERS) return seats;
  if (seatIndex < 0 || seatIndex >= seats.length) return seats;
  return seats.filter((_, idx) => idx !== seatIndex);
}

export function updateSeatColor(
  seats: SeatDraft[],
  seatIndex: number,
  nextColor: string,
): SeatDraft[] {
  const normalized = nextColor.trim();
  if (!normalized) return seats;
  return seats.map((s, idx) => (idx === seatIndex ? { ...s, color: normalized } : s));
}

export function buildMatchConfigPayload(
  draft: MatchFormDraft,
  bots: BotDescriptor[] = FALLBACK_BOTS,
): MatchConfigPayload {
  const botMap = new Map(bots.map((b) => [b.id, b]));
  const fallbackBotId = bots[0]?.id ?? 'baseline_novice';
  const activeSeats = draft.seats.slice(0, MAX_PLAYERS);
  while (activeSeats.length < MIN_PLAYERS) {
    const idx = activeSeats.length;
    activeSeats.push({
      uid: `seat_${idx + 1}`,
      selection: `bot:${fallbackBotId}`,
      color: TANK_PALETTE[idx % TANK_PALETTE.length],
    });
  }

  let usedP1 = false;
  let usedP2 = false;
  const participants: ParticipantConfig[] = activeSeats.map((seat, idx) => {
    const color = seat.color || TANK_PALETTE[idx % TANK_PALETTE.length];
    let role: ParticipantRole = 'bot';
    let botId: string | null = fallbackBotId;
    let name = stripBotDisplayName(fallbackBotId);
    let id = `bot_${idx + 1}`;

    if (seat.selection === 'human_p1' && !usedP1) {
      usedP1 = true;
      role = 'human_p1';
      botId = null;
      name = 'P1';
      id = 'p1';
    } else if (seat.selection === 'human_p2' && !usedP2) {
      usedP2 = true;
      role = 'human_p2';
      botId = null;
      name = 'P2';
      id = 'p2';
    } else {
      const requestedBotId = seat.selection.startsWith('bot:')
        ? seat.selection.slice(4)
        : fallbackBotId;
      const resolved = botMap.get(requestedBotId);
      botId = resolved ? resolved.id : requestedBotId || fallbackBotId;
      name = resolved ? stripBotDisplayName(resolved.name) : stripBotDisplayName(botId);
      id = `seat_${idx + 1}_${botId}`;
    }

    return {
      id,
      name,
      role,
      color,
      team_id: null,
      bot_id: botId,
    };
  });

  return {
    physics: {
      tank_max_hp: clampInt(draft.tankMaxHp, 1, 10, 1),
      self_damage_enabled: Boolean(draft.selfDamageEnabled),
    },
    maze: {
      map_size: draft.mapSize,
    },
    mode: {
      mode_id: draft.modeId,
      ffa_num_rounds: clampInt(draft.ffaNumRounds, 1, 600, 10),
      ffa_round_duration_sec: clampNumber(draft.ffaRoundDurationSec, 5, 600, 90),
      dm_duration_sec: clampNumber(draft.dmDurationSec, 5, 3600, 180),
    },
    participants,
  };
}
