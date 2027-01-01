import ast
import asyncio
import unittest
from pathlib import Path
from typing import Any


SOURCE_PATH = Path(__file__).resolve().parents[1] / "krishna.py"


class FakeCollection:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error

    async def find_one(self, _query):
        if self.error is not None:
            raise self.error
        return self.result


class FakeCursor:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self.rows)
        except StopIteration:
            raise StopAsyncIteration

    async def close(self):
        self.closed = True


class FakeAggregateCollection:
    def __init__(self, rows):
        self.cursor = FakeCursor(rows)
        self.pipeline = None
        self.batch_size = None

    def aggregate(self, pipeline, *, batchSize):
        self.pipeline = pipeline
        self.batch_size = batchSize
        return self.cursor


class MongoStartupReadSafetyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SOURCE_PATH.read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.source)

    def _load_db_load_doc(self):
        function = next(
            node for node in self.tree.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "db_load_doc"
        )
        logged = []
        namespace = {
            "Any": Any,
            "log_error_metric": logged.append,
        }
        exec(
            compile(ast.Module(body=[function], type_ignores=[]),
                    str(SOURCE_PATH), "exec"),
            namespace,
        )
        return namespace["db_load_doc"], logged

    def _load_required_user_state(self, collection):
        function = next(
            node for node in self.tree.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "db_load_required_user_state"
        )
        helpers = [
            node for node in self.tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "strip_split_user_fields"
        ]
        self.assertEqual(len(helpers), 1)
        namespace = {
            "Any": Any,
            "Dict": dict,
            "List": list,
            "Optional": __import__("typing").Optional,
            "col_users": collection,
            "copy": __import__("copy"),
            "LEGACY_SPLIT_USER_FIELDS": (
                "otp_charge_event_keys", "otp_manual_charge_keys",
                "otp_charged_number_count", "otp_historical_number_count",
                "otp_number_charge_v1", "watch_number_charged_count",
                "gift_claims", "gift_balance_total", "gift_balance_reset_total",
            ),
        }
        exec(
            compile(ast.Module(body=helpers + [function], type_ignores=[]),
                    str(SOURCE_PATH), "exec"),
            namespace,
        )
        return asyncio.run(namespace["db_load_required_user_state"]())

    def test_missing_document_uses_declared_default(self):
        load_doc, _logged = self._load_db_load_doc()
        default = {"safe": "declared-default"}
        result = asyncio.run(
            load_doc(FakeCollection(result=None), "optional", default,
                     raise_on_error=True)
        )
        self.assertEqual(result, default)

    def test_valid_document_returns_saved_data(self):
        load_doc, _logged = self._load_db_load_doc()
        saved = {"saved": [1, 2, 3]}
        result = asyncio.run(
            load_doc(FakeCollection(result={"_id": "settings", "data": saved}),
                     "settings", {}, raise_on_error=True)
        )
        self.assertEqual(result, saved)

    def test_startup_read_error_is_not_converted_to_default(self):
        load_doc, logged = self._load_db_load_doc()
        error = TimeoutError("simulated Mongo read timeout")
        with self.assertRaisesRegex(TimeoutError, "simulated Mongo read timeout"):
            asyncio.run(
                load_doc(FakeCollection(error=error), "settings", {},
                         raise_on_error=True)
            )
        self.assertEqual(len(logged), 4)
        self.assertIn("DB Load Error [settings]", logged[-1])

    def test_read_error_raises_by_default(self):
        load_doc, logged = self._load_db_load_doc()
        with self.assertRaisesRegex(TimeoutError, "temporary"):
            asyncio.run(
                load_doc(FakeCollection(error=TimeoutError("temporary")),
                         "settings", {})
            )
        self.assertEqual(len(logged), 4)

    def test_explicit_read_only_fallback_remains_available(self):
        load_doc, logged = self._load_db_load_doc()
        default = {"read-only-fallback": True}
        result = asyncio.run(
            load_doc(FakeCollection(error=TimeoutError("temporary")),
                     "settings", default, raise_on_error=False)
        )
        self.assertEqual(result, default)
        self.assertEqual(len(logged), 4)

    def test_every_startup_optional_read_uses_strict_helper(self):
        function = next(
            node for node in self.tree.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "load_all_from_mongodb"
        )
        calls = [
            node.func.id for node in ast.walk(function)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        ]
        self.assertGreaterEqual(calls.count("db_load_doc_strict"), 20)
        self.assertEqual(calls.count("db_load_doc"), 0)

    def test_both_mongo_client_constructions_share_configurable_timeouts(self):
        self.assertEqual(self.source.count(
            "serverSelectionTimeoutMS=MONGO_SERVER_SELECTION_TIMEOUT_MS,"), 2)
        self.assertEqual(self.source.count(
            "socketTimeoutMS=MONGO_SOCKET_TIMEOUT_MS,"), 2)
        self.assertIn(
            '"MONGO_SERVER_SELECTION_TIMEOUT_MS", 30000, 5000, 120000)',
            self.source,
        )
        self.assertIn(
            '"MONGO_SOCKET_TIMEOUT_MS", 300000, 30000, 600000)',
            self.source,
        )

    def test_both_mongo_clients_enable_zlib_wire_compression(self):
        self.assertIn('MONGO_COMPRESSORS = "zlib"', self.source)
        self.assertIn("MONGO_ZLIB_COMPRESSION_LEVEL = 1", self.source)
        self.assertEqual(
            self.source.count("compressors=MONGO_COMPRESSORS,"), 2)
        self.assertEqual(
            self.source.count(
                "zlibCompressionLevel=MONGO_ZLIB_COMPRESSION_LEVEL,"), 2)

    def test_required_user_state_is_reconstructed_from_streamed_rows(self):
        saved_metadata = {
            "payment_ledger": {"ledger-1": {"amount": 25}},
            "leaderboard": {"started_at": 123},
        }
        user_a = {"balance": 17, "refs": 2, "nested": [1, {"x": True}]}
        user_b = {"balance": 0, "refs": 0, "name": "user-b"}
        collection = FakeAggregateCollection([
            {
                "data_type": "object", "users_type": "object",
                "entry_index": 0, "metadata": saved_metadata,
                "user_key": "101", "user_value": user_a,
            },
            {
                "data_type": "object", "users_type": "object",
                "entry_index": 1, "user_key": "202", "user_value": user_b,
            },
        ])

        result = self._load_required_user_state(collection)

        self.assertEqual(result, {
            **saved_metadata,
            "users": {"101": user_a, "202": user_b},
        })
        self.assertEqual(collection.batch_size, 64)
        self.assertEqual(collection.pipeline[0], {"$match": {"_id": "referral_data"}})
        self.assertTrue(collection.cursor.closed)

    def test_required_user_state_drops_legacy_split_fields_from_cache(self):
        saved_metadata = {"payment_ledger": {"ledger-1": {"amount": 25}}}
        legacy_user = {
            "balance": 9,
            "gift_claims": {"CODE": {"amount": 5, "balance_after": 9}},
            "otp_charge_event_keys": ["hash"],
            "otp_charged_number_count": 4,
        }
        collection = FakeAggregateCollection([
            {
                "data_type": "object", "users_type": "object",
                "entry_index": 0, "metadata": saved_metadata,
                "user_key": "303", "user_value": legacy_user,
            },
        ])

        result = self._load_required_user_state(collection)

        self.assertEqual(result["users"]["303"], {"balance": 9})
        # The streamed row is not mutated in place.
        self.assertEqual(legacy_user["otp_charged_number_count"], 4)

    def test_required_user_state_rejects_invalid_shape_and_missing_document(self):
        invalid = FakeAggregateCollection([{
            "data_type": "object", "users_type": "array",
            "entry_index": 0, "metadata": {},
        }])
        with self.assertRaisesRegex(RuntimeError, "missing or invalid"):
            self._load_required_user_state(invalid)

        missing = FakeAggregateCollection([])
        with self.assertRaisesRegex(RuntimeError, "missing or invalid"):
            self._load_required_user_state(missing)


if __name__ == "__main__":
    unittest.main()
