"""Regression tests for the `users` / `user_data` / `gift_claims` split.

The shared `users.referral_data` document must only hold wallet/profile data.
OTP billing keys and gift-claim receipts are loaded from krishna.py and run
against in-memory fake collections that mimic the relevant Mongo behaviour.
"""

import ast
import asyncio
import copy
import logging
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional


SOURCE_PATH = Path(__file__).resolve().parents[1] / "krishna.py"
SOURCE = SOURCE_PATH.read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


class ReturnDocument:
    BEFORE = 0
    AFTER = 1


class UpdateOne:
    def __init__(self, filter, update, upsert=False):
        self.filter = filter
        self.update = update
        self.upsert = upsert


class DuplicateKeyError(Exception):
    def __init__(self):
        super().__init__("E11000 duplicate key")
        self.code = 11000


def load_functions(function_names, constant_names, namespace):
    nodes = []
    for node in TREE.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in function_names:
            nodes.append(node)
        elif isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in constant_names
                for target in node.targets):
            nodes.append(node)
    namespace.setdefault("application_stopping", False)
    namespace.setdefault("logger", logging.getLogger("split-storage-test"))
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE_PATH), "exec"),
         namespace)
    return namespace


SPLIT_FUNCTIONS = (
    "_split_doc_id", "strip_split_user_fields",
    "_user_data_update_one_with_retry", "_legacy_split_unset_stage",
    "user_data_add_otp_key", "user_data_remove_otp_key", "user_data_inc",
    "_normalize_legacy_gift_receipt", "_legacy_gift_receipt_amounts",
    "gift_claim_history_total", "_unset_legacy_split_fields",
    "migrate_split_user_fields_from_mongo",
    "gift_claim_ref", "load_gift_claim_receipt", "reserve_gift_claim_receipt",
    "_ledger_gift_claim_balance", "credit_gift_claim_once",
    "finalize_gift_claim_receipt", "claim_gift_code_atomic",
    "_ensure_user_record",
)
SPLIT_CONSTANTS = (
    "LEGACY_OTP_USER_FIELDS", "LEGACY_GIFT_USER_FIELDS", "LEGACY_SPLIT_USER_FIELDS",
    "OTP_RECONCILIATION_VERSION", "USER_DATA_OTP_KEY_LIMIT",
    "USER_DATA_MANUAL_KEY_LIMIT", "GIFT_CLAIM_LEDGER_REF_PREFIX",
)


def _evaluate(expr, record):
    """Evaluate the small subset of aggregation expressions used here."""
    if isinstance(expr, str) and expr.startswith("$"):
        current = record
        for part in expr[1:].split("."):
            if not isinstance(current, dict) or part not in current:
                return None
            current = current[part]
        return current
    if not isinstance(expr, dict):
        return expr
    if "$convert" in expr:
        convert = expr["$convert"]
        source = _evaluate(convert["input"], record)
        try:
            return int(source or 0)
        except (TypeError, ValueError):
            return 0
    if "$ifNull" in expr:
        value = _evaluate(expr["$ifNull"][0], record)
        return expr["$ifNull"][1] if value is None else value
    if "$add" in expr:
        return sum(_evaluate(part, record) for part in expr["$add"])
    if "$isArray" in expr:
        return isinstance(_evaluate(expr["$isArray"], record), list)
    if "$cond" in expr:
        cond, then_expr, else_expr = expr["$cond"]
        return _evaluate(then_expr if cond else else_expr, record)
    if "$concatArrays" in expr:
        result = []
        for part in expr["$concatArrays"]:
            value = _evaluate(part, record)
            result.extend(copy.deepcopy(value) if isinstance(value, list) else [value])
        return result
    if "$slice" in expr:
        array_expr, count = expr["$slice"]
        value = _evaluate(array_expr, record)
        return value[count:] if count < 0 else value[:count]
    if "$literal" in expr:
        return copy.deepcopy(expr["$literal"])
    return expr


