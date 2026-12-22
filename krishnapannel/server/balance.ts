import type { Collection, Document, Filter } from 'mongodb';

type BotDocument = Document & { _id: string };
export const CHECK_OTP_COST = 2;
const BALANCE_DOC_ID = 'referral_data';
const LEDGER_LIMIT = 100;

export interface DebitCommand {
  userId: string;
  actionId: string;
  number: string;
  nowSeconds: number;
}

export interface DebitPlan {
  filter: Filter<BotDocument>;
  update: Document[];
}

export function createDebitPlan(command: DebitCommand): DebitPlan {
  if (!/^\d{1,20}$/.test(command.userId)) throw new Error('Invalid user ID');
  if (!/^[0-9a-f-]{36}$/i.test(command.actionId)) throw new Error('Invalid action ID');
  const userPath = `data.users.${command.userId}`;
  const balancePath = `${userPath}.balance`;
  const ledgerPath = `${userPath}.balance_ledger`;
  const currentBalance = { $convert: {
    input: { $ifNull: [`$${balancePath}`, 0] },
    to: 'long', onError: 0, onNull: 0,
  } };
  const ledger = { $cond: [{ $isArray: `$${ledgerPath}` }, `$${ledgerPath}`, []] };
  const eventIds = { $map: { input: ledger, as: 'entry', in: '$$entry.event_id' } };
  const balanceAfter = { $subtract: [currentBalance, CHECK_OTP_COST] };
  const event = {
    event_id: { $literal: command.actionId },
    kind: { $literal: 'check_otp' },
    amount: { $literal: -CHECK_OTP_COST },
    balance_after: balanceAfter,
    actor_id: { $literal: Number(command.userId) },
    note: { $literal: `Check OTP — ${command.number}` },
    at: { $literal: command.nowSeconds },
  };
  const append = { $concatArrays: [ledger, [event]] };

  return {
    filter: {
      _id: BALANCE_DOC_ID,
      [userPath]: { $exists: true },
      $expr: { $and: [
        { $gte: [currentBalance, CHECK_OTP_COST] },
        { $not: [{ $in: [{ $literal: command.actionId }, eventIds] }] },
      ] },
    },
    update: [{ $set: {
      [balancePath]: balanceAfter,
      [ledgerPath]: { $slice: [append, -LEDGER_LIMIT] },
    } }],
  };
}

function numericBalance(value: unknown): number {
  const parsed = typeof value === 'number' ? value : Number(value ?? 0);
  return Number.isFinite(parsed) ? Math.max(0, Math.trunc(parsed)) : 0;
}

function recordAt(document: Document | null, userId: string): Document | null {
  const data = document?.data as Document | undefined;
  const users = data?.users as Document | undefined;
  const record = users?.[userId];
  return record && typeof record === 'object' ? record as Document : null;
}

export async function readCheckOtpBalance(
  users: Collection<BotDocument>, userId: string,
): Promise<{ status: 'ok' | 'user_missing'; balance: number }> {
  if (!/^\d{1,20}$/.test(userId)) throw new Error('Invalid user ID');
  const document = await users.findOne({ _id: BALANCE_DOC_ID }, {
    projection: { [`data.users.${userId}`]: 1 },
  });
  const record = recordAt(document, userId);
  if (!record) return { status: 'user_missing', balance: 0 };
  return { status: 'ok', balance: numericBalance(record.balance) };
}

export async function chargeCheckOtp(
  users: Collection<BotDocument>, command: DebitCommand,
): Promise<{ status: 'charged' | 'duplicate' | 'insufficient' | 'user_missing'; balance: number }> {
  const plan = createDebitPlan(command);
  const updated = await users.findOneAndUpdate(plan.filter, plan.update, {
    returnDocument: 'after',
    projection: { [`data.users.${command.userId}`]: 1 },
  });
  const updatedRecord = recordAt(updated, command.userId);
  if (updatedRecord) return { status: 'charged', balance: numericBalance(updatedRecord.balance) };

  const ledgerPath = `data.users.${command.userId}.balance_ledger`;
  const duplicateDoc = await users.findOne({
    _id: BALANCE_DOC_ID,
    [`${ledgerPath}.event_id`]: command.actionId,
  }, { projection: { [`data.users.${command.userId}`]: 1 } });
  const duplicateRecord = recordAt(duplicateDoc, command.userId);
  if (duplicateRecord) return { status: 'duplicate', balance: numericBalance(duplicateRecord.balance) };

  const currentDoc = await users.findOne({ _id: BALANCE_DOC_ID }, {
    projection: { [`data.users.${command.userId}`]: 1 },
  });
  const currentRecord = recordAt(currentDoc, command.userId);
  if (!currentRecord) return { status: 'user_missing', balance: 0 };
  return { status: 'insufficient', balance: numericBalance(currentRecord.balance) };
}
