import { useCallback, useEffect, useMemo, useState } from 'react';
import FullCalendar from '@fullcalendar/react';
import dayGridPlugin from '@fullcalendar/daygrid';
import timeGridPlugin from '@fullcalendar/timegrid';
import interactionPlugin from '@fullcalendar/interaction';
import ptLocale from '@fullcalendar/core/locales/pt';
import { publicApi, STUDIOS, toLocalIso, type Busy, type Studio } from './api';
import BookingDialog, { type Draft } from './BookingDialog';

const STUDIO_KEYS = Object.keys(STUDIOS) as Studio[];

/** The customers' page from the share link: busy/free per studio, and a booking request form. */
export default function PublicView({ token }: { token: string }) {
  const [visible, setVisible] = useState<Record<Studio, boolean>>({ small: true, big: true });
  const [range, setRange] = useState<{ start: Date; end: Date } | null>(null);
  const [busy, setBusy] = useState<Busy[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState('');
  const [sent, setSent] = useState(false);

  const load = useCallback(async () => {
    if (!range) return;
    try {
      setBusy(await publicApi.busy(token, range.start, range.end));
      setError('');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [range, token]);

  useEffect(() => {
    load();
    const id = window.setInterval(() => document.visibilityState === 'visible' && load(), 60_000);
    return () => window.clearInterval(id);
  }, [load]);

  const events = useMemo(
    () =>
      busy
        .filter((b) => visible[b.studio])
        .map((b, i) => ({
          id: String(i),
          title: `Reservado · ${b.studio === 'big' ? 'Grande' : 'Pequeno'}`,
          start: b.start,
          end: b.end,
          backgroundColor: STUDIOS[b.studio].color,
          borderColor: STUDIOS[b.studio].color,
        })),
    [busy, visible],
  );

  function openRequest(date: Date, allDay: boolean) {
    const iso = toLocalIso(date);
    if (iso.slice(0, 10) < toLocalIso(new Date()).slice(0, 10)) return; // no requests in the past
    setSent(false);
    setDraft({
      studio: STUDIO_KEYS.find((s) => visible[s]) ?? 'small',
      date: iso.slice(0, 10),
      time: allDay ? '21:00' : `${iso.slice(11, 13)}:${Number(iso.slice(14, 16)) < 30 ? '00' : '30'}`,
      hours: 2,
      client_name: '',
      phone: '',
      email: '',
      note: '',
    });
  }

  async function send(d: Draft) {
    await publicApi.request(token, {
      studio: d.studio, start: `${d.date}T${d.time}:00`, hours: d.hours,
      client_name: d.client_name, phone: d.phone, email: (d.email ?? '').trim(), note: d.note, website: '',
    });
    setDraft(null);
    setSent(true);
  }

  return (
    <div className="layout">
      <aside>
        <h1>Estúdio de Ensaios</h1>
        <p className="hint">Disponibilidade dos estúdios. Clique num dia ou numa hora livre para pedir uma reserva.</p>
        <button className="primary wide" onClick={() => openRequest(new Date(), true)}>+ Pedir reserva</button>
        {sent && <p className="ok">Pedido enviado. O estúdio vai confirmar consigo.</p>}

        <h3>Estúdios</h3>
        {STUDIO_KEYS.map((s) => (
          <label className="toggle" key={s}>
            <span className="dot" style={{ background: STUDIOS[s].color }} />
            <span className="name">{STUDIOS[s].label}</span>
            <input
              type="checkbox"
              role="switch"
              checked={visible[s]}
              onChange={() => setVisible((v) => ({ ...v, [s]: !v[s] }))}
            />
            <span className="switch" />
          </label>
        ))}
        {error && <p className="error">{error}</p>}
      </aside>

      <main>
        <FullCalendar
          plugins={[dayGridPlugin, timeGridPlugin, interactionPlugin]}
          locale={ptLocale}
          initialView="timeGridWeek"
          headerToolbar={{ left: 'prev,next today', center: 'title', right: 'dayGridMonth,timeGridWeek,timeGridDay' }}
          height="100%"
          events={events}
          displayEventEnd
          eventDisplay="block"
          eventTimeFormat={{ hour: '2-digit', minute: '2-digit', hour12: false }}
          slotLabelFormat={{ hour: '2-digit', minute: '2-digit', hour12: false }}
          slotMinTime="09:00:00"
          slotMaxTime="23:00:00"
          dayMaxEvents={4}
          datesSet={(a) => setRange({ start: a.start, end: a.end })}
          dateClick={(a) => openRequest(a.date, a.allDay)}
        />
      </main>

      {draft && <BookingDialog mode="request" initial={draft} onSave={send} onClose={() => setDraft(null)} />}
    </div>
  );
}
