import { useEffect, useState } from 'react';
import type { ControlAction, KeyBindingsMap, PlayerSlot } from '../types/arena';
import {
  CONTROL_ACTION_LABELS,
  DEFAULT_KEYBINDINGS,
  cloneKeyBindings,
  prettyKey,
  updateKeyBinding,
} from '../utils/keybindings';

interface KeybindingsModalProps {
  open: boolean;
  bindings: KeyBindingsMap;
  onChangeBindings: (next: KeyBindingsMap) => void;
  onClose: () => void;
}

export function KeybindingsModal({
  open,
  bindings,
  onChangeBindings,
  onClose,
}: KeybindingsModalProps) {
  const [listening, setListening] = useState<{
    player: PlayerSlot;
    action: ControlAction;
  } | null>(null);
  const [conflictMsg, setConflictMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !listening) return;

    const handleKeyDown = (e: KeyboardEvent) => {
      e.preventDefault();
      e.stopPropagation();

      if (e.code === 'Escape') {
        setListening(null);
        setConflictMsg(null);
        return;
      }

      const result = updateKeyBinding(bindings, listening.player, listening.action, e.code);
      if (!result.ok) {
        setConflictMsg(
          `按键冲突：${prettyKey(e.code)} 已被 ${result.conflict.player.toUpperCase()} 的「${result.conflict.label}」占用`,
        );
        return;
      }
      onChangeBindings(result.bindings);
      setListening(null);
      setConflictMsg(null);
    };

    window.addEventListener('keydown', handleKeyDown, true);
    return () => window.removeEventListener('keydown', handleKeyDown, true);
  }, [open, listening, bindings, onChangeBindings]);

  if (!open) return null;

  return (
    <div className="absolute inset-0 z-20 bg-zinc-950/45 backdrop-blur-[1px] flex items-center justify-center p-3">
      <div className="bg-white text-zinc-900 border border-[#d4d4d8] rounded-xl shadow-xl w-full max-w-[640px] flex flex-col overflow-hidden">
        <div className="px-4 py-3 border-b border-[#d4d4d8] flex items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold">同屏双人自定义键位</h2>
            <p className="text-xs text-zinc-500">
              基于物理键码 KeyboardEvent.code，点击按键块后按键盘新键即可重绑
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                onChangeBindings(cloneKeyBindings(DEFAULT_KEYBINDINGS));
                setListening(null);
                setConflictMsg(null);
              }}
              className="px-2.5 py-1 rounded border border-[#d4d4d8] text-xs font-medium text-zinc-700 hover:bg-zinc-100"
            >
              恢复默认
            </button>
            <button
              type="button"
              onClick={() => {
                setListening(null);
                setConflictMsg(null);
                onClose();
              }}
              className="px-3 py-1 rounded bg-zinc-900 text-white text-xs font-semibold hover:bg-zinc-700"
            >
              完成
            </button>
          </div>
        </div>

        <div className="p-4 space-y-3 text-xs">
          {conflictMsg && (
            <div className="px-3 py-2 rounded-lg border border-red-200 bg-red-50 text-red-700 font-medium">
              {conflictMsg}
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {(
              [
                ['p1', '玩家 1 (P1)', '#dc2626'],
                ['p2', '玩家 2 (P2)', '#d97706'],
              ] as Array<[PlayerSlot, string, string]>
            ).map(([slot, title, color]) => (
              <div
                key={slot}
                className="rounded-lg border border-[#d4d4d8] bg-zinc-50 p-3 space-y-2"
              >
                <div className="flex items-center gap-2 pb-1.5 border-b border-[#d4d4d8]">
                  <span
                    className="w-3 h-3 rounded-[2px]"
                    style={{ backgroundColor: color }}
                  />
                  <span className="font-bold">{title}</span>
                </div>
                <div className="space-y-1.5">
                  {CONTROL_ACTION_LABELS.map(({ action, label }) => {
                    const isListening =
                      listening?.player === slot && listening?.action === action;
                    return (
                      <div key={action} className="flex items-center justify-between">
                        <span className="text-zinc-600">{label}</span>
                        <button
                          type="button"
                          onClick={() => {
                            setListening({ player: slot, action });
                            setConflictMsg(null);
                          }}
                          className={
                            isListening
                              ? 'px-2.5 py-1 rounded font-mono font-bold bg-zinc-900 text-white animate-pulse'
                              : 'px-2.5 py-1 rounded font-mono font-semibold border border-[#d4d4d8] bg-white hover:border-zinc-900'
                          }
                        >
                          {isListening ? '请按键...' : prettyKey(bindings[slot][action])}
                        </button>
                      </div>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
