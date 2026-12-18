export const MIN_PLAYERS = 2;
export const MAX_PLAYERS = 8;

export interface TankColorOption {
  hex: string;
  label: string;
}

export const TANK_COLOR_OPTIONS: ReadonlyArray<TankColorOption> = [
  { hex: '#dc2626', label: '红色' },
  { hex: '#f97316', label: '橙色' },
  { hex: '#16a34a', label: '绿色' },
  { hex: '#2563eb', label: '蓝色' },
  { hex: '#9333ea', label: '紫色' },
  { hex: '#ffffff', label: '白色' },
  { hex: '#0891b2', label: '青色' },
  { hex: '#db2777', label: '粉色' },
  { hex: '#eab308', label: '黄色' },
  { hex: '#27272a', label: '黑色' },
];

export const TANK_PALETTE = [
  '#dc2626',
  '#f97316',
  '#16a34a',
  '#2563eb',
  '#9333ea',
  '#ffffff',
  '#0891b2',
  '#db2777',
] as const;

export type MapSize = 'small' | 'medium' | 'large';
export type GameModeId = 'free_for_all' | 'deathmatch';
export type ParticipantRole = 'human_p1' | 'human_p2' | 'bot';

export interface ModeMeta {
  id: string;
  name: string;
  description?: string;
}

export interface PowerUpMeta {
  id: string;
  name?: string;
  display_name?: string;
  slot: 'weapon' | 'buff' | 'instant';
  defaults?: Record<string, number | boolean>;
}

export interface BotDescriptor {
  supported_modes?: GameModeId[];
  id: string;
  name: string;
  source: 'builtin' | 'contestant' | string;
}

export interface WallSegment {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  is_inner?: boolean;
  wall_type?: 'solid' | 'destructible';
  hp?: number | null;
}

export interface HeldItemDto {
  id: string;
  remaining_time: number;
  max_duration?: number;
}

export interface ActiveWeaponDto {
  id: string;
  remaining_time: number;
  charges?: number | null;
  burst_remaining?: number;
  charge_timer?: number;
  charge_duration?: number;
  aim_points?: LaserPoint[];
}

export interface BuffDto {
  id: string;
  stacks: number;
  remaining_time: number;
}

export interface TankDto {
  id: string;
  name: string;
  role?: ParticipantRole;
  color: string;
  team_id?: string | null;
  x: number;
  y: number;
  angle: number;
  speed?: number;
  hp: number;
  max_hp: number;
  ammo?: number;
  max_ammo?: number;
  alive: boolean;
  invuln?: boolean;
  invuln_timer?: number;
  respawn_timer?: number;
  hit_flash_timer?: number;
  held_item?: HeldItemDto | null;
  active_weapon?: ActiveWeaponDto | null;
  buffs?: BuffDto[];
  kills?: number;
  deaths?: number;
  suicides?: number;
  wins?: number;
  score?: number;
}

export interface BulletDto {
  id: string;
  owner_id?: string;
  x: number;
  y: number;
  vx: number;
  vy: number;
  bounces_left?: number;
}

export interface PowerUpDto {
  id: string;
  item_type: string;
  slot?: string;
  x: number;
  y: number;
}

export type LaserPoint = [number, number] | { x: number; y: number };

export interface LaserBeamDto {
  id?: string;
  owner_id?: string;
  shooter_id?: string;
  color?: string;
  points: LaserPoint[];
  remaining_time?: number;
  duration?: number;
  flash_duration?: number;
  kind?: 'beam' | 'aim';
}

// 反弹发生在帧内，保留小数帧才能正确插值两侧的飞行位置。
export type ShotPoint = [tick: number, x: number, y: number];

export interface ArenaEvent {
  type: string;
  tick?: number;
  elapsed?: number;
  killer_id?: string;
  victim_id?: string;
  cause?: string;
  shooter_id?: string;
  bullet_path?: ShotPoint[];
  points?: LaserPoint[];
  [key: string]: unknown;
}

