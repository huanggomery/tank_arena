import type {
  ActiveWeaponDto,
  BuffDto,
  GameModeId,
  HeldItemDto,
  KeyBindingsMap,
  StandingDto,
  TankDto,
} from '../types/arena';
import { formatPlayerKeySummary } from '../utils/keybindings';
import { MiniTankIcon } from './MiniTankIcon';

interface BottomBarProps {
  modeId: GameModeId;
  standings: ReadonlyArray<StandingDto>;
  tanks: ReadonlyArray<TankDto>;
  keyBindings: KeyBindingsMap;
  hasMatch: boolean;
  onOpenKeys: () => void;
}

function VerticalAmmoMeter({
  ammo,
  maxAmmo,
  muted,
  compact,
}: {
  ammo: number;
  maxAmmo: number;
  muted: boolean;
  compact: boolean;
}) {
  const safeMax = Math.max(1, maxAmmo || 7);
  const safeAmmo = Math.max(0, Math.min(safeMax, ammo));
  const barW = compact ? 'w-2.5' : 'w-3';
  const barH = compact ? 'h-[3px]' : 'h-[4px]';
  const gap = compact ? 'gap-[1.5px]' : 'gap-[2px]';

  // Render top-to-bottom so filled bullets stack from the bottom up
  return (
    <div
      className={`flex flex-col ${gap} justify-end shrink-0`}
      title={`剩余子弹 ${safeAmmo}/${safeMax}`}
    >
      {Array.from({ length: safeMax }, (_, idx) => {
        const bulletIdx = safeMax - 1 - idx;
        const filled = bulletIdx < safeAmmo;
        const bg = filled
          ? muted
            ? 'bg-zinc-400'
            : 'bg-[#1f2937]'
          : 'bg-zinc-200';
        return (
          <span
            key={bulletIdx}
            className={`block ${barW} ${barH} rounded-[1px] ${bg}`}
          />
        );
      })}
    </div>
  );
}

function ItemGlyph({ itemId, size }: { itemId: string; size: number }) {
  const color =
    itemId === 'shotgun'
      ? '#ea580c'
      : itemId === 'shield'
        ? '#0284c7'
        : itemId === 'laser'
          ? '#db2777'
          : '#52525b';
  return (
    <svg width={size} height={size} viewBox="0 0 20 20" aria-hidden="true">
      {itemId === 'shotgun' && (
        <g stroke={color} fill={color} strokeWidth="1.6" strokeLinecap="round">
          <line x1="3.5" y1="10" x2="13.5" y2="5" />
          <line x1="3.5" y1="10" x2="15" y2="10" />
          <line x1="3.5" y1="10" x2="13.5" y2="15" />
          <circle cx="15.5" cy="4.2" r="1.4" stroke="none" />
          <circle cx="16.8" cy="10" r="1.4" stroke="none" />
          <circle cx="15.5" cy="15.8" r="1.4" stroke="none" />
        </g>
      )}
      {itemId === 'shield' && (
        <path
          d="M10 3 L16 5.5 L15.2 11.2 Q13.6 15.2 10 17 Q6.4 15.2 4.8 11.2 L4 5.5 Z"
          fill="rgba(2, 132, 199, 0.16)"
          stroke={color}
          strokeWidth="1.7"
          strokeLinejoin="round"
        />
      )}
      {itemId === 'laser' && (
        <g stroke={color} fill={color} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <polyline points="3.5,14.5 10,4.5 16.5,13" fill="none" />
          <circle cx="3.5" cy="14.5" r="1.4" stroke="none" />
          <circle cx="10" cy="4.5" r="1.4" stroke="none" />
        </g>
      )}
    </svg>
  );
}

function itemLabel(itemId: string): string {
  if (itemId === 'shotgun') return '霰弹';
  if (itemId === 'shield') return '护盾';
  if (itemId === 'laser') return '激光';
  return itemId;
}

