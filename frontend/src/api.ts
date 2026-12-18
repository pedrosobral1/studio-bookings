export type Studio = 'small' | 'big';

export interface Booking {
  id: number;
  studio: Studio;
  start: string; // local time, "2026-12-12T21:00:00"
  end: string;
  hours: number;
  client_name: string;
  phone: string;
  note: string;
  source: string;
}

export interface Busy {
  studio: Studio;
  start: string;
  end: string;
}

export interface BookingRequest {
  id: number;
  studio: Studio;
  start: string;
  end: string;
  client_name: string;
  phone: string;
  email: string;
  note: string;
  created_at: string;
}

export type RefusalEmailResult = 'sent' | 'failed' | 'not_configured' | 'no_address' | 'not_requested';

export interface NotificationSettings {
  email: string;
  phone: string;
  email_ready: boolean;
  email_delivery_failed: boolean;
}

/** Thrown when the owner's session is missing or expired. */
export class LoggedOut extends Error {}

export type BookingInput = Pick<Booking, 'studio' | 'start' | 'hours' | 'client_name' | 'phone' | 'note'>;

export const STUDIOS: Record<Studio, { label: string; color: string }> = {
  small: { label: 'Estúdio Pequeno', color: '#0f766e' },
  big: { label: 'Estúdio Grande', color: '#7c3aed' },
};

const pad = (n: number) => String(n).padStart(2, '0');

/** Local date-time without timezone, as the API expects. */
export function toLocalIso(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:00`;
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`/api${path}`, { headers: { 'Content-Type': 'application/json' }, ...init });
  if (r.status === 401 && !path.startsWith('/auth/')) throw new LoggedOut('Sessão terminada.');
  if (!r.ok) {
    let msg = `Erro ${r.status}`;
    try {
      const body = await r.json();
      if (typeof body.detail === 'string') msg = body.detail;
      else if (Array.isArray(body.detail) && body.detail[0]?.msg) msg = body.detail[0].msg;
    } catch {
      /* keep generic message */
    }
    throw new Error(msg);
  }
  return (r.status === 204 ? undefined : await r.json()) as T;
}

export const api = {
  list: (start: Date, end: Date) =>
    req<Booking[]>(`/bookings?start=${encodeURIComponent(toLocalIso(start))}&end=${encodeURIComponent(toLocalIso(end))}`),
  create: (b: BookingInput) => req<Booking>('/bookings', { method: 'POST', body: JSON.stringify(b) }),
  update: (id: number, b: BookingInput) => req<Booking>(`/bookings/${id}`, { method: 'PUT', body: JSON.stringify(b) }),
  remove: (id: number) => req<void>(`/bookings/${id}`, { method: 'DELETE' }),

  me: () => req<{ owner: boolean }>('/auth/me'),
  login: (username: string, password: string) =>
    req<void>('/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) }),
  logout: () => req<void>('/auth/logout', { method: 'POST' }),

  share: () => req<{ token: string }>('/share'),
  rotateShare: () => req<{ token: string }>('/share/rotate', { method: 'POST' }),

  requests: () => req<BookingRequest[]>('/requests'),
  approve: (id: number) => req<Booking>(`/requests/${id}/approve`, { method: 'POST' }),
  reject: (id: number, body: { message: string; send_email: boolean }) =>
    req<{ email: RefusalEmailResult }>(`/requests/${id}/reject`, { method: 'POST', body: JSON.stringify(body) }),
  settings: () => req<NotificationSettings>('/settings'),
  saveSettings: (settings: Pick<NotificationSettings, 'email' | 'phone'>) =>
    req<NotificationSettings>('/settings', { method: 'PUT', body: JSON.stringify(settings) }),
};

const range = (start: Date, end: Date) =>
  `start=${encodeURIComponent(toLocalIso(start))}&end=${encodeURIComponent(toLocalIso(end))}`;

/** The customers' page: busy/free only, plus booking requests. */
export const publicApi = {
  busy: (token: string, start: Date, end: Date) =>
    req<Busy[]>(`/public/${encodeURIComponent(token)}/availability?${range(start, end)}`),
  request: (token: string, b: BookingInput & { email: string; website: string }) =>
    req<{ ok: boolean }>(`/public/${encodeURIComponent(token)}/requests`, { method: 'POST', body: JSON.stringify(b) }),
};
