import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity, ArrowDownLeft, ArrowLeft, ArrowUpRight, Check, ChevronRight,
  CircleUserRound, Clock3, Coins, Copy, LogOut, MessageSquareText,
  RefreshCw, Search, ShieldCheck, Smartphone, UserRound, Wifi, X,
} from 'lucide-react';
import './app.css';

interface PanelUser {
  id: string;
  firstName: string;
  lastName: string;
  username: string;
}
interface NumberEntry {
  id: string;
  number: string;
  server: string;
  battery: string;
  lastSeen: string;
}
interface ServerSection {
  name: string;
  numbers: NumberEntry[];
}
interface SmsMessage {
  id: string;
  sender: string;
  text: string;
  receivedAt: string;
  timestamp: number;
  otp?: string;
}
type View = 'dashboard' | 'profile';
type AuthState = 'loading' | 'signed-out' | 'needs-start' | 'ready' | 'service-error';
interface MessageDialog {
  deviceId: string;
  number: string;
  server: string;
  state: 'loading' | 'success' | 'error';
  messages: SmsMessage[];
  liveToken?: string;
  checkedAt?: string;
  refreshError?: string;
  explanation?: string;
  charged?: boolean;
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
interface ApiError {
  error?: string;
  balance?: number;
  cost?: number;
  charged?: boolean;
}

const formatBalance = (value: number) => new Intl.NumberFormat('en-US').format(value);
const displayName = (user: PanelUser | null) => {
  if (!user) return 'Krishna user';
  return [user.firstName, user.lastName].filter(Boolean).join(' ') || user.username || 'Krishna user';
};

export default function App() {
  const [auth, setAuth] = useState<AuthState>('loading');
  const [user, setUser] = useState<PanelUser | null>(null);
  const [balance, setBalance] = useState(0);
  const [servers, setServers] = useState<ServerSection[]>([]);
  const [view, setView] = useState<View>('dashboard');
  const [query, setQuery] = useState('');
  const [botUsername, setBotUsername] = useState('');
  const [loginError, setLoginError] = useState('');
  const [busyNumber, setBusyNumber] = useState('');
  const [dialog, setDialog] = useState<MessageDialog | null>(null);
  const [notice, setNotice] = useState('');
  const loginMount = useRef<HTMLDivElement>(null);

  const loadAccount = useCallback(async () => {
    setAuth('loading');
    try {
      const profileResponse = await fetch('/api/me');
      if (profileResponse.status === 401) {
        setAuth('signed-out');
        return;
      }
      if (profileResponse.status === 404) {
        setAuth('needs-start');
        return;
      }
      if (!profileResponse.ok) throw new Error('profile_unavailable');
      const profile = await profileResponse.json() as { user: PanelUser; balance: number };
      const serverResponse = await fetch('/api/servers');
      if (!serverResponse.ok) throw new Error('pool_unavailable');
      const result = await serverResponse.json() as { servers: ServerSection[] };
      setUser(profile.user);
      setBalance(profile.balance);
      setServers(result.servers ?? []);
      setAuth('ready');
    } catch {
      setAuth('service-error');
    }
  }, []);

  useEffect(() => { void loadAccount(); }, [loadAccount]);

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
          if (!response.ok) throw new Error('Telegram Mini App sign-in failed');
          if (!cancelled) await loadAccount();
        })
        .catch(() => {
          if (!cancelled) setLoginError('Telegram Mini App sign-in could not be verified. Please reopen it from the bot.');
        });
      return () => { cancelled = true; };
    }
    fetch('/api/auth/config')
      .then(async (response) => {
        if (!response.ok) throw new Error('Telegram sign-in unavailable');
        return response.json() as Promise<{ botUsername: string }>;
      })
      .then((result) => { if (!cancelled) setBotUsername(result.botUsername); })
      .catch(() => { if (!cancelled) setLoginError('Telegram sign-in is temporarily unavailable. Please try again.'); });
    return () => { cancelled = true; };
  }, [auth]);

  useEffect(() => {
    if (auth !== 'signed-out' || !botUsername || !loginMount.current) return;
    let cancelled = false;
    window.onTelegramAuth = async (telegramUser: TelegramWidgetUser) => {
      setLoginError('');
      try {
        const response = await fetch('/api/auth/telegram', {
          method: 'POST',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify(telegramUser),
        });
        if (!response.ok) throw new Error('Telegram login verification failed. Please retry.');
        await loadAccount();
      } catch {
        setLoginError('Telegram sign-in could not be verified. Please try again.');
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
      cancelled = true;
      if (window.onTelegramAuth) delete window.onTelegramAuth;
      if (!cancelled) loginMount.current?.replaceChildren();
      else loginMount.current?.replaceChildren();
    };
  }, [auth, botUsername, loadAccount]);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(''), 3600);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    const deviceId = dialog?.deviceId;
    const liveToken = dialog?.liveToken;
    if (dialog?.state !== 'success' || !deviceId || !liveToken) return;

    let active = true;
    let inFlight = false;
    let controller: AbortController | null = null;
    const refresh = async () => {
      if (document.hidden || inFlight) return;
      inFlight = true;
      controller = new AbortController();
      try {
        const response = await fetch('/api/refresh-otp', {
          method: 'POST',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ deviceId, liveToken }),
          signal: controller.signal,
        });
        const result = await response.json() as { messages?: SmsMessage[]; checkedAt?: string; liveToken?: string; error?: string; balance?: number; charged?: boolean };
        if (!active) return;
        if (response.status === 410) {
          setDialog((current) => current?.liveToken === liveToken ? {
            ...current,
            liveToken: undefined,
            refreshError: 'Live scan expired. No points are deducted until a new SMS arrives.',
          } : current);
          return;
        }
        if (response.status === 402) {
          if (typeof result.balance === 'number') setBalance(result.balance);
          setDialog((current) => current?.liveToken === liveToken ? {
            ...current,
            state: 'error',
            messages: [],
            liveToken: undefined,
            charged: false,
            explanation: 'You need at least 2 points when a new SMS arrives. No points were deducted.',
          } : current);
          return;
        }
        if (!response.ok) throw new Error(result.error ?? 'refresh_failed');
        if (typeof result.balance === 'number') setBalance(result.balance);
        setDialog((current) => {
          if (current?.liveToken !== liveToken) return current;
          const merged = new Map(current.messages.map((message) => [message.id, message]));
          for (const message of result.messages ?? []) merged.set(message.id, message);
          const messages = [...merged.values()].sort((a, b) => b.timestamp - a.timestamp).slice(0, 100);
          return {
            ...current,
            messages,
            liveToken: result.liveToken ?? liveToken,
            checkedAt: result.checkedAt,
            charged: result.charged ?? current.charged ?? false,
            refreshError: undefined,
          };
        });
      } catch {
        if (active) setDialog((current) => current?.liveToken === liveToken ? {
          ...current,
          refreshError: 'Live refresh could not connect. It will retry automatically.',
        } : current);
      } finally {
        inFlight = false;
      }
    };

    const timer = window.setInterval(() => void refresh(), 6_000);
    const onVisibilityChange = () => { if (!document.hidden) void refresh(); };
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      active = false;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibilityChange);
      controller?.abort();
    };
  }, [dialog?.deviceId, dialog?.liveToken, dialog?.state]);

  const handleCheckOtp = async (number: NumberEntry) => {
    setBusyNumber(number.id);
    setDialog({ deviceId: number.id, number: number.number, server: number.server, state: 'loading', messages: [], charged: false });
    try {
      const response = await fetch('/api/check-otp', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ deviceId: number.id, actionId: crypto.randomUUID() }),
      });
      const result = await response.json() as ApiError & {
        number?: string; server?: string; messages?: SmsMessage[]; charged?: boolean;
        liveToken?: string; checkedAt?: string;
      };
      if (typeof result.balance === 'number') setBalance(result.balance);
      if (response.status === 402) {
        setDialog({ deviceId: number.id, number: number.number, server: number.server, state: 'error', messages: [], charged: false, explanation: 'You need at least 2 points to check this inbox. No points were deducted.' });
        return;
      }
      if (result.error === 'sms_feed_unavailable') {
        setDialog({ deviceId: number.id, number: number.number, server: number.server, state: 'error', messages: [], charged: false, explanation: 'The SMS feed is temporarily unavailable. No points were deducted.' });
        return;
      }
      if (!response.ok) throw new Error(result.error ?? 'check_failed');
      setDialog({
        deviceId: number.id,
        number: result.number ?? number.number,
        server: result.server ?? number.server,
        state: 'success',
        messages: result.messages ?? [],
        liveToken: result.liveToken,
        checkedAt: result.checkedAt,
        charged: result.charged ?? false,
      });
    } catch {
      setDialog({ deviceId: number.id, number: number.number, server: number.server, state: 'error', messages: [], explanation: 'The OTP check could not be completed. Please refresh the panel and try again.' });
    } finally {
      setBusyNumber('');
    }
  };

  const copyOtp = async (otp: string) => {
    try {
      if (navigator.clipboard?.writeText) {
        try {
          await navigator.clipboard.writeText(otp);
          setNotice('OTP code copied');
          return;
        } catch {
          // Continue to the browser-compatible fallback below.
        }
      }
      const temporary = document.createElement('textarea');
      temporary.value = otp;
      temporary.setAttribute('readonly', '');
      temporary.style.position = 'fixed';
      temporary.style.opacity = '0';
      document.body.appendChild(temporary);
      temporary.select();
      const copied = document.execCommand('copy');
      temporary.remove();
      if (!copied) throw new Error('clipboard_unavailable');
      setNotice('OTP code copied');
    } catch {
      setNotice('Could not copy OTP code');
    }
  };

  const signOut = async () => {
    try {
      await fetch('/api/auth/logout', { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}' });
    } finally {
      setUser(null); setServers([]); setBalance(0); setView('dashboard'); setAuth('signed-out');
    }
  };

  const copyUserId = async () => {
    if (!user) return;
    try {
      await navigator.clipboard.writeText(user.id);
      setNotice('Telegram ID copied');
    } catch {
      setNotice('Could not copy Telegram ID');
    }
  };

  const copyNumber = async (number: string) => {
    try {
      let copied = false;
      if (navigator.clipboard?.writeText) {
        try {
          await navigator.clipboard.writeText(number);
          copied = true;
        } catch {
          copied = false;
        }
      }
      if (!copied) {
        const temporary = document.createElement('textarea');
        temporary.value = number;
        temporary.setAttribute('readonly', '');
        temporary.style.position = 'fixed';
        temporary.style.opacity = '0';
        document.body.appendChild(temporary);
        temporary.select();
        const copied = document.execCommand('copy');
        temporary.remove();
        if (!copied) throw new Error('clipboard_unavailable');
      }
      setNotice('Phone number copied');
    } catch {
      setNotice('Could not copy phone number');
    }
  };

  if (auth === 'loading') return <BootScreen />;
  if (auth === 'signed-out') {
    return <LoginScreen mount={loginMount} error={loginError} />;
  }
  if (auth === 'needs-start') {
    return <StatusScreen
      icon={<CircleUserRound size={23} />}
      title="Bot account not found"
      detail="Open Krishna Bot in Telegram and send /start once. Then return here and refresh."
      action={<button className="primary-button" onClick={() => void loadAccount()}><RefreshCw size={16} /> Refresh account</button>}
    />;
  }
  if (auth === 'service-error') {
    return <StatusScreen
      icon={<Activity size={23} />}
      title="Panel temporarily unavailable"
      detail="The bot balance or server pool could not be loaded. Your balance was not changed."
      action={<button className="primary-button" onClick={() => void loadAccount()}><RefreshCw size={16} /> Retry connection</button>}
    />;
  }

  const totalNumbers = servers.reduce((total, server) => total + server.numbers.length, 0);
  const filteredServers = servers.map((server) => ({
    ...server,
    numbers: server.numbers.filter((number) => number.number.toLowerCase().includes(query.trim().toLowerCase())),
  }));

  return (
    <div className="panel-shell">
      <div className="panel-grid" aria-hidden="true" />
      <div className="panel-glow panel-glow-top ot-glow" aria-hidden="true" />
      <div className="panel-glow panel-glow-bottom ot-glow" aria-hidden="true" />
      <main className="panel-frame">
        <header className="panel-hero">
          <div className="panel-hero-icon ot-hero-icon"><Smartphone size={34} strokeWidth={1.7} /></div>
          <div className="panel-brand">
            <h1 className="ot-wave-title" aria-label="KRISHNA">
              {'KRISHNA'.split('').map((letter, index) => <span className="ot-wl" data-letter={letter} key={`${letter}-${index}`}>{letter}</span>)}
            </h1>
            <p className="ot-hero-sub">BOT · DEVICE MANAGEMENT CONSOLE</p>
          </div>
          <div className="panel-hero-actions">
            <button className="panel-identity" onClick={() => setView(view === 'dashboard' ? 'profile' : 'dashboard')} aria-label={view === 'dashboard' ? 'Open profile' : 'Back to numbers'}>
              <span className="panel-avatar">{displayName(user).slice(0, 1).toUpperCase()}</span>
              <span>{view === 'dashboard' ? displayName(user) : 'Back to numbers'}</span>
              {view === 'dashboard' ? <UserRound size={15} /> : <ArrowLeft size={15} />}
            </button>
            <div className="panel-balance"><Coins size={15} /><strong>{formatBalance(balance)}</strong><span>PTS</span></div>
          </div>
        </header>

        {view === 'dashboard' ? (
          <section className="panel-card glass-card" aria-label="Available phone numbers">
            <div className="panel-card-heading">
              <div className="panel-card-title"><Wifi size={17} /><h2>Available Numbers</h2></div>
              <span className="panel-count">{totalNumbers} {totalNumbers === 1 ? 'number' : 'numbers'}</span>
            </div>
            <p className="panel-card-description">Choose a number to copy it. 2 points are charged only when a new SMS arrives.</p>
            <label className="panel-search"><Search size={15} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search numbers" aria-label="Search numbers" /><kbd>/</kbd></label>

            <div className="panel-list">
              {filteredServers.filter((server) => !query.trim() || server.numbers.length > 0).map((server, index) => (
                <section className="panel-server" key={`${server.name}-${index}`}>
                  <div className="panel-server-heading"><span className="server-live-dot" />{server.name}<span className="panel-server-count">{server.numbers.length} {server.numbers.length === 1 ? 'number' : 'numbers'}</span></div>
                  {server.numbers.length ? server.numbers.map((number) => (
                    <article className="ot-panel-row number-row" key={number.id}>
                      <div className="number-row-icon"><Smartphone size={16} /></div>
                      <button className="number-row-copy" type="button" onClick={() => void copyNumber(number.number)} title="Tap to copy number" aria-label={`Copy phone number ${number.number}`}>
                        <strong>{number.number}</strong><span>{server.name} · Available</span>
                      </button>
                      <button className="number-row-check" onClick={() => void handleCheckOtp(number)} disabled={busyNumber === number.id}>
                        {busyNumber === number.id ? <span className="button-spinner" /> : <MessageSquareText size={14} />}
                        <span>{busyNumber === number.id ? 'Opening…' : 'Check OTP'}</span>
                      </button>
                    </article>
                  )) : <div className="panel-empty-row"><Smartphone size={15} /><span>No numbers available</span></div>}
                </section>
              ))}
              {!servers.length && <div className="panel-empty"><Wifi size={29} /><strong>No numbers available</strong><span>Configured number pools will appear here.</span></div>}
              {servers.length > 0 && query.trim() && filteredServers.every((server) => server.numbers.length === 0) && <div className="panel-empty panel-search-empty"><Search size={25} /><strong>No matching numbers</strong><span>Try another search.</span></div>}
            </div>

            <div className="panel-card-foot"><span><ShieldCheck size={14} /> Protected by Telegram</span><span>2 points on first SMS</span></div>
          </section>
        ) : (
          <section className="panel-card glass-card profile-panel" aria-label="Telegram profile">
            <div className="panel-card-heading">
              <div className="panel-card-title"><UserRound size={17} /><h2>Account Profile</h2></div>
              <span className="profile-connected"><span className="server-live-dot" /> Connected</span>
            </div>
            <p className="panel-card-description">Your Telegram identity and shared bot balance.</p>
            <div className="profile-panel-user"><div className="profile-panel-avatar">{displayName(user).slice(0, 1).toUpperCase()}</div><div><strong>{displayName(user)}</strong><span>{user?.username ? `@${user.username}` : 'Telegram account'}</span></div></div>
            <div className="profile-panel-detail"><span>Telegram user ID</span><button className="id-copy" onClick={() => void copyUserId()}>{user?.id}<Copy size={13} /></button></div>
            <div className="profile-panel-detail"><span>Authentication</span><span className="profile-verified"><ShieldCheck size={14} /> Verified</span></div>
            <div className="profile-panel-balance"><span><Coins size={15} /> Current balance</span><strong>{formatBalance(balance)} <small>PTS</small></strong><p>Synced from your Krishna Bot account.</p></div>
            <button className="panel-signout" onClick={() => void signOut()}><LogOut size={15} /> Sign out of panel <ArrowUpRight size={14} /></button>
            <div className="panel-card-foot"><span><ShieldCheck size={14} /> Secure Telegram-linked access</span><span>Krishna Bot</span></div>
          </section>
        )}

        <footer className="panel-footer"><span className="panel-footer-brand">KRISHNA BOT</span><span>Secure OTP control panel · Telegram linked</span></footer>
      </main>
      {notice && <div className="toast"><Check size={15} /> {notice}</div>}
      {dialog && <MessageModal dialog={dialog} onClose={() => setDialog(null)} onCopyOtp={(otp) => void copyOtp(otp)} />}
    </div>
  );
}