function HeldItemSlot({
  heldItem,
  activeWeapon,
  buffs,
  alive,
  compact,
}: {
  heldItem: HeldItemDto | null;
  activeWeapon: ActiveWeaponDto | null;
  buffs: ReadonlyArray<BuffDto>;
  alive: boolean;
  compact: boolean;
}) {
  const hasShieldBuff = buffs.some((b) => b.id === 'shield' && b.stacks > 0);
  const hasShotgunActive = activeWeapon?.id === 'shotgun' && activeWeapon.remaining_time > 0;
  const activeTag = hasShotgunActive ? 'shotgun' : hasShieldBuff ? 'shield' : null;

  const boxSize = compact ? 'w-7 h-7' : 'w-9 h-9';
  const iconSize = compact ? 14 : 18;

  if (!alive || !heldItem || heldItem.remaining_time <= 0) {
    const borderClass = activeTag === 'shotgun'
      ? 'border-orange-400 bg-orange-50'
      : activeTag === 'shield'
        ? 'border-sky-400 bg-sky-50'
        : 'border-dashed border-zinc-200 bg-zinc-50/70';
    return (
      <div
        className={`relative ${boxSize} rounded-md border ${borderClass} flex items-center justify-center shrink-0`}
        title={activeTag ? `${itemLabel(activeTag)}生效中` : '道具栏（空）'}
      >
        {activeTag ? (
          <div className="opacity-75">
            <ItemGlyph itemId={activeTag} size={iconSize} />
          </div>
        ) : (
          <span className="text-[10px] text-zinc-300 font-mono">-</span>
        )}
      </div>
    );
  }

  const maxDur = heldItem.max_duration && heldItem.max_duration > 0 ? heldItem.max_duration : 20;
  const pct = Math.max(0, Math.min(100, (heldItem.remaining_time / maxDur) * 100));
  const color =
    heldItem.id === 'shotgun'
      ? '#ea580c'
      : heldItem.id === 'shield'
        ? '#0284c7'
        : heldItem.id === 'laser'
          ? '#db2777'
          : '#52525b';

  return (
    <div
      className={`relative ${boxSize} rounded-md border bg-white flex flex-col items-center justify-center shrink-0 overflow-hidden`}
      style={{ borderColor: color }}
      title={`持有道具：${itemLabel(heldItem.id)}（剩余 ${Math.ceil(heldItem.remaining_time)}s）`}
    >
      <ItemGlyph itemId={heldItem.id} size={iconSize} />
      {!compact && (
        <span
          className="font-mono text-[9px] font-bold leading-none tabular-nums mt-0.5"
          style={{ color }}
        >
          {Math.ceil(heldItem.remaining_time)}s
        </span>
      )}
      <span
        className="absolute bottom-0 left-0 h-[2.5px] transition-all duration-100"
        style={{ width: `${pct.toFixed(1)}%`, backgroundColor: color }}
      />
    </div>
  );
}

