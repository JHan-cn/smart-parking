export type GateState = 'CLOSED' | 'OPENING' | 'OPEN' | 'CLOSING' | 'FAULT';
export type SessionStatus = 'PARKED' | 'EXITING' | 'PAID' | 'EXITED';
export type OrderStatus = 'PENDING' | 'PAID' | 'EXPIRED' | 'CANCELLED';
export type Channel = 'WECHAT' | 'ALIPAY';

export interface Gate {
  code: string;
  name: string;
  direction: 'IN' | 'OUT';
  state: GateState;
  mode: string;
  last_action_at: string | null;
  auto_close_at: string | null;
}

export interface Session {
  id: string;
  plate_no: string;
  plate_color: string;
  spot_no: string | null;
  entry_time: string;
  entry_snapshot: string | null;
  entry_confidence: number | null;
  entry_source: string;
  exit_time: string | null;
  exit_snapshot: string | null;
  exit_confidence: number | null;
  status: SessionStatus;
  billed_minutes: number;
  duration_text: string;
  amount_cents: number;
  paid_amount_cents: number;
  paid_at: string | null;
  order_no: string | null;
  created_at: string;
}

export interface FeeBreakdown {
  label: string;
  value: string;
}

export interface Fee {
  entry_time: string;
  exit_time: string;
  duration_minutes: number;
  duration_text: string;
  billable_minutes: number;
  billed_units: number;
  unit_minutes: number;
  unit_price_cents: number;
  amount_cents: number;
  amount_yuan: number;
  free_minutes: number;
  cap_applied: boolean;
  breakdown: FeeBreakdown[];
}

export interface Order {
  order_no: string;
  session_id: string;
  plate_no: string;
  channel: Channel;
  channel_label: string;
  amount_cents: number;
  amount_yuan: number;
  status: OrderStatus;
  qr_content: string | null;
  pay_url: string | null;
  trade_no: string | null;
  billed_minutes: number;
  expires_at: string;
  paid_at: string | null;
  created_at: string;
}

export interface Recognition {
  plate_no: string;
  confidence: number | null;
  plate_color?: string;
  bbox?: number[];
  engine: string;
  images: { raw?: string; annotated?: string };
}

export interface Overview {
  capacity: number;
  occupied: number;
  available: number;
  occupancy_rate: number;
  revenue_today_cents: number;
  revenue_today_yuan: number;
  orders_today: number;
  entries_today: number;
  avg_duration_minutes: number;
  rate_text: string;
  gates: Gate[];
  server_time: string;
}

export interface LiveEvent {
  id: string;
  type: string;
  level: 'INFO' | 'WARN' | 'ERROR';
  title: string;
  message: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface RevenuePoint {
  date: string;
  amount_cents: number;
  amount_yuan: number;
  orders: number;
  wechat_cents: number;
  alipay_cents: number;
}

export interface VisionStep {
  key: string;
  title: string;
  desc: string;
  url: string | null;
}

export interface VisionResult {
  plate_no: string;
  confidence: number;
  plate_color: string;
  bbox: number[];
  engine: string;
  candidates: { plate_no: string; confidence: number; bbox: number[]; plate_color: string }[];
  images: { raw?: string; annotated?: string };
  steps: VisionStep[];
}

export interface User {
  id: string;
  username: string;
  display_name: string;
  role: string;
  auth_enabled?: boolean;
}

export interface SimCycleResult {
  plate_no: string;
  steps: { key: string; title: string; detail: string }[];
  entry_images: { raw?: string; annotated?: string };
  exit_images: { raw?: string; annotated?: string };
  session: Session;
  fee: Fee;
  order: Order | null;
  gate: Gate;
}
