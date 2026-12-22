import type { Db } from 'mongodb';
import { createHash } from 'node:crypto';
import type { SmsMessage } from './messages.js';

export const OTP_HISTORY_LIMIT = 1_000;

export interface OtpHistoryEntry {
  event_id?: string;
  number: string;
  received_at: string;
  service: string;
  otp: string;
}

function safeText(value: unknown, maxLength: number): string {
  return (typeof value === 'string' || typeof value === 'number')
    ? String(value).trim().slice(0, maxLength) : '';
}

function validPhone(value: unknown): string | null {
  const number = safeText(value, 32);
  const digits = number.replace(/\D/g, '');
  return digits.length >= 7 && digits.length <= 15 && /^[+()\-\s\d.]+$/.test(number)
    ? number : null;
}

export function buildOtpHistoryEntries(
  number: string,
  service: string,
  actionId: string,
  messages: SmsMessage[],
): OtpHistoryEntry[] {
  const safeNumber = validPhone(number);
  if (!safeNumber || !/^[0-9a-f-]{36}$/i.test(actionId)) return [];
  return messages.flatMap((message) => {
    const otp = safeText(message.otp, 12);
    if (!otp || !/^[A-Z0-9]{4,8}$/i.test(otp)) return [];
    const stableMessageId = createHash('sha256').update(message.id).digest('base64url');
    const messageDate = new Date(message.timestamp);
    const timestamp = Number.isFinite(message.timestamp) && message.timestamp > 0
      && !Number.isNaN(messageDate.getTime())
      ? messageDate.toISOString() : new Date().toISOString();
    return [{
      event_id: `${actionId}:${stableMessageId}`,
      number: safeNumber,
      received_at: safeText(message.receivedAt, 80) || timestamp,
      service: safeText(service, 80) || 'General',
      otp,
    }];
  });
}

function normalizeEntry(value: unknown): OtpHistoryEntry | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const item = value as Record<string, unknown>;
  const number = validPhone(item.number);
  if (!number) return null;
  const otp = safeText(item.otp, 12);
  return {
    ...(safeText(item.event_id, 180) ? { event_id: safeText(item.event_id, 180) } : {}),
    number,
    received_at: safeText(item.received_at, 80),
    service: safeText(item.service, 80) || 'General',
    otp: /^[A-Z0-9]{4,8}$/i.test(otp) ? otp : '',
  };
}

export function normalizeOtpHistory(value: unknown): OtpHistoryEntry[] {
  if (!Array.isArray(value)) return [];
  return value.slice(-OTP_HISTORY_LIMIT).reverse()
    .map(normalizeEntry)
    .filter((entry): entry is OtpHistoryEntry => entry !== null);
}

export async function appendOtpHistory(
  db: Db,
  userId: string,
  entries: OtpHistoryEntry[],
): Promise<void> {
  if (!/^\d{1,20}$/.test(userId) || entries.length === 0) return;
  const collection = db.collection<{ _id: string; data?: OtpHistoryEntry[] }>('user_number_history');
  await collection.updateOne(
    { _id: userId },
    { $addToSet: { data: { $each: entries } } },
    { upsert: true },
  );
  await collection.updateOne(
    { _id: userId },
    [{ $set: { data: { $slice: [{ $ifNull: ['$data', []] }, -OTP_HISTORY_LIMIT] } } }],
  );
}
