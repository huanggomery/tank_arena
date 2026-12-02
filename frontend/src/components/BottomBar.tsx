import type {
  GameModeId,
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
  const safeMax = Math.max(1, maxAmmo || 5);
  const safeAmmo = Math.max(0, Math.min(safeMax, ammo));
  const barW = compact ? 'w-2.5' : 'w-3';
  const barH = compact ? 'h-[3px]' : 'h-[5px]';
  const gap = compact ? 'gap-[2px]' : 'gap-[3px]';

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

  // Keep seat order stable in the bottom bar so each player's ammo slot never jumps around
  const entries =
    tanks.length > 0
      ? tanks.map((t) => {
          const st = standingMap.get(t.id);
          return {
            id: t.id,
            name: t.name,
            color: t.color,
            alive: t.alive,
            ammo: t.ammo ?? 5,
            maxAmmo: t.max_ammo ?? 5,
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
          ammo: 5,
          maxAmmo: 5,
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
                className="flex items-center justify-center gap-2.5 min-w-0"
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
              </div>
            );
          }

          return (
            <div
              key={entry.id}
              className="flex flex-col items-center justify-center gap-1.5 min-w-0"
            >
              <div className="flex items-center justify-center gap-3.5">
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
