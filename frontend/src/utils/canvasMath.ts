import type { LaserPoint, WallSegment } from '../types/arena';

export interface BoardLayout {
  pad: number;
  cellPx: number;
  scale: number;
  canvasWidth: number;
  canvasHeight: number;
}

export interface DprCanvasSize {
  pixelWidth: number;
  pixelHeight: number;
  dpr: number;
}

export function computeBoardLayout(
  stageWidth: number,
  stageHeight: number,
  cols: number,
  rows: number,
  cellSize: number,
  pad = 8,
): BoardLayout {
  const safePad = Math.max(0, pad);
  if (
    !Number.isFinite(stageWidth) ||
    !Number.isFinite(stageHeight) ||
    !Number.isFinite(cols) ||
    !Number.isFinite(rows) ||
    !Number.isFinite(cellSize) ||
    stageWidth <= safePad * 2 ||
    stageHeight <= safePad * 2 ||
    cols <= 0 ||
    rows <= 0 ||
    cellSize <= 0
  ) {
    return {
      pad: safePad,
      cellPx: 0,
      scale: 0,
      canvasWidth: 0,
      canvasHeight: 0,
    };
  }

  const availW = stageWidth - safePad * 2;
  const availH = stageHeight - safePad * 2;
  const cellPx = Math.floor(Math.min(availW / cols, availH / rows));

  if (cellPx <= 0) {
    return {
      pad: safePad,
      cellPx: 0,
      scale: 0,
      canvasWidth: 0,
      canvasHeight: 0,
    };
  }

  return {
    pad: safePad,
    cellPx,
    scale: cellPx / cellSize,
    canvasWidth: cellPx * cols + safePad * 2,
    canvasHeight: cellPx * rows + safePad * 2,
  };
}

export function computeDprSize(
  cssWidth: number,
  cssHeight: number,
  devicePixelRatio = 1,
): DprCanvasSize {
  const dpr = Number.isFinite(devicePixelRatio) && devicePixelRatio > 0 ? devicePixelRatio : 1;
  const w = Math.max(0, cssWidth);
  const h = Math.max(0, cssHeight);
  return {
    pixelWidth: Math.round(w * dpr),
    pixelHeight: Math.round(h * dpr),
    dpr,
  };
}

export function worldToCanvas(
  wx: number,
  wy: number,
  layout: BoardLayout,
): [number, number] {
  return [
    layout.pad + wx * layout.scale,
    layout.pad + wy * layout.scale,
  ];
}

export function cellToCanvasRect(
  col: number,
  row: number,
  layout: BoardLayout,
): { x: number; y: number; size: number } {
  return {
    x: layout.pad + col * layout.cellPx,
    y: layout.pad + row * layout.cellPx,
    size: layout.cellPx,
  };
}

export function isOuterBoundaryWall(
  wall: WallSegment,
  cols: number,
  rows: number,
  cellSize: number,
): boolean {
  if (typeof wall.is_inner === 'boolean') {
    return !wall.is_inner;
  }

  const maxX = cols * cellSize;
  const maxY = rows * cellSize;
  const eps = 1e-3;

  const onLeft = Math.abs(wall.x1) < eps && Math.abs(wall.x2) < eps;
  const onRight = Math.abs(wall.x1 - maxX) < eps && Math.abs(wall.x2 - maxX) < eps;
  const onTop = Math.abs(wall.y1) < eps && Math.abs(wall.y2) < eps;
  const onBottom = Math.abs(wall.y1 - maxY) < eps && Math.abs(wall.y2 - maxY) < eps;

  return onLeft || onRight || onTop || onBottom;
}

export function extractLaserPoint(pt: LaserPoint): [number, number] {
  if (Array.isArray(pt)) {
    return [Number(pt[0]) || 0, Number(pt[1]) || 0];
  }
  return [Number(pt.x) || 0, Number(pt.y) || 0];
}

export function formatClock(seconds: number): string {
  const safe = Number.isFinite(seconds) ? Math.max(0, seconds) : 0;
  const mins = Math.floor(safe / 60);
  const rem = safe - mins * 60;
  const secStr = rem.toFixed(1).padStart(4, '0');
  return `${mins}:${secStr}`;
}

export function buildWsUrl(
  wsPathOrUrl: string,
  loc?: { protocol: string; host: string },
): string {
  if (/^wss?:\/\//i.test(wsPathOrUrl)) {
    return wsPathOrUrl;
  }
  const resolvedLoc =
    loc ??
    (typeof window !== 'undefined'
      ? { protocol: window.location.protocol, host: window.location.host }
      : { protocol: 'http:', host: '127.0.0.1:8000' });
  const wsProto = resolvedLoc.protocol === 'https:' ? 'wss:' : 'ws:';
  const normalizedPath = wsPathOrUrl.startsWith('/') ? wsPathOrUrl : `/${wsPathOrUrl}`;
  return `${wsProto}//${resolvedLoc.host}${normalizedPath}`;
}