export interface ScoreboardColumn {
  key: string;
  label: string;
  type: 'int' | 'float' | 'string';
  primary_sort?: boolean;
  order?: 'desc' | 'asc';
}

export interface StandingDto {
  id: string;
  name: string;
  role?: ParticipantRole;
  color?: string;
  wins?: number;
  kills?: number;
  deaths?: number;
  suicides?: number;
  net_kills?: number;
  score?: number;
  alive?: boolean;
  [key: string]: unknown;
}

export interface ParticipantConfig {
  id: string;
  name: string;
  role: ParticipantRole;
  color: string;
  team_id?: string | null;
  bot_id: string | null;
}

export interface MatchConfigPayload {
  physics: {
    tank_max_hp: number;
    self_damage_enabled: boolean;
  };
  maze: {
    map_size: MapSize;
  };
  mode: {
    mode_id: GameModeId;
    ffa_num_rounds: number;
    ffa_round_duration_sec: number;
    dm_duration_sec: number;
  };
  participants: ParticipantConfig[];
}

export interface ServerGameConfig {
  physics: {
    dt: number;
    cell_size: number;
    forward_speed: number;
    backward_speed: number;
    acceleration: number;
    deceleration: number;
    turn_speed: number;
    bullet_speed: number;
    max_ammo: number;
    fire_cooldown: number;
    ammo_refill_interval: number;
    bullet_lifetime: number;
    bullet_max_bounces: number;
    self_damage_enabled: boolean;
    tank_max_hp: number;
  };
  maze: {
    map_size: MapSize;
    cols: number;
    rows: number;
    loop_ratio: number;
  };
  powerups: {
    enabled: boolean;
    first_spawn_delay: number;
    spawn_interval: number;
    max_on_map: number;
    min_spawn_tank_distance_cells: number;
    inventory_ttl: number;
    shotgun: {
      enabled: boolean;
      duration: number;
      pellet_count: number;
      spread_angle_deg: number;
    };
    shield: {
      enabled: boolean;
      duration: number;
      max_hits: number;
    };
    laser: {
      enabled: boolean;
      charges: number;
      max_length_cells: number;
      max_bounces: number;
      flash_duration: number;
      charge_duration: number;
    };
  };
  mode: {
    mode_id: GameModeId;
    dm_duration_sec: number;
    dm_respawn_delay: number;
    dm_respawn_invuln: number;
    ffa_num_rounds: number;
    ffa_round_duration_sec: number;
    ffa_flood_window_sec: number;
    ffa_flood_warning_sec: number;
    ffa_flood_wave_safe_ratios: number[];
    ffa_poison_tick_interval: number;
    ffa_poison_damage: number;
    ffa_final_showdown_window_sec: number;
    ffa_final_showdown_blink_sec: number;
    ffa_final_showdown_bullet_speed_mult: number;
    ffa_final_showdown_refill_mult: number;
  };
}

export interface CreateMatchResponse {
  match_id: string;
  ws_url: string;
  config: Record<string, unknown>;
}

export interface MapInfo {
  cols: number;
  rows: number;
  cell_size: number;
  walls: WallSegment[];
  safe_center: [number, number];
}

export interface WsInitFrame {
  type: 'init';
  match_id: string;
  config: Record<string, unknown>;
  scoreboard_schema: ScoreboardColumn[];
  participants: ParticipantConfig[];
  map: MapInfo;
}

export interface WsRoundInitFrame {
  type: 'round_init';
  match_id?: string;
  round?: number;
  total_rounds?: number;
  map: MapInfo;
}

export interface WsStateFrame {
  type: 'state';
  tick: number;
  round: number;
  total_rounds: number;
  elapsed: number;
  time_left: number;
  paused: boolean;
  speed: number;
  final_showdown: boolean;
  wall_blink: boolean;
  walls_dissolved: boolean;
  round_over?: boolean;
  match_over?: boolean;
  winner_id?: string | null;
  tanks: TankDto[];
  bullets: BulletDto[];
  powerups: PowerUpDto[];
  lasers?: LaserBeamDto[];
  hazard_cells: Array<[number, number]>;
  warning_cells: Array<[number, number]>;
  showdown_walls?: WallSegment[];
  events: ArenaEvent[];
  standings: StandingDto[];
}

