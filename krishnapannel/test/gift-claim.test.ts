import type { Db } from 'mongodb';
import { describe, expect, it, vi } from 'vitest';
import { claimGiftCode } from '../server/gift-claim.js';

const userId = '987654321';

function mockDb({
  userRecord,
  giftInfo,
  claims,
}: {
  userRecord: Record<string, unknown>;
  giftInfo: Record<string, unknown>;
  claims?: Record<string, unknown>;
}) {
  const users = {
    findOne: vi.fn(async (_filter: unknown, options: { projection?: Record<string, number> }) => {
      const userPath = Object.keys(options?.projection ?? {}).find((key) => key.startsWith('data.users.'));
      const requestedUser = userPath?.slice('data.users.'.length).split('.')[0] ?? userId;
      return {
      _id: 'referral_data',
      data: { users: { [requestedUser]: userRecord }, payment_ledger: {} },
      };
    }),
    findOneAndUpdate: vi.fn(),
  };
  const giftCodes = {
    findOne: vi.fn(async (_filter: unknown, options: { projection?: Record<string, number> }) => {
      const codePath = Object.keys(options?.projection ?? {}).find((key) => key.startsWith('data.'));
      const code = codePath?.slice('data.'.length) ?? '';
      return { data: { [code]: giftInfo } };
    }),
    findOneAndUpdate: vi.fn(async (_filter: unknown, update: Record<string, unknown>) => {
      const claimedPath = Object.keys((update.$addToSet ?? {}) as Record<string, unknown>)[0] ?? '';
      const [, code] = claimedPath.split('.');
      return {
        _id: 'gift_codes',
        data: {
          [code]: {
            ...giftInfo,
            claimed_by: [Number(userId)],
            claim_status: { [userId]: 'pending' },
          },
        },
      };
    }),
    updateOne: vi.fn().mockResolvedValue({ acknowledged: true, matchedCount: 1 }),
  };
  const giftClaims = {
    findOne: vi.fn(async ({ _id }: { _id: string }) =>
      (claims ? { _id, claims } : null)),
    updateOne: vi.fn().mockResolvedValue({ acknowledged: true, matchedCount: 1, upsertedId: null }),
  };
  const settings = {
    findOne: vi.fn(async ({ _id }: { _id: string }) =>
      _id === 'admin_users'
        ? { _id, data: [] }
        : { _id, data: { verification_exempt_user_ids: [] } }),
  };
  const db = {
    collection: vi.fn((name: string) => {
      if (name === 'users') return users;
      if (name === 'gift_codes') return giftCodes;
      if (name === 'gift_claims') return giftClaims;
      if (name === 'settings') return settings;
      throw new Error(`Unexpected collection ${name}`);
    }),
  } as unknown as Db;
  return { db, users, giftCodes, giftClaims };
}

