import { useState } from 'react';
import { STUDIOS, type Studio } from './api';

export interface Draft {
  id?: number;
  studio: Studio;
  date: string; // YYYY-MM-DD
  time: string; // HH:MM, on :00 or :30
  hours: number;
  client_name: string;
  phone: string;
  /** Customer requests only: optional, used just to answer the request. */
  email?: string;
  note: string;
}

/** Bookings run between 09:00 and 23:00, the same rule as the server. */
export const OPEN_HOUR = 9;
export const CLOSE_HOUR = 23;
const minutes = (t: string) => Number(t.slice(0, 2)) * 60 + Number(t.slice(3, 5));
// Start times 09:00 … 22:00 (the last start that still fits 1 h).
const TIMES = Array.from({ length: (CLOSE_HOUR - 1 - OPEN_HOUR) * 2 + 1 }, (_, i) => {
  const m = OPEN_HOUR * 60 + i * 30;
  return `${String(Math.floor(m / 60)).padStart(2, '0')}:${m % 60 ? '30' : '00'}`;
});
/** Whole hours that still end by CLOSE_HOUR. */
const hoursFor = (time: string) =>
  Array.from({ length: Math.max(1, Math.min(12, Math.floor((CLOSE_HOUR * 60 - minutes(time)) / 60))) }, (_, i) => i + 1);
/** Moves a draft into opening hours (used when a dialog opens). */
export function fitHours<T extends { time: string; hours: number }>(d: T): T {
  let time = d.time;
  if (minutes(time) < OPEN_HOUR * 60) time = `${String(OPEN_HOUR).padStart(2, '0')}:00`;
  if (minutes(time) > (CLOSE_HOUR - 1) * 60) time = `${String(CLOSE_HOUR - 1).padStart(2, '0')}:00`;
  const max = hoursFor(time).length;
  return { ...d, time, hours: Math.min(Math.max(1, d.hours), max) };
}

function endLabel(d: Draft): string {
  const [h, m] = d.time.split(':').map(Number);
  const total = h * 60 + m + d.hours * 60;
  const eh = Math.floor(total / 60);
  const label = `${String(eh % 24).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`;
  return eh >= 24 ? `${label} (dia seguinte)` : label;
}

interface Props {
  initial: Draft;
  onSave: (d: Draft) => Promise<void>;
  onDelete?: (id: number) => Promise<void>;
  onClose: () => void;
  /** "request": a customer asking for a booking from the share link. */
  mode?: 'owner' | 'request';
}

export default function BookingDialog({ initial, onSave, onDelete, onClose, mode = 'owner' }: Props) {
  const isRequest = mode === 'request';
  const [d, setD] = useState<Draft>(() => fitHours(initial));
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setD((x) => ({ ...x, [k]: v }));

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError('');
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <form
        className="dialog"
        onSubmit={(e) => {
          e.preventDefault();
          run(() => onSave(d));
        }}
      >
        <h2>{isRequest ? 'Pedir reserva' : d.id ? 'Editar reserva' : 'Nova reserva'}</h2>
        {isRequest && <p className="hint">O estúdio responde ao pedido por telefone, WhatsApp ou email.</p>}

        <label>
          Estúdio
          <select value={d.studio} onChange={(e) => set('studio', e.target.value as Studio)}>
            {(Object.keys(STUDIOS) as Studio[]).map((s) => (
              <option key={s} value={s}>{STUDIOS[s].label}</option>
            ))}
          </select>
        </label>

        <div className="row">
          <label>
            Data
            <input type="date" required value={d.date} onChange={(e) => set('date', e.target.value)} />
          </label>
          <label>
            Início
            <select value={d.time} onChange={(e) => setD((x) => fitHours({ ...x, time: e.target.value }))}>
              {TIMES.map((t) => <option key={t}>{t}</option>)}
            </select>
          </label>
          <label>
            Duração
            <select value={d.hours} onChange={(e) => set('hours', Number(e.target.value))}>
              {hoursFor(d.time).map((h) => <option key={h} value={h}>{h} h</option>)}
            </select>
          </label>
        </div>
        <p className="hint">Termina às {endLabel(d)}</p>

        <label>
          {isRequest ? 'Nome ou banda' : 'Cliente'}
          <input required maxLength={120} value={d.client_name} onChange={(e) => set('client_name', e.target.value)} autoFocus />
        </label>
        <label>
          Telefone
          <input type="tel" required={isRequest} minLength={isRequest ? 6 : undefined} maxLength={40} value={d.phone} onChange={(e) => set('phone', e.target.value)} />
        </label>
        {isRequest && (
          <label>
            Email (opcional)
            <input type="email" maxLength={254} autoComplete="email" value={d.email ?? ''} onChange={(e) => set('email', e.target.value)} />
            <span className="hint">Só para lhe respondermos sobre este pedido. É apagado até 30 dias depois da resposta.</span>
          </label>
        )}
        <label>
          Nota
          <textarea rows={3} maxLength={isRequest ? 500 : 2000} value={d.note} onChange={(e) => set('note', e.target.value)} />
        </label>

        {error && <p className="error">{error}</p>}

        <div className="actions">
          {d.id !== undefined && onDelete && (
            <button
              type="button"
              className="danger"
              disabled={busy}
              onClick={() => confirm('Apagar esta reserva?') && run(() => onDelete(d.id!))}
            >
              Apagar
            </button>
          )}
          <span className="spacer" />
          <button type="button" onClick={onClose} disabled={busy}>Cancelar</button>
          <button type="submit" className="primary" disabled={busy}>{isRequest ? 'Enviar pedido' : 'Guardar'}</button>
        </div>
      </form>
    </div>
  );
}
