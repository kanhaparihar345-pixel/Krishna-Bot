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
  expiresAt?: number;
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
  BackButton?: {
    show: () => void;
    hide: () => void;
    onClick: (callback: () => void) => void;
    offClick: (callback: () => void) => void;
  };
}
interface ApiError {
  error?: string;
  balance?: number;
  cost?: number;
  charged?: boolean;
}

const formatBalance = (value: number) => new Intl.NumberFormat('en-US').format(value);
const formatTimer = (seconds: number) => `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`;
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
  const [cancelConfirm, setCancelConfirm] = useState(false);
  const [scanProgress, setScanProgress] = useState({ checked: 0, total: 0, running: false });
  const [checkingNumber, setCheckingNumber] = useState('');
  const [remainingSeconds, setRemainingSeconds] = useState(0);
  const [notice, setNotice] = useState('');
  const loginMount = useRef<HTMLDivElement>(null);
  const scanGeneration = useRef(0);
  const allowHistoryBack = useRef(false);

  const loadAccount = useCallback(async () => {
    const generation = ++scanGeneration.current;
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
      const candidates = (result.servers ?? []).flatMap((server) => server.numbers.map((number) => ({ server: server.name, number })));
      setServers((result.servers ?? []).map((server) => ({ ...server, numbers: [] })));
      setScanProgress({ checked: 0, total: candidates.length, running: candidates.length > 0 });
      setAuth('ready');
      for (let index = 0; index < candidates.length; index += 1) {
        if (scanGeneration.current !== generation) return;
        const candidate = candidates[index]!;
        setCheckingNumber(candidate.number.number);
        try {
          const verification = await fetch('/api/verify-number', {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ deviceId: candidate.number.id }),
          });
          const check = await verification.json() as { available?: boolean };
          if (verification.ok && check.available && scanGeneration.current === generation) {
            setServers((current) => current.map((server) => server.name === candidate.server
              ? { ...server, numbers: server.numbers.some((item) => item.id === candidate.number.id)
                ? server.numbers : [...server.numbers, candidate.number] }
              : server));
          }
        } catch {
          // A failed or indeterminate verification is not added to the available pool.
        }
        if (scanGeneration.current === generation) setScanProgress({ checked: index + 1, total: candidates.length, running: index + 1 < candidates.length });
      }
      if (scanGeneration.current === generation) setCheckingNumber('');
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

  const requestCancelSession = useCallback(() => setCancelConfirm(true), []);

  const confirmCancelSession = useCallback(() => {
    setCancelConfirm(false);
    setDialog(null);
    allowHistoryBack.current = true;
    window.history.back();
  }, []);

  useEffect(() => {
    if (!dialog) return;
    const marker = { krishnaOtpSession: dialog.deviceId };
    window.history.pushState(marker, '', window.location.href);
    const onPopState = () => {
      if (allowHistoryBack.current) {
        allowHistoryBack.current = false;
        return;
      }
      window.history.pushState(marker, '', window.location.href);
      setCancelConfirm(true);
    };
    window.addEventListener('popstate', onPopState);
    const backButton = window.Telegram?.WebApp?.BackButton;
    backButton?.show();
    backButton?.onClick(requestCancelSession);
    return () => {
      window.removeEventListener('popstate', onPopState);
      backButton?.offClick(requestCancelSession);
      backButton?.hide();
    };
  }, [dialog?.deviceId, requestCancelSession]);

  useEffect(() => {
    if (!dialog || (dialog.state !== 'loading' && !dialog.liveToken)) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [dialog?.deviceId, dialog?.liveToken, dialog?.state]);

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
        const result = await response.json() as { messages?: SmsMessage[]; checkedAt?: string; liveToken?: string; error?: string; balance?: number; charged?: boolean; expiresAt?: number };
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
          for (const message of result.messages ?? []) {
            if (message.otp) merged.set(message.id, message);
          }
          const messages = [...merged.values()].sort((a, b) => b.timestamp - a.timestamp).slice(0, 100);
          return {
            ...current,
            messages,
            liveToken: result.liveToken ?? liveToken,
            checkedAt: result.checkedAt,
            expiresAt: result.expiresAt ?? current.expiresAt,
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

    const timer = window.setInterval(() => void refresh(), 5_000);
    const onVisibilityChange = () => { if (!document.hidden) void refresh(); };
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      active = false;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibilityChange);
      controller?.abort();
    };
  }, [dialog?.deviceId, dialog?.liveToken, dialog?.state]);

  useEffect(() => {
    if (!dialog?.expiresAt || dialog.state !== 'success' || !dialog.liveToken) {
      setRemainingSeconds(0);
      return;
    }
    const updateRemaining = () => {
      const remaining = Math.max(0, Math.ceil((dialog.expiresAt! - Date.now()) / 1000));
      setRemainingSeconds(remaining);
      if (remaining === 0) {
        setDialog((current) => current?.deviceId === dialog.deviceId ? {
          ...current,
          liveToken: undefined,
          refreshError: undefined,
        } : current);
      }
    };
    updateRemaining();
    const timer = window.setInterval(updateRemaining, 1_000);
    return () => window.clearInterval(timer);
  }, [dialog?.deviceId, dialog?.expiresAt, dialog?.liveToken, dialog?.state]);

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
        liveToken?: string; checkedAt?: string; expiresAt?: number;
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
        expiresAt: result.expiresAt,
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
    scanGeneration.current += 1;
    setScanProgress((current) => ({ ...current, running: false }));
    setCheckingNumber('');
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
              <span className="panel-count">{scanProgress.running ? `${scanProgress.checked}/${scanProgress.total} checked` : `${totalNumbers} ${totalNumbers === 1 ? 'number' : 'numbers'}`}</span>
            </div>
            <p className="panel-card-description">Tap a verified number to open its live inbox. 2 points are charged only when a new SMS arrives.</p>
            {scanProgress.running && <div className="scan-progress" role="status"><span className="button-spinner" /> Checking {checkingNumber || 'next number'} · {scanProgress.checked} of {scanProgress.total}</div>}
            <label className="panel-search"><Search size={15} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search numbers" aria-label="Search numbers" /><kbd>/</kbd></label>

            <div className="panel-list">
              {filteredServers.filter((server) => !query.trim() || server.numbers.length > 0).map((server, index) => (
                <section className="panel-server" key={`${server.name}-${index}`}>
                  <div className="panel-server-heading"><span className="server-live-dot" />{server.name}<span className="panel-server-count">{server.numbers.length} {server.numbers.length === 1 ? 'number' : 'numbers'}</span></div>
                  {server.numbers.length ? server.numbers.map((number) => (
                    <article className="ot-panel-row number-row" key={number.id}>
                      <div className="number-row-icon"><Smartphone size={16} /></div>
                      <button className="number-row-copy" type="button" onClick={() => void handleCheckOtp(number)} disabled={busyNumber === number.id} title="Open live inbox" aria-label={`Open live inbox for ${number.number}`}>
                        <strong>{number.number}</strong><span>{server.name} · Verified · Tap to scan</span>
                      </button>
                      <button className="number-copy-icon" type="button" onClick={() => void copyNumber(number.number)} title="Copy phone number" aria-label={`Copy phone number ${number.number}`}><Copy size={13} /></button>
                      <button className="number-row-check" onClick={() => void handleCheckOtp(number)} disabled={busyNumber === number.id}>
                        {busyNumber === number.id ? <span className="button-spinner" /> : <MessageSquareText size={14} />}
                        <span>{busyNumber === number.id ? 'Opening…' : 'Check OTP'}</span>
                      </button>
                    </article>
                  )) : <div className="panel-empty-row"><Smartphone size={15} /><span>{scanProgress.running ? 'Checking for verified numbers…' : 'No verified numbers available'}</span></div>}
                </section>
              ))}
              {!servers.length && <div className="panel-empty"><Wifi size={29} /><strong>{scanProgress.running ? 'Checking number pool' : 'No numbers available'}</strong><span>{scanProgress.running ? 'Numbers will appear one by one after they pass the live check.' : 'Configured number pools will appear here.'}</span></div>}
              {servers.length > 0 && !scanProgress.running && scanProgress.total > 0 && totalNumbers === 0 && <div className="panel-empty panel-search-empty"><Wifi size={25} /><strong>No verified online numbers</strong><span>The bot check did not find an available number right now.</span></div>}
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
      {dialog && <MessageModal dialog={dialog} remainingSeconds={remainingSeconds} cancelConfirm={cancelConfirm} onClose={requestCancelSession} onCancelConfirm={() => setCancelConfirm(false)} onConfirmCancel={confirmCancelSession} onCopyOtp={(otp) => void copyOtp(otp)} />}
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

