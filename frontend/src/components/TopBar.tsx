import type { GameModeId, MapSize } from '../types/arena';
import type { SocketStatus } from '../hooks/useArenaSocket';
import { formatClock } from '../utils/canvasMath';

interface TopBarProps {
  modeId: GameModeId;
  mapSize: MapSize;
  cols: number;
  rows: number;
  round: number;
  totalRounds: number;
  timeLeft: number;
  paused: boolean;
  speed: number;
  finalShowdown: boolean;
  hasMatch: boolean;
  socketStatus: SocketStatus;
  onTogglePause: () => void;
  onSetSpeed: (speed: 1 | 2 | 4) => void;
  onOpenKeys: () => void;
  onOpenSetup: () => void;
  onBackHome: () => void;
}

const SPEED_OPTIONS: ReadonlyArray<1 | 2 | 4> = [1, 2, 4];

export function TopBar({
  modeId,
  mapSize,
  cols,
  rows,
  round,
  totalRounds,
  timeLeft,
  paused,
  speed,
  finalShowdown,
  hasMatch,
  socketStatus,
  onTogglePause,
  onSetSpeed,
  onOpenKeys,
  onOpenSetup,
  onBackHome,
}: TopBarProps) {
  const isDM = modeId === 'deathmatch';
  const mapLabel = `${mapSize.toUpperCase()} MAP (${cols}×${rows})`;

  const statusDotClass =
    socketStatus === 'connected'
      ? 'bg-emerald-500'
      : socketStatus === 'connecting'
        ? 'bg-amber-500 animate-pulse'
        : socketStatus === 'error'
          ? 'bg-red-500'
          : 'bg-zinc-300';

  return (
    <header className="shrink-0 h-11 px-3 border-b border-[#d4d4d8] flex items-center justify-between gap-2 bg-white">
      <div className="flex items-center gap-2 min-w-0">
        <button
          type="button"
          onClick={onBackHome}
          className="px-2 py-1 rounded border border-[#d4d4d8] text-xs font-semibold text-zinc-700 hover:bg-zinc-100 whitespace-nowrap"
          title="返回主界面"
        >
          ← 主界面
        </button>
        <span className="text-sm font-extrabold tracking-[0.12em] text-zinc-900 whitespace-nowrap">
          TANK ARENA
        </span>
        <span className="px-2 py-0.5 rounded text-xs font-bold tracking-wide bg-zinc-900 text-white whitespace-nowrap">
          {hasMatch ? (isDM ? 'DEATHMATCH' : 'FREE-FOR-ALL') : 'READY'}
        </span>
        <span
          className={`inline-block w-2 h-2 rounded-full ${statusDotClass}`}
          title={`WS: ${socketStatus}`}
        />
      </div>

      <div className="hidden md:block text-xs font-semibold tracking-wide text-zinc-600 truncate">
        {hasMatch ? (
          isDM ? (
            <>
              TIMED ARENA · {mapLabel} ·{' '}
              <span className="font-mono text-zinc-900">INFINITE RESPAWN</span>
            </>
          ) : (
            <>
              {mapLabel} ·{' '}
              <span className="font-mono text-zinc-900">
                ROUND {round}/{totalRounds}
              </span>
            </>
          )
        ) : (
          <span>点击「配置」创建并开始本地或 AI 对战</span>
        )}
      </div>

      <div className="flex items-center gap-2 shrink-0">
        {finalShowdown && (
          <span className="font-mono text-xs font-extrabold px-2 py-0.5 rounded bg-red-600 text-white">
            FINAL SHOWDOWN · 狂暴
          </span>
        )}
        <span
          className={`font-mono text-sm font-bold tabular-nums ${
            finalShowdown ? 'text-red-600' : 'text-zinc-900'
          }`}
        >
          {formatClock(timeLeft)}
        </span>

        <button
          type="button"
          onClick={onTogglePause}
          disabled={!hasMatch}
          className="px-2 py-1 rounded border border-[#d4d4d8] text-xs font-medium text-zinc-700 hover:bg-zinc-100 disabled:opacity-40 disabled:cursor-not-allowed"
        >
          {paused ? '继续' : '暂停'}
        </button>

        <div className="hidden sm:flex items-center gap-0.5 border border-[#d4d4d8] rounded p-0.5 text-xs font-mono">
          {SPEED_OPTIONS.map((opt) => (
            <button
              key={opt}
              type="button"
              disabled={!hasMatch}
              onClick={() => onSetSpeed(opt)}
              className={
                speed === opt
                  ? 'px-1.5 py-0.5 rounded bg-zinc-900 text-white font-semibold disabled:opacity-40'
                  : 'px-1.5 py-0.5 rounded text-zinc-600 hover:bg-zinc-100 disabled:opacity-40'
              }
            >
              {opt}x
            </button>
          ))}
        </div>

        <button
          type="button"
          onClick={onOpenKeys}
          className="px-2 py-1 rounded border border-[#d4d4d8] text-xs font-medium text-zinc-700 hover:bg-zinc-100"
        >
          键位
        </button>
        <button
          type="button"
          onClick={onOpenSetup}
          className="px-2 py-1 rounded border border-[#d4d4d8] text-xs font-medium text-zinc-700 hover:bg-zinc-100"
        >
          配置
        </button>
      </div>
    </header>
  );
}