def _elem_match(conditions, array):
    return any(isinstance(item, dict)
               and all(item.get(key) == value for key, value in conditions.items())
               for item in (array if isinstance(array, list) else []))


def _matches(record, conditions):
    for key, expected in conditions.items():
        value = _evaluate(f"${key}", record)
        if isinstance(expected, dict) and any(op.startswith("$") for op in expected):
            for op, operand in expected.items():
                if op == "$exists" and (value is not None) != operand:
                    return False
                if op == "$ne" and (value == operand or (
                        isinstance(value, list) and operand in value)):
                    return False
                if op == "$not" and _elem_match(operand.get("$elemMatch", {}), value):
                    return False
                if op == "$elemMatch" and _elem_match(operand, value):
                    return False
        elif value != expected:
            return False
    return True


class FakeUsersCollection:
    def __init__(self, users: Dict[str, Dict[str, Any]]):
        self.doc = {"_id": "referral_data",
                    "data": {"users": copy.deepcopy(users), "payment_ledger": {}}}
        self.find_one_and_update_calls = []
        self.fail_find_one_and_update_once = False

    async def find_one(self, query, projection=None):
        data = copy.deepcopy(self.doc)
        if projection:
            for path in projection:
                if path.startswith("data.users."):
                    parts = path.split(".")
                    uid = parts[2]
                    users = data["data"].get("users", {})
                    if uid not in users:
                        return None
                    user = users[uid]
                    # Support nested projections such as data.users.1.balance.
                    if len(parts) > 3 and not isinstance(user, dict):
                        return None
                    return {"_id": "referral_data", "data": {"users": {uid: user}}}
        return data

    async def find_one_and_update(self, query, pipeline, return_document=None,
                                  projection=None):
        self.find_one_and_update_calls.append((query, pipeline, return_document, projection))
        lose_reply = self.fail_find_one_and_update_once
        data = self.doc["data"]
        uid = next(key.split(".")[2] for key in query if key.startswith("data.users."))
        user = data["users"].get(uid)
        conditions = {k: v for k, v in query.items()
                      if not k.startswith("$") and k != "_id"}
        if lose_reply:
            self.fail_find_one_and_update_once = False
        if user is None or not _matches({"data": data}, conditions):
            if lose_reply:
                raise TimeoutError("simulated lost reply")
            return None
        record = data["users"][uid]
        set_stage = pipeline[0]["$set"]
        original = copy.deepcopy(record)
        new_record = copy.deepcopy(record)
        for path, expr in set_stage.items():
            field = path.split(".")[-1]
            # MongoDB evaluates every pipeline expression against the original
            # document, not against values set earlier in the same stage.
            value = _evaluate(expr, {"data": {"users": {uid: copy.deepcopy(original)}}})
            if isinstance(value, list):
                for entry in value:
                    if isinstance(entry, dict):
                        for entry_key, entry_value in list(entry.items()):
                            if isinstance(entry_value, dict):
                                entry[entry_key] = _evaluate(
                                    entry_value, {"data": {"users": {uid: copy.deepcopy(original)}}})
            new_record[field] = value
        data["users"][uid] = new_record
        if lose_reply:
            # The write committed but the reply was lost on the network.
            raise TimeoutError("simulated lost reply")
        return {"_id": "referral_data", "data": {"users": {uid: copy.deepcopy(new_record)}}}


