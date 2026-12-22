import { createHmac } from 'node:crypto';
import type { Db, Document } from 'mongodb';

type BotDocument = Document & { _id: string };

export interface NumberEntry {
  id: string;
  number: string;
  server: string;
  battery: string;
  lastSeen: string;
}

export interface ServerSection {
  name: string;
  numbers: NumberEntry[];
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown> : {};
}

function normalizedNumber(value: unknown): string | null {
  if (typeof value !== 'string' && typeof value !== 'number') return null;
  const raw = String(value).trim();
  const digits = raw.replace(/\D/g, '');
  if (digits.length < 7 || digits.length > 15) return null;
  if (!/^[+()\-\s\d.]+$/.test(raw)) return null;
  return raw;
}

function numberKey(value: unknown): string {
  return typeof value === 'string' || typeof value === 'number'
    ? String(value).replace(/\D/g, '') : '';
}

function serverDisplayName(name: string): string {
  const compact = name.trim().replace(/\s+/g, ' ');
  return compact.replace(/^server\s+1$/i, 'Server One').replace(/^server\s+2$/i, 'Server Two');
}

function isFirebaseRoot(value: unknown): value is string {
  if (typeof value !== 'string') return false;
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && !url.username && !url.password && !url.port
      && /(?:^|\.)(?:firebaseio\.com|firebasedatabase\.app)$/i.test(url.hostname)
      && url.pathname.length <= 160;
  } catch { return false; }
}

function opaqueId(server: string, key: string): string {
  const secret = process.env.TELEGRAM_BOT_TOKEN;
  if (!secret) throw new Error('Telegram integration is not configured');
  return createHmac('sha256', secret).update(`${server}\0${key}`).digest('base64url').slice(0, 32);
}

export interface ResolvedDevice extends NumberEntry {
  key: string;
  url: string;
}

export async function listServerSections(db: Db, userId: string): Promise<ServerSection[]> {
  const idAsNumber = Number(userId);
  if (!Number.isSafeInteger(idAsNumber) || idAsNumber <= 0) throw new Error('Invalid Telegram identity');
  const serversCollection = db.collection<BotDocument>('servers');
  const usageCollection = db.collection<BotDocument>('user_otp_number_usage');
  const [configDoc, poolDoc, usedRows] = await Promise.all([
    serversCollection.findOne({ _id: 'servers_config' }, { projection: { data: 1 } }),
    serversCollection.findOne({ _id: 'cached_device_pool' }, { projection: { data: 1 } }),
    usageCollection.find({ user_id: idAsNumber }, { projection: { number: 1 } }).toArray(),
  ]);

  const config = asRecord(configDoc?.data);
  const pools = asRecord(poolDoc?.data);
  const allowedNames = Object.keys(config).length ? Object.keys(config) : Object.keys(pools);
  const usedNumbers = new Set(usedRows.map((row) => numberKey(row.number)).filter(Boolean));
  const result: ServerSection[] = [];
  for (const serverName of allowedNames) {
    const rows = Array.isArray(pools[serverName]) ? pools[serverName] as unknown[] : [];
    const numbers: NumberEntry[] = [];
    const seenNumbers = new Set<string>();
    const seenKeys = new Set<string>();
    for (const rawRow of rows) {
      const row = asRecord(rawRow);
      const number = normalizedNumber(row.sim);
      const key = typeof row.key === 'string' ? row.key.trim() : '';
      if (!number || !key || !isFirebaseRoot(row.url)) continue;
      const cleaned = number.replace(/\D/g, '');
      if (usedNumbers.has(cleaned) || seenNumbers.has(cleaned) || seenKeys.has(key)) continue;
      seenNumbers.add(cleaned);
      seenKeys.add(key);
      numbers.push({
        id: opaqueId(serverName, key),
        number,
        server: serverDisplayName(serverName),
        battery: typeof row.battery === 'string' || typeof row.battery === 'number' ? String(row.battery).slice(0, 16) : '',
        lastSeen: typeof row.last_seen === 'string' || typeof row.last_seen === 'number' ? String(row.last_seen).slice(0, 40) : '',
      });
    }
    result.push({ name: serverDisplayName(serverName), numbers });
  }
  return result;
}

export async function resolveDevice(db: Db, userId: string, opaque: string): Promise<ResolvedDevice | null> {
  if (!/^[A-Za-z0-9_-]{24,48}$/.test(opaque)) return null;
  const sections = await listServerSections(db, userId);
  const candidate = sections.flatMap((section) => section.numbers).find((item) => item.id === opaque);
  if (!candidate) return null;

  const poolDoc = await db.collection<BotDocument>('servers').findOne(
    { _id: 'cached_device_pool' }, { projection: { data: 1 } },
  );
  const pools = asRecord(poolDoc?.data);
  const entry = Object.entries(pools).flatMap(([server, rows]) => {
    if (!Array.isArray(rows)) return [];
    return rows.map((raw) => ({ server, row: asRecord(raw) }));
  }).find(({ server, row }) => opaqueId(server, String(row.key ?? '')) === opaque && String(row.sim ?? '').trim() === candidate.number);
  if (!entry || !isFirebaseRoot(entry.row.url)) return null;
  return { ...candidate, key: String(entry.row.key), url: String(entry.row.url) };
}
