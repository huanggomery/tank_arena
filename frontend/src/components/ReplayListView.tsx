import { useState } from 'react';
import type { GameModeId, ReplayListItem } from '../types/arena';
import { formatClock } from '../utils/canvasMath';
import { getReadableAccentColor } from '../utils/color';
import { MiniTankIcon } from './MiniTankIcon';

interface ReplayListViewProps {
  replays: ReadonlyArray<ReplayListItem>;
  loading: boolean;
  errorMessage: string | null;
  onRefresh: () => void;
  onSelectReplay: (matchId: string) => void;
  onDeleteReplay: (matchId: string) => Promise<void>;
  onBackHome: () => void;
}

const MAP_LABELS: Record<string, string> = {
  small: '小图 10×7',
  medium: '中图 13×9',
  large: '大图 16×11',
};

function formatFileSize(bytes?: number): string {
  if (!bytes || bytes <= 0) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatCreatedAt(iso?: string): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const dd = String(d.getDate()).padStart(2, '0');
  const hh = String(d.getHours()).padStart(2, '0');
  const mi = String(d.getMinutes()).padStart(2, '0');
  return `${mm}-${dd} ${hh}:${mi}`;
}

export function ReplayListView({
  replays,
  loading,
  errorMessage,
  onRefresh,
  onSelectReplay,
  onDeleteReplay,
  onBackHome,
}: ReplayListViewProps) {
  const [filter, setFilter] = useState<'all' | GameModeId>('all');
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const filtered = replays.filter((r) => filter === 'all' || r.mode_id === filter);

  return (
    <div className="h-screen w-screen overflow-hidden flex flex-col bg-[#f3f3f1] text-zinc-900 select-none">
      {/* Header */}
      <header className="shrink-0 h-12 px-5 bg-white border-b border-[#d4d4d8] flex items-center justify-between gap-2">
        <div className="flex items-center gap-3 min-w-0">
          <button
            type="button"
            onClick={onBackHome}
            className="px-2.5 py-1 rounded-lg border border-[#d4d4d8] text-xs font-semibold text-zinc-700 hover:bg-zinc-100 whitespace-nowrap"
          >
            ← 主界面
          </button>
          <div className="h-4 w-px bg-zinc-200" />
          <h1 className="text-sm font-extrabold text-zinc-900 whitespace-nowrap">回放中心</h1>
          <span className="font-mono text-xs text-zinc-400 truncate">
            replays/ · 共 {replays.length} 场录像
          </span>
        </div>

        <div className="flex items-center gap-1.5 text-xs shrink-0">
          {(
            [
              ['all', '全部'],
              ['free_for_all', '大乱斗'],
              ['deathmatch', '个人竞技'],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setFilter(id)}
              className={
                filter === id
                  ? 'px-2.5 py-1 rounded-md bg-zinc-900 text-white font-semibold'
                  : 'px-2.5 py-1 rounded-md bg-zinc-100 text-zinc-600 font-semibold hover:bg-zinc-200'
              }
            >
              {label}
            </button>
          ))}
          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            className="ml-1 px-2.5 py-1 rounded-md border border-[#d4d4d8] bg-white text-zinc-700 font-medium hover:bg-zinc-100 disabled:opacity-50"
          >
            {loading ? '刷新中...' : '刷新'}
          </button>
        </div>
      </header>

      {/* Replay List Body */}
      <div className="flex-1 min-h-0 overflow-y-auto p-5">
        <div className="max-w-[920px] mx-auto space-y-2.5">
          {errorMessage && (
            <div className="px-3.5 py-2.5 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700">
              {errorMessage}
            </div>
          )}

          {loading && replays.length === 0 ? (
            <div className="py-16 text-center text-xs text-zinc-500">正在加载录像列表...</div>
          ) : filtered.length === 0 ? (
            <div className="py-16 text-center space-y-2">
              <div className="text-sm font-bold text-zinc-700">暂无录像</div>
              <p className="text-xs text-zinc-500">
                完成一局比赛后，系统会自动以 gzip 压缩保存 60Hz 全帧回放至 replays/ 目录。
              </p>
            </div>
          ) : (
            filtered.map((item) => {
              const isDM = item.mode_id === 'deathmatch';
              const winner = item.winner;
              const winnerColor = winner?.color ?? '#52525b';
              const mapLabel = MAP_LABELS[item.map_size ?? 'medium'] ?? item.map_size ?? '中图';
              const sizeStr = formatFileSize(item.frames_size_bytes);
              const durationStr = formatClock(item.total_duration_sec ?? 0);

              let winnerSummary = '';
              if (winner) {
                if (isDM) {
                  const net =
                    typeof winner.net_kills === 'number'
                      ? winner.net_kills
                      : (winner.kills ?? 0);
                  winnerSummary = `净击杀 ${net} · ${winner.kills ?? 0}杀 ${winner.deaths ?? 0}死`;
                } else {
                  winnerSummary = `总分 ${Math.round(winner.score ?? 0)} · ${winner.wins ?? 0}胜 ${winner.kills ?? 0}杀`;
                }
              }

              return (
                <div
                  key={item.match_id}
                  className="p-3.5 rounded-xl bg-white border border-[#d4d4d8] hover:border-zinc-900 transition-colors flex flex-wrap items-center justify-between gap-3"
                >
                  <div className="flex items-center gap-3.5 min-w-0">
                    <div
                      className="p-2 rounded-xl bg-zinc-50 border-2 shrink-0"
                      style={{ borderColor: winnerColor }}
                    >
                      <MiniTankIcon color={winnerColor} size={30} />
                    </div>
                    <div className="min-w-0">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="px-2 py-0.5 rounded bg-zinc-900 text-white font-mono text-xs font-bold">
                          {isDM ? '个人竞技' : '大乱斗'}
                        </span>
                        {winner?.name ? (
                          <span className="font-bold text-sm text-zinc-900">
                            冠军:{' '}
                            <span style={{ color: getReadableAccentColor(winnerColor) }}>{winner.name}</span>
                          </span>
                        ) : (
                          <span className="font-bold text-sm text-zinc-700">{item.match_id}</span>
                        )}
                        {winnerSummary && (
                          <span className="text-xs font-mono text-zinc-500">{winnerSummary}</span>
                        )}
                      </div>
                      <div className="text-xs font-mono text-zinc-400 mt-1 flex items-center gap-2 flex-wrap">
                        <span>{item.match_id}</span>
                        <span>·</span>
                        <span>{mapLabel}</span>
                        <span>·</span>
                        <span>
                          {isDM ? `时长 ${durationStr}` : `${item.rounds} 小局 (${durationStr})`}
                        </span>
                        <span>·</span>
                        <span>{item.participant_count ?? item.participants.length} 人</span>
                        {sizeStr && (
                          <>
                            <span>·</span>
                            <span>{sizeStr}</span>
                          </>
                        )}
                        {item.created_at && (
                          <>
                            <span>·</span>
                            <span>{formatCreatedAt(item.created_at)}</span>
                          </>
                        )}
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    {item.has_frames ? (
                      <button
                        type="button"
                        onClick={() => onSelectReplay(item.match_id)}
                        className="px-4 py-1.5 rounded-lg bg-zinc-900 text-white text-xs font-bold hover:bg-zinc-700"
                      >
                        ▶ 播放回放
                      </button>
                    ) : (
                      <span
                        className="px-3 py-1.5 rounded-lg bg-zinc-100 border border-zinc-200 text-zinc-400 text-xs font-medium"
                        title="旧版录像仅含摘要关键帧，未录制 60Hz 全帧数据"
                      >
                        旧版无全帧
                      </span>
                    )}

                    {confirmId === item.match_id ? (
                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          disabled={deletingId === item.match_id}
                          onClick={async () => {
                            setDeletingId(item.match_id);
                            try {
                              await onDeleteReplay(item.match_id);
                              setConfirmId(null);
                            } finally {
                              setDeletingId(null);
                            }
                          }}
                          className="px-2.5 py-1.5 rounded-lg bg-red-600 text-white text-xs font-bold hover:bg-red-700 disabled:opacity-50"
                        >
                          {deletingId === item.match_id ? '删除中...' : '确认删除'}
                        </button>
                        <button
                          type="button"
                          disabled={deletingId === item.match_id}
                          onClick={() => setConfirmId(null)}
                          className="px-2 py-1.5 rounded-lg border border-[#d4d4d8] bg-white text-zinc-600 text-xs font-medium hover:bg-zinc-100"
                        >
                          取消
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        onClick={() => setConfirmId(item.match_id)}
                        className="px-2.5 py-1.5 rounded-lg border border-[#d4d4d8] bg-white text-zinc-500 text-xs font-medium hover:border-red-400 hover:text-red-600 transition-colors"
                        title="删除该回放"
                      >
                        删除
                      </button>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