describe('Gift claim durability', () => {
  it('coalesces cold code/settings reads during a simultaneous claim burst', async () => {
    const code = `BURST_TEST_${Date.now()}`;
    const { db, giftCodes } = mockDb({
      userRecord: { verification_status: 'verified', balance: 10 },
      giftInfo: { balance: 15, max_users: 100, audience: 'all', claimed_by: [] },
    });

    const burstUsers = Array.from({ length: 300 }, (_, index) => String(1_000_000_000 + index));
    const results = await Promise.all(burstUsers.map((burstUserId) =>
      claimGiftCode(db, { userId: burstUserId, code, nowMs: Date.now() })));

    expect(results).toHaveLength(300);
    expect(giftCodes.findOne).toHaveBeenCalledTimes(1);
    const settings = db.collection('settings') as unknown as { findOne: ReturnType<typeof vi.fn> };
    expect(settings.findOne).toHaveBeenCalledTimes(2);
  });

  it('coalesces simultaneous retries for the same user and code', async () => {
    const code = `SAME_USER_BURST_${Date.now()}`;
    const { db, giftCodes } = mockDb({
      userRecord: { verification_status: 'verified', balance: 10 },
      giftInfo: { balance: 15, max_users: 100, audience: 'all', claimed_by: [] },
    });

    const results = await Promise.all(Array.from({ length: 4 }, () =>
      claimGiftCode(db, { userId, code, nowMs: Date.now() })));

    expect(results).toHaveLength(4);
    expect(results.every((result) => result === results[0])).toBe(true);
    expect(giftCodes.findOneAndUpdate).toHaveBeenCalledTimes(1);
  });

  it('replays a saved receipt as success without crediting a second time', async () => {
    const code = `REPLAY_TEST_${Date.now()}`;
    // Legacy receipts without a status were written only after the credit.
    const receipt = { amount: 20, balance_after: 45, claimed_at: 1_800_000_000 };
    const { db, users, giftCodes, giftClaims } = mockDb({
      userRecord: {
        verification_status: 'verified',
        balance: 45,
      },
      claims: { [code]: receipt },
      giftInfo: {
        balance: 20,
        max_users: 5,
        audience: 'all',
        claimed_by: [Number(userId)],
        expires_at: 1_799_999_999,
      },
    });

    const result = await claimGiftCode(db, { userId, code, nowMs: 1_800_000_000_000 });

    expect(result).toEqual({
      status: 'claimed', balance: 45, amount: 20, expiresAt: 0,
    });
    expect(users.findOneAndUpdate).not.toHaveBeenCalled();
    expect(giftCodes.findOneAndUpdate).not.toHaveBeenCalled();
    expect(giftClaims.updateOne).not.toHaveBeenCalled();
    expect(giftCodes.updateOne).toHaveBeenCalledWith(
      { _id: 'gift_codes', [`data.${code}`]: { $exists: true } },
      { $set: { [`data.${code}.claim_status.${userId}`]: 'credited' } },
    );
  });

  it('keeps the receipt in gift_claims and credits the wallet once with a ledger guard', async () => {
    const code = `REPLAY_TEST_${Date.now()}_NEW`;
    const claimTime = 1_800_000_000_000;
    const info = { balance: 15, max_users: 5, audience: 'all', claimed_by: [] };
    const { db, users, giftCodes, giftClaims } = mockDb({
      userRecord: { verification_status: 'verified', balance: 10 },
      giftInfo: info,
    });
    const claimRef = `gift_claim:${code}`;
    users.findOneAndUpdate.mockResolvedValue({
      _id: 'referral_data',
      data: {
        users: {
          [userId]: {
            balance: 25,
            balance_ledger: [{ kind: 'gift_code_claim', gift_ref: claimRef, balance_after: 25 }],
          },
        },
      },
    });
    giftCodes.findOneAndUpdate.mockResolvedValue({
      _id: 'gift_codes',
      data: {
        [code]: {
          ...info,
          claimed_by: [Number(userId)],
          claim_status: { [userId]: 'pending' },
        },
      },
    });

    const result = await claimGiftCode(db, { userId, code, nowMs: claimTime });

    expect(result).toEqual({ status: 'claimed', balance: 25, amount: 15, expiresAt: 0 });
    const [filter, pipeline] = users.findOneAndUpdate.mock.calls[0] as unknown as [
      Record<string, unknown>, Array<Record<string, unknown>>,
    ];
    expect(filter[`data.users.${userId}.balance_ledger`]).toEqual({
      $not: { $elemMatch: { gift_ref: claimRef } },
    });
    const setStage = pipeline[0].$set as Record<string, unknown>;
    expect(setStage).toHaveProperty(`data.users.${userId}.balance`);
    expect(setStage).toHaveProperty(`data.users.${userId}.balance_ledger`);
    expect(Object.keys(setStage).some((key) => key.includes('gift_claims'))).toBe(false);
    // Pending receipt first, then the credited receipt — never in `users`.
    const receiptUpdates = giftClaims.updateOne.mock.calls as unknown as Array<[Record<string, unknown>, Record<string, unknown>]>;
    expect(receiptUpdates[0]?.[0]).toEqual({ _id: userId, [`claims.${code}`]: { $exists: false } });
    expect((receiptUpdates[0]?.[1].$set as Record<string, unknown>)[`claims.${code}`])
      .toMatchObject({ status: 'pending', amount: 15 });
    const finalReceipt = (receiptUpdates.at(-1)?.[1].$set as Record<string, unknown>)[`claims.${code}`];
    expect(finalReceipt).toMatchObject({ status: 'credited', amount: 15, balance_after: 25 });
    const reserveFilter = giftCodes.findOneAndUpdate.mock.calls[0]?.[0] as Record<string, unknown>;
    expect(reserveFilter.$or).toEqual(expect.arrayContaining([
      { [`data.${code}.expires_at`]: { $exists: false } },
    ]));
  });
});
