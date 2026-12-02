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
  clampInt,
  clampNumber,
  removeSeatFromDraft,
  updateSeatSelectionUnique,
} from '../utils/matchConfig';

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

interface SetupModalProps {
  open: boolean;
  draft: MatchFormDraft;
  bots: ReadonlyArray<BotDescriptor>;
  submitting: boolean;
  errorMessage: string | null;
  onChangeDraft: (next: MatchFormDraft) => void;
  onOpenKeys: () => void;
  onClose: () => void;
  onStartMatch: () => void;
}

const HP_PRESETS = [1, 2, 3, 5] as const;

export function SetupModal({
  open,
  draft,
  bots,
  submitting,
  errorMessage,
  onChangeDraft,
  onOpenKeys,
  onClose,
  onStartMatch,
}: SetupModalProps) {
  if (!open) return null;

  const contestants = bots.filter((b) => b.source === 'contestant');
  const builtins = bots.filter((b) => b.source !== 'contestant');
  const fallbackBotId = bots[0]?.id ?? 'baseline_random';

  const patch = (partial: Partial<MatchFormDraft>) => {
    onChangeDraft({ ...draft, ...partial });
  };

  return (
    <div className="absolute inset-0 z-20 bg-zinc-950/45 backdrop-blur-[1px] flex items-center justify-center p-3">
      <div className="bg-white text-zinc-900 border border-[#d4d4d8] rounded-xl shadow-xl w-full max-w-[920px] max-h-full flex flex-col overflow-hidden">
        <div className="shrink-0 px-4 py-3 border-b border-[#d4d4d8] flex items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold">新建对局与规则配置</h2>
            <p className="text-xs text-zinc-500">
              AI 选手自动发现，参赛目录简洁显示 contestants/&lt;name&gt;
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3 py-1 rounded-md border border-[#d4d4d8] text-xs font-medium text-zinc-700 hover:bg-zinc-100"
            >
              取消
            </button>
            <button
              type="button"
              disabled={submitting}
              onClick={onStartMatch}
              className="px-3.5 py-1 rounded-md bg-zinc-900 text-white text-xs font-semibold hover:bg-zinc-700 disabled:opacity-50"
            >
              {submitting ? '启动中...' : '开始对局'}
            </button>
          </div>
        </div>

        {errorMessage && (
          <div className="mx-4 mt-3 px-3 py-2 rounded-lg bg-red-50 border border-red-200 text-xs text-red-700">
            {errorMessage}
          </div>
        )}

        <div className="p-4 grid grid-cols-1 md:grid-cols-12 gap-4 overflow-y-auto text-xs">
          {/* Left Column: Mode, HP, Map, Powerups */}
          <div className="md:col-span-6 space-y-3">
            <div>
              <div className="font-semibold text-zinc-500 mb-1.5">1. 游戏模式</div>
              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    ['free_for_all', '大乱斗', '多小局 · 综合分'],
                    ['deathmatch', '个人竞技', '限时 · 无限复活'],
                  ] as Array<[GameModeId, string, string]>
                ).map(([id, title, desc]) => (
                  <button
                    key={id}
                    type="button"
                    onClick={() => patch({ modeId: id })}
                    className={
                      draft.modeId === id
                        ? 'text-left p-2.5 rounded-lg border-2 border-zinc-900 bg-zinc-50'
                        : 'text-left p-2.5 rounded-lg border border-[#d4d4d8] bg-white hover:border-zinc-400'
                    }
                  >
                    <div className="font-bold">{title}</div>
                    <div className="text-zinc-500 mt-0.5">{desc}</div>
                  </button>
                ))}
                <div className="text-left p-2.5 rounded-lg border border-dashed border-[#d4d4d8] opacity-60">
                  <div className="font-bold">爆破模式</div>
                  <div className="text-zinc-500 mt-0.5 font-mono">Phase 3 预留</div>
                </div>
              </div>
            </div>

            {/* Tank Max HP */}
            <div className="p-3 rounded-lg bg-zinc-50 border border-[#d4d4d8] space-y-2">
              <div className="flex items-center justify-between">
                <span className="font-semibold">2. 坦克血量 (Tank Max HP)</span>
                <span className="font-mono font-bold px-2 py-0.5 rounded bg-zinc-900 text-white">
                  {draft.tankMaxHp === 1 ? '1 HP · 一击必杀' : `${draft.tankMaxHp} HP · 分段血条`}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {HP_PRESETS.map((hp) => (
                  <button
                    key={hp}
                    type="button"
                    onClick={() => patch({ tankMaxHp: hp })}
                    className={
                      draft.tankMaxHp === hp
                        ? 'px-2.5 py-1 rounded border border-zinc-900 bg-zinc-900 text-white font-mono font-semibold'
                        : 'px-2.5 py-1 rounded border border-[#d4d4d8] bg-white font-mono'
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
                  onChange={(e) => patch({ tankMaxHp: clampInt(Number(e.target.value), 1, 10, 1) })}
                  className="ml-auto w-24 accent-zinc-900"
                />
              </div>
            </div>

            {/* Map, rounds/duration, self damage */}
            <div className="grid grid-cols-2 gap-2">
              <div className="p-2 rounded-lg bg-zinc-50 border border-[#d4d4d8] flex items-center justify-between">
                <span className="font-medium">地图尺寸</span>
                <select
                  value={draft.mapSize}
                  onChange={(e) => patch({ mapSize: e.target.value as MapSize })}
                  className="bg-white border border-[#d4d4d8] rounded px-1.5 py-0.5 text-xs"
                >
                  <option value="small">小图 7×5</option>
                  <option value="medium">中图 10×7</option>
                  <option value="large">大图 13×9</option>
                </select>
              </div>

              <div className="p-2 rounded-lg bg-zinc-50 border border-[#d4d4d8] flex items-center justify-between">
                <span className="font-medium">反弹自伤</span>
                <input
                  type="checkbox"
                  checked={draft.selfDamageEnabled}
                  onChange={(e) => patch({ selfDamageEnabled: e.target.checked })}
                  className="w-3.5 h-3.5 accent-zinc-900"
                />
              </div>

              {draft.modeId === 'free_for_all' ? (
                <>
                  <div className="p-2 rounded-lg bg-zinc-50 border border-[#d4d4d8] flex items-center justify-between">
                    <span className="font-medium">小局数</span>
                    <NumericInput
                      min={1}
                      max={600}
                      integer
                      value={draft.ffaNumRounds}
                      onCommit={(v) => patch({ ffaNumRounds: v })}
                      className="w-16 bg-white border border-[#d4d4d8] rounded px-1.5 py-0.5 font-mono text-right"
                    />
                  </div>
                  <div className="p-2 rounded-lg bg-zinc-50 border border-[#d4d4d8] flex items-center justify-between">
                    <span className="font-medium">单局时长 (s)</span>
                    <NumericInput
                      min={10}
                      max={600}
                      integer
                      value={draft.ffaRoundDurationSec}
                      onCommit={(v) => patch({ ffaRoundDurationSec: v })}
                      className="w-16 bg-white border border-[#d4d4d8] rounded px-1.5 py-0.5 font-mono text-right"
                    />
                  </div>
                </>
              ) : (
                <div className="col-span-2 p-2 rounded-lg bg-zinc-50 border border-[#d4d4d8] flex items-center justify-between">
                  <span className="font-medium">单场总时长 (s)</span>
                  <NumericInput
                    min={15}
                    max={3600}
                    integer
                    value={draft.dmDurationSec}
                    onCommit={(v) => patch({ dmDurationSec: v })}
                    className="w-20 bg-white border border-[#d4d4d8] rounded px-1.5 py-0.5 font-mono text-right"
                  />
                </div>
              )}
            </div>

            {/* Power-Ups Settings */}
            <div className="p-2.5 rounded-lg bg-zinc-50 border border-[#d4d4d8] space-y-2">
              <div className="flex items-center justify-between">
                <span className="font-semibold">3. 随机道具系统</span>
                <label className="inline-flex items-center gap-1.5 cursor-pointer">
                  <span className="text-zinc-500">启用</span>
                  <input
                    type="checkbox"
                    checked={draft.powerupsEnabled}
                    onChange={(e) => patch({ powerupsEnabled: e.target.checked })}
                    className="w-3.5 h-3.5 accent-zinc-900"
                  />
                </label>
              </div>
              {draft.powerupsEnabled && (
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <label className="flex items-center gap-1.5">
                      <input
                        type="checkbox"
                        checked={draft.rapidFireEnabled}
                        onChange={(e) => patch({ rapidFireEnabled: e.target.checked })}
                        className="accent-zinc-900"
                      />
                      <span className="w-2.5 h-2.5 rounded-[2px] bg-orange-600 inline-block" />
                      <strong>速射炮</strong>
                    </label>
                    <span className="font-mono text-zinc-600">
                      <NumericInput
                        min={1}
                        max={60}
                        value={draft.rapidFireDuration}
                        onCommit={(v) => patch({ rapidFireDuration: v })}
                        className="w-11 bg-white border border-[#d4d4d8] rounded px-1 text-center"
                      />
                      s · 5发
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <label className="flex items-center gap-1.5">
                      <input
                        type="checkbox"
                        checked={draft.shieldEnabled}
                        onChange={(e) => patch({ shieldEnabled: e.target.checked })}
                        className="accent-zinc-900"
                      />
                      <span className="w-2.5 h-2.5 rounded-[2px] bg-sky-600 inline-block" />
                      <strong>保护罩</strong>
                    </label>
                    <span className="font-mono text-zinc-600">
                      <NumericInput
                        min={1}
                        max={10}
                        integer
                        value={draft.shieldMaxHits}
                        onCommit={(v) => patch({ shieldMaxHits: v })}
                        className="w-10 bg-white border border-[#d4d4d8] rounded px-1 text-center"
                      />
                      次 ·
                      <NumericInput
                        min={1}
                        max={60}
                        value={draft.shieldDuration}
                        onCommit={(v) => patch({ shieldDuration: v })}
                        className="w-10 ml-1 bg-white border border-[#d4d4d8] rounded px-1 text-center"
                      />
                      s
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <label className="flex items-center gap-1.5">
                      <input
                        type="checkbox"
                        checked={draft.laserEnabled}
                        onChange={(e) => patch({ laserEnabled: e.target.checked })}
                        className="accent-zinc-900"
                      />
                      <span className="w-2.5 h-2.5 rounded-[2px] bg-pink-600 inline-block" />
                      <strong>激光</strong>
                    </label>
                    <span className="font-mono text-zinc-600">
                      <NumericInput
                        min={2}
                        max={30}
                        value={draft.laserMaxLengthCells}
                        onCommit={(v) => patch({ laserMaxLengthCells: v })}
                        className="w-10 bg-white border border-[#d4d4d8] rounded px-1 text-center"
                      />
                      格·
                      <NumericInput
                        min={0}
                        max={12}
                        integer
                        value={draft.laserMaxBounces}
                        onCommit={(v) => patch({ laserMaxBounces: v })}
                        className="w-9 bg-white border border-[#d4d4d8] rounded px-1 text-center"
                      />
                      折·
                      <NumericInput
                        min={1}
                        max={60}
                        value={draft.laserDuration}
                        onCommit={(v) => patch({ laserDuration: v })}
                        className="w-9 bg-white border border-[#d4d4d8] rounded px-1 text-center"
                      />
                      s
                    </span>
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Right Column: Seats */}
          <div className="md:col-span-6 space-y-2">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <span className="font-semibold text-zinc-500">4. 参战席位</span>
                <span className="px-1.5 py-0.5 rounded bg-zinc-100 border border-[#d4d4d8] font-mono text-xs font-semibold text-zinc-700">
                  {draft.seats.length} / {MAX_PLAYERS}
                </span>
              </div>
              <button
                type="button"
                onClick={onOpenKeys}
                className="text-zinc-900 underline font-medium"
              >
                配置双人键位
              </button>
            </div>

            <div className="rounded-lg border border-[#d4d4d8] bg-zinc-50 divide-y divide-[#d4d4d8] max-h-[260px] overflow-y-auto">
              {draft.seats.map((seat, idx) => (
                <div
                  key={seat.uid}
                  className="px-2.5 py-2 flex items-center justify-between gap-2"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <span
                      className="w-3 h-3 rounded-[2px] shrink-0"
                      style={{ backgroundColor: seat.color }}
                    />
                    <span className="font-semibold">席位 {idx + 1}</span>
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
                      className="bg-white border border-[#d4d4d8] rounded px-2 py-0.5 text-xs font-mono"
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
                              {b.name}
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
                      className="w-6 h-6 rounded border border-[#d4d4d8] bg-white flex items-center justify-center text-xs font-bold text-zinc-600 hover:border-red-500 hover:text-red-600 disabled:opacity-30 disabled:cursor-not-allowed"
                    >
                      ×
                    </button>
                  </div>
                </div>
              ))}
            </div>

            <button
              type="button"
              disabled={draft.seats.length >= MAX_PLAYERS}
              onClick={() => patch({ seats: addSeatToDraft(draft.seats, bots) })}
              className="w-full py-1.5 rounded-lg border border-dashed border-[#d4d4d8] bg-white hover:border-zinc-900 text-xs font-semibold text-zinc-700 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
            >
              {draft.seats.length >= MAX_PLAYERS
                ? `已达最大人数 (${MAX_PLAYERS} / ${MAX_PLAYERS})`
                : `+ 添加参战席位 (${draft.seats.length} / ${MAX_PLAYERS})`}
            </button>

            <div className="p-2.5 rounded-lg border border-dashed border-[#d4d4d8] bg-zinc-50 text-zinc-500 leading-relaxed">
              <strong className="text-zinc-800">新建选手：</strong>
              <code className="font-mono text-zinc-900">arena-cli init-contestant &lt;name&gt;</code>
              ，自动在 <code className="font-mono">contestants/&lt;name&gt;/</code> 生成{' '}
              <code className="font-mono">bot.py</code>、<code className="font-mono">SDK_SPEC.md</code> 与{' '}
              <code className="font-mono">review_matches.py</code>。
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
