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
        initRef.current = frame;
        setInitData(frame);
        setStateData(null);
        setKillFeed([]);
        setEventLasers([]);
        setExplosions([]);
        return;
      }

      if (frame.type === 'round_init') {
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
        setStateData(frame);
        const now = performance.now();

        if (Array.isArray(frame.events) && frame.events.length > 0) {
          const newKills = extractKillFeedEntries(frame.events, frame.tanks, now);
          if (newKills.length > 0) {
            setKillFeed((prev) => {
              const alivePrev = prev.filter((item) => now - item.createdAt < KILL_FEED_TTL_MS);
              return [...newKills.reverse(), ...alivePrev].slice(0, KILL_FEED_MAX_ITEMS);
            });
          } else {
            setKillFeed((prev) => {
              const filtered = prev.filter((item) => now - item.createdAt < KILL_FEED_TTL_MS);
              return filtered.length === prev.length ? prev : filtered;
            });
          }

          const newLasers = extractLaserFlashesFromEvents(frame.events, now);
          if (newLasers.length > 0) {
            setEventLasers((prev) => [
              ...prev.filter((l) => l.expiresAt > now),
              ...newLasers,
            ]);
          }

          const tankMap = new Map(frame.tanks.map((t) => [t.id, t]));
          const newExplosions: ActiveExplosion[] = [];
          frame.events.forEach((ev, idx) => {
            if (ev.type !== 'tank_killed') return;
            const vid = typeof ev.victim_id === 'string' ? ev.victim_id : '';
            const victim = tankMap.get(vid);
            const x = typeof ev.victim_x === 'number' ? ev.victim_x : victim?.x;
            const y = typeof ev.victim_y === 'number' ? ev.victim_y : victim?.y;
            if (typeof x === 'number' && typeof y === 'number') {
              newExplosions.push({
                id: `${ev.tick ?? frame.tick}_${idx}_${vid}`,
                x,
                y,
                color: victim?.color ?? '#ef4444',
                startedAt: now,
                durationMs: 950,
              });
            }
          });
          if (newExplosions.length > 0) {
            setExplosions((prev) => [
              ...prev.filter((ex) => now - ex.startedAt < ex.durationMs),
              ...newExplosions,
            ]);
          }
        }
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
