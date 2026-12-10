import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { api, LoggedOut } from './api';

export default function SettingsPanel({ onLoggedOut }: { onLoggedOut: () => void }) {
  const [email, setEmail] = useState('');
  const [phone, setPhone] = useState('');
  const [emailReady, setEmailReady] = useState(false);
  const [emailDeliveryFailed, setEmailDeliveryFailed] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    api.settings()
      .then((settings) => {
        setEmail(settings.email);
        setPhone(settings.phone);
        setEmailReady(settings.email_ready);
        setEmailDeliveryFailed(settings.email_delivery_failed);
      })
      .catch((e) => {
        if (e instanceof LoggedOut) onLoggedOut();
        else setError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => setLoading(false));
  }, []);

  async function save(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError('');
    setSaved(false);
    try {
      const settings = await api.saveSettings({ email, phone });
      setEmail(settings.email);
      setPhone(settings.phone);
      setEmailReady(settings.email_ready);
      setEmailDeliveryFailed(settings.email_delivery_failed);
      setSaved(true);
    } catch (e) {
      if (e instanceof LoggedOut) onLoggedOut();
      else setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="settings-page">
      <header>
        <h2>Definições</h2>
        <p className="hint">Escolha para onde enviar os avisos de novos pedidos de reserva.</p>
      </header>

      {loading ? <p className="hint">A carregar definições…</p> : (
        <form className="settings-form" onSubmit={save}>
          <section className="settings-card">
            <h3>📧 Email</h3>
            <p>Envia um aviso automático quando um cliente submete um pedido. O pedido continua pendente até ser aprovado na área de gestão.</p>
            <label>
              Email de destino
              <input
                type="email"
                maxLength={254}
                autoComplete="email"
                placeholder="reservas@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </label>
            <p className={emailReady ? 'ok' : 'hint'}>
              {emailReady
                ? 'O servidor tem envio de email configurado. Preencha o destino para receber os avisos.'
                : 'O destino pode ser guardado agora; o envio só ficará ativo depois de configurar SMTP no servidor.'}
            </p>
            {emailDeliveryFailed && (
              <p className="error" role="alert">
                O último aviso por email não foi enviado. O pedido ficou guardado; contacte o suporte para verificar o envio.
              </p>
            )}
          </section>

          <section className="settings-card future-channel">
            <h3>💬 WhatsApp <span className="coming-soon">Em breve</span></h3>
            <p>O número fica guardado para a futura integração. Ainda não são enviadas notificações por WhatsApp.</p>
            <label>
              Telefone de destino
              <input
                type="tel"
                maxLength={40}
                autoComplete="tel"
                placeholder="+351 9xx xxx xxx"
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
              />
            </label>
          </section>

          {error && <p className="error">{error}</p>}
          {saved && <p className="ok">Definições guardadas.</p>}
          <button type="submit" className="primary" disabled={saving}>
            {saving ? 'A guardar…' : 'Guardar definições'}
          </button>
        </form>
      )}
    </section>
  );
}
