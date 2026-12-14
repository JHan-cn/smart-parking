export const fmtTime = (iso?: string | null) => {
  if (!iso) return '—';
  const d = new Date(iso);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(
    d.getSeconds(),
  ).padStart(2, '0')}`;
};

export const fmtDateTime = (iso?: string | null) => {
  if (!iso) return '—';
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getMonth() + 1}月${d.getDate()}日 ${pad(d.getHours())}:${pad(d.getMinutes())}`;
};

export const fmtFull = (iso?: string | null) => {
  if (!iso) return '—';
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(
    d.getMinutes(),
  )}:${pad(d.getSeconds())}`;
};

export const money = (cents: number) => (cents / 100).toFixed(2);

export const sessionStatus = (status: string) => {
  switch (status) {
    case 'PARKED':
      return { text: '在场', cls: 'badge-blue' };
    case 'EXITING':
      return { text: '待缴费', cls: 'badge-amber' };
    case 'PAID':
      return { text: '已缴费待离场', cls: 'badge-green' };
    case 'EXITED':
      return { text: '已离场', cls: 'badge-gray' };
    default:
      return { text: status, cls: 'badge-gray' };
  }
};

export const orderStatus = (status: string) => {
  switch (status) {
    case 'PAID':
      return { text: '已支付', cls: 'badge-green' };
    case 'PENDING':
      return { text: '待支付', cls: 'badge-amber' };
    case 'EXPIRED':
      return { text: '已超时', cls: 'badge-gray' };
    case 'CANCELLED':
      return { text: '已取消', cls: 'badge-gray' };
    default:
      return { text: status, cls: 'badge-gray' };
  }
};

export const gateStateText = (state: string) => {
  switch (state) {
    case 'OPEN':
      return '已抬杆';
    case 'OPENING':
      return '抬杆中';
    case 'CLOSING':
      return '回杆中';
    case 'FAULT':
      return '故障';
    default:
      return '已落杆';
  }
};

export const plateClass = (color?: string) => {
  if (color === 'GREEN') return 'plate-badge green';
  if (color === 'YELLOW') return 'plate-badge yellow';
  return 'plate-badge';
};

export const formatPlate = (plate?: string | null) => {
  if (!plate) return '—';
  if (plate.length <= 2) return plate;
  return `${plate.slice(0, 2)}·${plate.slice(2)}`;
};
