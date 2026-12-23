import type { Db, Document } from 'mongodb';

type BotDocument = Document & { _id: string };
type GiftInfo = Record<string, unknown>;

const GIFT_DOC_ID = 'gift_codes';
const USERS_DOC_ID = 'referral_data';
const DEPOSITS_DOC_ID = 'deposit_requests';
const SETTINGS_DOC_ID = 'bot_settings';
const ADMIN_DOC_ID = 'admin_users';
const IST_OFFSET_MS = (5 * 60 + 30) * 60 * 1000;
const MAX_DEPOSIT_SCAN = 5000;

export type GiftClaimStatus =
  | 'claimed'
  | 'invalid_code'
  | 'expired'
  | 'already_claimed'
  | 'limit_exceeded'
  | 'invalid_reward'
  | 'not_eligible'
  | 'not_verified'
  | 'verification_failed'
  | 'user_missing'
  | 'save_failed';

export type GiftRejectReason =
  | 'no_deposit'
  | 'no_deposit_today'
  | 'no_invite'
  | 'no_invite_and_deposit';

export interface GiftClaimResult {
  status: GiftClaimStatus;
  /** Balance after the claim (or current balance on failure). */
  balance: number;
  /** Gift amount credited on success. */
  amount: number;
  /** Machine-readable eligibility reason for not_eligible. */
  reason?: GiftRejectReason;
  expiresAt: number;
}

export function normalizeGiftCode(value: unknown): string {
  return typeof value === 'string' ? value.trim().toUpperCase().slice(0, 64) : '';
}

function numeric(value: unknown): number {
  const amount = typeof value === 'number' ? value : Number(value ?? 0);
  return Number.isFinite(amount) ? amount : 0;
}

