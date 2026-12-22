import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity, ArrowDownLeft, ArrowLeft, ArrowRight, ArrowUpRight, Check, ChevronLeft, ChevronRight,
  CircleUserRound, Clock3, Coins, Copy, History as HistoryIcon, LayoutGrid, LogOut, MessageSquareText,
  RefreshCw, Search, ShieldCheck, Smartphone, UserRound, Wifi, X,
} from 'lucide-react';
import './app.css';

interface PanelUser {
  id: string;
  firstName: string;
  lastName: string;
  username: string;
}
interface BalanceHistoryEntry {
  kind: string;
  amount: number;
  balanceAfter: number;
  note: string;
  at: number;
}
interface PanelProfile {
  accessUntil: number;
  referralCount: number;
  referrerId: string | null;
  referred: boolean;
  referralRewarded: boolean;
  referralRewardMode: 'points' | 'time' | null;
  referralRewardBalance: number;
  referralRewardDurationMinutes: number;
  pointsReferralReward: number;
  timeReferralRewardMinutes: number;
  balanceHistory: BalanceHistoryEntry[];
}
interface OtpHistoryEntry {
  event_id?: string;
  number: string;
  received_at: string;
  service: string;
  otp: string;
}
interface NumberEntry {
  id: string;
  number: string;
  server: string;
  battery: string;
  lastSeen: string;
  sharedVerified?: boolean;
  sharedVerifiedAt?: string;
  availabilitySource?: 'shared' | 'local';
}
interface ServerSection {
  name: string;
  numbers: NumberEntry[];
}
interface AppOption {
  key: string;
  name: string;
  description: string;
  pinned: boolean;
  official: boolean;
}
interface SmsMessage {
  id: string;
  sender: string;
  text: string;
  receivedAt: string;
  timestamp: number;
  otp?: string;
}
type View = 'apps' | 'dashboard' | 'profile' | 'history';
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
  previousSms?: SmsMessage;
  previousSmsLoading?: boolean;
  previousSmsLoaded?: boolean;
  previousSmsError?: string;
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
const formatAccessRemaining = (accessUntil: number) => {
  const seconds = Math.max(0, Math.floor(accessUntil - Date.now() / 1000));
  if (!seconds) return '0m';
  const days = Math.floor(seconds / 86_400);
  const hours = Math.floor((seconds % 86_400) / 3_600);
  const minutes = Math.floor((seconds % 3_600) / 60);
  return [days ? `${days}d` : '', hours ? `${hours}h` : '', !days && !hours ? `${minutes}m` : ''].filter(Boolean).join(' ');
};
const formatRewardTime = (minutes: number) => {
  const hours = Math.floor(minutes / 60);
  const remainingMinutes = minutes % 60;
  return [hours ? `${hours}h` : '', remainingMinutes ? `${remainingMinutes}m` : ''].filter(Boolean).join(' ') || '1m';
};
const formatHistoryDate = (value: string) => {
  if (!value) return 'Time unavailable';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
};
const displayName = (user: PanelUser | null) => {
  if (!user) return 'Krishna user';
  return [user.firstName, user.lastName].filter(Boolean).join(' ') || user.username || 'Krishna user';
};

