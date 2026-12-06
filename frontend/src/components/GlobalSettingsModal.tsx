import type { GlobalSettings, KeyBindingsMap } from '../types/arena';
import { prettyKey } from '../utils/keybindings';

interface GlobalSettingsModalProps {
  open: boolean;
  settings: GlobalSettings;
  keyBindings: KeyBindingsMap;
  onChangeSettings: (next: GlobalSettings) => void;
  onOpenKeybindings: () => void;
  onClose: () => void;
}

export function GlobalSettingsModal({
  open,
  settings,
  keyBindings,
  onChangeSettings,
  onOpenKeybindings,
  onClose,
}: GlobalSettingsModalProps) {
  if (!open) return null;

  return (
    <div className="fixed inset-0 z-30 bg-zinc-950/45 backdrop-blur-[1px] flex items-center justify-center p-4">
      <div className="bg-white text-zinc-900 border border-[#d4d4d8] rounded-xl shadow-2xl w-full max-w-[560px] overflow-hidden text-xs">
        <div className="px-4 py-3 border-b border-[#d4d4d8] flex items-center justify-between">
          <div>
            <h2 className="text-sm font-bold">通用配置与双人键位</h2>
            <p className="text-zinc-500 mt-0.5">调整本地双人控制键位与对局录像偏好</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="px-3 py-1 rounded-md bg-zinc-900 text-white font-semibold hover:bg-zinc-700"
          >
            完成
          </button>
        </div>

        <div className="p-4 space-y-4">
          {/* Keybindings Summary */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="font-bold text-zinc-800">双人本地键位</span>
              <button
                type="button"
                onClick={onOpenKeybindings}
                className="px-2.5 py-1 rounded-md border border-zinc-300 bg-white font-semibold text-zinc-800 hover:border-zinc-900"
              >
                自定义键位
              </button>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div className="p-3 rounded-lg bg-zinc-50 border border-[#d4d4d8] space-y-1.5">
                <div className="font-bold text-zinc-800 flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-[2px] bg-[#dc2626]" />
                  玩家 P1
                </div>
                <div className="flex justify-between font-mono text-zinc-600">
                  <span>前后左右</span>
                  <span className="font-bold text-zinc-900">
                    {prettyKey(keyBindings.p1.forward)} {prettyKey(keyBindings.p1.backward)}{' '}
                    {prettyKey(keyBindings.p1.left)} {prettyKey(keyBindings.p1.right)}
                  </span>
                </div>
                <div className="flex justify-between font-mono text-zinc-600">
                  <span>开火</span>
                  <span className="font-bold text-zinc-900">
                    {prettyKey(keyBindings.p1.fire)}
                  </span>
                </div>
                <div className="flex justify-between font-mono text-zinc-600">
                  <span>使用道具</span>
                  <span className="font-bold text-zinc-900">
                    {prettyKey(keyBindings.p1.useItem)}
                  </span>
                </div>
              </div>

              <div className="p-3 rounded-lg bg-zinc-50 border border-[#d4d4d8] space-y-1.5">
                <div className="font-bold text-zinc-800 flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-[2px] bg-[#d97706]" />
                  玩家 P2
                </div>
                <div className="flex justify-between font-mono text-zinc-600">
                  <span>前后左右</span>
                  <span className="font-bold text-zinc-900">
                    {prettyKey(keyBindings.p2.forward)} {prettyKey(keyBindings.p2.backward)}{' '}
                    {prettyKey(keyBindings.p2.left)} {prettyKey(keyBindings.p2.right)}
                  </span>
                </div>
                <div className="flex justify-between font-mono text-zinc-600">
                  <span>开火</span>
                  <span className="font-bold text-zinc-900">
                    {prettyKey(keyBindings.p2.fire)}
                  </span>
                </div>
                <div className="flex justify-between font-mono text-zinc-600">
                  <span>使用道具</span>
                  <span className="font-bold text-zinc-900">
                    {prettyKey(keyBindings.p2.useItem)}
                  </span>
                </div>
              </div>
            </div>
          </div>

          {/* Replay & General Preferences */}
          <div className="p-3 rounded-lg bg-zinc-50 border border-[#d4d4d8] space-y-2.5">
            <div className="font-bold text-zinc-800">对局录像设置</div>
            <label className="flex items-center justify-between cursor-pointer">
              <div>
                <div className="font-medium text-zinc-800">自动保存 60Hz 全帧回放</div>
                <div className="text-zinc-500">
                  对局结束后自动压缩保存至 replays/，可在主界面「回放中心」流畅回看
                </div>
              </div>
              <input
                type="checkbox"
                checked={settings.autoSaveReplay}
                onChange={(e) =>
                  onChangeSettings({ ...settings, autoSaveReplay: e.target.checked })
                }
                className="w-4 h-4 accent-zinc-900 ml-3 shrink-0"
              />
            </label>
          </div>
        </div>
      </div>
    </div>
  );
}
