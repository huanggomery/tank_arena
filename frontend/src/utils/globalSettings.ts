import type { GlobalSettings } from '../types/arena';

const STORAGE_KEY = 'tank_arena_global_settings_v1';

const DEFAULT_SETTINGS: GlobalSettings = {
  autoSaveReplay: true,
};

export function loadGlobalSettings(): GlobalSettings {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return { ...DEFAULT_SETTINGS };
    const parsed = JSON.parse(raw) as Partial<GlobalSettings>;
    return {
      autoSaveReplay:
        typeof parsed.autoSaveReplay === 'boolean'
          ? parsed.autoSaveReplay
          : DEFAULT_SETTINGS.autoSaveReplay,
    };
  } catch {
    return { ...DEFAULT_SETTINGS };
  }
}

export function saveGlobalSettings(next: GlobalSettings): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {
    // ignore storage quota errors
  }
}
