#!/usr/bin/env python3
"""One-time cleanup: trim SMS text fields in the ALREADY SAVED
cached_device_pool document so it goes well under MongoDB's 16 MiB limit.

- Reads MONGO_URI from environment, or from .env file in current folder,
  or from command-line argument.
- Takes a gzipped JSON backup (pool_backup_before_trim.json.gz) before
  updating anything.
- Trims source_message / last_message to 200 chars in every saved node.
- Node count and all other fields stay exactly the same.

Run (bot folder me):
    venv/bin/python trim_pool_once.py

Note: bot ko pehle latest code par restart kar lena, ya bot band karke
ye chalana — purana code chal raha ho to wo apne save se wapas bada
document likh sakta hai.
"""

import copy
import gzip
import json
import os
import sys

try:
    import bson
    from pymongo import MongoClient
except ImportError:
    print("pymongo/bson not found. Run with the bot venv python, e.g.:")
    print("  venv/bin/python trim_pool_once.py")
    sys.exit(1)

TEXT_FIELDS = ("source_message", "last_message")
TEXT_LIMIT = 200
BACKUP_FILE = "pool_backup_before_trim.json.gz"


def load_env_uri():
    uri = os.getenv("MONGO_URI", "").strip()
    if uri:
        return uri
    env_path = os.path.join(os.getcwd(), ".env")
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("MONGO_URI="):
                    value = line.split("=", 1)[1].strip()
                    return value.strip('"').strip("'")
    return ""


def fmt(n):
    return f"{n:,} bytes ({n / 1024 / 1024:.2f} MiB)"


def count_nodes(data):
    total = 0
    if isinstance(data, dict):
        for pool in data.values():
            if isinstance(pool, list):
                total += len(pool)
    return total


def trim_data(data, limit):
    trimmed = copy.deepcopy(data)
    changed = 0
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
                        changed += 1
    return trimmed, changed


def main():
    uri = sys.argv[1] if len(sys.argv) > 1 else load_env_uri()
    if not uri:
        print("MONGO_URI nahi mila (.env / env / argument teeno me).")
        sys.exit(1)

    client = MongoClient(uri, serverSelectionTimeoutMS=30000)
    col = client["krishna_otp_bot"]["servers"]

    doc = col.find_one({"_id": "cached_device_pool"})
    if not doc:
        print("cached_device_pool document mili hi nahi. Kuch nahi kiya.")
        sys.exit(1)

    data = doc.get("data", {})
    before_size = len(bson.encode(doc))
    before_nodes = count_nodes(data)
    print(f"Before : {fmt(before_size)} | nodes: {before_nodes:,}")

    trimmed, changed = trim_data(data, TEXT_LIMIT)
    after_doc = {"_id": "cached_device_pool", "data": trimmed}
    after_size = len(bson.encode(after_doc))
    print(f"After  : {fmt(after_size)} | text fields trimmed: {changed:,}")

    if changed == 0:
        print("Koi bada text field nahi mila — document pehle se trim hai.")
        client.close()
        return

    # Backup before touching Mongo.
    with gzip.open(BACKUP_FILE, "wt", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, default=str)
    print(f"Backup saved: {BACKUP_FILE}")

    result = col.update_one(
        {"_id": "cached_device_pool"},
        {"$set": {"data": trimmed}},
    )
    print(f"Mongo update matched: {result.matched_count}, "
          f"modified: {result.modified_count}")

    # Verify by re-reading.
    verify = col.find_one({"_id": "cached_device_pool"})
    verify_size = len(bson.encode(verify)) if verify else 0
    verify_nodes = count_nodes(verify.get("data", {})) if verify else 0
    print(f"Verify : {fmt(verify_size)} | nodes: {verify_nodes:,}")
    if verify_nodes == before_nodes:
        print("DONE — node count same hai, sirf SMS text trim hua hai.")
    else:
        print("WARNING — node count change ho gaya! Backup file dekho.")
    client.close()


if __name__ == "__main__":
    main()