class FakeDocCollection:
    def __init__(self, docs=None):
        self.docs = copy.deepcopy(docs or {})
        self.calls = []
        self.duplicate_once = False
        self.duplicate_payload = {}
        self.duplicate_on_mismatch = False

    async def find_one(self, query, projection=None):
        doc = self.docs.get(query.get("_id"))
        return copy.deepcopy(doc) if doc is not None else None

    async def update_one(self, query, update, upsert=False):
        self.calls.append(("update_one", query, update, upsert))
        doc_id = query.get("_id")
        doc = self.docs.get(doc_id)
        if doc is None and not upsert:
            return SimpleNamespace(acknowledged=True, matched_count=0, upserted_id=None)
        if doc is None:
            if self.duplicate_once:
                self.duplicate_once = False
                self.docs[doc_id] = {
                    "_id": doc_id, **copy.deepcopy(self.duplicate_payload)
                }  # concurrent insert
                raise DuplicateKeyError()
            doc = {"_id": doc_id}
            self.docs[doc_id] = doc
            for path, value in update.get("$setOnInsert", {}).items():
                self._set_path(doc, path, copy.deepcopy(value))
        if not _matches(doc, {k: v for k, v in query.items() if k != "_id"}):
            if upsert and self.duplicate_on_mismatch:
                raise DuplicateKeyError()
            return SimpleNamespace(acknowledged=True, matched_count=0, upserted_id=None)
        for path, value in update.get("$set", {}).items():
            self._set_path(doc, path, copy.deepcopy(value))
        for path, value in update.get("$inc", {}).items():
            self._set_path(doc, path, (doc.get(path, 0) or 0) + value)
        for path, spec in update.get("$push", {}).items():
            items = spec["$each"] if isinstance(spec, dict) else [spec]
            array = doc.get(path) or []
            array.extend(copy.deepcopy(items))
            limit = spec.get("$slice") if isinstance(spec, dict) else None
            if isinstance(limit, int) and limit < 0:
                array = array[limit:]
            doc[path] = array
        for path, value in update.get("$pull", {}).items():
            if isinstance(doc.get(path), list):
                doc[path] = [item for item in doc[path] if item != value]
        return SimpleNamespace(acknowledged=True, matched_count=1, upserted_id=None)

    async def bulk_write(self, operations, ordered=True):
        for operation in operations:
            if isinstance(operation.update.get("$setOnInsert"), dict) and \
                    "$set" in operation.update and len(operation.update) == 2 and \
                    not any(k.startswith("claims.") for k in operation.update["$set"]):
                await self.update_one(operation.filter, operation.update,
                                      upsert=operation.upsert)
            else:
                await self.update_one(operation.filter, operation.update,
                                      upsert=operation.upsert)
        return SimpleNamespace(acknowledged=True)

    @staticmethod
    def _set_path(doc, path, value):
        parts = path.split(".")
        current = doc
        for part in parts[:-1]:
            current = current.setdefault(part, {})
        current[parts[-1]] = value


class FakeUsersAggregateCollection(FakeUsersCollection):
    def __init__(self, users):
        super().__init__(users)
        self.unset_calls = []

    def aggregate(self, pipeline, batchSize=0):
        rows = []
        for key, record in self.doc["data"]["users"].items():
            if any(field in record for field in (
                    "otp_charge_event_keys", "otp_manual_charge_keys",
                    "otp_charged_number_count", "otp_historical_number_count",
                    "otp_number_charge_v1", "watch_number_charged_count",
                    "gift_claims", "gift_balance_total", "gift_balance_reset_total")):
                rows.append({"user_key": key, "user_value": copy.deepcopy(record)})
        return FakeAsyncCursor(rows)

    async def update_one(self, query, update, upsert=False):
        if "$unset" in update:
            self.unset_calls.append(update["$unset"])
            for path in update["$unset"]:
                parts = path.split(".")
                uid, field = parts[2], parts[3]
                record = self.doc["data"]["users"].get(uid)
                if isinstance(record, dict):
                    record.pop(field, None)
            return SimpleNamespace(acknowledged=True, matched_count=1, upserted_id=None)
        return SimpleNamespace(acknowledged=True, matched_count=1, upserted_id=None)


class FakeAsyncCursor:
    def __init__(self, rows):
        self.rows = iter(rows)

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self.rows)
        except StopIteration:
            raise StopAsyncIteration

    async def close(self):
        return None


