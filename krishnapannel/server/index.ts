import 'dotenv/config';
import express, { type NextFunction, type Request, type Response } from 'express';
import { createServer as createHttpServer } from 'node:http';
import { resolve } from 'node:path';
import { createServer as createViteServer } from 'vite';
import { chargeCheckOtp } from './balance.js';
import { listServerSections, resolveDevice } from './catalogue.js';
import { getBotDatabase } from './db.js';
import { createLiveCheckToken, verifyLiveCheckToken } from './live-check.js';
import { fetchFirebaseMessages } from './messages.js';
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
    const document = await users.findOne(
      { _id: 'referral_data' },
      { projection: { [`data.users.${principal.id}`]: 1 } },
    );
    const data = document?.data as Record<string, unknown> | undefined;
    const profiles = data?.users as Record<string, unknown> | undefined;
    const record = profiles?.[principal.id] as Record<string, unknown> | undefined;
    if (!record || typeof record !== 'object') return apiError(res, 404, 'bot_account_missing');
    return res.json({
      user: {
        id: principal.id,
        firstName: principal.firstName,
        lastName: principal.lastName,
        username: principal.username,
      },
      balance: numericBalance(record.balance),
    });
  } catch {
    return apiError(res, 503, 'balance_service_unavailable');
  }
});

app.get('/api/servers', requireLogin, async (_req, res) => {
  const principal = res.locals.principal as PanelSession;
  try {
    const db = await getBotDatabase();
    return res.json({ servers: await listServerSections(db, principal.id) });
  } catch {
    return apiError(res, 503, 'server_pool_unavailable');
  }
});

app.post('/api/check-otp', requireSameSiteJson, requireLogin, async (req, res) => {
  const principal = res.locals.principal as PanelSession;
  const deviceId = typeof req.body?.deviceId === 'string' ? req.body.deviceId : '';
  const actionId = typeof req.body?.actionId === 'string' ? req.body.actionId : '';
  if (!deviceId || deviceId.length > 64 || !/^[0-9a-f-]{36}$/i.test(actionId)) {
    return apiError(res, 400, 'invalid_check_request');
  }

  try {
    const db = await getBotDatabase();
    const device = await resolveDevice(db, principal.id, deviceId);
    if (!device) return apiError(res, 404, 'number_unavailable');

    const charge = await chargeCheckOtp(db.collection<{ _id: string } & Record<string, unknown>>('users'), {
      userId: principal.id,
      actionId,
      number: device.number,
      nowSeconds: Math.floor(Date.now() / 1000),
    });
    if (charge.status === 'user_missing') return apiError(res, 404, 'bot_account_missing');
    if (charge.status === 'insufficient') {
      return apiError(res, 402, 'insufficient_balance', { balance: charge.balance, cost: 2 });
    }

    try {
      const messages = await fetchFirebaseMessages(device.url, device.key);
      return res.json({
        number: device.number,
        server: device.server,
        messages,
        balance: charge.balance,
        chargeApplied: charge.status === 'charged',
        duplicateAction: charge.status === 'duplicate',
        liveToken: createLiveCheckToken(token(), principal.id, device.id),
        checkedAt: new Date().toISOString(),
      });
    } catch {
      return apiError(res, 502, 'sms_feed_unavailable', {
        balance: charge.balance,
        chargeApplied: charge.status === 'charged',
        duplicateAction: charge.status === 'duplicate',
      });
    }
  } catch {
    return apiError(res, 503, 'check_service_unavailable');
  }
});

app.post('/api/refresh-otp', requireSameSiteJson, requireLogin, async (req, res) => {
  const principal = res.locals.principal as PanelSession;
  const deviceId = typeof req.body?.deviceId === 'string' ? req.body.deviceId : '';
  const liveToken = req.body?.liveToken;
  if (!deviceId || deviceId.length > 64) return apiError(res, 400, 'invalid_refresh_request');
  if (!verifyLiveCheckToken(liveToken, token(), principal.id, deviceId)) {
    return apiError(res, 410, 'live_check_expired');
  }

  try {
    const db = await getBotDatabase();
    const device = await resolveDevice(db, principal.id, deviceId);
    if (!device) return apiError(res, 404, 'number_unavailable');
    const messages = await fetchFirebaseMessages(device.url, device.key);
    return res.json({
      messages,
      liveToken: createLiveCheckToken(token(), principal.id, device.id),
      checkedAt: new Date().toISOString(),
    });
  } catch {
    return apiError(res, 502, 'sms_feed_unavailable');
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