export default function App() {
  const [auth, setAuth] = useState<AuthState>('loading');
  const [user, setUser] = useState<PanelUser | null>(null);
  const [profile, setProfile] = useState<PanelProfile | null>(null);
  const [balance, setBalance] = useState(0);
  const [servers, setServers] = useState<ServerSection[]>([]);
  const [selectedServer, setSelectedServer] = useState<string | null>(null);
  const [apps, setApps] = useState<AppOption[]>([]);
  const [selectedApp, setSelectedApp] = useState<AppOption | null>(null);
  const [appPage, setAppPage] = useState(0);
  const [view, setView] = useState<View>('apps');
  const [historyEntries, setHistoryEntries] = useState<OtpHistoryEntry[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState('');
  const [historyPage, setHistoryPage] = useState(0);
  const [query, setQuery] = useState('');
  const [botUsername, setBotUsername] = useState('');
  const [loginError, setLoginError] = useState('');
  const [busyNumber, setBusyNumber] = useState('');
  const [dialog, setDialog] = useState<MessageDialog | null>(null);
  const [cancelConfirm, setCancelConfirm] = useState(false);
  const [scanProgress, setScanProgress] = useState({ checked: 0, total: 0, running: false });
  const [remainingSeconds, setRemainingSeconds] = useState(0);
  const [notice, setNotice] = useState('');
  const loginMount = useRef<HTMLDivElement>(null);
  const scanGeneration = useRef(0);
  const allowHistoryBack = useRef(false);
  const sessionHistoryEntry = useRef(false);
  const audioContext = useRef<AudioContext | null>(null);
  const previousOtpIds = useRef<Set<string>>(new Set());

  const playRobotSound = useCallback((kind: 'click' | 'otp' = 'click') => {
    try {
      const AudioContextClass = window.AudioContext;
      if (!AudioContextClass) return;
      const context = audioContext.current ?? (audioContext.current = new AudioContextClass());
      if (context.state === 'suspended') void context.resume();
      const now = context.currentTime;
      const tones = kind === 'otp' ? [660, 880, 1046] : [520, 760];
      tones.forEach((frequency, index) => {
        const oscillator = context.createOscillator();
        const gain = context.createGain();
        oscillator.type = 'square';
        oscillator.frequency.setValueAtTime(frequency, now + index * (kind === 'otp' ? 0.09 : 0.035));
        gain.gain.setValueAtTime(0.0001, now + index * (kind === 'otp' ? 0.09 : 0.035));
        gain.gain.exponentialRampToValueAtTime(kind === 'otp' ? 0.045 : 0.018, now + index * (kind === 'otp' ? 0.09 : 0.035) + 0.008);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + index * (kind === 'otp' ? 0.09 : 0.035) + (kind === 'otp' ? 0.075 : 0.045));
        oscillator.connect(gain);
        gain.connect(context.destination);
        oscillator.start(now + index * (kind === 'otp' ? 0.09 : 0.035));
        oscillator.stop(now + index * (kind === 'otp' ? 0.09 : 0.035) + (kind === 'otp' ? 0.08 : 0.05));
      });
    } catch {
      // Sound is an optional enhancement; unsupported audio must not affect panel actions.
    }
  }, []);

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
      const account = await profileResponse.json() as { user: PanelUser; balance: number; profile: PanelProfile };
      const [serverResponse, appsResponse] = await Promise.all([fetch('/api/servers'), fetch('/api/apps')]);
      if (!serverResponse.ok || !appsResponse.ok) throw new Error('pool_or_apps_unavailable');
      const [result, appResult] = await Promise.all([
        serverResponse.json() as Promise<{ servers: ServerSection[] }>,
        appsResponse.json() as Promise<{ apps: AppOption[] }>,
      ]);
      setUser(account.user);
      setProfile(account.profile);
      setBalance(account.balance);
      setApps(appResult.apps ?? []);
      setSelectedApp(null);
      setSelectedServer(null);
      setAppPage(0);
      setView('apps');
      const allCandidates = (result.servers ?? []).flatMap((server) => server.numbers.map((number) => ({ server: server.name, number })));
      const sharedCandidates = allCandidates.filter(({ number }) => number.sharedVerified);
      const candidates = allCandidates.filter(({ number }) => !number.sharedVerified);
      setServers((result.servers ?? []).map((server) => ({
        ...server,
        numbers: server.numbers.filter((number) => number.sharedVerified).map((number) => ({ ...number, availabilitySource: 'shared' as const })),
      })));
      setScanProgress({ checked: sharedCandidates.length, total: allCandidates.length, running: candidates.length > 0 });
      setAuth('ready');
      let nextIndex = 0;
      let completed = 0;
      const verifyWorker = async () => {
        while (scanGeneration.current === generation) {
          const index = nextIndex++;
          if (index >= candidates.length) return;
          const candidate = candidates[index]!;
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
                    ? server.numbers : [...server.numbers, { ...candidate.number, availabilitySource: 'local' }] }
                  : server));
            }
          } catch {
            // A failed or indeterminate verification is not added to the available pool.
          }
          completed += 1;
          if (scanGeneration.current === generation) {
            setScanProgress({ checked: sharedCandidates.length + completed, total: allCandidates.length, running: completed < candidates.length });
          }
        }
      };
      await Promise.all(Array.from({ length: Math.min(20, candidates.length) }, () => verifyWorker()));
    } catch {
      setAuth('service-error');
    }
  }, []);

  useEffect(() => { void loadAccount(); }, [loadAccount]);

  useEffect(() => {
    if (auth !== 'ready') return;
    let active = true;
    let inFlight = false;
    const syncSharedNumbers = async () => {
      if (inFlight || document.hidden) return;
      inFlight = true;
      try {
        const response = await fetch('/api/servers', { cache: 'no-store' });
        if (!response.ok) return;
        const result = await response.json() as { servers: ServerSection[] };
        if (!active) return;
        setServers((current) => (result.servers ?? []).map((server) => {
          const old = current.find((section) => section.name === server.name);
          const candidateIds = new Set(server.numbers.map((number) => number.id));
          const numbers = new Map<string, NumberEntry>();
          for (const number of old?.numbers ?? []) {
            if (number.availabilitySource === 'local' && candidateIds.has(number.id)) numbers.set(number.id, number);
          }
          for (const number of server.numbers) {
            if (number.sharedVerified && !numbers.has(number.id)) numbers.set(number.id, { ...number, availabilitySource: 'shared' });
          }
          return { ...server, numbers: [...numbers.values()] };
        }));
      } catch {
        // Shared refresh is best-effort; a failed poll must not interrupt local scanning.
      } finally {
        inFlight = false;
      }
    };
    void syncSharedNumbers();
    const timer = window.setInterval(() => void syncSharedNumbers(), 5_000);
    return () => { active = false; window.clearInterval(timer); };
  }, [auth]);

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
    if (auth !== 'ready') return;
    let active = true;
    fetch('/api/auth/config')
      .then(async (response) => {
        if (!response.ok) throw new Error('bot_config_unavailable');
        return response.json() as Promise<{ botUsername: string }>;
      })
      .then((result) => { if (active) setBotUsername(result.botUsername); })
      .catch(() => { if (active) setBotUsername(''); });
    return () => { active = false; };
  }, [auth]);

  useEffect(() => {
    if (auth !== 'ready' || view !== 'history') return;
    let active = true;
    setHistoryLoading(true);
    setHistoryError('');
    setHistoryPage(0);
    fetch('/api/otp-history')
      .then(async (response) => {
        if (!response.ok) throw new Error('history_unavailable');
        return response.json() as Promise<{ entries: OtpHistoryEntry[] }>;
      })
      .then((result) => { if (active) setHistoryEntries(result.entries ?? []); })
      .catch(() => { if (active) setHistoryError('OTP history could not be loaded. Please try again.'); })
      .finally(() => { if (active) setHistoryLoading(false); });
    return () => { active = false; };
  }, [auth, view]);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(''), 3600);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    const currentIds = new Set((dialog?.messages ?? []).filter((message) => message.otp).map((message) => message.id));
    const arrived = [...currentIds].some((id) => !previousOtpIds.current.has(id));
    if (arrived) playRobotSound('otp');
    previousOtpIds.current = currentIds;
  }, [dialog?.deviceId, dialog?.messages, playRobotSound]);

  const requestCancelSession = useCallback(() => setCancelConfirm(true), []);

  const confirmCancelSession = useCallback(() => {
    setCancelConfirm(false);
    setDialog(null);
    sessionHistoryEntry.current = false;
    allowHistoryBack.current = true;
    window.history.back();
    window.setTimeout(() => { allowHistoryBack.current = false; }, 250);
  }, []);

  useEffect(() => {
    if (!dialog) return;
    const marker = { krishnaOtpSession: dialog.deviceId };
    if (sessionHistoryEntry.current) window.history.replaceState(marker, '', window.location.href);
    else {
      window.history.pushState(marker, '', window.location.href);
      sessionHistoryEntry.current = true;
    }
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
          for (const message of result.messages ?? []) merged.set(message.id, message);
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

    void refresh();
    const timer = window.setInterval(() => void refresh(), 1_000);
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
    if (!dialog?.expiresAt || (dialog.state !== 'loading' && (dialog.state !== 'success' || !dialog.liveToken))) {
      setRemainingSeconds(0);
      return;
    }
    const updateRemaining = () => {
      const remaining = Math.max(0, Math.ceil((dialog.expiresAt! - Date.now()) / 1000));
      setRemainingSeconds(remaining);
      if (remaining === 0 && dialog.state === 'success') {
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
    setDialog({ deviceId: number.id, number: number.number, server: number.server, state: 'loading', messages: [], charged: false, expiresAt: Date.now() + 5 * 60_000 });
    try {
      const response = await fetch('/api/check-otp', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ deviceId: number.id, actionId: crypto.randomUUID(), ...(selectedApp ? { appKey: selectedApp.key } : {}) }),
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

  const handleLoadPreviousSms = async () => {
    if (!dialog?.liveToken || dialog.previousSmsLoaded || dialog.previousSmsLoading) return;
    const { deviceId, liveToken } = dialog;
    setDialog((current) => current?.deviceId === deviceId
      ? { ...current, previousSmsLoading: true, previousSmsError: undefined } : current);
    try {
      const response = await fetch('/api/recent-sms', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ deviceId, liveToken }),
      });
      const result = await response.json() as { message?: SmsMessage | null; error?: string };
      if (!response.ok) throw new Error(result.error ?? 'recent_sms_unavailable');
      setDialog((current) => current?.deviceId === deviceId
        ? { ...current, previousSms: result.message ?? undefined, previousSmsLoading: false, previousSmsLoaded: true } : current);
      if (!result.message) setNotice('No matching SMS in the previous 2 minutes');
    } catch {
      setDialog((current) => current?.deviceId === deviceId
        ? { ...current, previousSmsLoading: false, previousSmsError: 'Could not check the previous 2 minutes. Please try again.' } : current);
    }
  };

  const handleNextNumber = () => {
    if (!dialog) return;
    const available = servers.flatMap((section) => section.numbers);
    if (available.length < 2) return;
    const currentIndex = available.findIndex((item) => item.id === dialog.deviceId);
    const next = available[(currentIndex + 1 + available.length) % available.length];
    if (!next || next.id === dialog.deviceId) return;
    setCancelConfirm(false);
    void handleCheckOtp(next);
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
    try {
      await fetch('/api/auth/logout', { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}' });
    } finally {
      setUser(null); setProfile(null); setServers([]); setBalance(0); setHistoryEntries([]); setView('dashboard'); setAuth('signed-out');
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

  const copyInviteLink = async (link: string) => {
    if (!link) return;
    try {
      if (navigator.clipboard?.writeText) {
        try {
          await navigator.clipboard.writeText(link);
          setNotice('Invitation link copied');
          return;
        } catch { /* Continue with the browser-compatible fallback. */ }
      }
      const temporary = document.createElement('textarea');
      temporary.value = link;
      temporary.setAttribute('readonly', '');
      temporary.style.position = 'fixed';
      temporary.style.opacity = '0';
      document.body.appendChild(temporary);
      temporary.select();
      const copied = document.execCommand('copy');
      temporary.remove();
      if (!copied) throw new Error('clipboard_unavailable');
      setNotice('Invitation link copied');
    } catch {
      setNotice('Could not copy invitation link');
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
  const appPageSize = 5;
  const appPages = Math.max(1, Math.ceil(apps.length / appPageSize));
  const visibleApps = apps.slice(appPage * appPageSize, (appPage + 1) * appPageSize);
  const historyPageSize = 10;
  const historyPages = Math.max(1, Math.ceil(historyEntries.length / historyPageSize));
  const visibleHistory = historyEntries.slice(historyPage * historyPageSize, (historyPage + 1) * historyPageSize);
  const pointsInviteLink = botUsername && user ? `https://t.me/${botUsername}?start=refp_${user.id}` : '';
  const timeInviteLink = botUsername && user ? `https://t.me/${botUsername}?start=reft_${user.id}` : '';
  const pointsReward = profile?.pointsReferralReward ?? 10;
  const timeReward = formatRewardTime(profile?.timeReferralRewardMinutes ?? 60);
  const pointsShareLink = pointsInviteLink ? `https://t.me/share/url?${new URLSearchParams({ url: pointsInviteLink, text: `Join the bot with my link; I get +${pointsReward} points after a successful referral.` })}` : '';
  const timeShareLink = timeInviteLink ? `https://t.me/share/url?${new URLSearchParams({ url: timeInviteLink, text: `Join the bot with my link; I get +${timeReward} of access after a successful referral.` })}` : '';
  const filteredServers = servers.filter((server) => !selectedServer || server.name === selectedServer).map((server) => ({
    ...server,
    numbers: server.numbers.filter((number) => number.number.toLowerCase().includes(query.trim().toLowerCase())),
  }));
  const visibleNumbers = filteredServers.reduce((total, server) => total + server.numbers.length, 0);

  return (
    <div className={`panel-shell ${view === 'dashboard' ? '' : 'panel-shell-scroll'}`} onClickCapture={(event) => {
      if ((event.target as HTMLElement).closest('button, a, [role="button"]')) playRobotSound('click');
    }}>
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
            <button type="button" className={`panel-all-number ${view === 'dashboard' && !selectedApp ? 'active' : ''}`} onClick={() => { setSelectedApp(null); setView('dashboard'); }}><LayoutGrid size={14} /> All Number</button>
            <button className="panel-identity panel-profile-link" onClick={() => setView(view === 'history' ? 'profile' : view === 'profile' ? 'dashboard' : 'profile')} aria-label={view === 'history' ? 'Back to profile' : view === 'profile' ? 'Back to numbers' : `Open profile for ${displayName(user)}`}>
              <span className="panel-avatar">{displayName(user).slice(0, 1).toUpperCase()}</span>
              <span className="panel-profile-copy"><strong>{view === 'history' ? 'Back to profile' : view === 'profile' ? 'Back to numbers' : 'Profile'}</strong><small>{view === 'dashboard' || view === 'apps' ? displayName(user) : 'Krishna Bot'}</small></span>
              {view === 'dashboard' || view === 'apps' ? <ChevronRight size={15} /> : <ArrowLeft size={15} />}
            </button>
            <div className="panel-balance"><Coins size={15} /><strong>{formatBalance(balance)}</strong><span>PTS</span></div>
          </div>
        </header>

        {view === 'apps' ? (
          <section key={`apps-${appPage}`} className="panel-card glass-card app-picker panel-page" aria-label="Choose an app for OTP">
            <div className="panel-card-heading">
              <div className="panel-card-title"><LayoutGrid size={17} /><h2>Get Number</h2></div>
              <span className="panel-count">{apps.length} apps</span>
            </div>
            <p className="panel-card-description">Choose an app to see matching OTP messages, or use All Number for the regular number pool.</p>
            <button type="button" className="all-number-card" onClick={() => { setSelectedApp(null); setView('dashboard'); }}>
              <span className="all-number-icon"><Wifi size={18} /></span>
              <span><strong>All Number</strong><small>Show OTPs across all apps</small></span>
              <ArrowRight size={17} />
            </button>
            <div className="app-picker-heading"><span>PINNED &amp; AVAILABLE APPS</span><small>{apps.length ? `${appPage + 1} / ${appPages}` : 'No apps'}</small></div>
            {apps.length ? <div className="app-picker-grid">
              {visibleApps.map((app, index) => <button type="button" className="app-picker-item" key={app.key} onClick={() => { setSelectedApp(app); setView('dashboard'); setQuery(''); }} style={{ animationDelay: `${index * 45}ms` }}>
                <span className="app-picker-icon"><Smartphone size={17} /></span>
                <span className="app-picker-copy"><strong>{app.name}</strong><small>{app.description || (app.pinned ? 'Pinned app · filtered OTPs' : 'App-specific OTP filter')}</small></span>
                {app.pinned && <span className="app-pin-badge">Pinned</span>}
                <ChevronRight size={15} />
              </button>)}
            </div> : <div className="panel-empty"><LayoutGrid size={25} /><strong>No apps configured</strong><span>You can still use All Number to open the full number pool.</span></div>}
            {appPages > 1 && <div className="app-pagination"><button type="button" disabled={appPage === 0} onClick={() => setAppPage((page) => Math.max(0, page - 1))}><ChevronLeft size={14} /> Previous</button><span>{appPage + 1} / {appPages}</span><button type="button" disabled={appPage >= appPages - 1} onClick={() => setAppPage((page) => Math.min(appPages - 1, page + 1))}>Next <ChevronRight size={14} /></button></div>}
          </section>
        ) : view === 'dashboard' ? (
          <section key={`dashboard-${selectedApp?.key ?? 'all'}`} className="panel-card glass-card panel-page panel-page-back" aria-label="Available phone numbers">
            <button type="button" className="corner-back-button" onClick={() => setView('apps')} title="Back to Get Number" aria-label="Back to Get Number"><ArrowLeft size={17} /></button>
            <div className="panel-card-heading">
              <div className="panel-card-title"><Wifi size={17} /><h2>{selectedApp ? `${selectedApp.name} Numbers` : 'Available Numbers'}</h2></div>
              <div className="number-heading-actions">{selectedApp && <button type="button" className="app-filter-chip" onClick={() => setView('apps')}>{selectedApp.name}<span>Change app</span></button>}<span className="panel-count">{scanProgress.running ? `${scanProgress.checked}/${scanProgress.total} checked · 20 workers` : `${visibleNumbers} ${visibleNumbers === 1 ? 'number' : 'numbers'}`}</span></div>
            </div>
            <p className="panel-card-description">{selectedApp ? `Tap a verified number to receive only messages matching ${selectedApp.name} app rules. 2 points are charged only for a matching OTP.` : 'Tap a verified number to open its live inbox. 2 points are charged only when a new OTP arrives.'}</p>
            {scanProgress.running && <div className="scan-progress" role="status"><span className="button-spinner" /> Checking with up to 20 workers · {scanProgress.checked} of {scanProgress.total}</div>}
            <label className="panel-search"><Search size={15} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search numbers" aria-label="Search numbers" /><kbd>/</kbd></label>

            {servers.length > 0 && <div className="server-picker" role="group" aria-label="Select a server">
              <button type="button" className={!selectedServer ? 'active' : ''} onClick={() => setSelectedServer(null)}><LayoutGrid size={13} /> All servers</button>
              {servers.map((server) => <button type="button" key={server.name} className={selectedServer === server.name ? 'active' : ''} onClick={() => { setSelectedServer(server.name); setQuery(''); }}><Wifi size={13} /> {server.name}</button>)}
            </div>}

            <div className="panel-list">
              {filteredServers.filter((server) => !query.trim() || server.numbers.length > 0).map((server, index) => (
                <section className="panel-server" key={`${server.name}-${index}`}>
                  <div className="panel-server-heading"><span className="server-live-dot" />{server.name}<span className="panel-server-count">{server.numbers.length} {server.numbers.length === 1 ? 'number' : 'numbers'}</span></div>
                  {server.numbers.length ? server.numbers.map((number) => (
                    <article className="ot-panel-row number-row" key={number.id}>
                      <div className="number-row-main">
                        <div className="number-row-icon"><Smartphone size={16} /></div>
                        <button className="number-row-copy" type="button" onClick={() => void handleCheckOtp(number)} disabled={busyNumber === number.id} title="Open live inbox" aria-label={`Open live inbox for ${number.number}`}>
                          <strong>{number.number}</strong><span>{server.name} · Verified · Tap to scan</span>
                        </button>
                        <button className="number-copy-icon" type="button" onClick={() => void copyNumber(number.number)} title="Copy phone number" aria-label={`Copy phone number ${number.number}`}><Copy size={13} /></button>
                      </div>
                      <button className="number-row-check" onClick={() => void handleCheckOtp(number)} disabled={busyNumber === number.id}>
                        {busyNumber === number.id ? <span className="button-spinner" /> : <MessageSquareText size={14} />}
                        <span>{busyNumber === number.id ? 'Opening…' : 'Check OTP'}</span>
                      </button>
                    </article>
                  )) : <div className="panel-empty-row"><Smartphone size={15} /><span>{scanProgress.running ? 'Checking for verified numbers…' : 'No verified numbers available'}</span></div>}
                </section>
              ))}
              {!servers.length && <div className="panel-empty"><Wifi size={29} /><strong>{scanProgress.running ? 'Checking number pool' : 'No numbers available'}</strong><span>{scanProgress.running ? 'Numbers will appear one by one after they pass the live check.' : 'Configured number pools will appear here.'}</span></div>}
              {servers.length > 0 && !scanProgress.running && scanProgress.total > 0 && visibleNumbers === 0 && <div className="panel-empty panel-search-empty"><Wifi size={25} /><strong>No verified online numbers</strong><span>The bot check did not find an available number right now.</span></div>}
              {servers.length > 0 && query.trim() && filteredServers.every((server) => server.numbers.length === 0) && <div className="panel-empty panel-search-empty"><Search size={25} /><strong>No matching numbers</strong><span>Try another search.</span></div>}
            </div>

            <div className="panel-card-foot"><span><ShieldCheck size={14} /> Protected by Telegram</span><span>2 points on first SMS</span></div>
          </section>
        ) : view === 'profile' ? (
          <section key="profile" className="panel-card glass-card profile-panel panel-page panel-page-back" aria-label="Telegram profile">
            <button type="button" className="corner-back-button" onClick={() => setView('dashboard')} title="Back to numbers" aria-label="Back to numbers"><ArrowLeft size={17} /></button>
            <div className="panel-card-heading">
              <div className="panel-card-title"><UserRound size={17} /><h2>My Profile</h2></div>
              <span className="profile-connected"><span className="server-live-dot" /> Connected</span>
            </div>
            <p className="panel-card-description">Your Telegram account, balance and referral activity.</p>
            <div className="profile-panel-user"><div className="profile-panel-avatar">{displayName(user).slice(0, 1).toUpperCase()}</div><div className="profile-user-copy"><span className="profile-user-kicker">TELEGRAM ACCOUNT</span><strong>{displayName(user)}</strong><span>{user?.username ? `@${user.username}` : 'Telegram account'}</span></div><span className="profile-user-verified"><ShieldCheck size={14} /> Verified</span></div>
            <div className="profile-panel-balance"><span><Coins size={15} /> Current balance</span><strong>{formatBalance(balance)} <small>PTS</small></strong><p>Synced from your Krishna Bot account.</p></div>
            <div className="profile-stat-grid">
              <div className="profile-stat"><span><Clock3 size={13} /> Access time</span><strong>{formatAccessRemaining(profile?.accessUntil ?? 0)}</strong></div>
              <div className="profile-stat"><span><UserRound size={13} /> Successful referrals</span><strong>{profile?.referralCount ?? 0}</strong></div>
            </div>
            <div className="profile-panel-detail"><span>Telegram user ID</span><button className="id-copy" onClick={() => void copyUserId()}>{user?.id}<Copy size={13} /></button></div>
            <div className="profile-panel-detail"><span>Authentication</span><span className="profile-verified"><ShieldCheck size={14} /> Verified</span></div>
            <div className="profile-panel-detail"><span>Invited by</span><strong>{profile?.referrerId ?? 'Direct / not recorded'}</strong></div>
            <div className="profile-panel-detail"><span>Referral status</span><strong>{profile?.referred ? 'Referred' : 'Not referred'}</strong></div>

            <div className="invite-section">
              <div className="invite-section-title"><span><ArrowUpRight size={14} /> Refer &amp; Earn</span><small>{profile?.referralCount ?? 0} successful</small></div>
              {!botUsername ? <div className="invite-loading"><span className="button-spinner" /> Preparing bot invitation links…</div> : <>
                <div className="invite-link-card"><div><strong>+{pointsReward} points · Points link</strong><span>{pointsInviteLink}</span></div><button type="button" onClick={() => void copyInviteLink(pointsInviteLink)} aria-label="Copy points invitation link"><Copy size={13} /></button><a href={pointsShareLink} target="_blank" rel="noreferrer" aria-label="Share points invitation link"><ArrowUpRight size={13} /></a></div>
                <div className="invite-link-card"><div><strong>+{timeReward} access · Time link</strong><span>{timeInviteLink}</span></div><button type="button" onClick={() => void copyInviteLink(timeInviteLink)} aria-label="Copy time invitation link"><Copy size={13} /></button><a href={timeShareLink} target="_blank" rel="noreferrer" aria-label="Share time invitation link"><ArrowUpRight size={13} /></a></div>
              </>}
              <p>Referral rewards follow the same verification rules as the Krishna Bot.</p>
            </div>

            <div className="profile-activity">
              <div className="invite-section-title"><span><Coins size={14} /> Recent balance activity</span></div>
              {profile?.balanceHistory.length ? profile.balanceHistory.slice(0, 5).map((entry, index) => <div className="balance-history-row" key={`${entry.at}-${index}`}><span>{entry.kind.replaceAll('_', ' ')}</span><strong className={entry.amount < 0 ? 'negative' : 'positive'}>{entry.amount > 0 ? '+' : ''}{formatBalance(entry.amount)} PTS</strong><small>{entry.balanceAfter} after</small></div>) : <p className="profile-no-activity">No balance activity recorded yet.</p>}
            </div>
            <div className="profile-actions">
              <button className="profile-history-button" onClick={() => setView('history')}><HistoryIcon size={15} /><span>Open OTP number history</span><ChevronRight size={15} /></button>
              <button className="panel-signout" onClick={() => void signOut()}><LogOut size={15} /><span>Sign out of panel</span><ArrowUpRight size={14} /></button>
            </div>
            <div className="panel-card-foot"><span><ShieldCheck size={14} /> Secure Telegram-linked access</span><span>Krishna Bot</span></div>
          </section>
        ) : (
          <section key="history" className="panel-card glass-card history-panel panel-page panel-page-back" aria-label="OTP number history">
            <button type="button" className="corner-back-button" onClick={() => setView('profile')} title="Back to profile" aria-label="Back to profile"><ArrowLeft size={17} /></button>
            <div className="panel-card-heading">
              <div className="panel-card-title"><HistoryIcon size={17} /><h2>OTP Number History</h2></div>
              <span className="panel-count">{historyEntries.length} records</span>
            </div>
            <p className="panel-card-description">Delivered OTPs with the phone number, service and received time.</p>
            {historyLoading && <div className="invite-loading"><span className="button-spinner" /> Loading your history…</div>}
            {historyError && <div className="history-error" role="alert">{historyError}</div>}
            {!historyLoading && !historyError && visibleHistory.length === 0 && <div className="panel-empty history-empty"><HistoryIcon size={26} /><strong>No OTP history yet</strong><span>Successfully received OTPs will appear here with their number.</span></div>}
            <div className="history-list">
              {visibleHistory.map((entry, index) => <article className="history-entry" key={entry.event_id ?? `${entry.number}-${entry.received_at}-${index}`}>
                <div className="history-entry-head"><div><strong>{entry.number}</strong><span>{entry.service}</span></div><button type="button" className="history-copy-number" onClick={() => void copyNumber(entry.number)} aria-label={`Copy phone number ${entry.number}`}><Copy size={12} /></button></div>
                <div className="history-entry-foot"><time>{formatHistoryDate(entry.received_at)}</time>{entry.otp ? <button type="button" className="history-otp-copy" onClick={() => void copyOtp(entry.otp)}><span>OTP <code>{entry.otp}</code></span><Copy size={12} /></button> : <span className="history-otp-missing">OTP unavailable (older history)</span>}</div>
              </article>)}
            </div>
            {historyEntries.length > historyPageSize && <div className="history-pagination"><button type="button" onClick={() => setHistoryPage((page) => Math.max(0, page - 1))} disabled={historyPage === 0}><ArrowLeft size={13} /> Previous</button><span>{historyPage + 1} / {historyPages}</span><button type="button" onClick={() => setHistoryPage((page) => Math.min(historyPages - 1, page + 1))} disabled={historyPage >= historyPages - 1}>Next <ChevronRight size={13} /></button></div>}
            <div className="panel-card-foot"><span><ShieldCheck size={14} /> Private to your Telegram account</span><span>Latest 1,000 records</span></div>
          </section>
        )}

        <footer className="panel-footer"><span className="panel-footer-brand">KRISHNA BOT</span><span>Secure OTP control panel · Telegram linked</span></footer>
      </main>
      {notice && <div className="toast"><Check size={15} /> {notice}</div>}
      {dialog && <MessageModal dialog={dialog} remainingSeconds={remainingSeconds} cancelConfirm={cancelConfirm} canNextNumber={servers.flatMap((section) => section.numbers).some((number) => number.id !== dialog.deviceId)} onClose={requestCancelSession} onCancelConfirm={() => setCancelConfirm(false)} onConfirmCancel={confirmCancelSession} onCopyOtp={(otp) => void copyOtp(otp)} onCopyNumber={(number) => void copyNumber(number)} onNextNumber={handleNextNumber} onLoadPreviousSms={() => void handleLoadPreviousSms()} />}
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

function MessageModal({ dialog, remainingSeconds, cancelConfirm, canNextNumber, onClose, onCancelConfirm, onConfirmCancel, onCopyOtp, onCopyNumber, onNextNumber, onLoadPreviousSms }: { dialog: MessageDialog; remainingSeconds: number; cancelConfirm: boolean; canNextNumber: boolean; onClose: () => void; onCancelConfirm: () => void; onConfirmCancel: () => void; onCopyOtp: (otp: string) => void; onCopyNumber: (number: string) => void; onNextNumber: () => void; onLoadPreviousSms: () => void }) {
  return <div className="modal-backdrop" role="presentation">
    <section className="message-modal glass-card" role="dialog" aria-modal="true" aria-labelledby="message-title">
      <header className="modal-header"><div><div className="eyebrow"><span className="eyebrow-line" /> SMS MESSAGE BOX</div><div className="modal-number-line"><h2 id="message-title">{dialog.number}</h2><button type="button" className="modal-copy-number" onClick={() => onCopyNumber(dialog.number)} aria-label={`Copy phone number ${dialog.number}`}><Copy size={12} /> Copy</button></div><span className="modal-server"><Smartphone size={13} /> {dialog.server}</span></div><button className="icon-button modal-close" aria-label="Back to number list" onClick={onClose}><ArrowLeft size={17} /></button></header>
      <div className="modal-cost-row"><span>{dialog.state === 'loading' ? <><span className="live-scan-dot" /> Starting live scan now</> : dialog.liveToken ? <><span className="live-scan-dot" /> Live scan · checking every second</> : <>Live scan ended</>}</span><span className={`charge-chip ${dialog.liveToken && !dialog.charged ? 'charge-waiting' : ''}`}><Coins className={dialog.liveToken && !dialog.charged ? 'coin-spin' : ''} size={13} /> {dialog.charged ? '2 points charged' : dialog.state === 'error' ? 'No points deducted' : '2 points on first SMS'}</span></div>
      {(dialog.state === 'loading' || dialog.state === 'success') && dialog.expiresAt && <div className="session-timer" role="timer" aria-label={`Session time remaining ${formatTimer(remainingSeconds)}`}><span>{dialog.state === 'loading' ? 'SCAN STARTED · TIME LEFT' : dialog.liveToken ? 'SESSION TIME LEFT' : 'SESSION ENDED'}</span><strong>{formatTimer(remainingSeconds)}</strong><small>{dialog.state === 'loading' ? 'Connecting to inbox; live scanning starts immediately' : dialog.liveToken ? 'This inbox stays open while it scans' : 'The five-minute scan is complete'}</small></div>}
      <div className="message-list">
        {dialog.state === 'loading' && <div className="message-state"><span className="button-spinner" /><strong>Checking inbox…</strong><span>Retrieving messages for this number.</span></div>}
        {dialog.state === 'error' && <div className="message-state error-state"><div className="message-state-icon"><Activity size={18} /></div><strong>Inbox not available</strong><span>{dialog.explanation}</span></div>}
        {dialog.refreshError && <div className="refresh-warning" role="status">{dialog.refreshError}</div>}
        {dialog.state === 'success' && dialog.messages.length === 0 && <div className="message-state"><div className="message-state-icon"><ArrowDownLeft size={18} /></div><strong>No messages yet</strong><span>{dialog.liveToken ? 'Waiting for a new SMS. No points are deducted until one arrives.' : 'The five-minute session ended. Open a number again to start a new scan.'}</span></div>}
        {dialog.state === 'success' && dialog.messages.length > 0 && <>
          <div className="message-count"><span>{dialog.messages.length} {dialog.messages.length === 1 ? 'message' : 'messages'}</span><span>Updated {dialog.checkedAt ? new Date(dialog.checkedAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : 'just now'}</span></div>
          {dialog.messages.map((message) => <article className="sms-card" key={message.id}><div className="sms-head"><span className="sms-sender">{message.sender || 'Message'}</span><div className="sms-actions"><time>{message.receivedAt ? new Date(message.receivedAt).toLocaleString() : 'Time unavailable'}</time>{message.otp && <button className="copy-otp-button" type="button" onClick={() => onCopyOtp(message.otp!)} aria-label={`Copy OTP code ${message.otp}`}><Copy size={12} /> Copy OTP</button>}</div></div><p>{message.text}</p></article>)}
        </>}
        {dialog.previousSmsError && <div className="refresh-warning" role="alert">{dialog.previousSmsError}</div>}
        {dialog.previousSms && <article className="sms-card previous-sms-card"><div className="recent-sms-label"><Clock3 size={12} /> Previous SMS · within 2 minutes</div><div className="sms-head"><span className="sms-sender">{dialog.previousSms.sender || 'Message'}</span><div className="sms-actions"><time>{dialog.previousSms.receivedAt ? new Date(dialog.previousSms.receivedAt).toLocaleString() : 'Time unavailable'}</time>{dialog.previousSms.otp && <button className="copy-otp-button" type="button" onClick={() => onCopyOtp(dialog.previousSms!.otp!)} aria-label={`Copy OTP code ${dialog.previousSms!.otp}`}><Copy size={12} /> Copy OTP</button>}</div></div><p>{dialog.previousSms.text}</p></article>}
      </div>
      <footer className="modal-footer"><span><ShieldCheck size={13} /> Selected inbox stays open until you cancel or time ends</span><div className="modal-footer-actions">{dialog.liveToken && dialog.state === 'success' && <button type="button" className="modal-previous-sms" disabled={dialog.previousSmsLoading || dialog.previousSmsLoaded} onClick={onLoadPreviousSms}><Clock3 size={12} /> {dialog.previousSmsLoading ? 'Checking…' : dialog.previousSmsLoaded ? 'Checked' : 'Previous 2 min'}</button>}{dialog.liveToken && <button type="button" className="modal-next-number" disabled={!canNextNumber || dialog.state === 'loading'} onClick={onNextNumber}><RefreshCw size={12} /> Next Number</button>}<button className="modal-done" onClick={onClose}><ArrowLeft size={12} /> Back to number list</button></div></footer>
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
