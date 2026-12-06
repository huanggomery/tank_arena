import { useEffect, useRef, useState } from 'react';
import { TANK_COLOR_OPTIONS } from '../types/arena';
import { getSwatchCheckColor, isLightColor } from '../utils/color';

interface SeatColorPickerProps {
  color: string;
  usedColors?: ReadonlySet<string>;
  onChange: (nextColor: string) => void;
}

export function SeatColorPicker({
  color,
  usedColors,
  onChange,
}: SeatColorPickerProps) {
  const [open, setOpen] = useState(false);
  const [coords, setCoords] = useState<{ top: number; left: number; openUp: boolean }>({
    top: 0,
    left: 0,
    openUp: false,
  });
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);

  const normalizedColor = color.toLowerCase();
  const currentOption = TANK_COLOR_OPTIONS.find(
    (opt) => opt.hex.toLowerCase() === normalizedColor,
  );

  const updatePosition = () => {
    const btn = buttonRef.current;
    if (!btn) return;
    const rect = btn.getBoundingClientRect();
    const popoverHeight = 148;
    const popoverWidth = 204;
    const openUp = window.innerHeight - rect.bottom < popoverHeight + 12;
    const left = Math.max(8, Math.min(window.innerWidth - popoverWidth - 8, rect.left));
    const top = openUp ? rect.top - 6 : rect.bottom + 6;
    setCoords({ top, left, openUp });
  };

  useEffect(() => {
    if (!open) return;
    updatePosition();

    const handlePointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (
        buttonRef.current?.contains(target) ||
        popoverRef.current?.contains(target)
      ) {
        return;
      }
      setOpen(false);
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    const handleReposition = () => updatePosition();

    window.addEventListener('mousedown', handlePointerDown);
    window.addEventListener('keydown', handleKeyDown);
    window.addEventListener('resize', handleReposition);
    window.addEventListener('scroll', handleReposition, true);
    return () => {
      window.removeEventListener('mousedown', handlePointerDown);
      window.removeEventListener('keydown', handleKeyDown);
      window.removeEventListener('resize', handleReposition);
      window.removeEventListener('scroll', handleReposition, true);
    };
  }, [open]);

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        title={`点击选择颜色（当前：${currentOption?.label ?? color}）`}
        aria-label={`选择席位颜色，当前为${currentOption?.label ?? color}`}
        aria-expanded={open}
        className={`w-5 h-5 rounded-[5px] shrink-0 transition-transform hover:scale-105 focus:outline-none focus:ring-2 focus:ring-zinc-900/30 cursor-pointer ${
          isLightColor(color)
            ? 'border border-zinc-400 shadow-inner'
            : 'border border-black/15'
        }`}
        style={{ backgroundColor: color }}
      />

      {open && (
        <div
          ref={popoverRef}
          style={{
            position: 'fixed',
            top: coords.top,
            left: coords.left,
            transform: coords.openUp ? 'translateY(-100%)' : undefined,
          }}
          className="z-50 w-[204px] p-2.5 rounded-xl bg-white border border-[#d4d4d8] shadow-lg space-y-2.5"
        >
          <div className="flex items-center justify-between text-[11px]">
            <span className="font-bold text-zinc-700">选择坦克颜色</span>
            <span className="font-mono text-zinc-400">
              {currentOption?.label ?? normalizedColor}
            </span>
          </div>

          <div className="grid grid-cols-5 gap-1.5">
            {TANK_COLOR_OPTIONS.map((opt) => {
              const selected = opt.hex.toLowerCase() === normalizedColor;
              const light = isLightColor(opt.hex);
              const usedByOther =
                !selected &&
                usedColors !== undefined &&
                usedColors.has(opt.hex.toLowerCase());

              return (
                <button
                  key={opt.hex}
                  type="button"
                  title={usedByOther ? `${opt.label}（其他席位已用）` : opt.label}
                  onClick={() => {
                    onChange(opt.hex);
                    setOpen(false);
                  }}
                  className={`relative w-8 h-8 rounded-lg flex items-center justify-center transition-transform hover:scale-105 cursor-pointer ${
                    selected
                      ? 'ring-2 ring-zinc-900 ring-offset-1'
                      : light
                        ? 'border border-zinc-400'
                        : 'border border-black/15'
                  }`}
                  style={{ backgroundColor: opt.hex }}
                >
                  {selected && (
                    <svg
                      width="14"
                      height="14"
                      viewBox="0 0 16 16"
                      fill="none"
                      aria-hidden="true"
                    >
                      <path
                        d="M3.5 8.5L6.5 11.5L12.5 4.5"
                        stroke={getSwatchCheckColor(opt.hex)}
                        strokeWidth="2.2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    </svg>
                  )}
                  {usedByOther && (
                    <span
                      className="absolute bottom-0.5 right-0.5 w-1.5 h-1.5 rounded-full"
                      style={{
                        backgroundColor: light ? '#52525b' : 'rgba(255,255,255,0.85)',
                      }}
                    />
                  )}
                </button>
              );
            })}
          </div>

          <label className="pt-1.5 border-t border-zinc-100 flex items-center justify-between gap-2 text-[11px] text-zinc-600 cursor-pointer hover:text-zinc-900">
            <span className="font-medium">自定义颜色</span>
            <span className="flex items-center gap-1.5">
              <span className="font-mono text-[10px] text-zinc-400 uppercase">
                {normalizedColor}
              </span>
              <input
                type="color"
                value={/^#[0-9a-f]{6}$/i.test(color) ? color : '#2563eb'}
                onChange={(e) => onChange(e.target.value)}
                className="w-5 h-5 p-0 border border-zinc-300 rounded cursor-pointer bg-transparent"
              />
            </span>
          </label>
        </div>
      )}
    </>
  );
}
