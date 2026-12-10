import { useEffect, useState } from 'react';
import { api } from './api';
import App from './App';

/** Shows the login form until the owner is signed in, then the dashboard. */
export default function Owner() {
  const [state, setState] = useState<'loading' | 'out' | 'in'>('loading');

  useEffect(() => {
    api.me().then((r) => setState(r.owner ? 'in' : 'out')).catch(() => setState('out'));
  }, []);

  if (state === 'loading') return null;
  if (state === 'in') return <App onLoggedOut={() => setState('out')} />;
  return <Login onIn={() => setState('in')} />;
}

function Login({ onIn }: { onIn: () => void }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      await api.login(username, password);
      onIn();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="center">
      <form className="dialog" onSubmit={submit}>
        <h2>Estúdio Progressões</h2>
        <p className="hint">Área da gestão</p>
        <label>
          Utilizador
          <input autoComplete="username" required value={username} onChange={(e) => setUsername(e.target.value)} autoFocus />
        </label>
        <label>
          Palavra-passe
          <input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        {error && <p className="error">{error}</p>}
        <button type="submit" className="primary" disabled={busy}>Entrar</button>
      </form>
    </div>
  );
}
