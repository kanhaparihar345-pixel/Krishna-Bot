import { createHash, createHmac, timingSafeEqual } from 'node:crypto';
import type { Request, Response } from 'express';

export const SESSION_COOKIE = 'krishna_panel_session';
export const SESSION_SECONDS = 12 * 60 * 60;
const AUTH_MAX_AGE_SECONDS = 10 * 60;

type TelegramPayload = Record<string, unknown>;

export interface TelegramPrincipal {
  id: string;
  firstName: string;
  lastName: string;
  username: string;
  photoUrl: string;
}

export interface PanelSession extends TelegramPrincipal {
  exp: number;
}

function scalarString(value: unknown): string | null {
  if (typeof value === 'string' || typeof value === 'number') return String(value);
  return null;
}

function constantTimeHexEqual(a: string, b: string): boolean {
  if (!/^[a-f0-9]{64}$/i.test(a) || !/^[a-f0-9]{64}$/i.test(b)) return false;
  return timingSafeEqual(Buffer.from(a, 'hex'), Buffer.from(b, 'hex'));
}

export function verifyTelegramPayload(
  payload: TelegramPayload,
  botToken: string,
  nowSeconds = Math.floor(Date.now() / 1000),
): TelegramPrincipal | null {
  if (!botToken || !payload || typeof payload !== 'object') return null;
  const hash = scalarString(payload.hash);
  if (!hash || !/^[a-f0-9]{64}$/i.test(hash)) return null;

  const fields = Object.entries(payload)
    .filter(([key, value]) => key !== 'hash' && scalarString(value) !== null)
    .map(([key, value]) => `${key}=${scalarString(value)}`)
    .sort((a, b) => a.slice(0, a.indexOf('=')).localeCompare(b.slice(0, b.indexOf('='))));
  const secretKey = createHash('sha256').update(botToken).digest();
  const expected = createHmac('sha256', secretKey).update(fields.join('\n')).digest('hex');
  if (!constantTimeHexEqual(expected, hash)) return null;

  const id = scalarString(payload.id) ?? '';
  const authDate = Number(scalarString(payload.auth_date));
  if (!/^\d{1,20}$/.test(id) || !Number.isFinite(authDate)) return null;
  if (authDate > nowSeconds + 60 || nowSeconds - authDate > AUTH_MAX_AGE_SECONDS) return null;

  return {
    id,
    firstName: (scalarString(payload.first_name) ?? '').slice(0, 100),
    lastName: (scalarString(payload.last_name) ?? '').slice(0, 100),
    username: (scalarString(payload.username) ?? '').slice(0, 64),
    photoUrl: (scalarString(payload.photo_url) ?? '').slice(0, 1000),
  };
}

export function verifyTelegramWebAppInitData(
  initData: string,
  botToken: string,
  nowSeconds = Math.floor(Date.now() / 1000),
): TelegramPrincipal | null {
  if (!botToken || typeof initData !== 'string' || !initData || initData.length > 8192) return null;

  const params = new URLSearchParams(initData);
  const entries = [...params.entries()];
  if (!entries.length || new Set(entries.map(([key]) => key)).size !== entries.length) return null;

  const hash = params.get('hash') ?? '';
  const authDateText = params.get('auth_date') ?? '';
  const userText = params.get('user') ?? '';
  if (!/^\d{1,15}$/.test(authDateText) || !userText) return null;

  const fields = entries
    .filter(([key]) => key !== 'hash')
    .sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)
    .map(([key, value]) => `${key}=${value}`)
    .join('\n');
  const secretKey = createHmac('sha256', 'WebAppData').update(botToken).digest();
  const expected = createHmac('sha256', secretKey).update(fields).digest('hex');
  if (!constantTimeHexEqual(expected, hash)) return null;

  const authDate = Number(authDateText);
  if (!Number.isSafeInteger(authDate) || authDate > nowSeconds + 60 || nowSeconds - authDate > AUTH_MAX_AGE_SECONDS) return null;

  try {
    const user = JSON.parse(userText) as TelegramPayload;
    const id = scalarString(user.id) ?? '';
    if (!/^\d{1,20}$/.test(id)) return null;
    return {
      id,
      firstName: (scalarString(user.first_name) ?? '').slice(0, 100),
      lastName: (scalarString(user.last_name) ?? '').slice(0, 100),
      username: (scalarString(user.username) ?? '').slice(0, 64),
      photoUrl: (scalarString(user.photo_url) ?? '').slice(0, 1000),
    };
  } catch {
    return null;
  }
}

function signingKey(botToken: string): Buffer {
  return createHmac('sha256', botToken).update('krishna-otp-panel-session-v1').digest();
}

export function encodeSession(principal: TelegramPrincipal, botToken: string, nowSeconds = Math.floor(Date.now() / 1000)): string {
  const payload: PanelSession = { ...principal, exp: nowSeconds + SESSION_SECONDS };
  const encoded = Buffer.from(JSON.stringify(payload)).toString('base64url');
  const signature = createHmac('sha256', signingKey(botToken)).update(encoded).digest('base64url');
  return `${encoded}.${signature}`;
}

export function decodeSession(value: string | undefined, botToken: string, nowSeconds = Math.floor(Date.now() / 1000)): PanelSession | null {
  if (!value || !botToken) return null;
  const [encoded, signature, extra] = value.split('.');
  if (!encoded || !signature || extra !== undefined) return null;
  const expected = createHmac('sha256', signingKey(botToken)).update(encoded).digest();
  let provided: Buffer;
  try { provided = Buffer.from(signature, 'base64url'); } catch { return null; }
  if (provided.length !== expected.length || !timingSafeEqual(provided, expected)) return null;
  try {
    const data = JSON.parse(Buffer.from(encoded, 'base64url').toString('utf8')) as Partial<PanelSession>;
    if (!data || typeof data !== 'object' || typeof data.id !== 'string' || !/^\d{1,20}$/.test(data.id)) return null;
    if (typeof data.exp !== 'number' || data.exp <= nowSeconds) return null;
    return {
      id: data.id,
      firstName: typeof data.firstName === 'string' ? data.firstName.slice(0, 100) : '',
      lastName: typeof data.lastName === 'string' ? data.lastName.slice(0, 100) : '',
      username: typeof data.username === 'string' ? data.username.slice(0, 64) : '',
      photoUrl: typeof data.photoUrl === 'string' ? data.photoUrl.slice(0, 1000) : '',
      exp: data.exp,
    };
  } catch {
    return null;
  }
}

export function readCookie(req: Request, name: string): string | undefined {
  const header = req.headers.cookie;
  if (!header) return undefined;
  for (const part of header.split(';')) {
    const separator = part.indexOf('=');
    if (separator < 0) continue;
    if (part.slice(0, separator).trim() === name) {
      return decodeURIComponent(part.slice(separator + 1).trim());
    }
  }
  return undefined;
}

export function setSessionCookie(res: Response, value: string): void {
  res.setHeader('Set-Cookie', `${SESSION_COOKIE}=${encodeURIComponent(value)}; Path=/; HttpOnly; Secure; SameSite=None; Max-Age=${SESSION_SECONDS}`);
}

export function clearSessionCookie(res: Response): void {
  res.setHeader('Set-Cookie', `${SESSION_COOKIE}=; Path=/; HttpOnly; Secure; SameSite=None; Max-Age=0`);
}
