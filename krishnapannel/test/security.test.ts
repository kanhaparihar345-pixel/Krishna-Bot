import { createHash, createHmac } from 'node:crypto';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createDebitPlan, CHECK_OTP_COST } from '../server/balance.js';
import { buildOtpHistoryEntries, normalizeOtpHistory, OTP_HISTORY_LIMIT } from '../server/history.js';
import { createLiveCheckToken, LIVE_CHECK_TTL_SECONDS, readLiveCheckClaims, verifyLiveCheckToken } from '../server/live-check.js';
import { extractOtpCode, fingerprintMessageId, matchCustomAppOtp, messagesForCustomApp, messagesJustBeforeCheckStart, messagesSinceCheckStart, normalizeSmsFeed } from '../server/messages.js';
import { verifyTelegramPayload, verifyTelegramWebAppInitData } from '../server/telegram.js';
import { validateDeviceForSelection } from '../server/validation.js';

afterEach(() => vi.unstubAllGlobals());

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

  const session = {
    actionId: '12345678-1234-4234-a234-123456789abc',
    startedAtMs: now * 1000,
    baselineHashes: [fingerprintMessageId('existing-message')],
  };

  it('accepts a fresh token only for its bound user and device, retaining its signed billing session', () => {
    const token = createLiveCheckToken(secret, userId, deviceId, session, now);
    expect(verifyLiveCheckToken(token, secret, userId, deviceId, now)).toBe(true);
    expect(verifyLiveCheckToken(token, secret, '987654322', deviceId, now)).toBe(false);
    expect(verifyLiveCheckToken(token, secret, userId, 'other-device', now)).toBe(false);
    expect(verifyLiveCheckToken(token, 'wrong-secret', userId, deviceId, now)).toBe(false);
    expect(readLiveCheckClaims(token, secret, userId, deviceId, now)).toMatchObject(session);
  });

  it('rejects a changed signature, an expired token, and an invalid secret', () => {
    const token = createLiveCheckToken(secret, userId, deviceId, session, now);
    const [payload, signature = ''] = token.split('.');
    const tampered = `${payload}.${signature.startsWith('A') ? 'B' : 'A'}${signature.slice(1)}`;
    expect(verifyLiveCheckToken(tampered, secret, userId, deviceId, now)).toBe(false);
    expect(verifyLiveCheckToken(token, secret, userId, deviceId, now + LIVE_CHECK_TTL_SECONDS)).toBe(false);
    expect(() => createLiveCheckToken('', userId, deviceId, session, now)).toThrow();
  });

  it('keeps refresh tokens bound to the original five-minute session deadline', () => {
    const refreshed = createLiveCheckToken(secret, userId, deviceId, session, now + 120);
    const claims = readLiveCheckClaims(refreshed, secret, userId, deviceId, now + 120);
    expect(claims?.expiresAt).toBe(now + LIVE_CHECK_TTL_SECONDS);
    expect(readLiveCheckClaims(refreshed, secret, userId, deviceId, now + LIVE_CHECK_TTL_SECONDS)).toBeNull();
    expect(() => createLiveCheckToken(secret, userId, deviceId, session, now + LIVE_CHECK_TTL_SECONDS)).toThrow('expired');
  });

  it('keeps a selected app bound to the signed live inbox token', () => {
    const token = createLiveCheckToken(secret, userId, deviceId, { ...session, appKey: 'WhatsApp' }, now);
    expect(readLiveCheckClaims(token, secret, userId, deviceId, now)?.appKey).toBe('WhatsApp');
    expect(() => createLiveCheckToken(secret, userId, deviceId, { ...session, appKey: '   ' }, now)).toThrow();
  });
});

