import { useEffect, useRef, useState } from 'react';
import { api, STUDIOS, type BookingRequest, type RefusalEmailResult } from './api';

const MAX_MESSAGE = 500;

const dateLabel = (iso: string) =>
  new Intl.DateTimeFormat('pt-PT', { weekday: 'long', day: 'numeric', month: 'long' }).format(
    new Date(`${iso.slice(0, 10)}T12:00:00`),
  );

/** Ready-made replies. The owner can still edit the text freely. */
function templates(r: BookingRequest): Record<string, string> {
  const when = `${dateLabel(r.start)}, das ${r.start.slice(11, 16)} às ${r.end.slice(11, 16)}`;
  const studio = STUDIOS[r.studio].label;
  const hello = `Olá ${r.client_name}, obrigado pelo pedido.`;
  return {
    'Já está ocupado': `${hello} Infelizmente o ${studio} já não está disponível ${when}. Cumprimentos.`,
    'Não é possível': `${hello} Infelizmente não conseguimos ter o ${studio} disponível ${when}. Cumprimentos.`,
    'Sugerir outra data': `${hello} O ${studio} não está disponível ${when}. Podemos sugerir outra data: `,
  };
}

/** Digits for wa.me: international format, Portuguese numbers get 351 when it is missing. */
export function whatsappNumber(phone: string): string {
  let digits = phone.replace(/\D/g, '');
  if (digits.startsWith('00')) digits = digits.slice(2);
  if (digits.length === 9 && /^[29]/.test(digits)) digits = `351${digits}`;
  return digits;
}

const EMAIL_RESULT: Record<RefusalEmailResult, string> = {
  sent: 'Email enviado ao cliente.',
  failed: 'O email não foi enviado (erro no servidor de email). Use o WhatsApp ou o SMS.',
  not_configured: 'O email não foi enviado: o servidor de email não está configurado.',
  no_address: 'Este pedido não tem email.',
  not_requested: '',
};

interface Props {
  request: BookingRequest;
  onClose: () => void;
  /** Called once the request is refused (the list must reload). */
  onRefused: () => void;
}

