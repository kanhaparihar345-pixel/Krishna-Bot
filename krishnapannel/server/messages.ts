import { createHash } from 'node:crypto';

export interface SmsMessage {
  id: string;
  sender: string;
  text: string;
  otp?: string;
  receivedAt: string;
  timestamp: number;
}

export interface AppRule {
  type?: string;
  value?: string;
}

export function matchCustomAppOtp(rule: AppRule, sender: string, text: string): string | undefined {
  const type = String(rule.type || 'format').trim().toLowerCase();
  const value = String(rule.value || '').trim();
  if (!value || value.length > 500) return undefined;
  if (type === 'format') {
    if (!/\{\{OTP\}\}|\[OTP\]/i.test(value)) return undefined;
    const pattern = value.split(/(\{\{OTP\}\}|\[OTP\])/gi)
      .map((part) => /^(?:\{\{OTP\}\}|\[OTP\])$/i.test(part)
        ? '(\\d{4,8})(?!\\d)' : part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
      .join('');
    try {
      const match = new RegExp(pattern, 'i').exec(text);
      if (match?.[1]) return match[1];
    } catch { return undefined; }
    return undefined;
  }
  if (type === 'sender') {
    const expected = value.toLowerCase().replace(/[^a-z0-9]/g, '');
    const actual = sender.toLowerCase().replace(/[^a-z0-9]/g, '');
    return expected && actual.includes(expected) ? extractOtpCode(text) : undefined;
  }
  if (type === 'keyword' || type === 'match') {
    return text.toLowerCase().includes(value.toLowerCase()) ? extractOtpCode(text) : undefined;
  }
  return undefined;
}

export function messagesForCustomApp(messages: SmsMessage[], rules: AppRule[]): SmsMessage[] {
  return messages.flatMap((message) => {
    for (const rule of rules) {
      const otp = matchCustomAppOtp(rule, message.sender, message.text);
      if (otp) return [{ ...message, otp }];
      const type = String(rule.type || 'format').trim().toLowerCase();
      const keyword = String(rule.value || '').trim();
      if ((type === 'keyword' || type === 'match') && keyword
        && message.text.toLowerCase().includes(keyword.toLowerCase())) return [message];
    }
    return [];
  });
}

const OTP_LABEL = /\b(?:otp|one[ -]time(?:\s+(?:password|code))?|verification(?:\s+code)?|security\s+code|authentication(?:\s+code)?|passcode)\b/i;
const OTP_LABEL_AT_END = /\b(?:otp|one[ -]time(?:\s+(?:password|code))?|verification(?:\s+code)?|security\s+code|authentication(?:\s+code)?|passcode)\b[^0-9]{0,50}$/i;
const OTP_LABEL_AFTER = /^[^0-9]{0,50}\b(?:otp|one[ -]time(?:\s+(?:password|code))?|verification(?:\s+code)?|security\s+code|authentication(?:\s+code)?|passcode)\b/i;

export function extractOtpCode(text: string): string | undefined {
  const tokens = [...text.matchAll(/(?:^|[^A-Z0-9])([A-Z0-9]*\d[A-Z0-9]{3,7})(?![A-Z0-9])/gi)]
    .map((match) => {
      const code = match[1] ?? '';
      const start = (match.index ?? 0) + match[0].indexOf(code);
      return { code, start, end: start + code.length };
    });
  for (const token of tokens) {
    const before = text.slice(Math.max(0, token.start - 80), token.start);
    const after = text.slice(token.end, token.end + 60);
    if (OTP_LABEL_AT_END.test(before) || OTP_LABEL_AFTER.test(after)) return token.code;
  }
  if (tokens.length === 1 && OTP_LABEL.test(text)) return tokens[0]?.code;
  return undefined;
}

export function fingerprintMessageId(id: string): string {
  return createHash('sha256').update(id).digest('base64url');
}

export function messagesSinceCheckStart(
  messages: SmsMessage[], baselineHashes: string[], startedAtMs: number, requireOtp = true,
): SmsMessage[] {
  const baseline = new Set(baselineHashes);
  return messages.filter((message) => (!requireOtp || Boolean(message.otp))
    && (!baseline.has(fingerprintMessageId(message.id))
      || (message.timestamp > 0 && message.timestamp >= startedAtMs)));
}

export function messagesJustBeforeCheckStart(
  messages: SmsMessage[], startedAtMs: number, windowMs = 120_000,
): SmsMessage[] {
  if (!Number.isFinite(startedAtMs) || startedAtMs <= 0 || !Number.isFinite(windowMs) || windowMs <= 0) return [];
  const cutoff = startedAtMs - Math.min(windowMs, 120_000);
  return messages.filter((message) => message.timestamp > 0
    && message.timestamp >= cutoff && message.timestamp <= startedAtMs);
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown> : {};
}

function stringValue(value: unknown): string {
  if (typeof value === 'string' || typeof value === 'number') return String(value).trim().slice(0, 6000);
  return '';
}

function parseTimestamp(value: unknown): number {
  if (typeof value === 'number' && Number.isFinite(value)) return value < 1e12 ? value * 1000 : value;
  const text = stringValue(value);
  if (!text) return 0;
  const numeric = Number(text);
  if (Number.isFinite(numeric) && numeric > 0) return numeric < 1e12 ? numeric * 1000 : numeric;
  const parsed = Date.parse(text);
  return Number.isFinite(parsed) ? parsed : 0;
}

function extractText(entry: Record<string, unknown>): string {
  for (const key of ['message', 'body', 'text', 'sms', 'content', 'smsText', 'msg']) {
    const value = entry[key];
    const direct = stringValue(value);
    if (direct) return direct;
    const nested = asRecord(value);
    for (const nestedKey of ['message', 'body', 'text', 'sms', 'content']) {
      const text = stringValue(nested[nestedKey]);
      if (text) return text;
    }
  }
  return '';
}

export function normalizeSmsFeed(data: unknown, limit = 100): SmsMessage[] {
  if (!data || typeof data !== 'object') return [];
  const entries: Array<[string, unknown]> = Array.isArray(data)
    ? data.map((item, index) => [String(index), item])
    : Object.entries(data as Record<string, unknown>);
  return entries.map(([id, raw]) => {
    const entry = asRecord(raw);
    const text = typeof raw === 'string' ? raw.trim().slice(0, 6000) : extractText(entry);
    if (!text) return null;
    const timestamp = parseTimestamp(
      entry.timestamp_ms ?? entry.timestamp ?? entry.time ?? entry.dateTime ?? entry.date ?? entry.created_at ?? entry.received_at,
    );
    const sender = stringValue(entry.sender ?? entry.from ?? entry.address ?? entry.source_sender ?? entry.title).slice(0, 200);
    const otp = extractOtpCode(text);
    return {
      id: id.slice(0, 120),
      sender,
      text,
      ...(otp ? { otp } : {}),
      timestamp,
      receivedAt: timestamp ? new Date(timestamp).toISOString() : '',
    } satisfies SmsMessage;
  }).filter((item): item is SmsMessage => item !== null)
    .sort((a, b) => b.timestamp - a.timestamp)
    .slice(0, Math.max(1, Math.min(100, limit)));
}

export async function fetchFirebaseMessages(firebaseRoot: string, deviceKey: string): Promise<SmsMessage[]> {
  const root = new URL(firebaseRoot);
  const path = `${root.pathname.replace(/\/+$/, '')}/messages/${encodeURIComponent(deviceKey)}.json`;
  root.pathname = path.startsWith('/') ? path : `/${path}`;
  root.hash = '';
  root.searchParams.set('orderBy', '"$key"');
  root.searchParams.set('limitToLast', '100');
  const response = await fetch(root, { signal: AbortSignal.timeout(7_000), headers: { accept: 'application/json' } });
  if (!response.ok) throw new Error(`Firebase feed returned HTTP ${response.status}`);
  const data: unknown = await response.json();
  return normalizeSmsFeed(data);
}
