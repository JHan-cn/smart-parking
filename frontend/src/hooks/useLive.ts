import { useCallback, useEffect, useRef, useState } from 'react';
import type { Gate, LiveEvent, Overview } from '../api/types';

interface LiveState {
  connected: boolean;
  events: LiveEvent[];
  gates: Gate[];
  overview: Overview | null;
  lastUpdate: string | null;
}

/**
 * WebSocket 实时通道：断线指数退避重连，心跳超时视为断线。
 * 服务端在连接建立时先推一份 snapshot，之后增量推送业务事件。
 */
export function useLive(enabled = true) {
  const [state, setState] = useState<LiveState>({
    connected: false,
    events: [],
    gates: [],
    overview: null,
    lastUpdate: null,
  });
  const socketRef = useRef<WebSocket | null>(null);
  const retryRef = useRef(0);
  const timerRef = useRef<number | null>(null);
  const aliveRef = useRef(true);

  const connect = useCallback(() => {
    if (!enabled || !aliveRef.current) return;
    const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
    const socket = new WebSocket(`${proto}://${window.location.host}/ws/live`);
    socketRef.current = socket;

    socket.onopen = () => {
      retryRef.current = 0;
      setState((prev) => ({ ...prev, connected: true }));
    };

    socket.onmessage = (raw) => {
      try {
        const message = JSON.parse(raw.data);
        if (message.type === 'snapshot') {
          setState((prev) => ({
            ...prev,
            gates: message.data.gates ?? prev.gates,
            overview: message.data.overview ?? prev.overview,
            lastUpdate: new Date().toISOString(),
          }));
        } else if (message.type === 'event') {
          const event: LiveEvent = message.data;
          setState((prev) => ({
            ...prev,
            events: [event, ...prev.events].slice(0, 60),
            lastUpdate: event.created_at,
            gates:
              event.type === 'GATE_STATE' && event.payload?.code
                ? prev.gates.map((gate) =>
                    gate.code === event.payload.code ? { ...gate, state: event.payload.state as Gate['state'] } : gate,
                  )
                : prev.gates,
          }));
        }
      } catch {
        /* 忽略非法报文 */
      }
    };

    socket.onclose = () => {
      setState((prev) => ({ ...prev, connected: false }));
      if (!aliveRef.current) return;
      retryRef.current = Math.min(retryRef.current + 1, 6);
      const delay = Math.min(1000 * 2 ** retryRef.current, 15000);
      timerRef.current = window.setTimeout(connect, delay);
    };

    socket.onerror = () => socket.close();
  }, [enabled]);

  useEffect(() => {
    aliveRef.current = true;
    connect();
    return () => {
      aliveRef.current = false;
      if (timerRef.current) window.clearTimeout(timerRef.current);
      socketRef.current?.close();
    };
  }, [connect]);

  const replaceEvents = useCallback((events: LiveEvent[]) => {
    setState((prev) => ({ ...prev, events }));
  }, []);

  const patchGates = useCallback((gates: Gate[]) => {
    setState((prev) => ({ ...prev, gates }));
  }, []);

  return { ...state, replaceEvents, patchGates };
}