describe('SMS normalization', () => {
  it('returns safe text-only messages ordered newest first and capped', () => {
    const messages = normalizeSmsFeed({
      old: { message: 'Older text', timestamp: 1_700_000_000_000, sender: 'A' },
      newest: { body: 'Your verification code is 654321', timestamp_ms: 1_700_000_010_000, from: 'B', html: '<script>no</script>' },
      phone: { body: 'Call support at 5551212', timestamp: 1_700_000_005_000 },
      empty: { timestamp: 1_700_000_020_000 },
    });
    expect(messages).toHaveLength(3);
    expect(messages[0]?.text).toBe('Your verification code is 654321');
    expect(messages[0]?.otp).toBe('654321');
    expect(messages[0]?.sender).toBe('B');
    expect(messages.find((message) => message.id === 'phone')?.otp).toBeUndefined();
    expect(JSON.stringify(messages)).not.toContain('<script>');
  });

  it('extracts a labelled code only and returns only fresh OTP-bearing feed items', () => {
    expect(extractOtpCode('Your OTP is 482691.')).toBe('482691');
    expect(extractOtpCode('Verification code: AB12CD')).toBe('AB12CD');
    expect(extractOtpCode('Call support at 5551212')).toBeUndefined();
    expect(extractOtpCode('Your PIN is 482691.')).toBeUndefined();
    expect(extractOtpCode('Error code: 4045')).toBeUndefined();
    const startedAtMs = 1_700_000_020_000;
    const messages = normalizeSmsFeed({
      old: { message: 'Old code 111111', timestamp: startedAtMs - 1000 },
      arrivedDuringStart: { message: 'Your verification code: 222222', timestamp: startedAtMs + 1000 },
      newWithoutOtp: { message: 'Your request is being processed', timestamp: startedAtMs + 2000 },
      newWithoutTime: 'Your OTP is 333333',
    });
    const fresh = messagesSinceCheckStart(messages, [fingerprintMessageId('old')], startedAtMs);
    expect(fresh.map((message) => message.id)).toContain('arrivedDuringStart');
    expect(fresh.map((message) => message.id)).toContain('newWithoutTime');
    expect(fresh.map((message) => message.id)).not.toContain('old');
    expect(fresh.map((message) => message.id)).not.toContain('phone');
    expect(fresh.every((message) => Boolean(message.otp))).toBe(true);
    const allNewMessages = messagesSinceCheckStart(messages, [fingerprintMessageId('old')], startedAtMs, false);
    expect(allNewMessages.map((message) => message.id)).toContain('newWithoutOtp');
    expect(allNewMessages.find((message) => message.id === 'newWithoutOtp')?.otp).toBeUndefined();
  });

  it('limits previous-message lookup to the two minutes before scan start', () => {
    const startedAtMs = 1_700_000_020_000;
    const messages = normalizeSmsFeed({
      tooOld: { body: 'Old OTP is 111111', timestamp: startedAtMs - 121_000 },
      recent: { body: 'Your verification code is 222222', timestamp: startedAtMs - 90_000 },
      arrivedAfter: { body: 'Your OTP is 333333', timestamp: startedAtMs + 1_000 },
      noTime: 'Your OTP is 444444',
    });
    expect(messagesJustBeforeCheckStart(messages, startedAtMs).map((message) => message.id)).toEqual(['recent']);
    expect(messagesJustBeforeCheckStart(messages, startedAtMs, 900_000).map((message) => message.id)).toEqual(['recent']);
  });

  it('applies selected-app format, sender and keyword filters without leaking unmatched messages', () => {
    const formatRule = { type: 'format', value: 'Your WhatsApp code is {{OTP}}.' };
    expect(matchCustomAppOtp(formatRule, 'WhatsApp', 'Your WhatsApp code is 482691.')).toBe('482691');
    expect(matchCustomAppOtp(formatRule, 'WhatsApp', 'Your WhatsApp code is 482691!')).toBeUndefined();
    expect(matchCustomAppOtp({ type: 'sender', value: 'SecureBank' }, 'Secure-Bank', 'Code: 654321')).toBeUndefined();
    expect(matchCustomAppOtp({ type: 'keyword', value: 'SecureBank' }, 'Bank', 'SecureBank OTP is 654321')).toBe('654321');
    const messages = normalizeSmsFeed({
      app: { sender: 'WhatsApp', body: 'Your WhatsApp code is 482691.', timestamp: 1_700_000_010_000 },
      other: { sender: 'Other', body: 'Your verification code is 123456.', timestamp: 1_700_000_020_000 },
      keywordOnly: { sender: 'Notice', body: 'This app is currently unavailable', timestamp: 1_700_000_030_000 },
    });
    const selected = messagesForCustomApp(messages, [formatRule, { type: 'keyword', value: 'currently unavailable' }]);
    expect(selected.map((message) => message.id)).toEqual(['keywordOnly', 'app']);
    expect(selected.find((message) => message.id === 'app')?.otp).toBe('482691');
    expect(selected.find((message) => message.id === 'keywordOnly')?.otp).toBeUndefined();
  });
});

