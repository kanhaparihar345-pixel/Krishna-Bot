import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto';

export const LIVE_CHECK_TTL_SECONDS = 5 * 60;
const TOKEN_DOMAIN = 'krishna-otp-panel-live-check-v2';
const MAX_BASELINE_HASHES = 100;

export interface LiveCheckSession {
  actionId: string;
  startedAtMs: number;
  baselineHashes: string[];
  appKey?: string;
}

export interface LiveCheckClaims extends LiveCheckSession {
  userId: string;
  deviceId: string;
  expiresAt: number;
  nonce: string;
}

export function createLiveCheckToken(
  secret: string,
  userId: string,
  deviceId: string,
  session: LiveCheckSession,
  nowSeconds = Math.floor(Date.now() / 1000),
): string {
  if (!secret || !/^\d{1,20}$/.test(userId) || !/^[A-Za-z0-9_-]{1,64}$/.test(deviceId)
    || !/^[0-9a-f-]{36}$/i.test(session.actionId)
    || !Number.isSafeInteger(session.startedAtMs)
    || session.startedAtMs < 0
    || session.startedAtMs > nowSeconds * 1000 + 30_000
    || !Array.isArray(session.baselineHashes)
    || session.baselineHashes.length > MAX_BASELINE_HASHES
    || session.baselineHashes.some((hash) => !/^[A-Za-z0-9_-]{43}$/.test(hash))
    || (session.appKey !== undefined && (!session.appKey.trim() || session.appKey.length > 100
      || /[\u0000-\u001f\u007f]/.test(session.appKey)))) {
    throw new Error('Invalid live-check token parameters');
  }
  const sessionExpiresAt = Math.floor(session.startedAtMs / 1000) + LIVE_CHECK_TTL_SECONDS;
  if (sessionExpiresAt <= nowSeconds) throw new Error('Live-check session has expired');
  const payload: LiveCheckClaims = {
    userId,
    deviceId,
    actionId: session.actionId,
    startedAtMs: session.startedAtMs,
    baselineHashes: [...new Set(session.baselineHashes)],
    ...(session.appKey ? { appKey: session.appKey } : {}),
    expiresAt: sessionExpiresAt,
    nonce: randomBytes(16).toString('base64url'),
  };
  const encoded = Buffer.from(JSON.stringify(payload)).toString('base64url');
  const signature = createHmac('sha256', secret).update(`${TOKEN_DOMAIN}:${encoded}`).digest('base64url');
  return `${encoded}.${signature}`;
}

export function readLiveCheckClaims(
  token: unknown,
  secret: string,
  userId: string,
  deviceId: string,
  nowSeconds = Math.floor(Date.now() / 1000),
): LiveCheckClaims | null {
  if (typeof token !== 'string' || token.length > 10_000 || !secret) return null;
  const [encoded, signature, extra] = token.split('.');
  if (!encoded || !signature || extra !== undefined) return null;

  const expected = createHmac('sha256', secret).update(`${TOKEN_DOMAIN}:${encoded}`).digest();
  let supplied: Buffer;
  try {
    supplied = Buffer.from(signature, 'base64url');
  } catch {
    return null;
  }
  if (supplied.length !== expected.length || !timingSafeEqual(supplied, expected)) return null;

  try {
    const payload = JSON.parse(Buffer.from(encoded, 'base64url').toString('utf8')) as Partial<LiveCheckClaims>;
    if (payload.userId !== userId
      || payload.deviceId !== deviceId
      || typeof payload.expiresAt !== 'number'
      || !Number.isSafeInteger(payload.expiresAt)
      || payload.expiresAt <= nowSeconds
      || payload.expiresAt !== Math.floor(payload.startedAtMs! / 1000) + LIVE_CHECK_TTL_SECONDS
      || typeof payload.nonce !== 'string'
      || !/^[A-Za-z0-9_-]{20,30}$/.test(payload.nonce)
      || typeof payload.actionId !== 'string'
      || !/^[0-9a-f-]{36}$/i.test(payload.actionId)
      || typeof payload.startedAtMs !== 'number'
      || !Number.isSafeInteger(payload.startedAtMs)
      || payload.startedAtMs < 0
      || payload.startedAtMs > nowSeconds * 1000 + 30_000
      || !Array.isArray(payload.baselineHashes)
      || payload.baselineHashes.length > MAX_BASELINE_HASHES
      || payload.baselineHashes.some((hash) => typeof hash !== 'string' || !/^[A-Za-z0-9_-]{43}$/.test(hash))
      || (payload.appKey !== undefined && (typeof payload.appKey !== 'string'
        || !payload.appKey.trim() || payload.appKey.length > 100
        || /[\u0000-\u001f\u007f]/.test(payload.appKey)))) {
      return null;
    }
    return payload as LiveCheckClaims;
  } catch {
    return null;
  }
}

export function verifyLiveCheckToken(
  token: unknown,
  secret: string,
  userId: string,
  deviceId: string,
  nowSeconds = Math.floor(Date.now() / 1000),
): boolean {
  return readLiveCheckClaims(token, secret, userId, deviceId, nowSeconds) !== null;
}