function MessageModal({ dialog, remainingSeconds, cancelConfirm, onClose, onCancelConfirm, onConfirmCancel, onCopyOtp }: { dialog: MessageDialog; remainingSeconds: number; cancelConfirm: boolean; onClose: () => void; onCancelConfirm: () => void; onConfirmCancel: () => void; onCopyOtp: (otp: string) => void }) {
  return <div className="modal-backdrop" role="presentation">
    <section className="message-modal glass-card" role="dialog" aria-modal="true" aria-labelledby="message-title">
      <header className="modal-header"><div><div className="eyebrow"><span className="eyebrow-line" /> SMS MESSAGE BOX</div><h2 id="message-title">{dialog.number}</h2><span className="modal-server"><Smartphone size={13} /> {dialog.server}</span></div><button className="icon-button modal-close" aria-label="Close message box" onClick={onClose}><X size={18} /></button></header>
      <div className="modal-cost-row"><span>{dialog.state === 'success' ? dialog.liveToken ? <><span className="live-scan-dot" /> Live inbox · refreshing every 5s</> : <>Live scan ended</> : <><MessageSquareText size={14} /> One-time inbox check</>}</span><span className="charge-chip"><Coins size={13} /> {dialog.charged ? '2 points charged' : dialog.state === 'error' ? 'No points deducted' : '2 points on first SMS'}</span></div>
      {dialog.state === 'success' && dialog.expiresAt && <div className="session-timer" role="timer" aria-label={`Session time remaining ${formatTimer(remainingSeconds)}`}><span>{dialog.liveToken ? 'SESSION TIME LEFT' : 'SESSION ENDED'}</span><strong>{formatTimer(remainingSeconds)}</strong><small>{dialog.liveToken ? 'This inbox stays open while it scans' : 'The five-minute scan is complete'}</small></div>}
      <div className="message-list">
        {dialog.state === 'loading' && <div className="message-state"><span className="button-spinner" /><strong>Checking inbox…</strong><span>Retrieving messages for this number.</span></div>}
        {dialog.state === 'error' && <div className="message-state error-state"><div className="message-state-icon"><Activity size={18} /></div><strong>Inbox not available</strong><span>{dialog.explanation}</span></div>}
        {dialog.refreshError && <div className="refresh-warning" role="status">{dialog.refreshError}</div>}
        {dialog.state === 'success' && dialog.messages.length === 0 && <div className="message-state"><div className="message-state-icon"><ArrowDownLeft size={18} /></div><strong>No messages yet</strong><span>{dialog.liveToken ? 'Waiting for a new SMS. No points are deducted until one arrives.' : 'The five-minute session ended. Open a number again to start a new scan.'}</span></div>}
        {dialog.state === 'success' && dialog.messages.length > 0 && <>
          <div className="message-count"><span>{dialog.messages.length} {dialog.messages.length === 1 ? 'message' : 'messages'}</span><span>Updated {dialog.checkedAt ? new Date(dialog.checkedAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : 'just now'}</span></div>
          {dialog.messages.map((message) => <article className="sms-card" key={message.id}><div className="sms-head"><span className="sms-sender">{message.sender || 'Message'}</span><div className="sms-actions"><time>{message.receivedAt ? new Date(message.receivedAt).toLocaleString() : 'Time unavailable'}</time>{message.otp && <button className="copy-otp-button" type="button" onClick={() => onCopyOtp(message.otp!)} aria-label={`Copy OTP code ${message.otp}`}><Copy size={12} /> Copy OTP</button>}</div></div><p>{message.text}</p></article>)}
        </>}
      </div>
      <footer className="modal-footer"><span><ShieldCheck size={13} /> Selected inbox stays open until you cancel or time ends</span><button className="modal-done" onClick={onClose}>{dialog.liveToken ? 'Cancel session' : 'Close'}</button></footer>
    </section>
    {cancelConfirm && <div className="cancel-confirm-backdrop" role="presentation"><section className="cancel-confirm-card" role="alertdialog" aria-modal="true" aria-labelledby="cancel-session-title"><div className="cancel-confirm-icon"><X size={18} /></div><h3 id="cancel-session-title">Are you sure you want to cancel?</h3><p>The live scan for <strong>{dialog.number}</strong> will stop. You can reopen it from the number list.</p><div className="cancel-confirm-actions"><button type="button" className="cancel-keep" onClick={onCancelConfirm}>Keep scanning</button><button type="button" className="cancel-stop" onClick={onConfirmCancel}>Cancel session</button></div></section></div>}
  </div>;
}

declare global {
  interface Window {
    onTelegramAuth?: (user: TelegramWidgetUser) => Promise<void>;
    Telegram?: { WebApp?: TelegramWebApp };
  }
}
