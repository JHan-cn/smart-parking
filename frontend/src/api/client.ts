import type {
  Channel,
  Fee,
  Gate,
  LiveEvent,
  Order,
  Overview,
  Recognition,
  RevenuePoint,
  Session,
  SimCycleResult,
  User,
  VisionResult,
} from './types';

const BASE = '/api';

export class ApiError extends Error {
  code: string;
  status: number;
  details?: Record<string, unknown>;
  requestId?: string;

  constructor(message: string, code: string, status: number, details?: Record<string, unknown>, requestId?: string) {
    super(message);
    this.code = code;
    this.status = status;
    this.details = details;
    this.requestId = requestId;
  }
}

let refreshing: Promise<boolean> | null = null;

async function tryRefresh(): Promise<boolean> {
  if (!refreshing) {
    refreshing = fetch(`${BASE}/auth/refresh`, { method: 'POST', credentials: 'include' })
      .then((res) => res.ok)
      .catch(() => false)
      .finally(() => {
        setTimeout(() => (refreshing = null), 0);
      });
  }
  return refreshing;
}

interface RequestOptions extends Omit<RequestInit, 'body'> {
  body?: unknown;
  retry?: boolean;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, retry = true, headers, ...rest } = options;
  const isForm = body instanceof FormData;
  const res = await fetch(`${BASE}${path}`, {
    ...rest,
    credentials: 'include',
    headers: {
      ...(isForm ? {} : body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...(headers as Record<string, string>),
    },
    body: isForm ? body : body !== undefined ? JSON.stringify(body) : undefined,
  }).catch(() => {
    throw new ApiError('网络连接失败，请检查后端服务是否已启动', 'NETWORK_ERROR', 0);
  });

  if (res.status === 401 && retry && !path.startsWith('/auth/')) {
    const ok = await tryRefresh();
    if (ok) return request<T>(path, { ...options, retry: false });
  }

  if (!res.ok) {
    let payload: any = null;
    try {
      payload = await res.json();
    } catch {
      /* ignore */
    }
    const err = payload?.error;
    throw new ApiError(
      err?.message || `请求失败（${res.status}）`,
      err?.code || 'REQUEST_FAILED',
      res.status,
      err?.details,
      err?.request_id,
    );
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

function qs(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== '') search.set(key, String(value));
  });
  const str = search.toString();
  return str ? `?${str}` : '';
}

export const api = {
  login: (username: string, password: string) =>
    request<{ user: User; expires_in: number }>('/auth/login', { method: 'POST', body: { username, password }, retry: false }),
  logout: () => request<{ ok: boolean }>('/auth/logout', { method: 'POST', retry: false }),
  me: () => request<User>('/auth/me', { retry: false }),

  overview: () => request<Overview>('/stats/overview'),
  revenue: (days = 7) => request<{ series: RevenuePoint[]; total_cents: number }>(`/stats/revenue${qs({ days })}`),
  hourly: () => request<{ hours: { hour: string; count: number }[] }>('/stats/hourly'),
  events: (limit = 30) => request<{ events: LiveEvent[] }>(`/events${qs({ limit })}`),

  sessions: (params: { status?: string; plate?: string; page?: number; page_size?: number }) =>
    request<{ items: Session[]; total: number; page: number; page_size: number }>(`/sessions${qs(params)}`),
  session: (id: string) =>
    request<{ session: Session; fee: Fee; orders: Order[] }>(`/sessions/${id}`),
  orders: (params: { status?: string; channel?: string; page?: number; page_size?: number }) =>
    request<{ items: Order[]; total: number; page: number; page_size: number }>(`/orders${qs(params)}`),

  gates: () => request<{ gates: Gate[] }>('/gates'),
  gatePassed: (code: string, plate_no?: string) =>
    request<{ gate: Gate; exited: Session[] }>(
      `/gates/${code}/vehicle-passed${plate_no ? `?plate_no=${encodeURIComponent(plate_no)}` : ''}`,
      { method: 'POST' },
    ),
  gateOpen: (code: string, reason?: string) =>
    request<{ gate: Gate }>(`/gates/${code}/open`, { method: 'POST', body: { reason } }),
  gateClose: (code: string) =>
    request<{ gate: Gate }>(`/gates/${code}/close`, { method: 'POST', body: { reason: '人工回杆' } }),

  simEntry: (payload: { plate_no?: string; plate_color?: string; park_minutes?: number; seed?: number }) =>
    request<{ recognition: Recognition; session: Session; gate: Gate; images: { raw?: string; annotated?: string } }>(
      '/sim/entry',
      { method: 'POST', body: payload },
    ),
  simExit: (payload: { plate_no?: string; channel?: Channel; auto_pay?: boolean }) =>
    request<{
      recognition: Recognition;
      session: Session;
      fee: Fee;
      payable: boolean;
      order: Order | null;
      gate: Gate | null;
      images: { raw?: string; annotated?: string };
    }>('/sim/exit', { method: 'POST', body: payload }),
  simCycle: (payload: { plate_no?: string; plate_color?: string; park_minutes?: number; channel?: Channel }) =>
    request<SimCycleResult>('/sim/cycle', { method: 'POST', body: payload }),
  simCapture: (payload: { plate_no?: string; plate_color?: string }) =>
    request<{ plate_no: string; recognition: Recognition; images: { raw?: string; annotated?: string }; match: boolean }>(
      '/sim/capture',
      { method: 'POST', body: payload },
    ),

  createOrder: (session_id: string, channel: Channel) =>
    request<{ order: Order }>('/payments/orders', { method: 'POST', body: { session_id, channel } }),
  getOrder: (order_no: string) => request<{ order: Order }>(`/payments/orders/${order_no}`, { retry: false }),
  payOrder: (order_no: string) =>
    request<{ order: Order; session: Session; gate: Gate; idempotent: boolean }>(`/payments/orders/${order_no}/pay`, {
      method: 'POST',
      body: {},
      retry: false,
    }),

  visionAnalyze: (file: File) => {
    const form = new FormData();
    form.append('image', file);
    return request<VisionResult>('/vision/analyze', { method: 'POST', body: form });
  },

  exitRecognize: (form: FormData) =>
    request<{
      recognition: Recognition;
      session: Session;
      fee: Fee;
      payable: boolean;
      order: Order | null;
      gate: Gate | null;
      images: { raw?: string; annotated?: string };
    }>('/exit/recognize', { method: 'POST', body: form }),

  entryRecognize: (file: File) => {
    const form = new FormData();
    form.append('image', file);
    form.append('source', 'UPLOAD');
    return request<{ recognition: Recognition; session: Session; gate: Gate; images: { raw?: string; annotated?: string } }>(
      '/entry/recognize',
      { method: 'POST', body: form },
    );
  },

  systemInfo: () =>
    request<{
      rate_text: string;
      vision_engine: string;
      capacity: number;
      channels: { code: string; label: string; color: string }[];
    }>('/system/info'),
};










