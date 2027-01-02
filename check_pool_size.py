#!/usr/bin/env python3
"""Check whether the cached_device_pool Mongo document has crossed
MongoDB's 16 MiB (16777216 bytes) single-document limit.

Read-only script. Run on the VPS inside the bot folder:

    python3 check_pool_size.py

If MONGO_URI is not set in the environment, pass it as an argument:

    python3 check_pool_size.py "mongodb+srv://user:pass@cluster/..."

Requires pymongo (already installed in the bot venv):
    venv/bin/python check_pool_size.py
"""

import os
import sys

try:
    import bson
    from pymongo import MongoClient
except ImportError:
    print("pymongo/bson not found. Run with the bot venv python, e.g.:")
    print("  venv/bin/python check_pool_size.py")
    sys.exit(1)

LIMIT_BYTES = 16 * 1024 * 1024  # 16777216 - MongoDB single document limit
TEXT_FIELDS = ("source_message", "last_message")


def trim_copy(data, limit):
    """Deep-copy pool data with SMS text fields trimmed to `limit` chars."""
    import copy

    trimmed = copy.deepcopy(data)
    if isinstance(trimmed, dict):
        for pool in trimmed.values():
            if not isinstance(pool, list):
                continue
            for item in pool:
                if not isinstance(item, dict):
                    continue
                for field in TEXT_FIELDS:
                    value = item.get(field)
                    if isinstance(value, str) and len(value) > limit:
                        item[field] = value[:limit]
    return trimmed


def fmt(n):
    return f"{n:,} bytes ({n / 1024 / 1024:.2f} MiB)"


def main():
    uri = sys.argv[1] if len(sys.argv) > 1 else os.getenv("MONGO_URI", "").strip()
    if not uri:
        print("MONGO_URI nahi mila. Environment set karo ya argument me do:")
        print('  MONGO_URI="mongodb+srv://..." python3 check_pool_size.py')
        sys.exit(1)

    client = MongoClient(uri, serverSelectionTimeoutMS=30000)
    db = client["krishna_otp_bot"]
    col = db["servers"]

    doc = col.find_one({"_id": "cached_device_pool"})
    if not doc:
        print("cached_device_pool document Mongo me mili hi nahi.")
        sys.exit(1)

    data = doc.get("data", {})
    full_doc_size = len(bson.encode(doc))
    data_size = len(bson.encode({"data": data}))

    total_nodes = 0
    text_bytes = 0
    print("=" * 70)
    print("POOL DOCUMENT SIZE CHECK")
    print("=" * 70)
    print(f"Full document size : {fmt(full_doc_size)}")
    print(f"Data size          : {fmt(data_size)}")
    print(f"16 MiB limit       : {fmt(LIMIT_BYTES)}")
    if full_doc_size > LIMIT_BYTES:
        print(f"\n>>> LIMIT CROSS HO GAYA HAI! "
              f"({fmt(full_doc_size - LIMIT_BYTES)} zyada)")
    else:
        print(f"\n>>> Limit ke andar hai, "
              f"({fmt(LIMIT_BYTES - full_doc_size)} bacha hai)")

    print("\nPer-server breakdown:")
    if isinstance(data, dict):
        for server, pool in sorted(data.items()):
            if not isinstance(pool, list):
                print(f"  {server}: (not a list)")
                continue
            total_nodes += len(pool)
            server_text = 0
            for item in pool:
                if isinstance(item, dict):
                    for field in TEXT_FIELDS:
                        value = item.get(field)
                        if isinstance(value, str):
                            server_text += len(value.encode("utf-8", "ignore"))
            text_bytes += server_text
            # Estimate this server's share of the document
            single = len(bson.encode({"data": {server: pool}}))
            print(f"  {server}: {len(pool)} nodes | "
                  f"~{fmt(single)} | SMS text ~{fmt(server_text)}")

    print(f"\nTotal nodes        : {total_nodes:,}")
    print(f"SMS text total     : {fmt(text_bytes)} "
          f"({text_bytes * 100 // max(full_doc_size, 1)}% of document)")

    print("\nTrim estimates (agar text fields chhote kar dein to size):")
    for limit in (200, 80, 0):
        trimmed_size = len(bson.encode({"_id": "cached_device_pool",
                                         "data": trim_copy(data, limit)}))
        status = "OK (limit ke andar)" if trimmed_size <= LIMIT_BYTES else "ABHI BHI LIMIT SE UPAR"
        print(f"  text limit {limit:>3} chars -> {fmt(trimmed_size)}  [{status}]")

    print("\nCollection stats (servers):")
    try:
        stats = db.command("collStats", "servers")
        print(f"  documents : {stats.get('count')}")
        print(f"  avg size  : {fmt(int(stats.get('avgObjSize', 0)))}")
        print(f"  total size: {fmt(int(stats.get('size', 0)))}")
        print(f"  storage   : {fmt(int(stats.get('storageSize', 0)))}")
    except Exception as exc:
        print(f"  collStats failed: {exc}")

    client.close()


if __name__ == "__main__":
    main()
