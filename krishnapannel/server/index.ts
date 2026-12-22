import 'dotenv/config';
import express, { type NextFunction, type Request, type Response } from 'express';
import { createServer as createHttpServer } from 'node:http';
import { resolve } from 'node:path';
import { createServer as createViteServer } from 'vite';
import { listApps, readAppRecord, rulesFromApp } from './apps.js';
import { chargeCheckOtp, CHECK_OTP_COST, readCheckOtpBalance } from './balance.js';
import { listServerSections, resolveDevice } from './catalogue.js';
import { freshSharedScans, recordSharedScan } from './shared-scan.js';
import { getBotDatabase } from './db.js';
import { appendOtpHistory, buildOtpHistoryEntries, normalizeOtpHistory } from './history.js';
import { createLiveCheckToken, LIVE_CHECK_TTL_SECONDS, readLiveCheckClaims } from './live-check.js';
import { fetchFirebaseMessages, fingerprintMessageId, messagesForCustomApp, messagesJustBeforeCheckStart, messagesSinceCheckStart } from './messages.js';
import { validateDeviceForSelection } from './validation.js';
import {
  clearSessionCookie,
  decodeSession,
  encodeSession,
  readCookie,
  SESSION_COOKIE,
  setSessionCookie,
  verifyTelegramPayload,
  verifyTelegramWebAppInitData,
  type PanelSession,
} from './telegram.js';

const app = express();
const httpServer = createHttpServer(app);
const token = () => process.env.TELEGRAM_BOT_TOKEN?.trim() || process.env.BOT_TOKEN?.trim() || '';
let cachedBotUsername = '';
let botUsernameExpiry = 0;

app.disable('x-powered-by');
app.use(express.json({ limit: '20kb', type: 'application/json' }));
app.use(express.urlencoded({ extended: false, limit: '20kb' }));

function apiError(res: Response, status: number, code: string, extra: Record<string, unknown> = {}) {
  return res.status(status).json({ error: code, ...extra });
}

function sessionFor(req: Request): PanelSession | null {
  return decodeSession(readCookie(req, SESSION_COOKIE), token());
}

function requireLogin(req: Request, res: Response, next: NextFunction) {
  const principal = sessionFor(req);
  if (!principal) return apiError(res, 401, 'login_required');
  res.locals.principal = principal;
  return next();
}

function requireSameSiteJson(req: Request, res: Response, next: NextFunction) {
  if (!req.is('application/json')) return apiError(res, 415, 'json_required');
  const fetchSite = req.get('sec-fetch-site');
  if (fetchSite === 'cross-site') return apiError(res, 403, 'cross_site_request');
  return next();
}

function numericBalance(value: unknown): number {
  const amount = typeof value === 'number' ? value : Number(value ?? 0);
  return Number.isFinite(amount) ? Math.max(0, Math.trunc(amount)) : 0;
}

function finiteNumber(value: unknown): number {
  const amount = typeof value === 'number' ? value : Number(value ?? 0);
  return Number.isFinite(amount) ? amount : 0;
}

async function telegramUsername(): Promise<string> {
  if (!token()) throw new Error('Telegram integration is not configured');
  if (cachedBotUsername && Date.now() < botUsernameExpiry) return cachedBotUsername;
  const response = await fetch(`https://api.telegram.org/bot${token()}/getMe`, {
    signal: AbortSignal.timeout(6_000),
    headers: { accept: 'application/json' },
  });
  if (!response.ok) throw new Error('Telegram bot lookup failed');
  const result = await response.json() as { ok?: boolean; result?: { username?: string } };
  const username = result.ok && typeof result.result?.username === 'string'
    ? result.result.username.replace(/^@/, '') : '';
  if (!/^[a-zA-Z0-9_]{5,32}$/.test(username)) throw new Error('Telegram bot username unavailable');
  cachedBotUsername = username;
  botUsernameExpiry = Date.now() + 5 * 60_000;
  return username;
}

app.get('/api/health', (_req, res) => res.json({ ok: true, app: 'Krishna OTP Panel' }));

app.get('/api/auth/config', async (_req, res) => {
  try {
    return res.json({ botUsername: await telegramUsername() });
  } catch {
    return apiError(res, 503, 'telegram_login_unavailable');
  }
});

app.post('/api/auth/telegram', requireSameSiteJson, (req, res) => {
  const botToken = token();
  if (!botToken) return apiError(res, 503, 'telegram_login_unavailable');
  const principal = verifyTelegramPayload(req.body as Record<string, unknown>, botToken);
  if (!principal) return apiError(res, 401, 'telegram_signature_invalid_or_expired');
  setSessionCookie(res, encodeSession(principal, botToken));
  return res.json({ ok: true });
});

