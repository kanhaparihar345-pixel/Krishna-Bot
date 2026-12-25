"""Move legacy OTP state and gift receipts out of the `users` document.

Before the split, everything about a Telegram user was stored inside one
shared document: ``users.referral_data.data.users.<id>``. That document grew
past MongoDB's 16 MiB limit because of per-user OTP history.

This script copies the remaining OTP billing fields

    otp_charge_event_keys, otp_manual_charge_keys, otp_charged_number_count,
    otp_historical_number_count, otp_number_charge_v1,
    watch_number_charged_count

into the ``user_data`` collection and the gift-code claim fields

    gift_claims, gift_balance_total, gift_balance_reset_total

into the ``gift_claims`` collection, then removes them from ``users``.
Wallet data (balance, deposits, referral state, profile) stays in ``users``.

The bot also runs the same migration on startup, so this script is optional;
it is useful to migrate a large database ahead of a deploy. It is safe to run
while the old bot is stopped and safe to re-run (every write is idempotent).

Usage:
    MONGO_URI="mongodb://..." python3 migrate_split_user_data.py [--dry-run]
"""

import argparse
import os
import sys
import time
from typing import Any, Dict, Iterable, List, Optional

from pymongo import MongoClient, UpdateOne

DATABASE_NAME = "krishna_otp_bot"
USERS_DOC_ID = "referral_data"
OTP_RECONCILIATION_VERSION = "otp_number_charge_v1"

LEGACY_OTP_USER_FIELDS = (
    "otp_charge_event_keys",
    "otp_manual_charge_keys",
    "otp_charged_number_count",
    "otp_historical_number_count",
    OTP_RECONCILIATION_VERSION,
    "watch_number_charged_count",
)
LEGACY_GIFT_USER_FIELDS = (
    "gift_claims",
    "gift_balance_total",
    "gift_balance_reset_total",
)
LEGACY_SPLIT_USER_FIELDS = LEGACY_OTP_USER_FIELDS + LEGACY_GIFT_USER_FIELDS
UNSET_BATCH_SIZE = 25


