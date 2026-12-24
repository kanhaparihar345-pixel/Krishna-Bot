import { createHash, createHmac } from 'node:crypto';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  audienceRejection,
  istDayWindowMs,
  normalizeGiftCode,
  paymentTimeMs,
} from '../server/gift-claim.js';
import { verifyTelegramPayload, verifyTelegramWebAppInitData } from '../server/telegram.js';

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

describe('Gift code normalization', () => {
  it('trims, uppercases and rejects non-strings', () => {
    expect(normalizeGiftCode('  gift-abc ')).toBe('GIFT-ABC');
    expect(normalizeGiftCode('abc123')).toBe('ABC123');
    expect(normalizeGiftCode(123)).toBe('');
    expect(normalizeGiftCode(undefined)).toBe('');
    expect(normalizeGiftCode('x'.repeat(100))).toBe('');
    expect(normalizeGiftCode('BAD.CODE')).toBe('');
    expect(normalizeGiftCode('$where')).toBe('');
  });
});

describe('IST day window and payment times', () => {
  it('computes the IST calendar day containing a timestamp', () => {
    // 2026-12-23T00:00:00Z is 05:30 IST on 23 Dec; IST day starts 18:30Z previous day.
    const { startMs, endMs } = istDayWindowMs(Date.UTC(2026, 11, 23, 0, 0, 0));
    expect(endMs - startMs).toBe(86_400_000);
    expect(new Date(startMs).toISOString()).toBe('2026-12-22T18:30:00.000Z');
    expect(new Date(endMs).toISOString()).toBe('2026-12-23T18:30:00.000Z');
  });

  it('treats a timestamp just before IST midnight as the previous day', () => {
    // 2026-12-22T18:29:59Z = 23:59:59 IST on 22 Dec.
    const { startMs, endMs } = istDayWindowMs(Date.UTC(2026, 11, 22, 18, 29, 59));
    expect(new Date(endMs).toISOString()).toBe('2026-12-22T18:30:00.000Z');
    expect(startMs).toBeLessThan(Date.UTC(2026, 11, 22, 18, 29, 59));
  });

  it('parses seconds and milliseconds like the bot, rejects text dates', () => {
    expect(paymentTimeMs(1_700_000_000)).toBe(1_700_000_000_000);
    expect(paymentTimeMs(1_700_000_000_000)).toBe(1_700_000_000_000);
    expect(paymentTimeMs('1700000000')).toBe(1_700_000_000_000);
    expect(paymentTimeMs(new Date(1_700_000_000_000))).toBe(1_700_000_000_000);
    expect(paymentTimeMs('2026-12-23')).toBeNull();
    expect(paymentTimeMs('')).toBeNull();
    expect(paymentTimeMs(null)).toBeNull();
    expect(paymentTimeMs(undefined)).toBeNull();
    expect(paymentTimeMs(0)).toBeNull();
  });
});

describe('Gift audience eligibility', () => {
  const none = { hasDeposit: false, hasDepositToday: false, hasInvite: false };
  const depositOnly = { hasDeposit: true, hasDepositToday: false, hasInvite: false };
  const todayOnly = { hasDeposit: true, hasDepositToday: true, hasInvite: false };
  const inviteOnly = { hasDeposit: false, hasDepositToday: false, hasInvite: true };
  const both = { hasDeposit: true, hasDepositToday: true, hasInvite: true };

  it('allows everyone for the all audience', () => {
    expect(audienceRejection('all', none)).toBeNull();
    expect(audienceRejection('', none)).toBeNull();
  });

  it('requires a lifetime deposit for depositors audiences', () => {
    expect(audienceRejection('lifetime_deposit', none)).toBe('no_deposit');
    expect(audienceRejection('depositors', none)).toBe('no_deposit');
    expect(audienceRejection('lifetime_deposit', depositOnly)).toBeNull();
  });

  it('requires a deposit today for the today_deposit audience', () => {
    expect(audienceRejection('today_deposit', none)).toBe('no_deposit_today');
    expect(audienceRejection('today_deposit', depositOnly)).toBe('no_deposit_today');
    expect(audienceRejection('today_deposit', todayOnly)).toBeNull();
  });

  it('names the exact missing requirement for invite_plus_deposit', () => {
    expect(audienceRejection('invite_plus_deposit', none)).toBe('no_invite_and_deposit');
    expect(audienceRejection('invite_plus_deposit', inviteOnly)).toBe('no_deposit');
    expect(audienceRejection('invite_plus_deposit', depositOnly)).toBe('no_invite');
    expect(audienceRejection('invite_plus_deposit', both)).toBeNull();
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