app.post('/api/auth/webapp', requireSameSiteJson, (req, res) => {
  const botToken = token();
  if (!botToken) return apiError(res, 503, 'telegram_login_unavailable');
  const initData = typeof req.body?.initData === 'string' ? req.body.initData : '';
  const principal = verifyTelegramWebAppInitData(initData, botToken);
  if (!principal) return apiError(res, 401, 'telegram_webapp_signature_invalid_or_expired');
  setSessionCookie(res, encodeSession(principal, botToken));
  return res.json({ ok: true });
});

app.post('/api/auth/logout', requireSameSiteJson, (_req, res) => {
  clearSessionCookie(res);
  return res.json({ ok: true });
});

app.get('/api/me', requireLogin, async (_req, res) => {
  const principal = res.locals.principal as PanelSession;
  try {
    const db = await getBotDatabase();
    const users = db.collection<{ _id: string } & Record<string, unknown>>('users');
    const settings = db.collection<{ _id: string; data?: Record<string, unknown> }>('settings');
    const [document, settingsDocument] = await Promise.all([
      users.findOne({ _id: 'referral_data' }, { projection: { [`data.users.${principal.id}`]: 1 } }),
      settings.findOne({ _id: 'bot_settings' }, { projection: { data: 1 } }),
    ]);
    const data = document?.data as Record<string, unknown> | undefined;
    const profiles = data?.users as Record<string, unknown> | undefined;
    const record = profiles?.[principal.id] as Record<string, unknown> | undefined;
    if (!record || typeof record !== 'object') return apiError(res, 404, 'bot_account_missing');
    const settingsData = settingsDocument?.data ?? {};
    const rawTimeValue = settingsData.ref_bonus_time_minutes !== undefined
      ? Number(settingsData.ref_bonus_time_minutes)
      : Number(settingsData.ref_bonus_time_hours ?? 1) * 60;
    const configuredTimeMinutes = Number.isFinite(rawTimeValue) ? Math.trunc(rawTimeValue) : 60;
    const referralTimeRewardMinutes = Math.min(43_200, Math.max(1, configuredTimeMinutes));
    const rawPoints = Number(settingsData.ref_bonus_balance ?? 10);
    const pointsReferralReward = Number.isFinite(rawPoints) ? Math.max(0, Math.trunc(rawPoints)) : 10;
    return res.json({
      user: {
        id: principal.id,
        firstName: principal.firstName,
        lastName: principal.lastName,
        username: principal.username,
      },
      balance: numericBalance(record.balance),
      profile: {
        accessUntil: Math.max(0, finiteNumber(record.referral_access_until)),
        referralCount: numericBalance(record.refs),
        referrerId: typeof record.referrer_id === 'string' || typeof record.referrer_id === 'number'
          ? String(record.referrer_id) : null,
        referred: record.referred === true,
        referralRewarded: record.referral_rewarded === true,
        referralRewardMode: record.referral_reward_mode === 'time' ? 'time'
          : record.referral_reward_mode === 'points' ? 'points' : null,
        referralRewardBalance: numericBalance(record.referral_reward_balance),
        referralRewardDurationMinutes: numericBalance(record.referral_reward_duration_minutes),
        pointsReferralReward,
        timeReferralRewardMinutes: referralTimeRewardMinutes,
        balanceHistory: Array.isArray(record.balance_ledger)
          ? record.balance_ledger.slice(-8).reverse().flatMap((entry: unknown) => {
            if (!entry || typeof entry !== 'object' || Array.isArray(entry)) return [];
            const item = entry as Record<string, unknown>;
            return [{
              kind: typeof item.kind === 'string' ? item.kind.slice(0, 40) : 'event',
              amount: finiteNumber(item.amount),
              balanceAfter: numericBalance(item.balance_after),
              note: typeof item.note === 'string' ? item.note.slice(0, 120) : '',
              at: Math.max(0, finiteNumber(item.at)),
            }];
          })
          : [],
      },
    });
  } catch {
    return apiError(res, 503, 'balance_service_unavailable');
  }
});

app.get('/api/otp-history', requireLogin, async (_req, res) => {
  const principal = res.locals.principal as PanelSession;
  try {
    const db = await getBotDatabase();
    const history = await db.collection<{ _id: string; data?: unknown }>('user_number_history')
      .findOne({ _id: principal.id }, { projection: { data: 1 } });
    return res.json({ entries: normalizeOtpHistory(history?.data) });
  } catch {
    return apiError(res, 503, 'otp_history_unavailable');
  }
});

app.get('/api/apps', requireLogin, async (_req, res) => {
  const principal = res.locals.principal as PanelSession;
  try {
    const db = await getBotDatabase();
    return res.json({ apps: await listApps(db, principal.id) });
  } catch {
    return apiError(res, 503, 'app_catalog_unavailable');
  }
});

