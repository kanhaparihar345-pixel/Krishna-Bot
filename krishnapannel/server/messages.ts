export interface SmsMessage {
  id: string;
  sender: string;
  text: string;
  receivedAt: string;
  timestamp: number;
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
    return {
      id: id.slice(0, 120),
      sender,
      text,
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
