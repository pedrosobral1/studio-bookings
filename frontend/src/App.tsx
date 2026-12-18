import { useCallback, useEffect, useMemo, useState } from 'react';
import FullCalendar from '@fullcalendar/react';
import dayGridPlugin from '@fullcalendar/daygrid';
import timeGridPlugin from '@fullcalendar/timegrid';
import interactionPlugin from '@fullcalendar/interaction';
import ptLocale from '@fullcalendar/core/locales/pt';
import { api, LoggedOut, STUDIOS, toLocalIso, type Booking, type BookingRequest, type Studio } from './api';
import BookingDialog, { type Draft } from './BookingDialog';
import RefuseDialog from './RefuseDialog';
import SettingsPanel from './SettingsPanel';

const STUDIO_KEYS = Object.keys(STUDIOS) as Studio[];

const fmt = (iso: string) => `${iso.slice(8, 10)}/${iso.slice(5, 7)} ${iso.slice(11, 16)}`;

export default function App({ onLoggedOut }: { onLoggedOut: () => void }) {
  const [page, setPage] = useState<'calendar' | 'settings'>('calendar');
  const [visible, setVisible] = useState<Record<Studio, boolean>>({ small: true, big: true });
  const [range, setRange] = useState<{ start: Date; end: Date } | null>(null);
  const [bookings, setBookings] = useState<Booking[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState('');
  const [requests, setRequests] = useState<BookingRequest[]>([]);
  const [refusing, setRefusing] = useState<BookingRequest | null>(null);
  const [shareUrl, setShareUrl] = useState('');
  const [copied, setCopied] = useState(false);

  const fail = useCallback(
    (e: unknown) => {
      if (e instanceof LoggedOut) onLoggedOut();
      else setError(e instanceof Error ? e.message : String(e));
    },
    [onLoggedOut],
  );

  const load = useCallback(async () => {
    if (!range) return;
    try {
      const [list, pending] = await Promise.all([api.list(range.start, range.end), api.requests()]);
      setBookings(list);
      setRequests(pending);
      setError('');
    } catch (e) {
      fail(e);
    }
  }, [range, fail]);

  useEffect(() => {
    api.share().then((r) => setShareUrl(`${window.location.origin}/p/${r.token}`)).catch(fail);
  }, [fail]);

  async function approve(id: number) {
    try {
      await api.approve(id);
      await load();
    } catch (e) {
      fail(e);
    }
  }

  async function rotate() {
    if (!confirm('Criar um link novo? O link antigo deixa de funcionar para os clientes.')) return;
    try {
      const r = await api.rotateShare();
      setShareUrl(`${window.location.origin}/p/${r.token}`);
      setCopied(false);
    } catch (e) {
      fail(e);
    }
  }

  async function copyLink() {
    await navigator.clipboard.writeText(shareUrl);
    setCopied(true);
  }

  async function logout() {
    await api.logout().catch(() => undefined);
    onLoggedOut();
  }

  useEffect(() => {
    load();
  }, [load]);

  // WhatsApp bookings arrive on the server: refresh every 30 s while the tab is visible.
  useEffect(() => {
    const id = window.setInterval(() => {
      if (document.visibilityState === 'visible') load();
    }, 30_000);
    const onVisible = () => document.visibilityState === 'visible' && load();
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      window.clearInterval(id);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [load]);

  const events = useMemo(
    () =>
      bookings
        .filter((b) => visible[b.studio])
        .map((b) => ({
          id: String(b.id),
          title: `${b.source === 'whatsapp' ? '💬 ' : b.source === 'request' ? '🔗 ' : ''}${b.client_name} · ${b.studio === 'big' ? 'Grande' : 'Pequeno'}`,
          start: b.start,
          end: b.end,
          backgroundColor: STUDIOS[b.studio].color,
          borderColor: STUDIOS[b.studio].color,
          extendedProps: { booking: b },
        })),
    [bookings, visible],
  );

  const hoursBooked = (s: Studio) => bookings.filter((b) => b.studio === s).reduce((n, b) => n + b.hours, 0);

  function openNew(date: Date, allDay: boolean) {
    const iso = toLocalIso(date);
    const time = allDay ? '21:00' : `${iso.slice(11, 13)}:${Number(iso.slice(14, 16)) < 30 ? '00' : '30'}`;
    setDraft({
      studio: STUDIO_KEYS.find((s) => visible[s]) ?? 'small',
      date: iso.slice(0, 10),
      time,
      hours: 2,
      client_name: '',
      phone: '',
      note: '',
    });
  }

  function openEdit(b: Booking) {
    setDraft({
      id: b.id,
      studio: b.studio,
      date: b.start.slice(0, 10),
      time: b.start.slice(11, 16),
      hours: b.hours,
      client_name: b.client_name,
      phone: b.phone,
      note: b.note,
    });
  }

  async function save(d: Draft) {
    const body = { studio: d.studio, start: `${d.date}T${d.time}:00`, hours: d.hours, client_name: d.client_name, phone: d.phone, note: d.note };
    try {
      if (d.id) await api.update(d.id, body);
      else await api.create(body);
    } catch (e) {
      if (e instanceof LoggedOut) return onLoggedOut();
      throw e;
    }
    setDraft(null);
    await load();
  }

  async function remove(id: number) {
    await api.remove(id);
    setDraft(null);
    await load();
  }

  return (
    <div className="layout">
      <aside>
        <h1>Estúdio de Ensaios</h1>
        <nav className="side-nav" aria-label="Menu principal">
          <button className={page === 'calendar' ? 'primary' : ''} onClick={() => setPage('calendar')}>📅 Calendário</button>
          <button className={page === 'settings' ? 'primary' : ''} onClick={() => setPage('settings')}>⚙️ Definições</button>
        </nav>
        {page === 'calendar' && <>
        <button className="primary wide" onClick={() => openNew(new Date(), true)}>+ Nova reserva</button>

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

        <h3>Horas reservadas (vista atual)</h3>
        <ul className="stats">
          {STUDIO_KEYS.map((s) => (
            <li key={s}>
              <span className="dot" style={{ background: STUDIOS[s].color }} /> {STUDIOS[s].label}: <b>{hoursBooked(s)} h</b>
            </li>
          ))}
        </ul>
        <h3>Pedidos por confirmar {requests.length > 0 && <span className="badge">{requests.length}</span>}</h3>
        {requests.length === 0 ? (
          <p className="hint">Nenhum pedido novo.</p>
        ) : (
          <ul className="requests">
            {requests.map((r) => (
              <li key={r.id}>
                <span className="dot" style={{ background: STUDIOS[r.studio].color }} />
                <div className="request-body">
                  <div className="request-name"><b>{r.client_name}</b> · {r.studio === 'big' ? 'Grande' : 'Pequeno'}</div>
                  <div className="request-line">{fmt(r.start)}–{r.end.slice(11, 16)}</div>
                  <div className="request-line"><a href={`tel:${r.phone}`}>{r.phone}</a></div>
                  {r.email && <div className="request-line"><a href={`mailto:${encodeURIComponent(r.email).replace('%40', '@')}`}>{r.email}</a></div>}
                  {r.note && <div className="request-note">{r.note}</div>}
                  <div className="actions">
                    <button className="primary" onClick={() => approve(r.id)}>Aprovar</button>
                    <button className="danger" onClick={() => setRefusing(r)}>Recusar</button>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}

        <h3>Link para clientes</h3>
        <p className="hint">Mostra só livre/ocupado e deixa pedir reservas.</p>
        <div className="actions">
          <button onClick={copyLink} disabled={!shareUrl}>{copied ? 'Copiado ✓' : 'Copiar link'}</button>
          <button onClick={rotate}>Novo link</button>
        </div>

        {error && <p className="error">Sem ligação ao servidor: {error}</p>}
        </>}
        <span className="spacer" />
        <button onClick={logout}>Sair</button>
      </aside>

      {page === 'settings' ? <main><SettingsPanel onLoggedOut={onLoggedOut} /></main> : <main>
        <FullCalendar
          plugins={[dayGridPlugin, timeGridPlugin, interactionPlugin]}
          locale={ptLocale}
          initialView="dayGridMonth"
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
          dateClick={(a) => openNew(a.date, a.allDay)}
          eventClick={(a) => openEdit(a.event.extendedProps.booking as Booking)}
        />
      </main>}

      {draft && <BookingDialog initial={draft} onSave={save} onDelete={remove} onClose={() => setDraft(null)} />}
      {refusing && <RefuseDialog request={refusing} onClose={() => setRefusing(null)} onRefused={load} />}
    </div>
  );
}