function numericBalance(value: unknown): number {
  return Math.max(0, Math.trunc(numeric(value)));
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function toIdSet(value: unknown): Set<string> {
  const ids = new Set<string>();
  if (Array.isArray(value)) {
    for (const entry of value) ids.add(String(entry));
  }
  return ids;
}

/** IST calendar-day window [startMs, endMs) for a timestamp in ms. */
export function istDayWindowMs(nowMs: number): { startMs: number; endMs: number } {
  const istNow = nowMs + IST_OFFSET_MS;
  const startIst = Math.floor(istNow / 86_400_000) * 86_400_000;
  return { startMs: startIst - IST_OFFSET_MS, endMs: startIst - IST_OFFSET_MS + 86_400_000 };
}

/**
 * Mirrors the bot's _payment_datetime_ist: numeric timestamps are
 * seconds (or ms when > 1e11). Returns epoch ms, or null when the
 * value is empty or a non-numeric string (the bot additionally
 * date-parses strings; ledger/deposit paid_at values are numeric).
 */
export function paymentTimeMs(value: unknown): number | null {
  if (value instanceof Date) {
    const ms = value.getTime();
    return Number.isFinite(ms) ? ms : null;
  }
  if (value === null || value === undefined || value === '') return null;
  if (typeof value === 'string' && value.trim() && Number.isNaN(Number(value))) return null;
  const numericValue = numeric(value);
  if (!numericValue) return null;
  return numericValue > 100_000_000_000 ? numericValue : numericValue * 1000;
}

interface AudienceFacts {
  hasDeposit: boolean;
  hasDepositToday: boolean;
  hasInvite: boolean;
}

export function audienceRejection(
  audience: string,
  facts: AudienceFacts,
): GiftRejectReason | null {
  if (audience === 'today_deposit') {
    return facts.hasDepositToday ? null : 'no_deposit_today';
  }
  if (audience === 'depositors' || audience === 'lifetime_deposit') {
    return facts.hasDeposit ? null : 'no_deposit';
  }
  if (audience === 'invite_plus_deposit') {
    if (facts.hasInvite && facts.hasDeposit) return null;
    if (!facts.hasInvite && !facts.hasDeposit) return 'no_invite_and_deposit';
    return facts.hasInvite ? 'no_deposit' : 'no_invite';
  }
  return null;
}

export function ownerId(): string {
  const raw = process.env.OWNER_ID?.trim();
  return raw && /^\d{1,20}$/.test(raw) ? raw : '8672932823';
}

/**
 * Claim a gift code for a logged-in panel user.
 *
 * Concurrency-safe design: the bot stores every code inside one
 * `gift_codes` document and rewrites that whole document on each
 * claim, which loses updates under heavy load. This module instead
 * claims directly on the bot's own documents with small atomic
 * updates, so the bot and the panel always share one truth:
 *
 *  1. Reserve the claim with ONE guarded atomic update on the
 *     `gift_codes` document: the user must not already be in
 *     `data.<CODE>.claimed_by` (numeric Telegram id, same as the bot)
 *     and the array size must be below `max_users`. `$addToSet` on
 *     the array is atomic, so two simultaneous claims can never
 *     both pass, and the size guard is re-checked by MongoDB inside
 *     the same update.
 *  2. Credit the wallet with a pipeline update (balance and
 *     gift_balance_total), exactly like the bot. If the credit
 *     fails, the reservation is pulled back so the user can retry.
 *
 * Eligibility (verification, audience) is validated from fresh
 * MongoDB reads before reserving, mirroring the bot's rules.
 */
export async function claimGiftCode(
  db: Db,
  command: { userId: string; code: string; nowMs: number },
): Promise<GiftClaimResult> {
  const { userId, code } = command;
  const nowMs = Math.floor(command.nowMs);
  const nowSeconds = Math.floor(nowMs / 1000);
  if (!/^\d{1,20}$/.test(userId)) throw new Error('Invalid user ID');
  if (!code) throw new Error('Invalid gift code');

  const users = db.collection<BotDocument>('users');
  const giftCodes = db.collection<BotDocument>('gift_codes');
  const deposits = db.collection<BotDocument>('deposit_requests');
  const settings = db.collection<BotDocument>('settings');

  const [userDoc, giftDoc, depositDoc, adminDoc, settingsDoc] = await Promise.all([
    users.findOne(
      { _id: USERS_DOC_ID },
      { projection: { [`data.users.${userId}`]: 1, 'data.payment_ledger': 1 } },
    ),
    giftCodes.findOne({ _id: GIFT_DOC_ID }, { projection: { data: 1 } }),
    deposits.findOne({ _id: DEPOSITS_DOC_ID }, { projection: { data: 1 } }),
    settings.findOne({ _id: ADMIN_DOC_ID }, { projection: { data: 1 } }),
    settings.findOne({ _id: SETTINGS_DOC_ID }, { projection: { data: 1 } }),
  ]);

  const userData = userDoc?.data as GiftInfo | undefined;
  const record = (userData?.users as GiftInfo | undefined)?.[userId];
  if (!isRecord(record)) {
    return { status: 'user_missing', balance: 0, amount: 0, expiresAt: 0 };
  }
  const currentBalance = numericBalance(record.balance);
  const fail = (
    status: GiftClaimStatus,
    extra: Partial<GiftClaimResult> = {},
  ): GiftClaimResult => ({ status, balance: currentBalance, amount: 0, expiresAt: 0, ...extra });

  // --- device verification gate (same rule as the bot) ---
  const adminIds = toIdSet(adminDoc?.data);
  adminIds.add(ownerId());
  const settingsData = isRecord(settingsDoc?.data) ? settingsDoc.data : {};
  const exemptIds = toIdSet(settingsData.verification_exempt_user_ids);
  const isAdmin = adminIds.has(userId);
  const verificationStatus = typeof record.verification_status === 'string'
    ? record.verification_status : '';
  if (!isAdmin && !exemptIds.has(userId)) {
    if (verificationStatus === 'failed') return fail('verification_failed');
    if (verificationStatus !== 'verified') return fail('not_verified');
  }

  // --- gift code lookup ---
  const giftData = isRecord(giftDoc?.data) ? giftDoc.data : {};
  const info = giftData[code];
  if (!isRecord(info)) return fail('invalid_code');

  const expiresAt = numeric(info.expires_at);
  if (expiresAt && nowSeconds >= expiresAt) return fail('expired', { expiresAt });

  const reward = Math.trunc(numeric(info.balance ?? info.points ?? 0));
  if (reward <= 0) return fail('invalid_reward', { expiresAt });

  // Fast paths from the bot's own claimed_by list (the atomic
  // reservation below is still the real guard against races).
  const claimedBy = Array.isArray(info.claimed_by) ? info.claimed_by : [];
  if (claimedBy.some((entry) => String(entry) === userId)) {
    return fail('already_claimed', { expiresAt });
  }
  const maxUsers = Math.max(1, Math.trunc(numeric(info.max_users ?? 1)));
  if (claimedBy.length >= maxUsers) return fail('limit_exceeded', { expiresAt });

  // --- audience eligibility (same rules as the bot) ---
  const depositRecords = isRecord(depositDoc?.data) ? depositDoc.data : {};
  const ledger = isRecord(userData?.payment_ledger) ? userData.payment_ledger : {};
  const { startMs, endMs } = istDayWindowMs(nowMs);
  let hasDeposit = false;
  let hasDepositToday = false;
  const consider = (entry: unknown, requirePaid: boolean) => {
    if (!isRecord(entry)) return;
    if (String(entry.user_id ?? '') !== userId) return;
    if (requirePaid && String(entry.status ?? 'paid').toLowerCase() !== 'paid') return;
    hasDeposit = true;
    const paidMs = paymentTimeMs(entry.paid_at ?? entry.payment_time ?? entry.completed_at
      ?? entry.leaderboard_at ?? entry.created_ms ?? entry.created_at);
    if (paidMs !== null && paidMs >= startMs && paidMs < endMs) hasDepositToday = true;
  };
  let scanned = 0;
  for (const entry of Object.values(depositRecords)) {
    consider(entry, true);
    scanned += 1;
    if (scanned >= MAX_DEPOSIT_SCAN) break;
  }
  if (!hasDeposit || !hasDepositToday) {
    for (const entry of Object.values(ledger)) consider(entry, false);
  }
  const facts: AudienceFacts = {
    hasDeposit,
    hasDepositToday,
    hasInvite: numericBalance(record.refs) > 0,
  };
  const rejection = audienceRejection(String(info.audience ?? 'all').toLowerCase(), facts);
  if (rejection) return fail('not_eligible', { reason: rejection, expiresAt });

  // --- reserve this user's claim atomically on the bot's document ---
  // Numeric Telegram ids are < 2^53, so Number(userId) matches the
  // bot's int entries in claimed_by exactly.
  const numericUserId = Number(userId);
  const codePath = `data.${code}`;
  const claimedPath = `${codePath}.claimed_by`;
  const reserveFilter = {
    _id: GIFT_DOC_ID,
    [codePath]: { $exists: true },
    [`${codePath}.expires_at`]: { $gt: nowSeconds },
    $expr: {
      $and: [
        { $not: [{ $in: [{ $literal: numericUserId }, { $ifNull: [`$${claimedPath}`, []] }] }] },
        { $lt: [{ $size: { $ifNull: [`$${claimedPath}`, []] } }, maxUsers] },
      ],
    },
  };
  const reserved = await giftCodes.findOneAndUpdate(
    reserveFilter,
    {
      $addToSet: { [claimedPath]: numericUserId },
      $set: { [`${codePath}.claimed_at.${userId}`]: nowSeconds },
    },
    { returnDocument: 'after', projection: { data: 1 } },
  );
  const reservedInfo = isRecord((reserved as BotDocument | null)?.data)
    ? ((reserved as BotDocument).data as GiftInfo)[code] : undefined;
  if (!isRecord(reservedInfo)) {
    // Guard failed: re-read to explain (already claimed / limit / expired).
    const fresh = await giftCodes.findOne(
      { _id: GIFT_DOC_ID },
      { projection: { [`data.${code}`]: 1 } },
    );
    const freshInfo = isRecord(fresh?.data) ? (fresh.data as GiftInfo)[code] : undefined;
    if (!isRecord(freshInfo)) return fail('invalid_code');
    const freshExpires = numeric(freshInfo.expires_at);
    if (freshExpires && nowSeconds >= freshExpires) return fail('expired', { expiresAt: freshExpires });
    const freshClaimed = Array.isArray(freshInfo.claimed_by) ? freshInfo.claimed_by : [];
    if (freshClaimed.some((entry) => String(entry) === userId)) {
      return fail('already_claimed', { expiresAt: freshExpires });
    }
    return fail('limit_exceeded', { expiresAt: freshExpires });
  }

  // --- credit the wallet (pipeline update, never a full-doc rewrite) ---
  const userPath = `data.users.${userId}`;
  const balanceField = `${userPath}.balance`;
  const giftTotalField = `${userPath}.gift_balance_total`;
  const current = {
    $convert: { input: { $ifNull: [`$${balanceField}`, 0] }, to: 'long', onError: 0, onNull: 0 },
  };
  const currentGift = {
    $convert: { input: { $ifNull: [`$${giftTotalField}`, 0] }, to: 'long', onError: 0, onNull: 0 },
  };
  let creditedRecord: Record<string, unknown> | null = null;
  try {
    const credited = await users.findOneAndUpdate(
      { _id: USERS_DOC_ID, [userPath]: { $exists: true } },
      [{
        $set: {
          [balanceField]: { $add: [current, reward] },
          [giftTotalField]: { $add: [currentGift, reward] },
        },
      }],
      { returnDocument: 'after', projection: { [`data.users.${userId}`]: 1 } },
    );
    const creditedUser = ((credited as BotDocument | null)?.data as GiftInfo | undefined)
      ?.users as GiftInfo | undefined;
    const candidate = creditedUser?.[userId];
    creditedRecord = isRecord(candidate) ? candidate : null;
  } catch {
    creditedRecord = null;
  }
  if (!creditedRecord) {
    // Wallet credit failed after reserving: release the reservation
    // so the user can retry, then report a save failure.
    await giftCodes.updateOne(
      { _id: GIFT_DOC_ID },
      {
        $pull: { [claimedPath]: numericUserId },
        $unset: { [`${codePath}.claimed_at.${userId}`]: '' },
      } as never,
    ).catch(() => undefined);
    return fail('save_failed', { expiresAt });
  }

  return { status: 'claimed', balance: numericBalance(creditedRecord.balance), amount: reward, expiresAt };
}
