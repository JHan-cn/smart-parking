import { createContext, useContext, type ReactNode } from 'react';
import { useLive } from './useLive';

type LiveValue = ReturnType<typeof useLive>;
const LiveContext = createContext<LiveValue | null>(null);

export function LiveProvider({ children }: { children: ReactNode }) {
  const live = useLive(true);
  return <LiveContext.Provider value={live}>{children}</LiveContext.Provider>;
}

export function useLiveContext(): LiveValue {
  const ctx = useContext(LiveContext);
  if (!ctx) throw new Error('useLiveContext 必须在 LiveProvider 内使用');
  return ctx;
}