class FakeGiftCodesCollection:
    def __init__(self, codes: Dict[str, Dict[str, Any]]):
        self.doc = {"_id": "gift_codes", "data": copy.deepcopy(codes)}
        self.calls = []

    async def find_one(self, query, projection=None):
        return copy.deepcopy(self.doc)

    async def update_one(self, query, update):
        self.calls.append(("update_one", query, update))
        data = self.doc["data"]
        for path, value in update.get("$set", {}).items():
            FakeDocCollection._set_path(self.doc, path, value)
        return SimpleNamespace(acknowledged=True, matched_count=1, upserted_id=None)

    async def find_one_and_update(self, query, update, return_document=None,
                                  projection=None):
        self.calls.append(("find_one_and_update", query, update))
        code = next(key.split(".")[1] for key in update["$addToSet"])
        claimed_path = next(iter(update["$addToSet"]))
        info = self.doc["data"].get(code)
        add_value = update["$addToSet"][claimed_path]
        user_id = add_value if not isinstance(add_value, list) else add_value[0]
        if not isinstance(info, dict):
            return None
        claimed = info.get("claimed_by", [])
        status = (info.get("claim_status") or {}).get(str(user_id), "")
        expires_at = info.get("expires_at", 0) or 0
        now_seconds = int(time.time())
        if expires_at and now_seconds >= expires_at:
            return None
        if not ((status == "pending" and user_id in claimed)
                or (user_id not in claimed and len(claimed) < max(1, int(info.get("max_users", 1))))):
            return None
        if user_id not in claimed:
            claimed.append(user_id)
        info["claimed_by"] = claimed
        info.setdefault("claim_status", {})[str(user_id)] = "pending"
        return copy.deepcopy(self.doc)