app.get('/api/servers', requireLogin, async (_req, res) => {
  const principal = res.locals.principal as PanelSession;
  try {
    const db = await getBotDatabase();
    const servers = await listServerSections(db, principal.id);
    const candidateIds = servers.flatMap((section) => section.numbers.map((number) => number.id));
    const sharedMarks = await freshSharedScans(db, candidateIds);
    return res.json({ servers: servers.map((section) => ({
      ...section,
      numbers: section.numbers.map((number) => {
        const sharedVerifiedAt = sharedMarks.get(number.id);
        return sharedVerifiedAt ? { ...number, sharedVerified: true, sharedVerifiedAt } : number;
      }),
    })) });
  } catch {
    return apiError(res, 503, 'server_pool_unavailable');
  }
});

app.post('/api/verify-number', requireSameSiteJson, requireLogin, async (req, res) => {
  const principal = res.locals.principal as PanelSession;
  const deviceId = typeof req.body?.deviceId === 'string' ? req.body.deviceId : '';
  if (!deviceId || deviceId.length > 64) return apiError(res, 400, 'invalid_number_request');

  try {
    const db = await getBotDatabase();
    const device = await resolveDevice(db, principal.id, deviceId);
    if (!device) return res.json({ available: false });
    const available = await validateDeviceForSelection(device.url, device.key);
    if (available) await recordSharedScan(db, device.id);
    return res.json({ available });
  } catch {
    return res.json({ available: false });
  }
});

app.post('/api/check-otp', requireSameSiteJson, requireLogin, async (req, res) => {
  const principal = res.locals.principal as PanelSession;
  const deviceId = typeof req.body?.deviceId === 'string' ? req.body.deviceId : '';
  const actionId = typeof req.body?.actionId === 'string' ? req.body.actionId : '';
  const appKey = typeof req.body?.appKey === 'string' ? req.body.appKey : undefined;
  if (!deviceId || deviceId.length > 64 || !/^[0-9a-f-]{36}$/i.test(actionId)) {
    return apiError(res, 400, 'invalid_check_request');
  }
  if (req.body?.appKey !== undefined && (typeof req.body.appKey !== 'string'
    || !req.body.appKey.trim() || req.body.appKey.length > 100)) {
    return apiError(res, 400, 'invalid_app_selection');
  }

  try {
    const db = await getBotDatabase();
    const appRecord = appKey ? await readAppRecord(db, appKey) : null;
    if (appKey && appRecord === null) return apiError(res, 404, 'app_unavailable');
    const device = await resolveDevice(db, principal.id, deviceId);
    if (!device) return apiError(res, 404, 'number_unavailable');

    const users = db.collection<{ _id: string } & Record<string, unknown>>('users');
    const account = await readCheckOtpBalance(users, principal.id);
    if (account.status === 'user_missing') return apiError(res, 404, 'bot_account_missing');
    if (account.balance < CHECK_OTP_COST) {
      return apiError(res, 402, 'insufficient_balance', { balance: account.balance, cost: CHECK_OTP_COST });
    }

    const startedAtMs = Date.now();
    let baselineMessages;
    try {
      baselineMessages = await fetchFirebaseMessages(device.url, device.key);
    } catch {
      return apiError(res, 502, 'sms_feed_unavailable', { balance: account.balance, chargeApplied: false });
    }

    const session = {
      actionId,
      startedAtMs,
      baselineHashes: baselineMessages.map((message) => fingerprintMessageId(message.id)),
      ...(appKey ? { appKey } : {}),
    };
    return res.json({
      number: device.number,
      server: device.server,
      messages: [],
      balance: account.balance,
      charged: false,
      liveToken: createLiveCheckToken(token(), principal.id, device.id, session),
      checkedAt: new Date(startedAtMs).toISOString(),
      expiresAt: startedAtMs + LIVE_CHECK_TTL_SECONDS * 1000,
    });
  } catch {
    return apiError(res, 503, 'check_service_unavailable');
  }
});