function LoginScreen({ mount, error }: { mount: React.RefObject<HTMLDivElement | null>; error: string }) {
  return <div className="auth-screen"><div className="ambient ambient-one" /><div className="ambient ambient-two" /><div className="auth-card glass-card">
    <div className="brand-mark auth-mark"><Smartphone size={22} /></div><div className="auth-kicker">KRISHNA BOT · SECURE ACCESS</div><h1>OTP <span className="title-accent">Panel</span></h1><p>Sign in with Telegram to view your balance, server pools and OTP inboxes.</p>
    <div className="login-widget" ref={mount}><span className="widget-placeholder"><span className="button-spinner" /> Preparing Telegram sign-in…</span></div>
    {error && <div className="auth-error">{error}</div>}
    <div className="auth-note"><ShieldCheck size={14} /> Your bot balance and Telegram identity stay linked.</div>
    <div className="auth-footer">No panel setup required. Your dashboard opens after sign-in.</div>
  </div></div>;
}

function BootScreen() {
  return <div className="boot-screen"><div className="brand-mark"><Smartphone size={21} /></div><span className="button-spinner" /><span>Connecting to Krishna Bot…</span></div>;
}

function StatusScreen({ icon, title, detail, action }: { icon: React.ReactNode; title: string; detail: string; action: React.ReactNode }) {
  return <div className="auth-screen"><div className="ambient ambient-one" /><div className="ambient ambient-two" /><section className="status-card glass-card"><div className="metric-icon blue status-icon">{icon}</div><div className="eyebrow">KRISHNA BOT · OTP PANEL</div><h1>{title}</h1><p>{detail}</p>{action}<div className="status-foot"><ShieldCheck size={14} /> Secure Telegram-linked access</div></section></div>;
}

