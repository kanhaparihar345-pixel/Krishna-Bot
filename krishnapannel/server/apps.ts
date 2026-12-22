import type { Db, Document } from 'mongodb';
import type { AppRule } from './messages.js';

type BotDocument = Document & { _id: string; data?: unknown };

export interface AppOption {
  key: string;
  name: string;
  description: string;
  pinned: boolean;
  official: boolean;
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown> : {};
}

function cleanRule(value: unknown): AppRule | null {
  const item = asRecord(value);
  const type = typeof item.type === 'string' ? item.type.slice(0, 20) : 'format';
  const ruleValue = typeof item.value === 'string' ? item.value.slice(0, 500) : '';
  return ruleValue ? { type, value: ruleValue } : null;
}

export function rulesFromApp(value: unknown): AppRule[] {
  const data = asRecord(value);
  const raw = Array.isArray(value) ? value : data.rules;
  return Array.isArray(raw) ? raw.map(cleanRule).filter((rule): rule is AppRule => rule !== null).slice(0, 100) : [];
}

export async function readAppRecord(db: Db, appKey: string): Promise<unknown | null> {
  const doc = await db.collection<BotDocument>('custom_apps').findOne({ _id: 'custom_apps' }, { projection: { data: 1 } });
  const catalog = asRecord(doc?.data);
  return Object.hasOwn(catalog, appKey) ? catalog[appKey] : null;
}

export async function listApps(db: Db, userId: string): Promise<AppOption[]> {
  if (!/^\d{1,20}$/.test(userId)) throw new Error('Invalid Telegram identity');
  const [catalogDoc, officialDoc, userPinsDoc] = await Promise.all([
    db.collection<BotDocument>('custom_apps').findOne({ _id: 'custom_apps' }, { projection: { data: 1 } }),
    db.collection<BotDocument>('custom_apps').findOne({ _id: 'official_pinned_apps' }, { projection: { data: 1 } }),
    db.collection<BotDocument>('user_pinned_apps').findOne({ _id: userId }, { projection: { data: 1 } }),
  ]);
  const catalog = asRecord(catalogDoc?.data);
  const keys = Object.keys(catalog);
  const officialPins = Array.isArray(officialDoc?.data) ? officialDoc.data.map(String) : [];
  const userPins = Array.isArray(userPinsDoc?.data) ? userPinsDoc.data.map(String) : [];
  const official = [...new Set(officialPins)].filter((key) => Object.hasOwn(catalog, key));
  const personal = [...new Set(userPins)].filter((key) => Object.hasOwn(catalog, key) && !official.includes(key));
  const rest = keys.filter((key) => !official.includes(key) && !personal.includes(key))
    .sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }));
  return [...official, ...personal, ...rest].map((key) => {
    const raw = catalog[key];
    const app = asRecord(raw);
    return {
      key,
      name: typeof app.name === 'string' && app.name.trim() ? app.name.trim().slice(0, 80) : key.slice(0, 80),
      description: typeof app.description === 'string' ? app.description.slice(0, 240) : '',
      pinned: official.includes(key) || personal.includes(key),
      official: official.includes(key),
    };
  });
}
