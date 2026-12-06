import { getReadableAccentColor } from '../utils/color';

interface MiniTankIconProps {
  color: string;
  size?: number;
  eliminated?: boolean;
}

export function MiniTankIcon({
  color,
  size = 20,
  eliminated = false,
}: MiniTankIconProps) {
  const height = Math.round(size * 1.15);
  const tread = '#1f2937';
  const stroke = '#1f2937';

  return (
    <svg
      width={size}
      height={height}
      viewBox="0 0 44 50"
      className="shrink-0"
      aria-hidden="true"
    >
      {/* Thick rounded dark treads */}
      <rect x="2" y="12" width="8" height="35" rx="4" fill={tread} />
      <rect x="34" y="12" width="8" height="35" rx="4" fill={tread} />
      {/* Rounded armored hull */}
      <rect
        x="9"
        y="15"
        width="26"
        height="29"
        rx="6"
        fill={color}
        stroke={stroke}
        strokeWidth="2.4"
      />
      {/* Rear hull bevel line */}
      <line
        x1="15"
        y1="39"
        x2="29"
        y2="39"
        stroke={stroke}
        strokeOpacity="0.35"
        strokeWidth="2"
        strokeLinecap="round"
      />
      {/* Long clean cannon barrel */}
      <rect
        x="19"
        y="2"
        width="6"
        height="20"
        rx="2.5"
        fill={color}
        stroke={stroke}
        strokeWidth="2.2"
      />
      {/* Circular turret with soft top highlight */}
      <circle
        cx="22"
        cy="29.5"
        r="8.2"
        fill={color}
        stroke={stroke}
        strokeWidth="2.4"
      />
      <path
        d="M 17.5 26.5 A 5.2 5.2 0 0 1 25 25"
        fill="none"
        stroke="#ffffff"
        strokeOpacity="0.45"
        strokeWidth="1.8"
        strokeLinecap="round"
      />

      {/* Crisp faction-colored X overlay when eliminated */}
      {eliminated && (
        <g strokeLinecap="round">
          <line x1="4" y1="6" x2="40" y2="44" stroke="#ffffff" strokeWidth="6" strokeOpacity="0.82" />
          <line x1="40" y1="6" x2="4" y2="44" stroke="#ffffff" strokeWidth="6" strokeOpacity="0.82" />
          <line x1="4" y1="6" x2="40" y2="44" stroke={getReadableAccentColor(color)} strokeWidth="3.6" />
          <line x1="40" y1="6" x2="4" y2="44" stroke={getReadableAccentColor(color)} strokeWidth="3.6" />
        </g>
      )}
    </svg>
  );
}
