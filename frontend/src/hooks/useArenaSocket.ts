import { useCallback, useEffect, useRef, useState } from 'react';
import type {
  KillFeedEntry,
  LaserBeamDto,
  PlayerInputState,
  PlayerSlot,
  WsControlMessage,
  WsInitFrame,
  WsStateFrame,
} from '../types/arena';
import { buildWsUrl } from '../utils/canvasMath';
import {
  extractKillFeedEntries,
  extractLaserFlashesFromEvents,
  parseServerFrame,
} from '../utils/protocol';

export type SocketStatus = 'idle' | 'connecting' | 'connected' | 'closed' | 'error';

export interface ActiveLaserFlash extends LaserBeamDto {
  expiresAt: number;
  durationMs: number;
}

export interface ActiveExplosion {
  id: string;
  x: number;
  y: number;
  color: string;
  startedAt: number;
  durationMs: number;
}

export interface ArenaSocketState {
  status: SocketStatus;
  errorMessage: string | null;
  initData: WsInitFrame | null;
  stateData: WsStateFrame | null;
  killFeed: KillFeedEntry[];
  eventLasers: ActiveLaserFlash[];
  explosions: ActiveExplosion[];
  sendInput: (player: PlayerSlot, input: PlayerInputState) => void;
  sendControl: (ctrl: WsControlMessage) => boolean;
}

const KILL_FEED_TTL_MS = 8000;
const KILL_FEED_MAX_ITEMS = 4;

