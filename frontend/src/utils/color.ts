/**
 * Color luminance and contrast helpers so light tank colors (such as white #ffffff)
 * remain clearly legible on light UI surfaces and the arena canvas.
 */

function parseHexRgb(hex: string): [number, number, number] | null {
  const clean = hex.trim().replace(/^#/, '');
  if (clean.length === 3) {
    const r = parseInt(clean[0] + clean[0], 16);
    const g = parseInt(clean[1] + clean[1], 16);
    const b = parseInt(clean[2] + clean[2], 16);
    return Number.isNaN(r) || Number.isNaN(g) || Number.isNaN(b) ? null : [r, g, b];
  }
  if (clean.length === 6) {
    const r = parseInt(clean.slice(0, 2), 16);
    const g = parseInt(clean.slice(2, 4), 16);
    const b = parseInt(clean.slice(4, 6), 16);
    return Number.isNaN(r) || Number.isNaN(g) || Number.isNaN(b) ? null : [r, g, b];
  }
  return null;
}

/** Returns true when a hex color is very bright (e.g. white or pale yellow) and needs a dark border/fallback on light backgrounds. */
export function isLightColor(hex: string): boolean {
  const rgb = parseHexRgb(hex);
  if (!rgb) return false;
  const [r, g, b] = rgb;
  const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
  return luminance >= 0.82;
}

/** Returns a readable accent color on white/light backgrounds (falls back to slate-700 for white/near-white). */
export function getReadableAccentColor(hex: string, fallback = '#3f3f46'): string {
  return isLightColor(hex) ? fallback : hex;
}

/** Returns the stroke/checkmark color with good contrast on top of a filled swatch of `hex`. */
export function getSwatchCheckColor(hex: string): string {
  const rgb = parseHexRgb(hex);
  if (!rgb) return '#ffffff';
  const [r, g, b] = rgb;
  const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
  return luminance >= 0.65 ? '#18181b' : '#ffffff';
}
