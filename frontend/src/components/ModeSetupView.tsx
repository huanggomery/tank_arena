import { useEffect, useState } from 'react';
import {
  MAX_PLAYERS,
  MIN_PLAYERS,
  type BotDescriptor,
  type GameModeId,
  type MapSize,
} from '../types/arena';
import {
  type MatchFormDraft,
  addSeatToDraft,
  botModeError,
  supportsMode,
  clampInt,
  clampNumber,
  removeSeatFromDraft,
  updateSeatColor,
  updateSeatSelectionUnique,
} from '../utils/matchConfig';
import { SeatColorPicker } from './SeatColorPicker';

interface NumericInputProps {
  value: number;
  min: number;
  max: number;
  integer?: boolean;
  onCommit: (next: number) => void;
  className?: string;
}

function NumericInput({
  value,
  min,
  max,
  integer = false,
  onCommit,
  className,
}: NumericInputProps) {
  const [text, setText] = useState(String(value));
  const [focused, setFocused] = useState(false);

  useEffect(() => {
    if (!focused) {
      setText(String(value));
    }
  }, [value, focused]);

  const commit = (raw: string) => {
    const trimmed = raw.trim();
    if (trimmed === '') {
      setText(String(value));
      return;
    }
    const parsed = Number(trimmed);
    const clamped = integer
      ? clampInt(parsed, min, max, value)
      : clampNumber(parsed, min, max, value);
    setText(String(clamped));
    if (clamped !== value) {
      onCommit(clamped);
    }
  };

  return (
    <input
      type="text"
      inputMode={integer ? 'numeric' : 'decimal'}
      value={text}
      onFocus={() => setFocused(true)}
      onChange={(e) => {
        const nextRaw = e.target.value;
        const pattern = integer ? /^\d*$/ : /^\d*\.?\d*$/;
        if (!pattern.test(nextRaw)) return;
        setText(nextRaw);
        if (nextRaw !== '' && nextRaw !== '.') {
          const parsed = Number(nextRaw);
          if (Number.isFinite(parsed) && parsed >= min && parsed <= max) {
            const normalized = integer ? Math.round(parsed) : parsed;
            if (normalized !== value) {
              onCommit(normalized);
            }
          }
        }
      }}
      onBlur={() => {
        setFocused(false);
        commit(text);
      }}
      onKeyDown={(e) => {
        if (e.key === 'Enter') {
          e.currentTarget.blur();
        }
      }}
      className={className}
    />
  );
}

interface ModeSetupViewProps {
  draft: MatchFormDraft;
  bots: ReadonlyArray<BotDescriptor>;
  submitting: boolean;
  errorMessage: string | null;
  onChangeDraft: (next: MatchFormDraft) => void;
  onOpenKeys: () => void;
  onBackHome: () => void;
  onStartMatch: () => void;
}

const HP_PRESETS = [1, 2, 3, 5] as const;
const FFA_ROUND_PRESETS = [3, 5, 10, 15] as const;
const FFA_DURATION_PRESETS = [45, 60, 90, 120] as const;
const DM_DURATION_PRESETS = [60, 120, 180, 300, 600] as const;
const MAP_SIZE_OPTIONS: ReadonlyArray<{ id: MapSize; label: string; dims: string }> = [
  { id: 'small', label: '小图', dims: '10 × 7' },
  { id: 'medium', label: '中图', dims: '13 × 9' },
  { id: 'large', label: '大图', dims: '16 × 11' },
];

