import type { Gate } from '../api/types';
import { gateStateText } from '../utils/format';

interface Props {
  gate: Gate | undefined;
  compact?: boolean;
  onPass?: () => void;
  bus?: boolean;
}

export function GateVisual({ gate, compact = false, onPass, bus = true }: Props) {
  const state = gate?.state ?? 'CLOSED';
  const isOpen = state === 'OPEN' || state === 'OPENING';

  return (
    <div>
      <div className="gate-stage" style={compact ? { height: 104 } : undefined}>
        <div className="gate-road" />
        <div className={`gate-lamp${isOpen ? ' open' : ''}`} />
        <div className="gate-post" />
        <div className={`gate-arm${isOpen ? ' open' : ''}`} style={compact ? { width: 132 } : undefined} />
        <svg
          className="gate-car"
          viewBox="0 0 120 54"
          style={compact ? { width: 74 } : undefined}
          aria-hidden
        >
          <path d="M6 40h108" stroke="#93a1ba" strokeWidth="2" strokeLinecap="round" />
          <path d="M14 34V26l10-10h52l14 10v8" fill="#334155" opacity="0.9" />
          <path d="M28 24h38l9 6H20z" fill="#cbd5e1" opacity="0.65" />
          <rect x="14" y="32" width="88" height="10" rx="4" fill="#1e293b" />
          <circle cx="32" cy="44" r="6" fill="#0f172a" />
          <circle cx="32" cy="44" r="2.4" fill="#94a3b8" />
          <circle cx="84" cy="44" r="6" fill="#0f172a" />
          <circle cx="84" cy="44" r="2.4" fill="#94a3b8" />
        </svg>
        {bus && (
          <div className="camera-tag" style={{ position: 'absolute', right: 10, top: 10 }}>
            {gate?.code ?? 'GATE'}
          </div>
        )}
      </div>

      <div className="spread" style={{ marginTop: 10 }}>
        <div>
          <div style={{ fontWeight: 600, fontSize: 13 }}>{gate?.name ?? '道闸未连接'}</div>
          <div className="gate-state">
            {gateStateText(state)} · {gate?.mode === 'AUTO' ? '自动模式' : '手动模式'}
          </div>
        </div>
        {onPass && (
          <button className="btn btn-sm" onClick={onPass} disabled={!isOpen}>
            模拟车辆通过
          </button>
        )}
      </div>
    </div>
  );
}