function MessageModal({ dialog, onClose, onCopyOtp }: { dialog: MessageDialog; onClose: () => void; onCopyOtp: (otp: string) => void }) {
  return <div className="modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="message-modal glass-card" role="dialog" aria-modal="true" aria-labelledby="message-title">
      <header className="modal-header"><div><div className="eyebrow"><span className="eyebrow-line" /> SMS MESSAGE BOX</div><h2 id="message-title">{dialog.number}</h2><span className="modal-server"><Smartphone size={13} /> {dialog.server}</span></div><button className="icon-button modal-close" aria-label="Close message box" onClick={onClose}><X size={18} /></button></header>
      <div className="modal-cost-row"><span>{dialog.state === 'success' ? dialog.liveToken ? <><span className="live-scan-dot" /> Live inbox · refreshing every 6s</> : <>Live scan ended</> : <><MessageSquareText size={14} /> One-time inbox check</>}</span><span className="charge-chip"><Coins size={13} /> {dialog.charged ? '2 points charged' : dialog.state === 'error' ? 'No points deducted' : '2 points on first SMS'}</span></div>
      <div className="message-list">
        {dialog.state === 'loading' && <div className="message-state"><span className="button-spinner" /><strong>Checking inbox…</strong><span>Retrieving messages for this number.</span></div>}
        {dialog.state === 'error' && <div className="message-state error-state"><div className="message-state-icon"><Activity size={18} /></div><strong>Inbox not available</strong><span>{dialog.explanation}</span></div>}
        {dialog.refreshError && <div className="refresh-warning" role="status">{dialog.refreshError}</div>}
        {dialog.state === 'success' && dialog.messages.length === 0 && <div className="message-state"><div className="message-state-icon"><ArrowDownLeft size={18} /></div><strong>No messages yet</strong><span>{dialog.liveToken ? 'Waiting for a new SMS. No points are deducted until one arrives.' : 'The live session ended. Select Check OTP to start a new scan.'}</span></div>}
        {dialog.state === 'success' && dialog.messages.length > 0 && <>
          <div className="message-count"><span>{dialog.messages.length} {dialog.messages.length === 1 ? 'message' : 'messages'}</span><span>Updated {dialog.checkedAt ? new Date(dialog.checkedAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : 'just now'}</span></div>
          {dialog.messages.map((message) => <article className="sms-card" key={message.id}><div className="sms-head"><span className="sms-sender">{message.sender || 'Message'}</span><div className="sms-actions"><time>{message.receivedAt ? new Date(message.receivedAt).toLocaleString() : 'Time unavailable'}</time>{message.otp && <button className="copy-otp-button" type="button" onClick={() => onCopyOtp(message.otp!)} aria-label={`Copy OTP code ${message.otp}`}><Copy size={12} /> Copy OTP</button>}</div></div><p>{message.text}</p></article>)}
        </>}
      </div>
      <footer className="modal-footer"><span><ShieldCheck size={13} /> Visible only in your signed-in panel</span><button className="modal-done" onClick={onClose}>Close</button></footer>
    </section>
  </div>;
}

declare global {
  interface Window {
    onTelegramAuth?: (user: TelegramWidgetUser) => Promise<void>;
    Telegram?: { WebApp?: TelegramWebApp };
  }
}
