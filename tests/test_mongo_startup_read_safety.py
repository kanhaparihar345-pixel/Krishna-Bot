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
        self.assertEqual(len(logged), 1)
        self.assertIn("DB Load Error [settings]", logged[0])

    def test_read_error_raises_by_default(self):
        load_doc, logged = self._load_db_load_doc()
        with self.assertRaisesRegex(TimeoutError, "temporary"):
            asyncio.run(
                load_doc(FakeCollection(error=TimeoutError("temporary")),
                         "settings", {})
            )
        self.assertEqual(len(logged), 1)

    def test_explicit_read_only_fallback_remains_available(self):
        load_doc, logged = self._load_db_load_doc()
        default = {"read-only-fallback": True}
        result = asyncio.run(
            load_doc(FakeCollection(error=TimeoutError("temporary")),
                     "settings", default, raise_on_error=False)
        )
        self.assertEqual(result, default)
        self.assertEqual(len(logged), 1)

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
            '"MONGO_SOCKET_TIMEOUT_MS", 120000, 30000, 600000)',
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


if __name__ == "__main__":
    unittest.main()