describe('OTP number history', () => {
  it('stores only the delivered OTP metadata and produces stable deduplication IDs', () => {
    const messages = normalizeSmsFeed({
      msg1: { body: 'Your verification code is 654321', timestamp: 1_700_000_010_000 },
      msg2: { body: 'Call support at 5551212', timestamp: 1_700_000_020_000 },
    });
    const first = buildOtpHistoryEntries('+1 (555) 123-4567', 'Server One', '12345678-1234-4234-a234-123456789abc', messages);
    const second = buildOtpHistoryEntries('+1 (555) 123-4567', 'Server One', '12345678-1234-4234-a234-123456789abc', messages);
    expect(first).toHaveLength(1);
    expect(first[0]).toMatchObject({ number: '+1 (555) 123-4567', service: 'Server One', otp: '654321' });
    expect(first[0]?.event_id).toBe(second[0]?.event_id);
    expect(JSON.stringify(first)).not.toContain('Your verification code');
  });

  it('returns newest-first bot-format entries, hides invalid records and caps at the bot limit', () => {
    const normalized = normalizeOtpHistory([
      { number: '+15551234567', otp: '111111', service: 'A', received_at: 'older' },
      { number: '+15557654321', otp: '222222', service: 'B', received_at: 'newer' },
      { number: 'null', otp: '333333', service: 'invalid', received_at: 'bad' },
    ]);
    expect(normalized.map((entry) => entry.otp)).toEqual(['222222', '111111']);
    expect(normalizeOtpHistory(Array.from({ length: OTP_HISTORY_LIMIT + 4 }, (_, index) => ({
      number: `+1555${String(index).padStart(7, '0')}`,
      otp: '123456',
      received_at: String(index),
    })))).toHaveLength(OTP_HISTORY_LIMIT);
  });
});

describe('Live number verification', () => {
  const root = 'https://example-default-rtdb.firebaseio.com';
  const key = 'device/with slash';

  it('accepts a live non-empty client with exactly one probe', async () => {
    const fetchMock = vi.fn(async (_input: string | URL | Request) => new Response(JSON.stringify({ status: 'online' }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(validateDeviceForSelection(root, key)).resolves.toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain('device%2Fwith%20slash.json');
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain('/clients/');
  });

  it('rejects offline, null and empty client nodes without retrying or probing messages', async () => {
    const offlineFetch = vi.fn(async () => new Response(JSON.stringify({ status: 'offline' }), { status: 200 }));
    vi.stubGlobal('fetch', offlineFetch);
    await expect(validateDeviceForSelection(root, key)).resolves.toBe(false);
    expect(offlineFetch).toHaveBeenCalledTimes(1);

    for (const body of ['null', '{}', '[]']) {
      const emptyFetch = vi.fn(async () => new Response(body, { status: 200 }));
      vi.stubGlobal('fetch', emptyFetch);
      await expect(validateDeviceForSelection(root, key)).resolves.toBe(false);
      expect(emptyFetch).toHaveBeenCalledTimes(1);
    }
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
