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
  if (typeof value !== 'string') return '';
  const code = value.trim().toUpperCase();
  return /^[A-Z0-9_-]{3,64}$/.test(code) ? code : '';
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

// --- short-lived caches (values change rarely; claim stays safe
// because the atomic reservation below is the real guard) ---
const CODE_CACHE_MS = 15_000;
const SETTINGS_CACHE_MS = 60_000;
interface CodeCacheEntry { info: GiftInfo; at: number }
const codeCache = new Map<string, CodeCacheEntry>();
const codeReadsInFlight = new Map<string, Promise<BotDocument | null>>();
type SettingsCache = { adminIds: Set<string>; exemptIds: Set<string>; at: number };
let settingsCache: SettingsCache | null = null;
let settingsReadInFlight: Promise<SettingsCache> | null = null;

async function cachedSettings(db: Db, nowMs: number) {
  if (settingsCache && nowMs - settingsCache.at < SETTINGS_CACHE_MS) return settingsCache;
  if (settingsReadInFlight) return settingsReadInFlight;
  const settings = db.collection<BotDocument>('settings');
  const pending = (async (): Promise<SettingsCache> => {
    const [adminDoc, settingsDoc] = await Promise.all([
      settings.findOne({ _id: ADMIN_DOC_ID }, { projection: { data: 1 } }),
      settings.findOne({ _id: SETTINGS_DOC_ID }, { projection: { data: 1 } }),
    ]);
    const adminIds = toIdSet(adminDoc?.data);
    adminIds.add(ownerId());
    const settingsData = isRecord(settingsDoc?.data) ? settingsDoc.data : {};
    const loaded = {
      adminIds,
      exemptIds: toIdSet(settingsData.verification_exempt_user_ids),
      at: nowMs,
    };
    settingsCache = loaded;
    return loaded;
  })();
  settingsReadInFlight = pending;
  try {
    return await pending;
  } finally {
    if (settingsReadInFlight === pending) settingsReadInFlight = null;
  }
}