app.post('/api/refresh-otp', requireSameSiteJson, requireLogin, async (req, res) => {
  const principal = res.locals.principal as PanelSession;
  const deviceId = typeof req.body?.deviceId === 'string' ? req.body.deviceId : '';
  const liveToken = req.body?.liveToken;
  if (!deviceId || deviceId.length > 64) return apiError(res, 400, 'invalid_refresh_request');
  const claims = readLiveCheckClaims(liveToken, token(), principal.id, deviceId);
  if (!claims) return apiError(res, 410, 'live_check_expired');

  try {
    const db = await getBotDatabase();
    const device = await resolveDevice(db, principal.id, deviceId);
    if (!device) return apiError(res, 404, 'number_unavailable');
    const feed = await fetchFirebaseMessages(device.url, device.key);
    let messages = messagesSinceCheckStart(feed, claims.baselineHashes, claims.startedAtMs, !claims.appKey);
    if (claims.appKey) {
      const appRecord = await readAppRecord(db, claims.appKey);
      if (appRecord === null) return apiError(res, 410, 'selected_app_unavailable');
      messages = messagesForCustomApp(messages, rulesFromApp(appRecord));
    }
    const otpMessages = messages.filter((message) => Boolean(message.otp));

    let balance: number | undefined;
    let charged: boolean | undefined;
    if (otpMessages.length) {
      const charge = await chargeCheckOtp(db.collection<{ _id: string } & Record<string, unknown>>('users'), {
        userId: principal.id,
        actionId: claims.actionId,
        number: device.number,
        nowSeconds: Math.floor(Date.now() / 1000),
      });
      if (charge.status === 'user_missing') return apiError(res, 404, 'bot_account_missing');
      if (charge.status === 'insufficient') {
        return apiError(res, 402, 'insufficient_balance', { balance: charge.balance, cost: CHECK_OTP_COST });
      }
      balance = charge.balance;
      charged = charge.status === 'charged' || charge.status === 'duplicate';
      try {
        const entries = buildOtpHistoryEntries(device.number, claims.appKey ?? device.server, claims.actionId, otpMessages);
        await appendOtpHistory(db, principal.id, entries);
      } catch (error) {
        const name = error instanceof Error ? error.name : 'UnknownError';
        console.error(`OTP history write failed (${name})`);
      }
    }

    const session = {
      actionId: claims.actionId,
      startedAtMs: claims.startedAtMs,
      baselineHashes: claims.baselineHashes,
      ...(claims.appKey ? { appKey: claims.appKey } : {}),
    };
    return res.json({
      messages,
      ...(balance !== undefined ? { balance } : {}),
      ...(charged !== undefined ? { charged } : {}),
      liveToken: createLiveCheckToken(token(), principal.id, device.id, session),
      checkedAt: new Date().toISOString(),
      expiresAt: claims.expiresAt * 1000,
    });
  } catch {
    return apiError(res, 502, 'sms_feed_unavailable');
  }
});

app.post('/api/recent-sms', requireSameSiteJson, requireLogin, async (req, res) => {
  const principal = res.locals.principal as PanelSession;
  const deviceId = typeof req.body?.deviceId === 'string' ? req.body.deviceId : '';
  const liveToken = req.body?.liveToken;
  if (!deviceId || deviceId.length > 64) return apiError(res, 400, 'invalid_recent_sms_request');
  const claims = readLiveCheckClaims(liveToken, token(), principal.id, deviceId);
  if (!claims) return apiError(res, 410, 'live_check_expired');

  try {
    const db = await getBotDatabase();
    const device = await resolveDevice(db, principal.id, deviceId);
    if (!device) return apiError(res, 404, 'number_unavailable');
    let previous = messagesJustBeforeCheckStart(await fetchFirebaseMessages(device.url, device.key), claims.startedAtMs);
    if (claims.appKey) {
      const appRecord = await readAppRecord(db, claims.appKey);
      if (appRecord === null) return apiError(res, 410, 'selected_app_unavailable');
      previous = messagesForCustomApp(previous, rulesFromApp(appRecord));
    } else {
      previous = previous.filter((message) => Boolean(message.otp));
    }
    return res.json({ message: previous[0] ?? null, windowSeconds: 120, charged: false });
  } catch {
    return apiError(res, 502, 'recent_sms_unavailable');
  }
});

app.use('/api', (_req, res) => apiError(res, 404, 'api_route_not_found'));

const isProduction = process.env.NODE_ENV === 'production';
if (isProduction) {
  const staticRoot = resolve(process.cwd(), 'dist/client');
  app.use(express.static(staticRoot, { index: false, maxAge: '1h' }));
  app.get(/^(?!\/api(?:\/|$)).*/, (_req, res) => res.sendFile(resolve(staticRoot, 'index.html')));
} else {
  const vite = await createViteServer({
    configFile: resolve(process.cwd(), 'vite.config.ts'),
    server: { middlewareMode: true, hmr: { server: httpServer } },
    appType: 'spa',
  });
  app.use(vite.middlewares);
}

app.use((error: unknown, _req: Request, res: Response, _next: NextFunction) => {
  const name = error instanceof Error ? error.name : 'UnknownError';
  console.error(`Request failed (${name})`);
  if (!res.headersSent) apiError(res, 500, 'internal_error');
});

const port = Number(process.env.PORT || 3000);
httpServer.listen(port, '0.0.0.0', () => {
  console.log(`Krishna OTP Panel listening on port ${port}`);
});
