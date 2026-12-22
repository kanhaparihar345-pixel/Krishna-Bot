import type { Db } from 'mongodb';

const COLLECTION = 'shared_number_scans';
export const SHARED_SCAN_TTL_SECONDS = 45;
const FRESHNESS_MS = SHARED_SCAN_TTL_SECONDS * 1000;
type SharedScanDocument = { _id: string; verifiedAt?: Date; expiresAt?: Date };
let indexSetup: Promise<void> | undefined;

async function ensureExpiryIndex(db: Db): Promise<void> {
  if (!indexSetup) {
    indexSetup = db.collection(COLLECTION).createIndex(
      { expiresAt: 1 },
      { expireAfterSeconds: 0, name: 'shared_scan_expiry' },
    ).then(() => undefined).catch(() => undefined);
  }
  await indexSetup;
}

/** Record a successful validation without ever changing its caller's result. */
export async function recordSharedScan(db: Db, opaqueId: string, now = Date.now()): Promise<void> {
  try {
    await ensureExpiryIndex(db);
    const verifiedAt = new Date(now);
    await db.collection<SharedScanDocument>(COLLECTION).updateOne(
      { _id: opaqueId },
      { $set: { verifiedAt, expiresAt: new Date(now + FRESHNESS_MS) } },
      { upsert: true },
    );
  } catch {
    // Shared discovery is an optional cache; it must not affect local verification.
  }
}

/** Return timestamps only for caller-supplied candidate IDs with fresh marks. */
export async function freshSharedScans(
  db: Db,
  candidateIds: readonly string[],
  now = Date.now(),
): Promise<Map<string, string>> {
  if (!candidateIds.length) return new Map();
  try {
    await ensureExpiryIndex(db);
    const rows = await db.collection<SharedScanDocument>(COLLECTION)
      .find({ _id: { $in: [...new Set(candidateIds)] }, expiresAt: { $gt: new Date(now) } }, {
        projection: { _id: 1, verifiedAt: 1 },
      }).toArray();
    const result = new Map<string, string>();
    for (const row of rows) {
      if (row.verifiedAt instanceof Date && now - row.verifiedAt.getTime() <= FRESHNESS_MS) {
        result.set(row._id, row.verifiedAt.toISOString());
      }
    }
    return result;
  } catch {
    return new Map();
  }
}
