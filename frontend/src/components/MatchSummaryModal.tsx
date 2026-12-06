import type {
  GameModeId,
  ScoreboardColumn,
  StandingDto,
  TankDto,
} from '../types/arena';
import { sortStandings } from '../utils/protocol';
import { getReadableAccentColor } from '../utils/color';
import { MiniTankIcon } from './MiniTankIcon';

interface MatchSummaryModalProps {
  open: boolean;
  modeId: GameModeId;
  totalRounds: number;
  elapsed: number;
  standings: ReadonlyArray<StandingDto>;
  tanks: ReadonlyArray<TankDto>;
  scoreboardSchema: ReadonlyArray<ScoreboardColumn>;
  onViewBattlefield: () => void;
  onOpenSetup: () => void;
  onRestart: () => void;
  onBackHome: () => void;
}

export function MatchSummaryModal({
  open,
  modeId,
  totalRounds,
  elapsed,
  standings,
  tanks,
  scoreboardSchema,
  onViewBattlefield,
  onOpenSetup,
  onRestart,
  onBackHome,
}: MatchSummaryModalProps) {
  if (!open) return null;

  const isDM = modeId === 'deathmatch';
  const tankMap = new Map(tanks.map((t) => [t.id, t]));
  const sorted = sortStandings(standings, scoreboardSchema);

  const rows =
    sorted.length > 0
      ? sorted.map((s) => {
          const live = tankMap.get(s.id);
          const kills = s.kills ?? live?.kills ?? 0;
          const deaths = s.deaths ?? live?.deaths ?? 0;
          const suicides = s.suicides ?? live?.suicides ?? 0;
          const wins = s.wins ?? live?.wins ?? 0;
          const netKills =
            typeof s.net_kills === 'number' ? s.net_kills : kills - suicides;
          const score =
            typeof s.score === 'number' ? Math.round(s.score) : Math.round(live?.score ?? 0);
          return {
            id: s.id,
            name: s.name,
            color: s.color ?? live?.color ?? '#52525b',
            kills,
            deaths,
            suicides,
            wins,
            netKills,
            score,
          };
        })
      : [];

  const champ = rows[0];
  const mins = Math.floor(elapsed / 60);
  const secs = Math.floor(elapsed % 60)
    .toString()
    .padStart(2, '0');

  return (
    <div className="absolute inset-0 z-20 bg-zinc-950/35 backdrop-blur-[2px] flex items-center justify-center p-4">
      <div className="bg-white text-zinc-900 border border-zinc-300 rounded-2xl shadow-2xl w-full max-w-[660px] max-h-full flex flex-col overflow-hidden">
        {/* Champion Banner */}
        {champ && (
          <div className="shrink-0 px-6 py-4 border-b border-zinc-200 bg-zinc-50/90 flex flex-wrap items-center justify-between gap-4">
            <div className="flex items-center gap-3.5">
              <div
                className="p-2.5 rounded-xl bg-white border-2"
                style={{ borderColor: getReadableAccentColor(champ.color) }}
              >
                <MiniTankIcon color={champ.color} size={40} />
              </div>
              <div>
                <div className="flex items-center gap-2">
                  <span className="px-2 py-0.5 rounded bg-amber-100 text-amber-800 text-xs font-extrabold">
                    CHAMPION #1
                  </span>
                  <span className="text-xs font-mono text-zinc-400">
                    {isDM ? `个人竞技 · ${mins}:${secs}` : `大乱斗 · ${totalRounds} 小局`}
                  </span>
                </div>
                <div
                  className="text-xl font-black mt-1"
                  style={{ color: getReadableAccentColor(champ.color) }}
                >
                  {champ.name}
                </div>
              </div>
            </div>

            <div className="text-right font-mono">
              <div className="text-xs text-zinc-400 font-sans">
                {isDM ? '净击杀' : '总积分'}
              </div>
              <div className="text-3xl font-black text-zinc-900 leading-none mt-0.5 tabular-nums">
                {isDM ? champ.netKills : champ.score}
              </div>
              <div className="text-xs text-zinc-500 mt-1">
                {isDM
                  ? `${champ.kills} 杀 / ${champ.deaths} 死`
                  : `${champ.wins} 胜 · ${champ.kills} 杀`}
              </div>
            </div>
          </div>
        )}

        {/* Full Data Overview Table */}
        <div className="p-4 overflow-y-auto min-h-0">
          <table className="w-full text-left border-collapse text-xs">
            <thead>
              <tr className="border-b border-zinc-200 text-zinc-400 font-semibold uppercase tracking-wider">
                <th className="py-2 px-2">排名</th>
                <th className="py-2 px-2">玩家</th>
                {isDM ? (
                  <>
                    <th className="py-2 px-2 text-right">净击杀</th>
                    <th className="py-2 px-2 text-right">击杀</th>
                    <th className="py-2 px-2 text-right">死亡</th>
                    <th className="py-2 px-2 text-right">自杀</th>
                    <th className="py-2 px-2 text-right">K/D</th>
                  </>
                ) : (
                  <>
                    <th className="py-2 px-2 text-right">总积分</th>
                    <th className="py-2 px-2 text-right">胜场</th>
                    <th className="py-2 px-2 text-right">击杀</th>
                    <th className="py-2 px-2 text-right">死亡</th>
                    <th className="py-2 px-2 text-right">自杀</th>
                    <th className="py-2 px-2 text-right">胜率</th>
                  </>
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-100">
              {rows.map((p, idx) => {
                const kd =
                  p.deaths > 0
                    ? (p.kills / p.deaths).toFixed(2)
                    : p.kills.toFixed(2);
                const winRate =
                  totalRounds > 0 ? Math.round((p.wins / totalRounds) * 100) : 0;

                return (
                  <tr key={p.id} className={idx === 0 ? 'bg-amber-50/40' : ''}>
                    <td
                      className={`py-2.5 px-2 font-mono font-extrabold ${
                        idx === 0 ? 'text-amber-600' : 'text-zinc-400'
                      }`}
                    >
                      #{idx + 1}
                    </td>
                    <td className="py-2.5 px-2">
                      <div className="flex items-center gap-2">
                        <MiniTankIcon color={p.color} size={20} />
                        <span className="font-bold text-zinc-900">{p.name}</span>
                      </div>
                    </td>
                    {isDM ? (
                      <>
                        <td className="py-2.5 px-2 text-right font-mono font-black text-sm text-zinc-900 tabular-nums">
                          {p.netKills}
                        </td>
                        <td className="py-2.5 px-2 text-right font-mono font-bold text-zinc-700 tabular-nums">
                          {p.kills}
                        </td>
                        <td className="py-2.5 px-2 text-right font-mono text-zinc-500 tabular-nums">
                          {p.deaths}
                        </td>
                        <td className="py-2.5 px-2 text-right font-mono text-zinc-400 tabular-nums">
                          {p.suicides}
                        </td>
                        <td className="py-2.5 px-2 text-right font-mono font-semibold text-zinc-700 tabular-nums">
                          {kd}
                        </td>
                      </>
                    ) : (
                      <>
                        <td className="py-2.5 px-2 text-right font-mono font-black text-sm text-zinc-900 tabular-nums">
                          {p.score}
                        </td>
                        <td className="py-2.5 px-2 text-right font-mono font-bold text-zinc-700 tabular-nums">
                          {p.wins}
                        </td>
                        <td className="py-2.5 px-2 text-right font-mono font-bold text-zinc-700 tabular-nums">
                          {p.kills}
                        </td>
                        <td className="py-2.5 px-2 text-right font-mono text-zinc-500 tabular-nums">
                          {p.deaths}
                        </td>
                        <td className="py-2.5 px-2 text-right font-mono text-zinc-400 tabular-nums">
                          {p.suicides}
                        </td>
                        <td className="py-2.5 px-2 text-right font-mono font-semibold text-zinc-700 tabular-nums">
                          {winRate}%
                        </td>
                      </>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {/* Footer Actions */}
        <div className="shrink-0 px-6 py-3 border-t border-zinc-200 bg-zinc-50/70 flex flex-wrap items-center justify-between gap-2 text-xs">
          <button
            type="button"
            onClick={onBackHome}
            className="px-3 py-1.5 rounded-lg border border-zinc-300 bg-white text-zinc-700 font-semibold hover:bg-zinc-100"
          >
            ← 返回主界面
          </button>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onViewBattlefield}
              className="px-3 py-1.5 rounded-lg border border-zinc-300 bg-white text-zinc-700 font-medium hover:bg-zinc-100"
            >
              查看战场
            </button>
            <button
              type="button"
              onClick={onOpenSetup}
              className="px-3 py-1.5 rounded-lg border border-zinc-300 bg-white text-zinc-700 font-medium hover:bg-zinc-100"
            >
              修改配置
            </button>
            <button
              type="button"
              onClick={onRestart}
              className="px-4 py-1.5 rounded-lg bg-zinc-900 text-white font-semibold hover:bg-zinc-700"
            >
              再来一局
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