export function useArenaSocket(wsPathOrUrl: string | null): ArenaSocketState {
  const [status, setStatus] = useState<SocketStatus>(wsPathOrUrl ? 'connecting' : 'idle');
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [initData, setInitData] = useState<WsInitFrame | null>(null);
  const [stateData, setStateData] = useState<WsStateFrame | null>(null);
  const [killFeed, setKillFeed] = useState<KillFeedEntry[]>([]);
  const [eventLasers, setEventLasers] = useState<ActiveLaserFlash[]>([]);
  const [explosions, setExplosions] = useState<ActiveExplosion[]>([]);

  const wsRef = useRef<WebSocket | null>(null);
  const initRef = useRef<WsInitFrame | null>(null);

  useEffect(() => {
    if (!wsPathOrUrl) {
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
      setStatus('idle');
      return;
    }

    let disposed = false;
    let flushRafId = 0;
    let pendingState: WsStateFrame | null = null;
    let pendingKills: KillFeedEntry[] = [];
    let pendingLasers: ActiveLaserFlash[] = [];
    let pendingExplosions: ActiveExplosion[] = [];
    let hasPendingEventSweep = false;

    const cancelPendingFlush = () => {
      if (flushRafId !== 0) {
        window.cancelAnimationFrame(flushRafId);
        flushRafId = 0;
      }
      pendingState = null;
      pendingKills = [];
      pendingLasers = [];
      pendingExplosions = [];
      hasPendingEventSweep = false;
    };

    const flushFrame = () => {
      flushRafId = 0;
      if (disposed) return;

      const nextState = pendingState;
      const nextKills = pendingKills;
      const nextLasers = pendingLasers;
      const nextExplosions = pendingExplosions;
      const sweepEvents = hasPendingEventSweep;

      pendingState = null;
      pendingKills = [];
      pendingLasers = [];
      pendingExplosions = [];
      hasPendingEventSweep = false;

      if (nextState) {
        setStateData(nextState);
      }

      const now = performance.now();
      if (nextKills.length > 0) {
        setKillFeed((prev) => {
          const alivePrev = prev.filter((item) => now - item.createdAt < KILL_FEED_TTL_MS);
          return [...nextKills.reverse(), ...alivePrev].slice(0, KILL_FEED_MAX_ITEMS);
        });
      } else if (sweepEvents) {
        setKillFeed((prev) => {
          const filtered = prev.filter((item) => now - item.createdAt < KILL_FEED_TTL_MS);
          return filtered.length === prev.length ? prev : filtered;
        });
      }

      if (nextLasers.length > 0) {
        setEventLasers((prev) => [
          ...prev.filter((l) => l.expiresAt > now),
          ...nextLasers,
        ]);
      } else if (sweepEvents) {
        setEventLasers((prev) => {
          const filtered = prev.filter((l) => l.expiresAt > now);
          return filtered.length === prev.length ? prev : filtered;
        });
      }

      if (nextExplosions.length > 0) {
        setExplosions((prev) => [
          ...prev.filter((ex) => now - ex.startedAt < ex.durationMs),
          ...nextExplosions,
        ]);
      } else if (sweepEvents) {
        setExplosions((prev) => {
          const filtered = prev.filter((ex) => now - ex.startedAt < ex.durationMs);
          return filtered.length === prev.length ? prev : filtered;
        });
      }
    };

    const scheduleFlush = () => {
      if (flushRafId !== 0) return;
      flushRafId = window.requestAnimationFrame(flushFrame);
    };

    setStatus('connecting');
    setErrorMessage(null);
    setKillFeed([]);
    setEventLasers([]);
    setExplosions([]);

    let socket: WebSocket;
    try {
      socket = new WebSocket(buildWsUrl(wsPathOrUrl));
    } catch (err) {
      setStatus('error');
      setErrorMessage(err instanceof Error ? err.message : 'WebSocket 初始化失败');
      return;
    }

    wsRef.current = socket;

    socket.onopen = () => {
      if (disposed) return;
      setStatus('connected');
      setErrorMessage(null);
    };

    socket.onmessage = (event: MessageEvent) => {
      if (disposed || typeof event.data !== 'string') return;
      const frame = parseServerFrame(event.data);
      if (!frame) return;

      if (frame.type === 'init') {
        cancelPendingFlush();
        initRef.current = frame;
        setInitData(frame);
        setStateData(null);
        setKillFeed([]);
        setEventLasers([]);
        setExplosions([]);
        return;
      }

      if (frame.type === 'round_init') {
        cancelPendingFlush();
        setInitData((prev) => {
          if (!prev) return prev;
          const updated: WsInitFrame = { ...prev, map: frame.map };
          initRef.current = updated;
          return updated;
        });
        setEventLasers([]);
        setExplosions([]);
        return;
      }

      if (frame.type === 'state') {
        pendingState = frame;
        const now = performance.now();

        if (Array.isArray(frame.events) && frame.events.length > 0) {
          hasPendingEventSweep = true;
          const newKills = extractKillFeedEntries(frame.events, frame.tanks, now);
          if (newKills.length > 0) {
            pendingKills.push(...newKills);
          }

          const newLasers = extractLaserFlashesFromEvents(frame.events, now);
          if (newLasers.length > 0) {
            pendingLasers.push(...newLasers);
          }

          const tankMap = new Map(frame.tanks.map((t) => [t.id, t]));
          frame.events.forEach((ev, idx) => {
            if (ev.type !== 'tank_killed') return;
            const vid = typeof ev.victim_id === 'string' ? ev.victim_id : '';
            const victim = tankMap.get(vid);
            const x = typeof ev.victim_x === 'number' ? ev.victim_x : victim?.x;
            const y = typeof ev.victim_y === 'number' ? ev.victim_y : victim?.y;
            if (typeof x === 'number' && typeof y === 'number') {
              pendingExplosions.push({
                id: `${ev.tick ?? frame.tick}_${idx}_${vid}`,
                x,
                y,
                color: victim?.color ?? '#ef4444',
                startedAt: now,
                durationMs: 950,
              });
            }
          });
        }
        scheduleFlush();
      }
    };

    socket.onerror = () => {
      if (disposed) return;
      setStatus('error');
      setErrorMessage('WebSocket 连接失败，请确认后端服务已启动');
    };

    socket.onclose = () => {
      if (disposed) return;
      setStatus((prev) => (prev === 'error' ? 'error' : 'closed'));
    };

    return () => {
      disposed = true;
      cancelPendingFlush();
      if (wsRef.current === socket) {
        wsRef.current = null;
      }
      socket.close();
    };
  }, [wsPathOrUrl]);

  const sendInput = useCallback((player: PlayerSlot, input: PlayerInputState) => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    ws.send(
      JSON.stringify({
        type: 'input',
        player,
        move: input.move,
        turn: input.turn,
        fire: input.fire,
        use_item: input.useItem,
      }),
    );
  }, []);

  const sendControl = useCallback((ctrl: WsControlMessage): boolean => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify(ctrl));
    return true;
  }, []);

  return {
    status,
    errorMessage,
    initData,
    stateData,
    killFeed,
    eventLasers,
    explosions,
    sendInput,
    sendControl,
  };
}