export default function RefuseDialog({ request: r, onClose, onRefused }: Props) {
  const options = templates(r);
  const [message, setMessage] = useState(options['Já está ocupado']);
  const [emailReady, setEmailReady] = useState<boolean | null>(null);
  const [byEmail, setByEmail] = useState(Boolean(r.email));
  const [byWhatsApp, setByWhatsApp] = useState(true);
  const [bySms, setBySms] = useState(false);
  const [silent, setSilent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState<RefusalEmailResult | null>(null);
  const textRef = useRef<HTMLTextAreaElement>(null);

  const [templateUsed, setTemplateUsed] = useState(0);

  /** Use a ready-made reply and leave the cursor at its end, ready to keep typing. */
  function applyTemplate(value: string) {
    setMessage(value);
    setTemplateUsed((n) => n + 1);
  }

  useEffect(() => {
    const el = textRef.current;
    if (!templateUsed || !el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  }, [templateUsed]);

  useEffect(() => {
    api.settings().then((s) => setEmailReady(s.email_ready)).catch(() => setEmailReady(false));
  }, []);

  const emailPossible = Boolean(r.email) && emailReady === true;
  const sendEmail = !silent && byEmail && emailPossible;
  const openWhatsApp = !silent && byWhatsApp;
  const openSms = !silent && bySms;
  const anyChannel = sendEmail || openWhatsApp || openSms;
  const text = message.trim();
  const waLink = `https://wa.me/${whatsappNumber(r.phone)}?text=${encodeURIComponent(text)}`;
  const smsLink = `sms:${r.phone.replace(/[^\d+]/g, '')}?&body=${encodeURIComponent(text)}`;

  async function refuse() {
    if (anyChannel && !text) {
      setError('Escreva a mensagem para o cliente.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const result = await api.reject(r.id, { message: sendEmail ? text : '', send_email: sendEmail });
      setDone(result.email);
      onRefused();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const summary = (
    <p className="refuse-summary">
      <b>{r.client_name}</b> · {STUDIOS[r.studio].label} · {dateLabel(r.start)}, {r.start.slice(11, 16)}–{r.end.slice(11, 16)}
    </p>
  );

  if (done !== null) {
    return (
      <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
        <div className="dialog" role="dialog" aria-labelledby="refuse-title">
          <h2 id="refuse-title">Pedido recusado</h2>
          {summary}
          {EMAIL_RESULT[done] && <p className={done === 'sent' ? 'ok' : 'error'}>{EMAIL_RESULT[done]}</p>}
          {(openWhatsApp || openSms || done === 'failed') && (
            <>
              <p className="hint">Falta enviar a mensagem (abre com o texto já escrito):</p>
              <div className="actions">
                {(openWhatsApp || done === 'failed') && (
                  <a className="button" href={waLink} target="_blank" rel="noopener noreferrer">Abrir WhatsApp</a>
                )}
                {(openSms || done === 'failed') && <a className="button" href={smsLink}>Abrir SMS</a>}
              </div>
            </>
          )}
          <div className="actions">
            <span className="spacer" />
            <button type="button" className="primary" onClick={onClose} autoFocus>Fechar</button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <form
        className="dialog"
        aria-labelledby="refuse-title"
        onSubmit={(e) => {
          e.preventDefault();
          refuse();
        }}
      >
        <h2 id="refuse-title">Recusar pedido</h2>
        {summary}

        <label>
          Mensagem para o cliente
          <textarea
            ref={textRef}
            rows={5}
            maxLength={MAX_MESSAGE}
            value={message}
            disabled={silent}
            onChange={(e) => setMessage(e.target.value)}
            autoFocus
          />
        </label>
        <div className="refuse-row">
          <div className="chips">
            {Object.entries(options).map(([label, value]) => (
              <button key={label} type="button" className="chip" disabled={silent} onClick={() => applyTemplate(value)}>
                {label}
              </button>
            ))}
          </div>
          <span className="hint">{message.length} / {MAX_MESSAGE}</span>
        </div>

        <fieldset className="channels" disabled={silent}>
          <legend>Enviar por</legend>
          <label className="channel">
            <input type="checkbox" checked={byEmail && emailPossible} disabled={!emailPossible} onChange={(e) => setByEmail(e.target.checked)} />
            <span>
              {r.email ? `Email para ${r.email}` : 'Email'}
              <small>
                {!r.email
                  ? 'O cliente não deixou email.'
                  : emailReady === false
                    ? 'O servidor de email não está configurado.'
                    : 'Enviado pelo servidor. As respostas do cliente vão para o email das Definições.'}
              </small>
            </span>
          </label>
          <label className="channel">
            <input type="checkbox" checked={byWhatsApp} onChange={(e) => setByWhatsApp(e.target.checked)} />
            <span>
              WhatsApp para {r.phone}
              <small>Depois de recusar, abre o WhatsApp com a mensagem escrita. Só falta carregar em enviar.</small>
            </span>
          </label>
          <label className="channel">
            <input type="checkbox" checked={bySms} onChange={(e) => setBySms(e.target.checked)} />
            <span>
              SMS para {r.phone}
              <small>Abre a app de Mensagens com o texto (no telemóvel).</small>
            </span>
          </label>
        </fieldset>

        <label className="channel">
          <input type="checkbox" checked={silent} onChange={(e) => setSilent(e.target.checked)} />
          <span>Recusar sem enviar mensagem</span>
        </label>

        {error && <p className="error">{error}</p>}

        <div className="actions">
          <span className="spacer" />
          <button type="button" onClick={onClose} disabled={busy}>Cancelar</button>
          <button type="submit" className="danger solid" disabled={busy}>
            {anyChannel ? 'Recusar e enviar' : 'Recusar'}
          </button>
        </div>
      </form>
    </div>
  );
}