/**
 * Claim a gift code for a logged-in panel user — FAST PATH.
 *
 * The bot stores every code inside one `gift_codes` document and
 * rewrites that whole document on each claim, which is what made
 * bot-side claiming hang under load. This module claims directly on
 * the bot's own documents with small atomic updates, so the bot and
 * the panel always share one truth:
 *
 *  1. Targeted reads: only this user's record + payment ledger
 *     (projection) and only this code's subdocument. No full-document
 *     downloads. The code subdocument is cached for 15s; claimed_by
 *     from the cache is used only as a hint — atomic reservation is
 *     still the real guard.
 *  2. Reserve with ONE guarded atomic update on the `gift_codes`
 *     document: the user must not already be in `claimed_by`
 *     (numeric Telegram id, same as the bot) and the array size must
 *     be below `max_users`. `$addToSet` is atomic, so simultaneous
 *     claims can never both pass.
 *  3. Credit the wallet and write a per-code receipt in one pipeline
 *     update. A pending reservation is resumed safely after interruptions;
 *     ambiguous outcomes are never reported as success or double-credited.
 *
 * Audience codes ('all' is the common case) skip the deposit scan
 * entirely. Deposit/invite audiences read the deposit document but
 * only until this user's paid entry is found (early exit).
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
  const codePath = `data.${code}`;
  const claimedPath = `${codePath}.claimed_by`;
  const statusPath = `${codePath}.claim_status.${userId}`;
  const receiptPath = `data.users.${userId}.gift_claims.${code}`;
  const userPath = `data.users.${userId}`;

  // --- one targeted read: this user + ledger, this code only ---
  const cached = codeCache.get(code);
  let giftRead: Promise<BotDocument | null>;
  if (cached && nowMs - cached.at < CODE_CACHE_MS) {
    giftRead = Promise.resolve(null);
  } else {
    let pending = codeReadsInFlight.get(code);
    if (!pending) {
      pending = giftCodes.findOne(
        { _id: GIFT_DOC_ID },
        { projection: { [codePath]: 1 } },
      ).then((document) => {
        const data = document?.data as GiftInfo | undefined;
        const info = data?.[code];
        if (isRecord(info)) codeCache.set(code, { info, at: Date.now() });
        return document;
      }).finally(() => {
        if (codeReadsInFlight.get(code) === pending) codeReadsInFlight.delete(code);
      });
      codeReadsInFlight.set(code, pending);
    }
    giftRead = pending;
  }
  const [userDoc, giftDoc] = await Promise.all([
    users.findOne(
      { _id: USERS_DOC_ID },
      { projection: { [`data.users.${userId}`]: 1, 'data.payment_ledger': 1 } },
    ),
    giftRead,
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

  // A committed receipt is authoritative. If the prior HTTP response was
  // lost, replay success without crediting the wallet a second time.
  const oldClaims = isRecord(record.gift_claims) ? record.gift_claims : {};
  const oldReceipt = oldClaims[code];
  if (isRecord(oldReceipt)) {
    const receiptAmount = Math.max(0, Math.trunc(numeric(oldReceipt.amount)));
    const receiptBalance = numericBalance(oldReceipt.balance_after);
    await giftCodes.updateOne(
      { _id: GIFT_DOC_ID, [codePath]: { $exists: true } },
      { $set: { [statusPath]: 'credited' } },
    ).catch(() => undefined);
    return { status: 'claimed', balance: receiptBalance, amount: receiptAmount, expiresAt: 0 };
  }

  // --- gift code info (cache or fresh targeted read) ---
  let info: GiftInfo;
  if (cached && nowMs - cached.at < CODE_CACHE_MS) {
    info = cached.info;
  } else {
    const freshInfo = isRecord(giftDoc?.data) ? (giftDoc.data as GiftInfo)[code] : undefined;
    if (!isRecord(freshInfo)) return fail('invalid_code');
    info = freshInfo;
    codeCache.set(code, { info, at: nowMs });
  }

  const expiresAt = numeric(info.expires_at);
  if (expiresAt && nowSeconds >= expiresAt) return fail('expired', { expiresAt });

  const reward = Math.trunc(numeric(info.balance ?? info.points ?? 0));
  if (reward <= 0) return fail('invalid_reward', { expiresAt });

  // claimed_by can contain a reservation from a process that stopped between
  // reserving a slot and crediting the wallet. Do not call that success or
  // reject it permanently; the guarded update below resumes pending claims.
  const maxUsers = Math.max(1, Math.trunc(numeric(info.max_users ?? 1)));

  // --- device verification gate (same rule as the bot, cached settings) ---
  const { adminIds, exemptIds } = await cachedSettings(db, nowMs);
  const isAdmin = adminIds.has(userId);
  const verificationStatus = typeof record.verification_status === 'string'
    ? record.verification_status : '';
  if (!isAdmin && !exemptIds.has(userId)) {
    if (verificationStatus === 'failed') return fail('verification_failed');
    if (verificationStatus !== 'verified') return fail('not_verified');
  }

  // --- audience eligibility (same rules as the bot) ---
  const audience = String(info.audience ?? 'all').toLowerCase();
  if (audience !== 'all') {
    const depositDoc = await db.collection<BotDocument>('deposit_requests')
      .findOne({ _id: DEPOSITS_DOC_ID }, { projection: { data: 1 } });
    const depositRecords = isRecord(depositDoc?.data) ? depositDoc.data : {};
    const ledger = isRecord(userData?.payment_ledger) ? userData.payment_ledger : {};
    const { startMs, endMs } = istDayWindowMs(nowMs);
    let hasDeposit = false;
    let hasDepositToday = false;
    const consider = (entry: unknown, requirePaid: boolean): boolean => {
      if (!isRecord(entry)) return false;
      if (String(entry.user_id ?? '') !== userId) return false;
      if (requirePaid && String(entry.status ?? 'paid').toLowerCase() !== 'paid') return false;
      hasDeposit = true;
      const paidMs = paymentTimeMs(entry.paid_at ?? entry.payment_time ?? entry.completed_at
        ?? entry.leaderboard_at ?? entry.created_ms ?? entry.created_at);
      if (paidMs !== null && paidMs >= startMs && paidMs < endMs) hasDepositToday = true;
      return true;
    };
    // Early exit: stop scanning as soon as both facts are known.
    let scanned = 0;
    for (const entry of Object.values(depositRecords)) {
      consider(entry, true);
      scanned += 1;
      if (hasDeposit && hasDepositToday) break;
      if (scanned >= MAX_DEPOSIT_SCAN) break;
    }
    if (!hasDeposit || !hasDepositToday) {
      for (const entry of Object.values(ledger)) {
        consider(entry, false);
        if (hasDeposit && hasDepositToday) break;
      }
    }
    const facts: AudienceFacts = {
      hasDeposit,
      hasDepositToday,
      hasInvite: numericBalance(record.refs) > 0,
    };
    const rejection = audienceRejection(audience, facts);
    if (rejection) return fail('not_eligible', { reason: rejection, expiresAt });
  }

  // --- reserve this user's claim atomically on the bot's document ---
  // Numeric Telegram ids are < 2^53, so Number(userId) matches the
  // bot's int entries in claimed_by exactly.
  const numericUserId = Number(userId);
  const reserveFilter = {
    _id: GIFT_DOC_ID,
    [codePath]: { $exists: true },
    $or: [
      { [`${codePath}.expires_at`]: { $exists: false } },
      { [`${codePath}.expires_at`]: null },
      { [`${codePath}.expires_at`]: { $lte: 0 } },
      { [`${codePath}.expires_at`]: { $gt: nowSeconds } },
    ],
    $expr: {
      $let: {
        vars: {
          claims: { $ifNull: [`$${claimedPath}`, []] },
          claimStatus: { $ifNull: [`$${statusPath}`, ''] },
        },
        in: {
          $or: [
            { $and: [
              { $eq: ['$$claimStatus', 'pending'] },
              { $in: [{ $literal: numericUserId }, '$$claims'] },
            ] },
            { $and: [
              { $not: [{ $in: [{ $literal: numericUserId }, '$$claims'] }] },
              { $lt: [{ $size: '$$claims' }, maxUsers] },
            ] },
          ],
        },
      },
    },
  };
  const reserved = await giftCodes.findOneAndUpdate(
    reserveFilter,
    {
      $addToSet: { [claimedPath]: numericUserId },
      $set: {
        [`${codePath}.claimed_at.${userId}`]: nowSeconds,
        [statusPath]: 'pending',
      },
    },
    { returnDocument: 'after', projection: { [codePath]: 1 } },
  );
  const reservedInfo = isRecord((reserved as BotDocument | null)?.data)
    ? ((reserved as BotDocument).data as GiftInfo)[code] : undefined;
  if (!isRecord(reservedInfo)) {
    // Another request for this same Telegram user may have completed between
    // our initial read and reservation. Confirm its receipt before returning
    // "already claimed", so concurrent retries still receive success.
    const completed = await users.findOne(
      { _id: USERS_DOC_ID },
      { projection: { [userPath]: 1 } },
    ).catch(() => null);
    const completedUser = ((completed?.data as GiftInfo | undefined)?.users as GiftInfo | undefined)
      ?.[userId];
    const completedReceipt = isRecord(completedUser)
      && isRecord(completedUser.gift_claims)
      ? completedUser.gift_claims[code] : undefined;
    if (isRecord(completedReceipt)) {
      await giftCodes.updateOne(
        { _id: GIFT_DOC_ID, [codePath]: { $exists: true } },
        { $set: { [statusPath]: 'credited' } },
      ).catch(() => undefined);
      return {
        status: 'claimed',
        balance: numericBalance(completedReceipt.balance_after),
        amount: Math.max(0, Math.trunc(numeric(completedReceipt.amount))),
        expiresAt,
      };
    }
    // Guard failed: re-read this code only to explain
    // (already claimed / limit / expired / deleted).
    const fresh = await giftCodes.findOne(
      { _id: GIFT_DOC_ID },
      { projection: { [codePath]: 1 } },
    );
    const freshInfo = isRecord(fresh?.data) ? (fresh.data as GiftInfo)[code] : undefined;
    if (!isRecord(freshInfo)) {
      codeCache.delete(code);
      return fail('invalid_code');
    }
    codeCache.set(code, { info: freshInfo, at: nowMs });
    const freshExpires = numeric(freshInfo.expires_at);
    if (freshExpires && nowSeconds >= freshExpires) return fail('expired', { expiresAt: freshExpires });
    const freshClaimed = Array.isArray(freshInfo.claimed_by) ? freshInfo.claimed_by : [];
    const freshStatus = isRecord(freshInfo.claim_status)
      ? String(freshInfo.claim_status[userId] ?? '') : '';
    if (freshClaimed.some((entry) => String(entry) === userId)
        && freshStatus !== 'pending') {
      return fail('already_claimed', { expiresAt: freshExpires });
    }
    return fail('limit_exceeded', { expiresAt: freshExpires });
  }
  // Keep the cache warm with the post-reservation state.
  codeCache.set(code, { info: reservedInfo, at: nowMs });

  // --- credit the wallet (pipeline update, never a full-doc rewrite) ---
  const balanceField = `${userPath}.balance`;
  const giftTotalField = `${userPath}.gift_balance_total`;
  const current = {
    $convert: { input: { $ifNull: [`$${balanceField}`, 0] }, to: 'long', onError: 0, onNull: 0 },
  };
  const currentGift = {
    $convert: { input: { $ifNull: [`$${giftTotalField}`, 0] }, to: 'long', onError: 0, onNull: 0 },
  };
  let creditedRecord: Record<string, unknown> | null = null;
  const receiptAt = nowSeconds;
  try {
    const credited = await users.findOneAndUpdate(
      {
        _id: USERS_DOC_ID,
        [userPath]: { $exists: true },
        [receiptPath]: { $exists: false },
      },
      [{
        $set: {
          [balanceField]: { $add: [current, reward] },
          [giftTotalField]: { $add: [currentGift, reward] },
          [receiptPath]: {
            amount: reward,
            balance_after: { $add: [current, reward] },
            claimed_at: receiptAt,
          },
        },
      }],
      { returnDocument: 'after', projection: { [`data.users.${userId}`]: 1 } },
    );
    const creditedUser = ((credited as BotDocument | null)?.data as GiftInfo | undefined)
      ?.users as GiftInfo | undefined;
    const candidate = creditedUser?.[userId];
    creditedRecord = isRecord(candidate) ? candidate : null;
  } catch {
    // Mongo may commit and then lose the reply. Confirm the per-user receipt
    // before deciding whether the credit failed.
    try {
      const confirmed = await users.findOne(
        { _id: USERS_DOC_ID },
        { projection: { [userPath]: 1 } },
      );
      const confirmedUser = ((confirmed?.data as GiftInfo | undefined)?.users as GiftInfo | undefined)
        ?.[userId];
      if (isRecord(confirmedUser) && isRecord((confirmedUser.gift_claims as GiftInfo | undefined)?.[code])) {
        creditedRecord = confirmedUser;
      }
    } catch {
      creditedRecord = null;
    }
  }
  if (!creditedRecord) {
    const confirmed = await users.findOne(
      { _id: USERS_DOC_ID },
      { projection: { [userPath]: 1 } },
    ).catch(() => null);
    const confirmedUser = ((confirmed?.data as GiftInfo | undefined)?.users as GiftInfo | undefined)
      ?.[userId];
    if (isRecord(confirmedUser) && isRecord((confirmedUser.gift_claims as GiftInfo | undefined)?.[code])) {
      creditedRecord = confirmedUser;
    }
  }
  if (!creditedRecord) {
    // Keep the reservation marked pending. A retry can resume safely; never
    // release an ambiguous reservation and risk crediting twice.
    return fail('save_failed', { expiresAt });
  }

  await giftCodes.updateOne(
    { _id: GIFT_DOC_ID, [codePath]: { $exists: true } },
    { $set: { [statusPath]: 'credited' } },
  ).catch(() => undefined);
  const finalInfo = { ...reservedInfo, claim_status: {
    ...(isRecord(reservedInfo.claim_status) ? reservedInfo.claim_status : {}),
    [userId]: 'credited',
  } };
  codeCache.set(code, { info: finalInfo, at: nowMs });
  const receipt = ((creditedRecord.gift_claims as GiftInfo | undefined)?.[code]);
  const resultAmount = isRecord(receipt) ? Math.max(0, Math.trunc(numeric(receipt.amount))) : reward;
  const resultBalance = isRecord(receipt)
    ? numericBalance(receipt.balance_after) : numericBalance(creditedRecord.balance);
  return { status: 'claimed', balance: resultBalance, amount: resultAmount, expiresAt };
}