export interface WsControlMessage {
  type: 'control';
  paused?: boolean;
  speed?: 1 | 2 | 4;
  action?: 'pause' | 'resume' | 'toggle_pause' | 'restart' | 'next_round';
}

export type PlayerSlot = 'p1' | 'p2';
export type ControlAction = 'forward' | 'backward' | 'left' | 'right' | 'fire' | 'useItem';

export interface PlayerKeyMap {
  forward: string;
  backward: string;
  left: string;
  right: string;
  fire: string;
  useItem: string;
}

export interface KeyBindingsMap {
  p1: PlayerKeyMap;
  p2: PlayerKeyMap;
}

export interface PlayerInputState {
  move: -1 | 0 | 1;
  turn: -1 | 0 | 1;
  fire: boolean;
  useItem: boolean;
}

export interface KillFeedEntry {
  id: string;
  killerName: string;
  killerColor: string;
  victimName: string;
  victimColor: string;
  causeLabel: string;
  isSuicide: boolean;
  createdAt: number;
}

export interface GlobalSettings {
  autoSaveReplay: boolean;
}

export interface ReplayWinnerSummary {
  id?: string;
  name?: string;
  color?: string;
  score?: number;
  wins?: number;
  kills?: number;
  deaths?: number;
  net_kills?: number;
}

export interface ReplayListItem {
  match_id: string;
  created_at?: string;
  mode_id: GameModeId;
  map_size?: MapSize;
  rounds: number;
  total_duration_sec?: number;
  participants: string[];
  participant_count?: number;
  winner?: ReplayWinnerSummary | null;
  has_frames?: boolean;
  frames_size_bytes?: number;
}

export type CompactTankTuple = [
  number, // 0: x
  number, // 1: y
  number, // 2: angle
  number, // 3: hp
  number, // 4: ammo
  number, // 5: alive (0 | 1)
  string | null, // 6: weapon_id
  number, // 7: shield_stacks
  number, // 8: kills
  number, // 9: deaths
  number, // 10: wins
  number, // 11: score
  number, // 12: hit_flash (0 | 1)
  number, // 13: invuln (0 | 1)
  number, // 14: suicides
  (string | null)?, // 15: held_item_id
  number?, // 16: held_item_remaining_time
];

export type CompactBulletTuple = [number, number, number]; // [x, y, owner_idx]
export type CompactPowerUpTuple = [string, string, number, number]; // [id, type, x, y]
export type CompactLaserTuple = [
  string,
  Array<[number, number]>,
  number,
  number,
  ('beam' | 'aim')?,
]; // [shooter_id, points, remaining, duration, kind?]

export type CompactFrameTuple = [
  number, // 0: tick
  number, // 1: elapsed
  number, // 2: time_left
  number, // 3: flags bitmask
  CompactTankTuple[], // 4: tanks
  CompactBulletTuple[], // 5: bullets
  CompactPowerUpTuple[] | null, // 6: powerups (delta)
  Array<[number, number]> | null, // 7: hazard_cells (delta)
  Array<[number, number]> | null, // 8: warning_cells (delta)
  CompactLaserTuple[] | null, // 9: laser_flashes
  ArenaEvent[] | null, // 10: events
];

export interface ReplayFramesRound {
  round: number;
  map: MapInfo;
  winner_id?: string | null;
  duration_sec: number;
  frames: CompactFrameTuple[];
}

export interface ReplayFramesPayload {
  version: number;
  match_id: string;
  created_at?: string;
  mode_id: GameModeId;
  dt: number;
  tank_max_hp: number;
  max_ammo: number;
  inventory_ttl?: number;
  participants: ParticipantConfig[];
  final_standings: StandingDto[];
  rounds: ReplayFramesRound[];
}
