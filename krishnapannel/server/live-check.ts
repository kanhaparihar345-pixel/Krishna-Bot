import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto';

export const LIVE_CHECK_TTL_SECONDS = 60 * 60;
const TOKEN_DOMAIN = 'krishna-otp-panel-live-check-v1';

interface LiveCheckPayload {
  userId: string;
  deviceId: string;
  expiresAt: number;
  nonce: string;
}

export function createLiveCheckToken(
  secret: string,
  userId: string,
  deviceId: string,
  nowSeconds = Math.floor(Date.now() / 1000),
): string {
  if (!secret || !/^\d{1,20}$/.test(userId) || !/^[A-Za-z0-9_-]{1,64}$/.test(deviceId)) {
    throw new Error('Invalid live-check token parameters');
  }
  const payload: LiveCheckPayload = {
    userId,
    deviceId,
    expiresAt: nowSeconds + LIVE_CHECK_TTL_SECONDS,
    nonce: randomBytes(16).toString('base64url'),
  };
  const encoded = Buffer.from(JSON.stringify(payload)).toString('base64url');
  const signature = createHmac('sha256', secret).update(`${TOKEN_DOMAIN}:${encoded}`).digest('base64url');
  return `${encoded}.${signature}`;
}

export function verifyLiveCheckToken(
  token: unknown,
  secret: string,
  userId: string,
  deviceId: string,
  nowSeconds = Math.floor(Date.now() / 1000),
): boolean {
  if (typeof token !== 'string' || token.length > 1024 || !secret) return false;
  const [encoded, signature, extra] = token.split('.');
  if (!encoded || !signature || extra !== undefined) return false;

  const expected = createHmac('sha256', secret).update(`${TOKEN_DOMAIN}:${encoded}`).digest();
  let supplied: Buffer;
  try {
    supplied = Buffer.from(signature, 'base64url');
  } catch {
    return false;
  }
  if (supplied.length !== expected.length || !timingSafeEqual(supplied, expected)) return false;

  try {
    const payload = JSON.parse(Buffer.from(encoded, 'base64url').toString('utf8')) as Partial<LiveCheckPayload>;
    return payload.userId === userId
      && payload.deviceId === deviceId
      && typeof payload.expiresAt === 'number'
      && Number.isSafeInteger(payload.expiresAt)
      && payload.expiresAt > nowSeconds
      && payload.expiresAt <= nowSeconds + LIVE_CHECK_TTL_SECONDS
      && typeof payload.nonce === 'string'
      && /^[A-Za-z0-9_-]{20,30}$/.test(payload.nonce);
  } catch {
    return false;
  }
}
