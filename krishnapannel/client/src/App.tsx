import { useCallback, useEffect, useRef, useState } from 'react';
import { CircleUserRound, Coins, Gift, LoaderCircle, LogOut, RefreshCw, ShieldCheck, TicketCheck } from 'lucide-react';
import './app.css';

interface PanelUser {
  id: string;
  firstName: string;
  lastName: string;
  username: string;
}

interface TelegramWidgetUser {
  id: number;
  first_name: string;
  last_name?: string;
  username?: string;
  photo_url?: string;
  auth_date: number;
  hash: string;
}

interface TelegramWebApp {
  initData: string;
  ready: () => void;
  expand: () => void;
}

type AuthState = 'loading' | 'signed-out' | 'needs-start' | 'ready' | 'service-error';

interface ClaimOutcome {
  kind: 'success' | 'error';
  title: string;
  detail: string;
}

declare global {
  interface Window {
    Telegram?: { WebApp?: TelegramWebApp };
    onTelegramAuth?: (user: TelegramWidgetUser) => void;
  }
}

const formatBalance = (value: number) => new Intl.NumberFormat('en-IN').format(value);

const displayName = (user: PanelUser | null) => {
  if (!user) return 'Krishna user';
  return [user.firstName, user.lastName].filter(Boolean).join(' ') || user.username || 'Krishna user';
};

function claimOutcome(status: string, reason: string | undefined, amount: number): ClaimOutcome {
  switch (status) {
    case 'claimed':
      return {
        kind: 'success',
        title: `+${amount} balance add ho gaya!`,
        detail: 'Gift code successfully claim ho gaya. Naya balance upar dikh raha hai.',
      };
    case 'already_claimed':
      return { kind: 'error', title: 'Pehle hi claim kar chuke ho', detail: 'Yeh gift code aap pehle claim kar chuke hain, isliye dobara nahi milega.' };
    case 'limit_exceeded':
      return { kind: 'error', title: 'Limit khatam ho gayi', detail: 'Is gift code ki max claim limit poori ho chuki hai.' };
    case 'expired':
      return { kind: 'error', title: 'Code expire ho chuka hai', detail: 'Is gift code ki validity khatam ho gayi hai.' };
    case 'invalid_code':
      return { kind: 'error', title: 'Invalid gift code', detail: 'Yeh code galat hai. Sahi code dobara check karke daalo.' };
    case 'invalid_reward':
      return { kind: 'error', title: 'Invalid gift code', detail: 'Is code ka reward sahi nahi hai. Admin se sahi code lo.' };
    case 'not_verified':
      return { kind: 'error', title: 'Pehle device verification karo', detail: 'Gift code claim karne se pehle bot mein device verification complete karo, phir yahan claim karo.' };
    case 'verification_failed':
      return { kind: 'error', title: 'Verification failed hai', detail: 'Aapka device verification failed hai (same device detected). Isliye claim nahi hoga.' };
    case 'user_missing':
      return { kind: 'error', title: 'Account nahi mila', detail: 'Pehle Telegram bot mein /start karke account banao, phir claim karo.' };
    case 'not_eligible':
      if (reason === 'no_deposit_today') {
        return { kind: 'error', title: 'Aaj deposit nahi kiya', detail: 'Yeh code sirf un users ke liye hai jinhone aaj successful deposit kiya hai. Aapne aaj deposit nahi kiya hai.' };
      }
      if (reason === 'no_invite') {
        return { kind: 'error', title: 'Refer nahi kiya hai', detail: 'Yeh code sirf un users ke liye hai jinhone kam se kam ek ko refer kiya hai. Aapne abhi tak kisi ko refer nahi kiya hai.' };
      }
      if (reason === 'no_invite_and_deposit') {
        return { kind: 'error', title: 'Deposit aur refer dono nahi kiye', detail: 'Yeh code sirf un users ke liye hai jinhone deposit bhi kiya ho aur refer bhi kiya ho. Aapne deposit nahi kiya hai aur refer bhi nahi kiya hai.' };
      }
      return { kind: 'error', title: 'Deposit nahi kiya hai', detail: 'Yeh code sirf un users ke liye hai jinhone successful deposit kiya hai. Aapne abhi tak deposit nahi kiya hai.' };
    default:
      return { kind: 'error', title: 'Claim nahi ho paya', detail: 'Abhi server busy hai. Kuch der baad dobara try karo.' };
  }
}