export function BottomBar({
  modeId,
  standings,
  tanks,
  keyBindings,
  hasMatch,
  onOpenKeys,
}: BottomBarProps) {
  const isDM = modeId === 'deathmatch';
  const standingMap = new Map(standings.map((s) => [s.id, s]));

  // Keep seat order stable in the bottom bar so each player's ammo & item slots never jump around
  const entries =
    tanks.length > 0
      ? tanks.map((t) => {
          const st = standingMap.get(t.id);
          return {
            id: t.id,
            name: t.name,
            color: t.color,
            alive: t.alive,
            ammo: t.ammo ?? 7,
            maxAmmo: t.max_ammo ?? 7,
            heldItem: t.held_item ?? null,
            activeWeapon: t.active_weapon ?? null,
            buffs: t.buffs ?? [],
            wins: st?.wins ?? t.wins ?? 0,
            kills: st?.kills ?? t.kills ?? 0,
            deaths: st?.deaths ?? t.deaths ?? 0,
            score:
              typeof st?.score === 'number'
                ? Math.round(st.score)
                : Math.round(t.score ?? 0),
          };
        })
      : standings.map((s) => ({
          id: s.id,
          name: s.name,
          color: s.color ?? '#52525b',
          alive: s.alive ?? true,
          ammo: 7,
          maxAmmo: 7,
          heldItem: null as HeldItemDto | null,
          activeWeapon: null as ActiveWeaponDto | null,
          buffs: [] as BuffDto[],
          wins: s.wins ?? 0,
          kills: s.kills ?? 0,
          deaths: s.deaths ?? 0,
          score: typeof s.score === 'number' ? Math.round(s.score) : 0,
        }));

  if (!hasMatch || entries.length === 0) {
    return (
      <footer className="shrink-0 h-[96px] px-4 border-t border-zinc-200 bg-white flex items-center justify-between text-xs text-zinc-500">
        <span>
          P1:{' '}
          <strong className="font-mono text-zinc-700">
            {formatPlayerKeySummary(keyBindings.p1)}
          </strong>
          {' · '}
          P2:{' '}
          <strong className="font-mono text-zinc-700">
            {formatPlayerKeySummary(keyBindings.p2)}
          </strong>
        </span>
        <button
          type="button"
          onClick={onOpenKeys}
          className="text-zinc-900 underline font-medium hover:text-zinc-600"
        >
          自定义键位
        </button>
      </footer>
    );
  }

  const compact = entries.length > 6;

  return (
    <footer
      className={`shrink-0 ${
        compact ? 'h-[120px] py-2' : 'h-[106px] py-2.5'
      } px-4 border-t border-zinc-200 bg-white flex items-center overflow-hidden`}
    >
      <div
        className={`w-full grid items-center ${compact ? 'gap-x-3 gap-y-2' : 'gap-3'}`}
        style={{
          gridTemplateColumns: `repeat(${compact ? 4 : entries.length}, minmax(0, 1fr))`,
        }}
      >
        {entries.map((entry) => {
          const isDead = !entry.alive;

          if (compact) {
            return (
              <div
                key={entry.id}
                className="flex items-center justify-center gap-2 min-w-0"
              >
                <MiniTankIcon color={entry.color} size={26} eliminated={isDead} />
                <div className="min-w-0">
                  {isDM ? (
                    <div className="font-mono text-sm font-extrabold leading-none tabular-nums text-zinc-900">
                      {entry.kills}
                      <span className="text-zinc-300 mx-0.5">/</span>
                      {entry.deaths}
                    </div>
                  ) : (
                    <div className="flex items-baseline gap-1 leading-none">
                      <span className="font-mono text-base font-black tabular-nums text-zinc-900">
                        {entry.score}
                      </span>
                      <span className="font-mono text-xs text-zinc-400">
                        {entry.wins}胜·{entry.kills}杀
                      </span>
                    </div>
                  )}
                  <div
                    className="text-xs font-bold truncate mt-0.5 text-zinc-800"
                    title={entry.name}
                  >
                    {entry.name}
                  </div>
                </div>
                <VerticalAmmoMeter
                  ammo={entry.ammo}
                  maxAmmo={entry.maxAmmo}
                  muted={false}
                  compact
                />
                <HeldItemSlot
                  heldItem={entry.heldItem}
                  activeWeapon={entry.activeWeapon}
                  buffs={entry.buffs}
                  alive={entry.alive}
                  compact
                />
              </div>
            );
          }

          return (
            <div
              key={entry.id}
              className="flex flex-col items-center justify-center gap-1.5 min-w-0"
            >
              <div className="flex items-center justify-center gap-3">
                <MiniTankIcon color={entry.color} size={40} eliminated={isDead} />

                {isDM ? (
                  <div className="flex flex-col items-center leading-none">
                    <div className="font-mono text-2xl font-black tabular-nums whitespace-nowrap text-zinc-900">
                      {entry.kills}
                      <span className="text-zinc-300 mx-1">/</span>
                      {entry.deaths}
                    </div>
                    <span className="text-xs font-medium text-zinc-400 mt-1">
                      击杀 / 死亡
                    </span>
                  </div>
                ) : (
                  <div className="flex flex-col items-center leading-none">
                    <span className="font-mono text-3xl font-black tabular-nums text-zinc-900">
                      {entry.score}
                    </span>
                    <span className="font-mono text-xs font-semibold text-zinc-400 mt-1 whitespace-nowrap">
                      {entry.wins}胜 · {entry.kills}杀
                    </span>
                  </div>
                )}

                <VerticalAmmoMeter
                  ammo={entry.ammo}
                  maxAmmo={entry.maxAmmo}
                  muted={false}
                  compact={false}
                />
                <HeldItemSlot
                  heldItem={entry.heldItem}
                  activeWeapon={entry.activeWeapon}
                  buffs={entry.buffs}
                  alive={entry.alive}
                  compact={false}
                />
              </div>

              <div
                className="text-xs font-bold truncate max-w-full text-zinc-900"
                title={entry.name}
              >
                {entry.name}
              </div>
            </div>
          );
        })}
      </div>
    </footer>
  );
}
