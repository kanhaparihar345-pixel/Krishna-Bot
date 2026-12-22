import { createHash, createHmac } from 'node:crypto';
import { describe, expect, it } from 'vitest';
import { createDebitPlan, CHECK_OTP_COST } from '../server/balance.js';
import { createLiveCheckToken, LIVE_CHECK_TTL_SECONDS, verifyLiveCheckToken } from '../server/live-check.js';
import { normalizeSmsFeed } from '../server/messages.js';
import { verifyTelegramPayload, verifyTelegramWebAppInitData } from '../server/telegram.js';

function signedTelegramPayload(botToken: string, fields: Record<string, string>): Record<string, string> {
  const check = Object.entries(fields).sort(([a], [b]) => a.localeCompare(b)).map(([key, value]) => `${key}=${value}`).join('\n');
  const secretKey = createHash('sha256').update(botToken).digest();
  return { ...fields, hash: createHmac('sha256', secretKey).update(check).digest('hex') };
}

function signedWebAppInitData(botToken: string, now: number): string {
  const fields = {
    auth_date: String(now),
    query_id: 'AAE-test-query',
    user: JSON.stringify({ id: 987654321, first_name: 'Test', username: 'otp_user' }),
  };
  const check = Object.entries(fields).sort(([a], [b]) => a.localeCompare(b)).map(([key, value]) => `${key}=${value}`).join('\n');
  const secretKey = createHmac('sha256', 'WebAppData').update(botToken).digest();
  return new URLSearchParams({ ...fields, hash: createHmac('sha256', secretKey).update(check).digest('hex') }).toString();
}

describe('Check OTP billing', () => {
  it('builds a guarded atomic debit and appends a negative 2-point ledger entry', () => {
    const plan = createDebitPlan({ userId: '12345', actionId: '12345678-1234-4234-a234-123456789abc', number: '+15551234567', nowSeconds: 1000 });
    expect(CHECK_OTP_COST).toBe(2);
    expect(plan.filter._id).toBe('referral_data');
    expect(plan.filter['data.users.12345']).toEqual({ $exists: true });
    expect(plan.update[0]?.$set?.['data.users.12345.balance']).toEqual({
      $subtract: [{ $convert: { input: { $ifNull: ['$data.users.12345.balance', 0] }, to: 'long', onError: 0, onNull: 0 } }, 2],
    });
    const pipelineText = JSON.stringify(plan.update);
    expect(pipelineText).toContain('check_otp');
    expect(pipelineText).toContain('"amount":{"$literal":-2}');
    expect(JSON.stringify(plan.filter)).toContain('$gte');
    expect(JSON.stringify(plan.filter)).toContain('$in');
  });
});

describe('Live inbox authorization', () => {
  const secret = 'unit-test-bot-token';
  const now = 1_800_000_000;
  const userId = '987654321';
  const deviceId = 'aBcD_123-device';

  it('accepts a fresh token only for its bound user and device', () => {
    const token = createLiveCheckToken(secret, userId, deviceId, now);
    expect(verifyLiveCheckToken(token, secret, userId, deviceId, now)).toBe(true);
    expect(verifyLiveCheckToken(token, secret, '987654322', deviceId, now)).toBe(false);
    expect(verifyLiveCheckToken(token, secret, userId, 'other-device', now)).toBe(false);
    expect(verifyLiveCheckToken(token, 'wrong-secret', userId, deviceId, now)).toBe(false);
  });

  it('rejects a changed signature, an expired token, and an invalid secret', () => {
    const token = createLiveCheckToken(secret, userId, deviceId, now);
    const [payload, signature = ''] = token.split('.');
    const tampered = `${payload}.${signature.slice(0, -1)}${signature.endsWith('A') ? 'B' : 'A'}`;
    expect(verifyLiveCheckToken(tampered, secret, userId, deviceId, now)).toBe(false);
    expect(verifyLiveCheckToken(token, secret, userId, deviceId, now + LIVE_CHECK_TTL_SECONDS)).toBe(false);
    expect(() => createLiveCheckToken('', userId, deviceId, now)).toThrow();
  });
});

describe('SMS normalization', () => {
  it('returns safe text-only messages ordered newest first and capped', () => {
    const messages = normalizeSmsFeed({
      old: { message: 'Older text', timestamp: 1_700_000_000_000, sender: 'A' },
      newest: { body: 'Latest text', timestamp_ms: 1_700_000_010_000, from: 'B', html: '<script>no</script>' },
      empty: { timestamp: 1_700_000_020_000 },
    });
    expect(messages).toHaveLength(2);
    expect(messages[0]?.text).toBe('Latest text');
    expect(messages[0]?.sender).toBe('B');
    expect(JSON.stringify(messages)).not.toContain('<script>');
  });
});

describe('Telegram login verification', () => {
  const token = '123456789:unit-test-token';
  const now = 1_800_000_000;
  const fields = { id: '987654321', first_name: 'Test', username: 'otp_user', auth_date: String(now) };

  it('accepts an authentic fresh login payload', () => {
    expect(verifyTelegramPayload(signedTelegramPayload(token, fields), token, now)?.id).toBe(fields.id);
  });

  it('rejects a changed field, wrong token, and stale login payload', () => {
    const valid = signedTelegramPayload(token, fields);
    expect(verifyTelegramPayload({ ...valid, first_name: 'Changed' }, token, now)).toBeNull();
    expect(verifyTelegramPayload(valid, 'wrong-token', now)).toBeNull();
    expect(verifyTelegramPayload(valid, token, now + 601)).toBeNull();
  });
});

describe('Telegram Mini App login verification', () => {
  const token = '123456789:unit-test-token';
  const now = 1_800_000_000;

  it('accepts fresh signed initData and extracts the Telegram user', () => {
    expect(verifyTelegramWebAppInitData(signedWebAppInitData(token, now), token, now)?.id).toBe('987654321');
  });

  it('rejects tampered, stale, wrong-token, and duplicate-field initData', () => {
    const valid = signedWebAppInitData(token, now);
    expect(verifyTelegramWebAppInitData(valid.replace('Test', 'Other'), token, now)).toBeNull();
    expect(verifyTelegramWebAppInitData(valid, token, now + 601)).toBeNull();
    expect(verifyTelegramWebAppInitData(valid, 'wrong-token', now)).toBeNull();
    expect(verifyTelegramWebAppInitData(`${valid}&user=%7B%7D`, token, now)).toBeNull();
  });
});
