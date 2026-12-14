import type { ReactNode } from 'react';
import { formatPlate, plateClass } from '../utils/format';

export function StatCard({
  label,
  value,
  unit,
  icon,
  foot,
  tone = '',
}: {
  label: string;
  value: ReactNode;
  unit?: string;
  icon?: ReactNode;
  foot?: ReactNode;
  tone?: '' | 'teal' | 'amber' | 'green';
}) {
  return (
    <div className="card kpi">
      <div className="kpi-label">{label}</div>
      <div className="kpi-value">
        {value}
        {unit && <span className="kpi-unit">{unit}</span>}
      </div>
      {foot && <div className="kpi-foot">{foot}</div>}
      {icon && <div className={`kpi-icon ${tone}`}>{icon}</div>}
    </div>
  );
}

export function PlateTag({ plate, color }: { plate?: string | null; color?: string }) {
  if (!plate) return <span className="dim">—</span>;
  return <span className={plateClass(color)}>{formatPlate(plate)}</span>;
}

export function EmptyState({ text }: { text: string }) {
  return <div className="empty">{text}</div>;
}

export function SectionCard({
  title,
  sub,
  extra,
  children,
  bodyClass = '',
}: {
  title: ReactNode;
  sub?: ReactNode;
  extra?: ReactNode;
  children: ReactNode;
  bodyClass?: string;
}) {
  return (
    <section className="card">
      <div className="card-head">
        <div>
          <div className="card-title">{title}</div>
          {sub && <div className="card-sub">{sub}</div>}
        </div>
        {extra}
      </div>
      <div className={`card-body ${bodyClass}`}>{children}</div>
    </section>
  );
}