export default function App() {
  const [auth, setAuth] = useState<AuthState>('loading');
  const [user, setUser] = useState<PanelUser | null>(null);
  const [balance, setBalance] = useState(0);
  const [botUsername, setBotUsername] = useState('');
  const [loginError, setLoginError] = useState('');
  const [code, setCode] = useState('');
  const [claiming, setClaiming] = useState(false);
  const [outcome, setOutcome] = useState<ClaimOutcome | null>(null);
  const loginMount = useRef<HTMLDivElement>(null);

  const loadAccount = useCallback(async () => {
    setAuth('loading');
    try {
      const response = await fetch('/api/me', { cache: 'no-store' });
      if (response.status === 401) {
        setAuth('signed-out');
        return;
      }
      if (response.status === 404) {
        setAuth('needs-start');
        return;
      }
      if (!response.ok) throw new Error('account_unavailable');
      const account = await response.json() as { user: PanelUser; balance: number };
      setUser(account.user);
      setBalance(account.balance);
      setAuth('ready');
    } catch {
      setAuth('service-error');
    }
  }, []);

  useEffect(() => { void loadAccount(); }, [loadAccount]);

  // Telegram Mini App (bot se khula ho) to initData se seedha login.
  useEffect(() => {
    if (auth !== 'signed-out') return;
    let cancelled = false;
    const webApp = window.Telegram?.WebApp;
    if (webApp?.initData) {
      webApp.ready();
      webApp.expand();
      fetch('/api/auth/webapp', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ initData: webApp.initData }),
      })
        .then(async (response) => {
          if (!response.ok) throw new Error('webapp_login_failed');
          if (!cancelled) await loadAccount();
        })
        .catch(() => {
          if (!cancelled) setLoginError('Telegram sign-in verify nahi ho paya. Bot se dobara kholo.');
        });
      return () => { cancelled = true; };
    }
    fetch('/api/auth/config')
      .then(async (response) => {
        if (!response.ok) throw new Error('login_unavailable');
        return response.json() as Promise<{ botUsername: string }>;
      })
      .then((result) => { if (!cancelled) setBotUsername(result.botUsername); })
      .catch(() => { if (!cancelled) setLoginError('Telegram sign-in abhi available nahi hai. Thodi der baad try karo.'); });
    return () => { cancelled = true; };
  }, [auth, loadAccount]);

  // Browser mein khula ho to Telegram Login Widget.
  useEffect(() => {
    if (auth !== 'signed-out' || !botUsername || !loginMount.current) return;
    window.onTelegramAuth = async (telegramUser: TelegramWidgetUser) => {
      setLoginError('');
      try {
        const response = await fetch('/api/auth/telegram', {
          method: 'POST',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify(telegramUser),
        });
        if (!response.ok) throw new Error('telegram_login_failed');
        await loadAccount();
      } catch {
        setLoginError('Telegram sign-in verify nahi ho paya. Dobara try karo.');
      }
    };
    const script = document.createElement('script');
    script.async = true;
    script.src = 'https://telegram.org/js/telegram-widget.js?22';
    script.setAttribute('data-telegram-login', botUsername);
    script.setAttribute('data-size', 'large');
    script.setAttribute('data-radius', '11');
    script.setAttribute('data-onauth', 'onTelegramAuth(user)');
    script.setAttribute('data-request-access', 'read');
    loginMount.current.replaceChildren(script);
    return () => {
      delete window.onTelegramAuth;
      loginMount.current?.replaceChildren();
    };
  }, [auth, botUsername, loadAccount]);

  const signOut = async () => {
    try {
      await fetch('/api/auth/logout', { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}' });
    } finally {
      setUser(null);
      setBalance(0);
      setCode('');
      setOutcome(null);
      setAuth('signed-out');
    }
  };

  const handleClaim = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = code.trim().toUpperCase();
    if (!trimmed || claiming) return;
    setClaiming(true);
    setOutcome(null);
    try {
      // Burst ke waqt queued claim ko 30s do, phir ek receipt-safe retry.
      // Retry receipt se resolve hota hai: committed claim par success
      // replay hota hai, aur balance dobara credit nahi hota.
      const claimOnce = async () => {
        const controller = new AbortController();
        const timer = window.setTimeout(() => controller.abort(), 30_000);
        try {
          return await fetch('/api/gift/claim', {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ code: trimmed }),
            signal: controller.signal,
          });
        } finally {
          window.clearTimeout(timer);
        }
      };
      let response: Response;
      try {
        response = await claimOnce();
      } catch {
        response = await claimOnce();
      }
      const result = await response.json().catch(() => ({})) as {
        status?: string; balance?: number; amount?: number; reason?: string; error?: string;
      };
      if (typeof result.balance === 'number' && result.balance > 0) setBalance(result.balance);
      if (response.status === 429) {
        setOutcome({ kind: 'error', title: 'Bahut zyada try kar rahe ho', detail: 'Thodi der ruk ke dobara claim karo.' });
        return;
      }
      setOutcome(claimOutcome(result.status ?? '', result.reason, result.amount ?? 0));
      if (result.status === 'claimed') setCode('');
      else if (typeof result.balance === 'number') setBalance(result.balance);
    } catch {
      setOutcome({ kind: 'error', title: 'Claim nahi ho paya', detail: 'Network/server error hai. Kuch der baad dobara try karo.' });
    } finally {
      setClaiming(false);
    }
  };

  if (auth === 'loading') {
    return (
      <main className="screen">
        <div className="card center-card">
          <LoaderCircle className="spin" size={34} />
          <p>Loading…</p>
        </div>
      </main>
    );
  }

  if (auth === 'signed-out') {
    return (
      <main className="screen">
        <div className="card center-card">
          <div className="logo-badge"><Gift size={30} /></div>
          <h1>Krishna Gift Panel</h1>
          <p className="muted">Balance dekhne aur gift code claim karne ke liye Telegram se login karo.</p>
          {loginError ? <p className="alert alert-error">{loginError}</p> : null}
          <div ref={loginMount} className="login-mount" aria-label="Telegram login" />
        </div>
      </main>
    );
  }

  if (auth === 'needs-start') {
    return (
      <main className="screen">
        <div className="card center-card">
          <div className="logo-badge"><CircleUserRound size={30} /></div>
          <h1>Bot account nahi mila</h1>
          <p className="muted">Pehle Telegram bot khol ke /start bhejo, account ban jayega. Phir yahan refresh karo.</p>
          <button type="button" className="primary-button" onClick={() => void loadAccount()}>
            <RefreshCw size={16} /> Refresh karo
          </button>
        </div>
      </main>
    );
  }

  if (auth === 'service-error') {
    return (
      <main className="screen">
        <div className="card center-card">
          <div className="logo-badge"><ShieldCheck size={30} /></div>
          <h1>Panel abhi available nahi hai</h1>
          <p className="muted">Balance load nahi ho paya. Aapka balance change nahi hua hai, thodi der baad dobara try karo.</p>
          <button type="button" className="primary-button" onClick={() => void loadAccount()}>
            <RefreshCw size={16} /> Dobara try karo
          </button>
        </div>
      </main>
    );
  }

  return (
    <main className="screen">
      <div className="column">
        <header className="topbar card">
          <div className="user-row">
            <span className="avatar">{displayName(user).slice(0, 1).toUpperCase()}</span>
            <div className="user-meta">
              <strong>{displayName(user)}</strong>
              {user?.username ? <small>@{user.username}</small> : <small>Telegram user</small>}
            </div>
          </div>
          <button type="button" className="ghost-button" onClick={() => void signOut()} aria-label="Logout">
            <LogOut size={16} /> <span>Logout</span>
          </button>
        </header>

        <section className="card balance-card" aria-label="Balance">
          <div className="balance-label"><Coins size={18} /> Tumhara Balance</div>
          <div className="balance-value">{formatBalance(balance)}</div>
          <button type="button" className="refresh-button" onClick={() => void loadAccount()}>
            <RefreshCw size={14} /> Refresh
          </button>
        </section>

        <section className="card claim-card" aria-label="Gift code claim">
          <div className="claim-heading">
            <span className="claim-icon"><TicketCheck size={22} /></span>
            <div>
              <h2>Gift Code Claim</h2>
              <p className="muted">Code daalo, Claim dabao — balance turant add ho jayega.</p>
            </div>
          </div>
          <form onSubmit={handleClaim} className="claim-form">
            <label htmlFor="gift-code" className="sr-only">Gift code</label>
            <input
              id="gift-code"
              type="text"
              inputMode="text"
              autoComplete="off"
              autoCapitalize="characters"
              placeholder="Gift code yahan daalo"
              value={code}
              onChange={(event) => { setCode(event.target.value); setOutcome(null); }}
              maxLength={64}
            />
            <button type="submit" className="primary-button claim-button" disabled={claiming || !code.trim()}>
              {claiming ? <LoaderCircle className="spin" size={18} /> : <Gift size={18} />}
              {claiming ? 'Claim ho raha hai…' : 'Claim'}
            </button>
          </form>
          {outcome ? (
            <div className={`alert ${outcome.kind === 'success' ? 'alert-success' : 'alert-error'}`} role="status">
              <strong>{outcome.title}</strong>
              <span>{outcome.detail}</span>
            </div>
          ) : null}
        </section>
      </div>
    </main>
  );
}
