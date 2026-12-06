import type {
  ControlAction,
  KeyBindingsMap,
  PlayerInputState,
  PlayerKeyMap,
  PlayerSlot,
} from '../types/arena';

export const KEYBINDINGS_STORAGE_KEY = 'tank_arena.keybindings.v2';

export const CONTROL_ACTION_LABELS: ReadonlyArray<{ action: ControlAction; label: string }> = [
  { action: 'forward', label: '前进' },
  { action: 'backward', label: '后退' },
  { action: 'left', label: '左转' },
  { action: 'right', label: '右转' },
  { action: 'fire', label: '开火' },
  { action: 'useItem', label: '使用道具' },
];

export const DEFAULT_KEYBINDINGS: KeyBindingsMap = {
  p1: {
    forward: 'KeyW',
    backward: 'KeyS',
    left: 'KeyA',
    right: 'KeyD',
    fire: 'Space',
    useItem: 'KeyE',
  },
  p2: {
    forward: 'ArrowUp',
    backward: 'ArrowDown',
    left: 'ArrowLeft',
    right: 'ArrowRight',
    fire: 'Enter',
    useItem: 'ShiftRight',
  },
};

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

export interface KeyConflict {
  player: PlayerSlot;
  action: ControlAction;
  label: string;
  code: string;
}

export function cloneKeyBindings(bindings: KeyBindingsMap): KeyBindingsMap {
  return {
    p1: { ...bindings.p1 },
    p2: { ...bindings.p2 },
  };
}

export function prettyKey(code: string): string {
  if (!code) return '';
  if (code.startsWith('Key') && code.length === 4) {
    return code.slice(3);
  }
  if (code.startsWith('Digit') && code.length === 6) {
    return code.slice(5);
  }
  if (code.startsWith('Numpad')) {
    return `Num${code.slice(6)}`;
  }
  const special: Record<string, string> = {
    ArrowUp: '↑',
    ArrowDown: '↓',
    ArrowLeft: '←',
    ArrowRight: '→',
    Space: 'Space',
    Enter: 'Enter',
    ShiftLeft: 'L-Shift',
    ShiftRight: 'R-Shift',
    ControlLeft: 'L-Ctrl',
    ControlRight: 'R-Ctrl',
    AltLeft: 'L-Alt',
    AltRight: 'R-Alt',
    Tab: 'Tab',
    Backspace: 'Backspace',
  };
  return special[code] ?? code;
}

export function findKeyConflict(
  bindings: KeyBindingsMap,
  targetPlayer: PlayerSlot,
  targetAction: ControlAction,
  candidateCode: string,
): KeyConflict | null {
  const players: PlayerSlot[] = ['p1', 'p2'];
  for (const player of players) {
    for (const { action, label } of CONTROL_ACTION_LABELS) {
      if (player === targetPlayer && action === targetAction) {
        continue;
      }
      if (bindings[player][action] === candidateCode) {
        return { player, action, label, code: candidateCode };
      }
    }
  }
  return null;
}

export function updateKeyBinding(
  bindings: KeyBindingsMap,
  targetPlayer: PlayerSlot,
  targetAction: ControlAction,
  candidateCode: string,
):
  | { ok: true; bindings: KeyBindingsMap }
  | { ok: false; conflict: KeyConflict } {
  const conflict = findKeyConflict(bindings, targetPlayer, targetAction, candidateCode);
  if (conflict) {
    return { ok: false, conflict };
  }
  const next = cloneKeyBindings(bindings);
  next[targetPlayer][targetAction] = candidateCode;
  return { ok: true, bindings: next };
}

function isValidKeyBindings(raw: unknown): raw is KeyBindingsMap {
  if (!raw || typeof raw !== 'object') return false;
  const candidate = raw as Record<string, unknown>;
  const seen = new Set<string>();
  for (const player of ['p1', 'p2'] as const) {
    const map = candidate[player];
    if (!map || typeof map !== 'object') return false;
    const mapObj = map as Record<string, unknown>;
    for (const { action } of CONTROL_ACTION_LABELS) {
      const val = mapObj[action];
      if (typeof val !== 'string' || val.trim().length === 0) return false;
      if (seen.has(val)) return false;
      seen.add(val);
    }
  }
  return true;
}

function getDefaultStorage(): StorageLike | null {
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      return window.localStorage;
    }
  } catch {
    return null;
  }
  return null;
}

export function loadKeyBindings(storage?: StorageLike | null): KeyBindingsMap {
  const store = storage === undefined ? getDefaultStorage() : storage;
  if (!store) {
    return cloneKeyBindings(DEFAULT_KEYBINDINGS);
  }
  try {
    const raw = store.getItem(KEYBINDINGS_STORAGE_KEY);
    if (!raw) return cloneKeyBindings(DEFAULT_KEYBINDINGS);
    const parsed: unknown = JSON.parse(raw);
    if (!isValidKeyBindings(parsed)) {
      return cloneKeyBindings(DEFAULT_KEYBINDINGS);
    }
    return cloneKeyBindings(parsed);
  } catch {
    return cloneKeyBindings(DEFAULT_KEYBINDINGS);
  }
}

export function saveKeyBindings(
  bindings: KeyBindingsMap,
  storage?: StorageLike | null,
): boolean {
  const store = storage === undefined ? getDefaultStorage() : storage;
  if (!store) return false;
  try {
    store.setItem(KEYBINDINGS_STORAGE_KEY, JSON.stringify(bindings));
    return true;
  } catch {
    return false;
  }
}

export function computePlayerInput(
  pressedCodes: ReadonlySet<string>,
  map: PlayerKeyMap,
): PlayerInputState {
  const forward = pressedCodes.has(map.forward) ? 1 : 0;
  const backward = pressedCodes.has(map.backward) ? 1 : 0;
  // Canvas 2D has +Y pointing downward: increasing angle rotates clockwise (Right).
  const right = pressedCodes.has(map.right) ? 1 : 0;
  const left = pressedCodes.has(map.left) ? 1 : 0;

  return {
    move: (forward - backward) as -1 | 0 | 1,
    turn: (right - left) as -1 | 0 | 1,
    fire: pressedCodes.has(map.fire),
    useItem: pressedCodes.has(map.useItem),
  };
}

export function isBoundGameplayCode(
  code: string,
  bindings: KeyBindingsMap,
): boolean {
  if (
    code === 'Space' ||
    code === 'ArrowUp' ||
    code === 'ArrowDown' ||
    code === 'ArrowLeft' ||
    code === 'ArrowRight'
  ) {
    return true;
  }
  for (const player of ['p1', 'p2'] as const) {
    for (const { action } of CONTROL_ACTION_LABELS) {
      if (bindings[player][action] === code) {
        return true;
      }
    }
  }
  return false;
}

export function formatPlayerKeySummary(map: PlayerKeyMap): string {
  return `${prettyKey(map.forward)}/${prettyKey(map.backward)}/${prettyKey(map.left)}/${prettyKey(map.right)} · ${prettyKey(map.fire)} · ${prettyKey(map.useItem)}`;
}