def _to_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _normalize_receipt(receipt: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(receipt, dict) or not receipt:
        return None
    normalized = dict(receipt)
    if not normalized.get("status"):
        normalized["status"] = "credited"
    return normalized


def _legacy_receipt_total(claims: Any) -> int:
    if not isinstance(claims, dict):
        return 0
    return sum(_to_int(receipt.get("amount")) for receipt in claims.values()
               if isinstance(receipt, dict))


def iter_legacy_users(users_collection) -> Iterable[Dict[str, Any]]:
    pipeline = [
        {"$match": {"_id": USERS_DOC_ID}},
        {"$project": {
            "entries": {"$objectToArray": {"$ifNull": ["$data.users", {}]}},
        }},
        {"$unwind": "$entries"},
        {"$match": {
            "entries.v": {"$type": "object"},
            "$or": [{f"entries.v.{field}": {"$exists": True}}
                    for field in LEGACY_SPLIT_USER_FIELDS],
        }},
        {"$project": {"user_key": "$entries.k", "user_value": "$entries.v"}},
    ]
    yield from users_collection.aggregate(pipeline, batchSize=32)


def build_operations(user_key: str, record: Dict[str, Any], now: float):
    user_data_ops = []
    gift_ops = []
    otp_fields = {field: record[field] for field in LEGACY_OTP_USER_FIELDS
                  if field in record}
    if otp_fields:
        user_data_ops.append(UpdateOne(
            {"_id": user_key},
            {"$setOnInsert": {**otp_fields, "created_at": now},
             "$set": {"updated_at": now}},
            upsert=True,
        ))
    gift_fields = {field: record[field] for field in LEGACY_GIFT_USER_FIELDS
                   if field in record}
    if gift_fields:
        gift_ops.append(UpdateOne(
            {"_id": user_key},
            {"$setOnInsert": {"created_at": now}, "$set": {"updated_at": now}},
            upsert=True,
        ))
        legacy_claims = gift_fields.pop("gift_claims", None)
        if isinstance(legacy_claims, dict):
            for code, receipt in legacy_claims.items():
                normalized = _normalize_receipt(receipt)
                if not normalized:
                    continue
                gift_ops.append(UpdateOne(
                    {"_id": user_key, f"claims.{code}": {"$exists": False}},
                    {"$set": {f"claims.{code}": normalized}},
                ))
        total = max(_to_int(gift_fields.pop("gift_balance_total", 0)),
                    _legacy_receipt_total(legacy_claims))
        if total > 0:
            gift_ops.append(UpdateOne(
                {"_id": user_key, "gift_balance_total": {"$exists": False}},
                {"$set": {"gift_balance_total": total}},
            ))
        reset_total = _to_int(gift_fields.pop("gift_balance_reset_total", 0))
        if reset_total > 0:
            gift_ops.append(UpdateOne(
                {"_id": user_key, "gift_balance_reset_total": {"$exists": False}},
                {"$set": {"gift_balance_reset_total": reset_total}},
            ))
    return user_data_ops, gift_ops


def flush_unset(users_collection, user_keys: List[str], dry_run: bool) -> None:
    if not user_keys or dry_run:
        return
    paths = {f"data.users.{key}.{field}": ""
             for key in user_keys for field in LEGACY_SPLIT_USER_FIELDS}
    users_collection.update_one({"_id": USERS_DOC_ID}, {"$unset": paths})


def migrate(mongo_uri: str, dry_run: bool = False) -> Dict[str, int]:
    client = MongoClient(mongo_uri, serverSelectionTimeoutMS=30000,
                         socketTimeoutMS=300000, appName="krishna-split-migration")
    try:
        db = client[DATABASE_NAME]
        users_collection = db["users"]
        user_data = db["user_data"]
        gift_claims = db["gift_claims"]
        stats = {"users_migrated": 0, "otp_users": 0, "gift_users": 0,
                 "otp_fields": 0, "gift_fields": 0}
        pending: List[str] = []
        for row in iter_legacy_users(users_collection):
            user_key = str(row.get("user_key", "") or "")
            record = row.get("user_value")
            if not user_key or not isinstance(record, dict):
                continue
            user_data_ops, gift_ops = build_operations(user_key, record, time.time())
            if not dry_run:
                if user_data_ops:
                    user_data.bulk_write(user_data_ops, ordered=False)
                if gift_ops:
                    gift_claims.bulk_write(gift_ops, ordered=False)
            stats["users_migrated"] += 1
            if user_data_ops:
                stats["otp_users"] += 1
                stats["otp_fields"] += sum(
                    1 for field in LEGACY_OTP_USER_FIELDS if field in record)
            if gift_ops:
                stats["gift_users"] += 1
                stats["gift_fields"] += sum(
                    1 for field in LEGACY_GIFT_USER_FIELDS if field in record)
            pending.append(user_key)
            if len(pending) >= UNSET_BATCH_SIZE:
                flush_unset(users_collection, pending, dry_run)
                pending = []
            if stats["users_migrated"] % 250 == 0:
                print(f"...{stats['users_migrated']} user records processed",
                      flush=True)
        flush_unset(users_collection, pending, dry_run)
        return stats
    finally:
        client.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true",
                        help="Only count records; do not write anything")
    args = parser.parse_args()
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    mongo_uri = os.getenv("MONGO_URI", "").strip()
    if not mongo_uri:
        print("MONGO_URI environment variable is required", file=sys.stderr)
        return 2
    stats = migrate(mongo_uri, dry_run=args.dry_run)
    mode = "DRY RUN (nothing written)" if args.dry_run else "done"
    print(f"Split user-data migration {mode}: {stats}")
    print("user_data now holds OTP keys/counters; gift_claims holds gift "
          "receipts; users keeps only wallet/profile data.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
