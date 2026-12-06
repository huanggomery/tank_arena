import type { GameModeId, ScoreboardColumn, StandingDto, TankDto } from '../types/arena';
import { sortStandings } from '../utils/protocol';
import { getReadableAccentColor } from '../utils/color';
import { MiniTankIcon } from './MiniTankIcon';

interface SidebarProps {
  modeId: GameModeId;
  tanks: ReadonlyArray<TankDto>;
  standings: ReadonlyArray<StandingDto>;
  scoreboardSchema: ReadonlyArray<ScoreboardColumn>;
  hasMatch: boolean;
}

export function Sidebar({
  modeId,
  tanks,
  standings,
  scoreboardSchema,
  hasMatch,
}: SidebarProps) {
  const isDM = modeId === 'deathmatch';
  const tankMap = new Map(tanks.map((t) => [t.id, t]));

  const sorted = sortStandings(standings, scoreboardSchema);
  const rows =
    sorted.length > 0
      ? sorted.map((s) => {
          const live = tankMap.get(s.id);
          return {
            id: s.id,
            name: s.name,
            color: s.color ?? live?.color ?? '#52525b',
            alive: live ? live.alive : (s.alive ?? true),
            wins: s.wins ?? live?.wins ?? 0,
            kills: s.kills ?? live?.kills ?? 0,
            deaths: s.deaths ?? live?.deaths ?? 0,
          };
        })
      : [...tanks]
          .sort((a, b) => {
            if (isDM) {
              const netA = (a.kills ?? 0) - (a.suicides ?? 0);
              const netB = (b.kills ?? 0) - (b.suicides ?? 0);
              if (netA !== netB) return netB - netA;
              return (a.deaths ?? 0) - (b.deaths ?? 0);
            }
            const scoreDiff = (b.score ?? 0) - (a.score ?? 0);
            if (scoreDiff !== 0) return scoreDiff;
            return (b.wins ?? 0) - (a.wins ?? 0) || (b.kills ?? 0) - (a.kills ?? 0);
          })
          .map((t) => ({
            id: t.id,
            name: t.name,
            color: t.color,
            alive: t.alive,
            wins: t.wins ?? 0,
            kills: t.kills ?? 0,
            deaths: t.deaths ?? 0,
          }));

  return (
    <aside className="shrink-0 w-[116px] bg-[#14171d] text-white flex flex-col justify-between py-3 px-2.5 select-none">
      <div className="min-h-0 flex flex-col gap-2.5 overflow-hidden">
        <div className="text-center text-xs font-semibold tracking-wider text-zinc-400 shrink-0">
          {isDM ? '击杀 / 死亡' : '胜利 / 击杀'}
        </div>

        <div className="flex flex-col gap-2 overflow-y-auto min-h-0">
          {!hasMatch || rows.length === 0 ? (
            <div className="py-6 text-center text-xs text-zinc-500">待开局</div>
          ) : (
            rows.map((row) => {
              const isDead = !row.alive;
              const primary = isDM ? row.kills : row.wins;
              const secondary = isDM ? row.deaths : row.kills;

              return (
                <div
                  key={row.id}
                  className="flex items-center justify-between gap-2 px-0.5"
                  title={row.name}
                >
                  <div
                    className="relative w-9 h-9 rounded-lg bg-white flex items-center justify-center shrink-0 overflow-hidden"
                    style={{
                      boxShadow: isDead
                        ? `inset 0 0 0 2.5px ${getReadableAccentColor(row.color)}`
                        : undefined,
                    }}
                  >
                    <MiniTankIcon color={row.color} size={26} />
                    {isDead && (
                      <svg
                        className="absolute inset-0 w-full h-full pointer-events-none"
                        viewBox="0 0 36 36"
                        aria-hidden="true"
                      >
                        <g strokeLinecap="round">
                          <line x1="4.5" y1="4.5" x2="31.5" y2="31.5" stroke="#ffffff" strokeWidth="4.4" strokeOpacity="0.82" />
                          <line x1="31.5" y1="4.5" x2="4.5" y2="31.5" stroke="#ffffff" strokeWidth="4.4" strokeOpacity="0.82" />
                          <line x1="4.5" y1="4.5" x2="31.5" y2="31.5" stroke={getReadableAccentColor(row.color)} strokeWidth="2.8" />
                          <line x1="31.5" y1="4.5" x2="4.5" y2="31.5" stroke={getReadableAccentColor(row.color)} strokeWidth="2.8" />
                        </g>
                      </svg>
                    )}
                  </div>
                  <div className="font-mono text-base font-extrabold tabular-nums text-right flex-1 leading-none whitespace-nowrap">
                    <span className="text-white">{primary}</span>
                    <span className="text-zinc-600 mx-0.5">/</span>
                    <span className="text-zinc-400 text-xs">{secondary}</span>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>
    </aside>
  );
}