export function ModeSetupView({
  draft,
  bots,
  submitting,
  errorMessage,
  onChangeDraft,
  onOpenKeys,
  onBackHome,
  onStartMatch,
}: ModeSetupViewProps) {
  const isFFA = draft.modeId === 'free_for_all';
  const modeError = botModeError(draft, bots);
  const visibleError = modeError ?? errorMessage;
  const contestants = bots.filter((b) => b.source === 'contestant');
  const builtins = bots.filter((b) => b.source !== 'contestant');
  const fallbackBotId = bots[0]?.id ?? 'baseline_novice';

  const patch = (partial: Partial<MatchFormDraft>) => {
    onChangeDraft({ ...draft, ...partial });
  };

  const toggleMode = () => {
    const nextMode: GameModeId = isFFA ? 'deathmatch' : 'free_for_all';
    patch({ modeId: nextMode });
  };

  return (
    <div className="h-screen w-screen overflow-hidden flex flex-col bg-[#f3f3f1] text-zinc-900 select-none">
      {/* Top Bar */}
      <header className="shrink-0 h-13 px-6 bg-white border-b border-[#d4d4d8] flex items-center justify-between gap-2">
        <div className="flex items-center gap-3 min-w-0">
          <button
            type="button"
            onClick={onBackHome}
            className="px-2.5 py-1 rounded-lg border border-[#d4d4d8] bg-white text-xs font-semibold text-zinc-700 hover:bg-zinc-100 whitespace-nowrap"
          >
            ← 主界面
          </button>
          <div className="h-4 w-px bg-zinc-200" />
          <span className="px-2 py-0.5 rounded bg-zinc-900 text-white font-mono text-[11px] font-bold tracking-wider whitespace-nowrap">
            {isFFA ? 'FREE-FOR-ALL' : 'DEATHMATCH'}
          </span>
          <h1 className="text-sm font-extrabold text-zinc-900 truncate">
            {isFFA ? '大乱斗 · 对局配置' : '个人竞技 · 对局配置'}
          </h1>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={toggleMode}
            className="px-3 py-1 rounded-lg border border-[#d4d4d8] bg-white text-xs font-medium text-zinc-600 hover:bg-zinc-100"
          >
            切换为{isFFA ? '个人竞技' : '大乱斗'}
          </button>
          <button
            type="button"
            disabled={submitting || Boolean(modeError)}
            onClick={onStartMatch}
            className="px-4 py-1.5 rounded-lg bg-zinc-900 text-white text-xs font-bold hover:bg-zinc-700 disabled:opacity-50 shadow-sm"
          >
            {submitting ? '启动中...' : '进入战场 →'}
          </button>
        </div>
      </header>

      {/* Main Content */}
      <div className="flex-1 min-h-0 overflow-y-auto px-6 py-5 flex">
        <div className="w-full max-w-[1020px] mx-auto my-auto space-y-4">
          {visibleError && (
            <div role="alert" className="px-3.5 py-2.5 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700">
              {visibleError}
            </div>
          )}

          <div className="grid grid-cols-1 md:grid-cols-12 gap-4 items-stretch text-xs">
            {/* Left Column: Mode Rules + HP */}
            <div className="md:col-span-6 flex flex-col gap-3.5">
              {/* 1. Mode & Match Rules */}
              <div className="p-4 rounded-[14px] bg-white border border-[#d4d4d8] space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[13px] font-extrabold text-zinc-900">
                    1. 模式与对局规则
                  </span>
                  <span className="font-mono text-[11px] text-zinc-400">
                    {isFFA ? '多轮毒圈淘汰 · FINAL SHOWDOWN' : '无限复活 · 净击杀排名'}
                  </span>
                </div>

                {isFFA ? (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                    <div className="p-3 rounded-[10px] bg-zinc-50 border border-zinc-200 space-y-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-zinc-700">小局数</span>
                        <NumericInput
                          min={1}
                          max={600}
                          integer
                          value={draft.ffaNumRounds}
                          onCommit={(v) => patch({ ffaNumRounds: v })}
                          className="w-16 h-7 bg-white border border-[#d4d4d8] rounded-md px-2 font-mono text-right font-bold text-zinc-900"
                        />
                      </div>
                      <div className="grid grid-cols-4 gap-1 font-mono">
                        {FFA_ROUND_PRESETS.map((n) => (
                          <button
                            key={n}
                            type="button"
                            onClick={() => patch({ ffaNumRounds: n })}
                            className={
                              draft.ffaNumRounds === n
                                ? 'py-1 rounded-md border border-zinc-900 bg-zinc-900 text-white text-[11px] font-semibold'
                                : 'py-1 rounded-md border border-[#d4d4d8] bg-white text-zinc-600 text-[11px] font-semibold hover:border-zinc-400'
                            }
                          >
                            {n}局
                          </button>
                        ))}
                      </div>
                    </div>

                    <div className="p-3 rounded-[10px] bg-zinc-50 border border-zinc-200 space-y-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-zinc-700">单局时长 (s)</span>
                        <NumericInput
                          min={10}
                          max={600}
                          integer
                          value={draft.ffaRoundDurationSec}
                          onCommit={(v) => patch({ ffaRoundDurationSec: v })}
                          className="w-16 h-7 bg-white border border-[#d4d4d8] rounded-md px-2 font-mono text-right font-bold text-zinc-900"
                        />
                      </div>
                      <div className="grid grid-cols-4 gap-1 font-mono">
                        {FFA_DURATION_PRESETS.map((sec) => (
                          <button
                            key={sec}
                            type="button"
                            onClick={() => patch({ ffaRoundDurationSec: sec })}
                            className={
                              draft.ffaRoundDurationSec === sec
                                ? 'py-1 rounded-md border border-zinc-900 bg-zinc-900 text-white text-[11px] font-semibold'
                                : 'py-1 rounded-md border border-[#d4d4d8] bg-white text-zinc-600 text-[11px] font-semibold hover:border-zinc-400'
                            }
                          >
                            {sec}s
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="p-3 rounded-[10px] bg-zinc-50 border border-zinc-200 space-y-2.5">
                    <div className="flex items-center justify-between gap-3">
                      <div>
                        <div className="font-semibold text-zinc-700">单场总时长 (s)</div>
                        <div className="text-[11px] text-zinc-500 mt-0.5">
                          倒计时结束按净击杀数结算胜负
                        </div>
                      </div>
                      <NumericInput
                        min={15}
                        max={3600}
                        integer
                        value={draft.dmDurationSec}
                        onCommit={(v) => patch({ dmDurationSec: v })}
                        className="w-20 h-7 bg-white border border-[#d4d4d8] rounded-md px-2 font-mono text-right font-bold text-zinc-900"
                      />
                    </div>
                    <div className="flex flex-wrap gap-1.5 font-mono">
                      {DM_DURATION_PRESETS.map((sec) => (
                        <button
                          key={sec}
                          type="button"
                          onClick={() => patch({ dmDurationSec: sec })}
                          className={
                            draft.dmDurationSec === sec
                              ? 'px-2.5 py-1 rounded-md border border-zinc-900 bg-zinc-900 text-white text-[11px] font-semibold'
                              : 'px-2.5 py-1 rounded-md border border-[#d4d4d8] bg-white text-zinc-600 text-[11px] font-semibold hover:border-zinc-400'
                          }
                        >
                          {sec}s
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {/* Map Size Segmented Cards */}
                <div className="p-3 rounded-[10px] bg-zinc-50 border border-zinc-200 space-y-2">
                  <div className="font-semibold text-zinc-700">地图尺寸</div>
                  <div className="grid grid-cols-3 gap-2">
                    {MAP_SIZE_OPTIONS.map((opt) => {
                      const active = draft.mapSize === opt.id;
                      return (
                        <button
                          key={opt.id}
                          type="button"
                          onClick={() => patch({ mapSize: opt.id })}
                          className={
                            active
                              ? 'py-2 px-2 rounded-lg border-2 border-zinc-900 bg-zinc-100 text-center'
                              : 'py-2 px-2 rounded-lg border border-[#d4d4d8] bg-white text-center hover:border-zinc-400'
                          }
                        >
                          <div className="font-bold text-zinc-900">{opt.label}</div>
                          <div className="font-mono text-[11px] text-zinc-500 mt-0.5">
                            {opt.dims}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* Self Damage Toggle */}
                <div
                  role="button"
                  tabIndex={0}
                  onClick={() => patch({ selfDamageEnabled: !draft.selfDamageEnabled })}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      patch({ selfDamageEnabled: !draft.selfDamageEnabled });
                    }
                  }}
                  className="px-3 py-2.5 rounded-[10px] bg-zinc-50 border border-zinc-200 flex items-center justify-between gap-3 cursor-pointer hover:border-zinc-300"
                >
                  <div>
                    <div className="font-semibold text-zinc-700">反弹自伤</div>
                    <div className="text-[11px] text-zinc-500 mt-0.5">
                      开启后，自身射出的反弹子弹与折返激光可击伤自己
                    </div>
                  </div>
                  <span
                    role="switch"
                    aria-checked={draft.selfDamageEnabled}
                    className={`relative inline-flex h-[22px] w-[38px] shrink-0 items-center rounded-full transition-colors ${
                      draft.selfDamageEnabled ? 'bg-zinc-900' : 'bg-zinc-300'
                    }`}
                  >
                    <span
                      className={`inline-block h-4 w-4 rounded-full bg-white transition-transform ${
                        draft.selfDamageEnabled ? 'translate-x-[19px]' : 'translate-x-[3px]'
                      }`}
                    />
                  </span>
                </div>
              </div>

              {/* 2. Tank Max HP */}
              <div className="p-4 rounded-[14px] bg-white border border-[#d4d4d8] space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[13px] font-extrabold text-zinc-900">
                    2. 坦克血量 (Tank Max HP)
                  </span>
                  <span className="font-mono text-[11px] font-bold px-2.5 py-0.5 rounded-md bg-zinc-900 text-white">
                    {draft.tankMaxHp === 1 ? '1 HP · 一击必杀' : `${draft.tankMaxHp} HP · 分段血条`}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {HP_PRESETS.map((hp) => (
                    <button
                      key={hp}
                      type="button"
                      onClick={() => patch({ tankMaxHp: hp })}
                      className={
                        draft.tankMaxHp === hp
                          ? 'px-2.5 py-1 rounded-md border border-zinc-900 bg-zinc-900 text-white font-mono font-semibold'
                          : 'px-2.5 py-1 rounded-md border border-[#d4d4d8] bg-white font-mono text-zinc-800 hover:border-zinc-400'
                      }
                    >
                      {hp} HP
                    </button>
                  ))}
                  <input
                    type="range"
                    min={1}
                    max={10}
                    value={draft.tankMaxHp}
                    onChange={(e) =>
                      patch({ tankMaxHp: clampInt(Number(e.target.value), 1, 10, 1) })
                    }
                    className="ml-auto w-28 accent-zinc-900"
                  />
                </div>
              </div>
            </div>

            {/* Right Column: Seats */}
            <div className="md:col-span-6 flex">
              <div className="w-full p-4 rounded-[14px] bg-white border border-[#d4d4d8] flex flex-col justify-between gap-3">
                <div className="space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="text-[13px] font-extrabold text-zinc-900">
                        3. 参战席位
                      </span>
                      <span className="px-2 py-0.5 rounded-md bg-zinc-100 border border-[#d4d4d8] font-mono text-[11px] font-bold text-zinc-700">
                        {draft.seats.length} / {MAX_PLAYERS}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={onOpenKeys}
                      className="px-2.5 py-1 rounded-md border border-[#d4d4d8] bg-white text-[11px] font-bold text-zinc-900 hover:border-zinc-900"
                    >
                      配置双人键位
                    </button>
                  </div>

                  <div className="rounded-[10px] border border-zinc-200 bg-zinc-50 divide-y divide-zinc-200 max-h-[320px] overflow-y-auto">
                    {draft.seats.map((seat, idx) => {
                      const isHuman =
                        seat.selection === 'human_p1' || seat.selection === 'human_p2';
                      const otherColors = new Set(
                        draft.seats
                          .filter((_, i) => i !== idx)
                          .map((s) => s.color.toLowerCase()),
                      );
                      return (
                        <div
                          key={seat.uid}
                          className="px-3 py-2.5 flex items-center justify-between gap-2"
                        >
                          <div className="flex items-center gap-2 min-w-0">
                            <SeatColorPicker
                              color={seat.color}
                              usedColors={otherColors}
                              onChange={(nextColor) =>
                                patch({ seats: updateSeatColor(draft.seats, idx, nextColor) })
                              }
                            />
                            <span className="font-bold text-zinc-900">席位 {idx + 1}</span>
                            <span className="px-1.5 py-0.5 rounded bg-zinc-200/70 text-[10px] font-semibold text-zinc-600">
                              {isHuman ? '人类' : 'AI'}
                            </span>
                          </div>
                          <div className="flex items-center gap-1.5">
                            <select
                              value={seat.selection}
                              onChange={(e) =>
                                patch({
                                  seats: updateSeatSelectionUnique(
                                    draft.seats,
                                    idx,
                                    e.target.value,
                                    fallbackBotId,
                                  ),
                                })
                              }
                              className="bg-white border border-[#d4d4d8] rounded-md px-2.5 py-1 text-xs font-mono text-zinc-900"
                            >
                              <option value="human_p1">人类玩家 P1</option>
                              <option value="human_p2">人类玩家 P2</option>
                              {contestants.length > 0 && (
                                <optgroup label="参赛选手 (contestants)">
                                  {contestants.map((b) => (
                                    <option key={b.id} value={`bot:${b.id}`}>
                                      {b.name}
                                    </option>
                                  ))}
                                </optgroup>
                              )}
                              {builtins.length > 0 && (
                                <optgroup label="内置基线">
                                  {builtins.map((b) => (
                                    <option key={b.id} value={`bot:${b.id}`}>
                                      {b.name}{!supportsMode(b, draft.modeId) && '（仅大乱斗）'}
                                    </option>
                                  ))}
                                </optgroup>
                              )}
                            </select>
                            <button
                              type="button"
                              disabled={draft.seats.length <= MIN_PLAYERS}
                              onClick={() => patch({ seats: removeSeatFromDraft(draft.seats, idx) })}
                              title={
                                draft.seats.length <= MIN_PLAYERS
                                  ? `至少保留 ${MIN_PLAYERS} 名玩家`
                                  : '移除该席位'
                              }
                              className="w-6 h-6 rounded-md border border-zinc-200 bg-white flex items-center justify-center text-xs font-bold text-zinc-500 hover:border-red-500 hover:text-red-600 disabled:opacity-35 disabled:cursor-not-allowed"
                            >
                              ×
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  <button
                    type="button"
                    disabled={draft.seats.length >= MAX_PLAYERS}
                    onClick={() => patch({ seats: addSeatToDraft(draft.seats, bots, draft.modeId) })}
                    className="w-full py-2 rounded-lg border border-dashed border-[#d4d4d8] bg-white hover:border-zinc-900 text-xs font-semibold text-zinc-700 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
                  >
                    {draft.seats.length >= MAX_PLAYERS
                      ? `已达最大人数 (${MAX_PLAYERS} / ${MAX_PLAYERS})`
                      : `+ 添加参战席位 (${draft.seats.length} / ${MAX_PLAYERS})`}
                  </button>
                </div>

                <div className="p-2.5 rounded-[10px] border border-dashed border-[#d4d4d8] bg-zinc-50 text-[11px] text-zinc-500 leading-relaxed">
                  <strong className="text-zinc-800">新建 AI 选手：</strong>运行{' '}
                  <code className="font-mono text-zinc-900 bg-zinc-200/60 px-1 py-0.5 rounded">
                    arena-cli init-contestant &lt;name&gt;
                  </code>
                  ，自动在 <code className="font-mono">contestants/&lt;name&gt;/</code> 生成{' '}
                  <code className="font-mono">bot.py</code>、
                  <code className="font-mono">SDK_SPEC.md</code> 与{' '}
                  <code className="font-mono">review_matches.py</code>。
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
