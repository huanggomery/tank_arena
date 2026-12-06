import type { GameModeId, KeyBindingsMap } from '../types/arena';
import { prettyKey } from '../utils/keybindings';
import { MiniTankIcon } from './MiniTankIcon';

interface HomeViewProps {
  selectedMode: GameModeId;
  replayCount: number;
  botCount: number;
  keyBindings: KeyBindingsMap;
  onSelectMode: (mode: GameModeId) => void;
  onStartGame: () => void;
  onOpenReplays: () => void;
  onOpenSettings: () => void;
}

export function HomeView({
  selectedMode,
  replayCount,
  botCount,
  keyBindings,
  onSelectMode,
  onStartGame,
  onOpenReplays,
  onOpenSettings,
}: HomeViewProps) {
  const isFFA = selectedMode === 'free_for_all';
  const p1Move = `${prettyKey(keyBindings.p1.forward)}${prettyKey(keyBindings.p1.left)}${prettyKey(keyBindings.p1.backward)}${prettyKey(keyBindings.p1.right)}`;
  const p1Fire = prettyKey(keyBindings.p1.fire);
  const p1Item = prettyKey(keyBindings.p1.useItem);
  const p2Move = `${prettyKey(keyBindings.p2.forward)}${prettyKey(keyBindings.p2.left)}${prettyKey(keyBindings.p2.backward)}${prettyKey(keyBindings.p2.right)}`;
  const p2Fire = prettyKey(keyBindings.p2.fire);
  const p2Item = prettyKey(keyBindings.p2.useItem);

  return (
    <div
      className="h-screen w-screen overflow-hidden relative flex flex-col justify-between p-6 sm:p-8 select-none text-zinc-900"
      style={{
        backgroundColor: '#f3f3f1',
        backgroundImage:
          'linear-gradient(to right, rgba(43, 48, 58, 0.055) 1px, transparent 1px), linear-gradient(to bottom, rgba(43, 48, 58, 0.055) 1px, transparent 1px)',
        backgroundSize: '44px 44px',
      }}
    >
      {/* Subtle decorative maze lines */}
      <svg
        className="absolute inset-0 w-full h-full pointer-events-none opacity-[0.13]"
        viewBox="0 0 1280 720"
        preserveAspectRatio="xMidYMid slice"
        fill="none"
        aria-hidden="true"
      >
        <g stroke="#2b303a" strokeWidth="6" strokeLinecap="round">
          <path d="M88 88 H264 V176 H176" />
          <path d="M1016 88 H1192 V264" />
          <path d="M88 460 V632 H264" />
          <path d="M1016 632 H1192 V500 H1104" />
          <path d="M352 132 H484" />
          <path d="M796 588 H928" />
        </g>
      </svg>

      {/* Top minimal bar */}
      <header className="relative z-10 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <span className="w-2.5 h-2.5 rounded-full bg-emerald-500" />
          <span className="font-mono text-xs font-semibold text-zinc-500 tracking-wider">
            LOCAL &amp; AI ARENA
          </span>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onOpenSettings}
            className="px-3 py-1.5 rounded-lg bg-white/90 border border-zinc-300 text-xs font-semibold text-zinc-700 hover:bg-white hover:border-zinc-900 transition-colors flex items-center gap-1.5 shadow-sm"
          >
            <span>配置</span>
          </button>
          <button
            type="button"
            onClick={onOpenReplays}
            className="px-3 py-1.5 rounded-lg bg-white/90 border border-zinc-300 text-xs font-semibold text-zinc-700 hover:bg-white hover:border-zinc-900 transition-colors flex items-center gap-1.5 shadow-sm"
          >
            <span>回放</span>
            <span className="px-1.5 py-0.2 rounded bg-zinc-100 font-mono text-zinc-600">
              {replayCount}
            </span>
          </button>
        </div>
      </header>

      {/* Center Hero & Mode Selector */}
      <main className="relative z-10 max-w-[780px] w-full mx-auto flex flex-col items-center gap-6 my-auto">
        <div className="text-center space-y-2">
          <div className="inline-flex items-center justify-center gap-3 mb-1">
            <MiniTankIcon color="#dc2626" size={34} />
            <MiniTankIcon color="#2563eb" size={34} />
            <MiniTankIcon color="#16a34a" size={34} />
            <MiniTankIcon color="#9333ea" size={34} />
          </div>
          <h1 className="text-4xl sm:text-5xl font-black tracking-[0.16em] text-zinc-900">
            TANK ARENA
          </h1>
          <p className="text-xs sm:text-sm text-zinc-500">
            极简迷宫坦克竞技场 · 支持本地双人同屏与 AI Bot 自动对战
          </p>
        </div>

        {/* Mode Selection */}
        <div className="w-full space-y-2">
          <div className="flex items-center justify-between px-1">
            <span className="text-xs font-bold uppercase tracking-wider text-zinc-400">
              选择游戏模式
            </span>
            <span className="text-xs font-mono text-zinc-500">
              {isFFA ? '当前：大乱斗 · 多小局生存' : '当前：个人竞技 · 限时无限复活'}
            </span>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <button
              type="button"
              onClick={() => onSelectMode('free_for_all')}
              className={
                isFFA
                  ? 'text-left p-4 rounded-xl bg-white border-2 border-zinc-900 shadow-md transition-all'
                  : 'text-left p-4 rounded-xl bg-white/85 border border-zinc-300 hover:border-zinc-500 transition-all'
              }
            >
              <div className="flex items-center justify-between mb-2">
                <span
                  className={
                    isFFA
                      ? 'px-2 py-0.5 rounded bg-zinc-900 text-white font-mono text-xs font-bold'
                      : 'px-2 py-0.5 rounded bg-zinc-100 text-zinc-700 font-mono text-xs font-bold'
                  }
                >
                  FREE-FOR-ALL
                </span>
                <span
                  className={
                    isFFA
                      ? 'w-5 h-5 rounded-full bg-zinc-900 text-white flex items-center justify-center text-xs font-bold'
                      : 'w-5 h-5 rounded-full border border-zinc-300 text-transparent flex items-center justify-center text-xs font-bold'
                  }
                >
                  ✓
                </span>
              </div>
              <div className="text-base font-extrabold text-zinc-900">大乱斗</div>
              <p className="text-xs text-zinc-500 mt-1 leading-relaxed">
                多小局淘汰制，毒圈缩圈与 FINAL SHOWDOWN 拆墙决战，按综合积分决出总冠军。
              </p>
            </button>

            <button
              type="button"
              onClick={() => onSelectMode('deathmatch')}
              className={
                !isFFA
                  ? 'text-left p-4 rounded-xl bg-white border-2 border-zinc-900 shadow-md transition-all'
                  : 'text-left p-4 rounded-xl bg-white/85 border border-zinc-300 hover:border-zinc-500 transition-all'
              }
            >
              <div className="flex items-center justify-between mb-2">
                <span
                  className={
                    !isFFA
                      ? 'px-2 py-0.5 rounded bg-zinc-900 text-white font-mono text-xs font-bold'
                      : 'px-2 py-0.5 rounded bg-zinc-100 text-zinc-700 font-mono text-xs font-bold'
                  }
                >
                  DEATHMATCH
                </span>
                <span
                  className={
                    !isFFA
                      ? 'w-5 h-5 rounded-full bg-zinc-900 text-white flex items-center justify-center text-xs font-bold'
                      : 'w-5 h-5 rounded-full border border-zinc-300 text-transparent flex items-center justify-center text-xs font-bold'
                  }
                >
                  ✓
                </span>
              </div>
              <div className="text-base font-extrabold text-zinc-900">个人竞技</div>
              <p className="text-xs text-zinc-500 mt-1 leading-relaxed">
                限时无限复活混战，快节奏拼枪反弹，按净击杀数实时排名。
              </p>
            </button>

            <div className="text-left p-4 rounded-xl bg-white/50 border border-dashed border-zinc-300 opacity-65 cursor-not-allowed">
              <div className="flex items-center justify-between mb-2">
                <span className="px-2 py-0.5 rounded bg-zinc-100 text-zinc-400 font-mono text-xs font-bold">
                  PHASE 3
                </span>
              </div>
              <div className="text-base font-extrabold text-zinc-600">爆破模式</div>
              <p className="text-xs text-zinc-400 mt-1 leading-relaxed">
                2D 战争迷雾与 A/B 雷区攻防，将在后续阶段开放。
              </p>
            </div>
          </div>
        </div>

        {/* Action Buttons */}
        <div className="w-full flex flex-col sm:flex-row items-center justify-center gap-3 pt-1">
          <button
            type="button"
            onClick={onStartGame}
            className="w-full sm:w-auto min-w-[240px] px-7 py-3 rounded-xl bg-zinc-900 text-white text-sm font-extrabold tracking-wide hover:bg-zinc-700 transition-all shadow-lg flex items-center justify-center gap-2"
          >
            <span>{isFFA ? '开始游戏 · 大乱斗' : '开始游戏 · 个人竞技'}</span>
            <span className="text-base leading-none">→</span>
          </button>
          <button
            type="button"
            onClick={onOpenReplays}
            className="w-full sm:w-auto px-5 py-3 rounded-xl bg-white border border-zinc-300 text-zinc-800 text-sm font-bold hover:border-zinc-900 transition-colors shadow-sm"
          >
            回放中心
          </button>
          <button
            type="button"
            onClick={onOpenSettings}
            className="w-full sm:w-auto px-5 py-3 rounded-xl bg-white border border-zinc-300 text-zinc-800 text-sm font-bold hover:border-zinc-900 transition-colors shadow-sm"
          >
            配置与键位
          </button>
        </div>
      </main>

      {/* Bottom footer */}
      <footer className="relative z-10 flex flex-wrap items-center justify-between gap-2 text-xs text-zinc-400 font-mono">
        <span>
          P1: {p1Move} + {p1Fire} + {p1Item} · P2: {p2Move} + {p2Fire} + {p2Item}
        </span>
        <span>已发现 {botCount} 个可用 AI Bot</span>
      </footer>
    </div>
  );
}
