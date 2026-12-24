import type { Db } from 'mongodb';
import { describe, expect, it, vi } from 'vitest';
import { claimGiftCode } from '../server/gift-claim.js';

const userId = '987654321';

function mockDb({
  userRecord,
  giftInfo,
}: {
  userRecord: Record<string, unknown>;
  giftInfo: Record<string, unknown>;
}) {
  const users = {
    findOne: vi.fn().mockResolvedValue({
      _id: 'referral_data',
      data: { users: { [userId]: userRecord }, payment_ledger: {} },
    }),
    findOneAndUpdate: vi.fn(),
  };
  const giftCodes = {
    findOne: vi.fn(async (_filter: unknown, options: { projection?: Record<string, number> }) => {
      const codePath = Object.keys(options?.projection ?? {}).find((key) => key.startsWith('data.'));
      const code = codePath?.slice('data.'.length) ?? '';
      return { data: { [code]: giftInfo } };
    }),
    findOneAndUpdate: vi.fn().mockResolvedValue({
      _id: 'gift_codes',
      data: {
        REPLAY_TEST: {
          ...giftInfo,
          claimed_by: [Number(userId)],
          claim_status: { [userId]: 'pending' },
        },
      },
    }),
    updateOne: vi.fn().mockResolvedValue({ acknowledged: true, matchedCount: 1 }),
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
      if (name === 'settings') return settings;
      throw new Error(`Unexpected collection ${name}`);
    }),
  } as unknown as Db;
  return { db, users, giftCodes };
}

describe('Gift claim durability', () => {
  it('replays a saved receipt as success without crediting a second time', async () => {
    const code = `REPLAY_TEST_${Date.now()}`;
    const receipt = { amount: 20, balance_after: 45, claimed_at: 1_800_000_000 };
    const { db, users, giftCodes } = mockDb({
      userRecord: {
        verification_status: 'verified',
        balance: 45,
        gift_claims: { [code]: receipt },
      },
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
    expect(giftCodes.updateOne).toHaveBeenCalledWith(
      { _id: 'gift_codes', [`data.${code}`]: { $exists: true } },
      { $set: { [`data.${code}.claim_status.${userId}`]: 'credited' } },
    );
  });

  it('stores the credit receipt atomically with the balance and resumes non-expiring codes', async () => {
    const code = `REPLAY_TEST_${Date.now()}_NEW`;
    const claimTime = 1_800_000_000_000;
    const info = { balance: 15, max_users: 5, audience: 'all', claimed_by: [] };
    const { db, users, giftCodes } = mockDb({
      userRecord: { verification_status: 'verified', balance: 10 },
      giftInfo: info,
    });
    users.findOneAndUpdate.mockResolvedValue({
      _id: 'referral_data',
      data: {
        users: {
          [userId]: {
            verification_status: 'verified',
            balance: 25,
            gift_claims: { [code]: { amount: 15, balance_after: 25, claimed_at: 1_800_000_000 } },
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
    const [filter, update] = users.findOneAndUpdate.mock.calls[0] as unknown as [
      Record<string, unknown>, Array<Record<string, unknown>>,
    ];
    expect(filter[`data.users.${userId}.gift_claims.${code}`]).toEqual({ $exists: false });
    expect(update[0]?.$set).toHaveProperty(`data.users.${userId}.gift_claims.${code}`);
    const reserveFilter = giftCodes.findOneAndUpdate.mock.calls[0]?.[0] as Record<string, unknown>;
    expect(reserveFilter.$or).toEqual(expect.arrayContaining([
      { [`data.${code}.expires_at`]: { $exists: false } },
    ]));
  });
});