class SplitUserStorageTest(unittest.TestCase):
    def setUp(self):
        self.users = FakeUsersCollection({})
        self.user_data = FakeDocCollection()
        self.gift_claims = FakeDocCollection()
        self.gift_codes = FakeGiftCodesCollection({})
        self.referral_data = {"users": {}}
        self.ns = load_functions(SPLIT_FUNCTIONS, SPLIT_CONSTANTS, {
            "Any": Any, "Dict": Dict, "List": List, "Optional": Optional,
            "copy": copy, "time": time, "ReturnDocument": ReturnDocument,
            "UpdateOne": UpdateOne,
            "col_users": self.users,
            "col_user_data": self.user_data,
            "col_gift_claims": self.gift_claims,
            "col_gift_codes": self.gift_codes,
            "gift_codes_data": {},
            "referral_data": self.referral_data,
            "get_user_balance": self._get_user_balance,
        })

    def _get_user_balance(self, user_id):
        record = self.referral_data.setdefault("users", {}).setdefault(str(user_id), {})
        try:
            return max(0, int(record.get("balance", 0) or 0))
        except (TypeError, ValueError):
            return 0

    def _add_user(self, uid, **fields):
        record = {"balance": 0, "refs": 0}
        record.update(fields)
        self.users.doc["data"]["users"][str(uid)] = record
        self.referral_data["users"][str(uid)] = {"balance": record["balance"]}
        return record

    # --- per-OTP keys -----------------------------------------------------
    def test_otp_key_is_added_once(self):
        add_key = self.ns["user_data_add_otp_key"]
        first = asyncio.run(add_key(7, "otp_charge_event_keys", "hash-a", 1000))
        second = asyncio.run(add_key(7, "otp_charge_event_keys", "hash-b", 1000))
        third = asyncio.run(add_key(7, "otp_charge_event_keys", "hash-a", 1000))
        self.assertEqual((first, second, third), ("added", "added", "exists"))
        doc = self.user_data.docs["7"]
        self.assertEqual(doc["otp_charge_event_keys"], ["hash-a", "hash-b"])
        self.assertNotIn("data", doc)  # stored flat, not inside the users doc

    def test_otp_key_survives_concurrent_insert(self):
        add_key = self.ns["user_data_add_otp_key"]
        self.user_data.duplicate_once = True
        status = asyncio.run(add_key(8, "otp_charge_event_keys", "hash-x", 10))
        self.assertEqual(status, "added")
        self.assertEqual(self.user_data.docs["8"]["otp_charge_event_keys"], ["hash-x"])

    def test_otp_key_duplicate_upsert_race_is_reported_as_exists(self):
        add_key = self.ns["user_data_add_otp_key"]
        self.user_data.duplicate_once = True
        self.user_data.duplicate_payload = {"otp_charge_event_keys": ["hash-x"]}
        self.user_data.duplicate_on_mismatch = True
        status = asyncio.run(add_key(8, "otp_charge_event_keys", "hash-x", 10))
        self.assertEqual(status, "exists")
        self.assertEqual(self.user_data.docs["8"]["otp_charge_event_keys"], ["hash-x"])
        self.assertEqual(len(self.user_data.calls), 3)
        self.assertFalse(self.user_data.calls[-1][3])

    def test_user_data_counter_survives_concurrent_upsert(self):
        self.user_data.duplicate_once = True
        increment = self.ns["user_data_inc"]
        asyncio.run(increment(18, "otp_charged_number_count", 1))
        self.assertEqual(self.user_data.docs["18"]["otp_charged_number_count"], 1)
        self.assertEqual(len(self.user_data.calls), 2)

    def test_otp_key_list_is_bounded(self):
        add_key = self.ns["user_data_add_otp_key"]
        for index in range(5):
            asyncio.run(add_key(9, "otp_charge_event_keys", f"h{index}", 3))
        self.assertEqual(self.user_data.docs["9"]["otp_charge_event_keys"],
                         ["h2", "h3", "h4"])

    # --- migration ----------------------------------------------------------
    def test_migration_moves_otp_and_gift_fields_out_of_users(self):
        users = FakeUsersAggregateCollection({
            "1": {"balance": 10, "otp_charge_event_keys": ["a"],
                  "otp_charged_number_count": 3, "gift_claims": {"FREE": {"amount": 20, "balance_after": 30}},
                  "gift_balance_total": 20},
            "2": {"balance": 5},
        })
        self.ns["col_users"] = users
        migrate = self.ns["migrate_split_user_fields_from_mongo"]
        stats = asyncio.run(migrate())

        self.assertEqual(stats["users_migrated"], 1)
        self.assertEqual(users.doc["data"]["users"]["1"], {"balance": 10})
        self.assertEqual(self.user_data.docs["1"]["otp_charge_event_keys"], ["a"])
        self.assertEqual(self.user_data.docs["1"]["otp_charged_number_count"], 3)
        receipt = self.gift_claims.docs["1"]["claims"]["FREE"]
        self.assertEqual(receipt["status"], "credited")
        self.assertEqual(receipt["amount"], 20)
        self.assertEqual(self.gift_claims.docs["1"]["gift_balance_total"], 20)
        # A user without legacy fields is untouched.
        self.assertEqual(users.doc["data"]["users"]["2"], {"balance": 5})

    def test_migration_retries_user_data_upsert_duplicate_key(self):
        users = FakeUsersAggregateCollection({
            "18": {"balance": 1, "otp_charged_number_count": 4},
        })
        self.ns["col_users"] = users
        self.user_data.duplicate_once = True
        stats = asyncio.run(self.ns["migrate_split_user_fields_from_mongo"]())
        self.assertEqual(stats["users_migrated"], 1)
        self.assertEqual(self.user_data.docs["18"]["otp_charged_number_count"], 4)
        self.assertEqual(len(self.user_data.calls), 3)
        self.assertTrue(self.user_data.calls[0][3])
        self.assertTrue(self.user_data.calls[1][3])
        self.assertFalse(self.user_data.calls[2][3])

    def test_migration_is_idempotent(self):
        users = FakeUsersAggregateCollection({"1": {"balance": 1, "gift_claims": {
            "X": {"amount": 3, "status": "credited", "balance_after": 4}}}})
        self.ns["col_users"] = users
        migrate = self.ns["migrate_split_user_fields_from_mongo"]
        asyncio.run(migrate())
        second = asyncio.run(migrate())
        self.assertEqual(second["users_migrated"], 0)

    # --- gift claims ----------------------------------------------------------
    def test_legacy_receipt_is_treated_as_credited(self):
        load_receipt = self.ns["load_gift_claim_receipt"]
        self.gift_claims.docs["5"] = {"_id": "5", "claims": {"OLD": {"amount": 2, "balance_after": 9}}}
        receipt = asyncio.run(load_receipt(5, "OLD"))
        self.assertEqual(receipt["status"], "credited")
        self.assertIsNone(asyncio.run(load_receipt(5, "MISSING")))

    def test_gift_history_total_uses_credited_claims(self):
        total = self.ns["gift_claim_history_total"]
        self.assertEqual(total({"claims": {
            "A": {"amount": 5, "status": "credited"},
            "B": {"amount": 7, "status": "pending"},
        }, "gift_balance_total": 4}), 5)
        self.assertEqual(total({"gift_balance_total": 30}), 30)
        self.assertEqual(total(None), 0)

    def test_claim_credits_once_and_stores_receipt_outside_users(self):
        self._add_user(11, balance=10)
        self.gift_codes.doc["data"]["GIFT1"] = {"balance": 15, "max_users": 5}
        claim = self.ns["claim_gift_code_atomic"]

        status, balance = asyncio.run(claim(11, "GIFT1", 15, 5))
        self.assertEqual((status, balance), ("claimed", 25))
        record = self.users.doc["data"]["users"]["11"]
        self.assertEqual(record["balance"], 25)
        self.assertNotIn("gift_claims", record)
        self.assertNotIn("gift_balance_total", record)
        self.assertEqual(record["balance_ledger"][-1]["gift_ref"], "gift_claim:GIFT1")
        receipt = self.gift_claims.docs["11"]["claims"]["GIFT1"]
        self.assertEqual(receipt["status"], "credited")
        self.assertEqual(receipt["balance_after"], 25)
        self.assertEqual(self.gift_codes.doc["data"]["GIFT1"]["claim_status"]["11"], "credited")

        # Replay: success without a second credit.
        status, balance = asyncio.run(claim(11, "GIFT1", 15, 5))
        self.assertEqual((status, balance), ("claimed", 25))
        self.assertEqual(self.users.doc["data"]["users"]["11"]["balance"], 25)

    def test_retry_after_lost_reply_confirms_without_double_credit(self):
        self._add_user(12, balance=0)
        self.gift_codes.doc["data"]["GIFT2"] = {"balance": 9, "max_users": 5}
        self.users.fail_find_one_and_update_once = True
        claim = self.ns["claim_gift_code_atomic"]

        status, balance = asyncio.run(claim(12, "GIFT2", 9, 5))
        self.assertEqual((status, balance), ("claimed", 9))
        self.assertEqual(self.users.doc["data"]["users"]["12"]["balance"], 9)

        # A second retry (e.g. user sends the code again) must not credit again.
        status, balance = asyncio.run(claim(12, "GIFT2", 9, 5))
        self.assertEqual((status, balance), ("claimed", 9))
        self.assertEqual(self.users.doc["data"]["users"]["12"]["balance"], 9)

    def test_pending_receipt_resumes_without_double_credit(self):
        self._add_user(13, balance=5, balance_ledger=[
            {"kind": "gift_code_claim", "amount": 7, "gift_ref": "gift_claim:GIFT3",
             "balance_after": 12}])
        self.gift_codes.doc["data"]["GIFT3"] = {
            "balance": 7, "max_users": 5, "claimed_by": [13],
            "claim_status": {"13": "pending"}}
        self.gift_claims.docs["13"] = {"_id": "13", "claims": {
            "GIFT3": {"status": "pending", "amount": 7}}}
        claim = self.ns["claim_gift_code_atomic"]

        status, balance = asyncio.run(claim(13, "GIFT3", 7, 5))
        self.assertEqual((status, balance), ("claimed", 12))
        self.assertEqual(self.users.doc["data"]["users"]["13"]["balance"], 5)
        self.assertEqual(self.gift_claims.docs["13"]["claims"]["GIFT3"]["status"], "credited")


if __name__ == "__main__":
    unittest.main()
