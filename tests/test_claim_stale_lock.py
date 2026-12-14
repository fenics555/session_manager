import json
import os
import shutil
import sys
import time

TEST_QUEUE = r"D:\AI\PROBA\sm_stale_lock_test"
os.environ["SESSION_MANAGER_QUEUE"] = TEST_QUEUE
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))
import claim_queue as cq  # noqa: E402

if os.path.isdir(TEST_QUEUE):
    shutil.rmtree(TEST_QUEUE, ignore_errors=True)
for d in ("incoming", "processing", "archive", "error"):
    os.makedirs(os.path.join(TEST_QUEUE, d), exist_ok=True)
fails = 0


def ok(cond, label):
    global fails
    if cond:
        print("OK   " + label)
    else:
        print("FAIL: " + label)
        fails += 1


# 1. осиротевший lock старше 30 c (без PID) снимается
cq.put({"task_id": "old"})
lock = os.path.join(TEST_QUEUE, "processing", "old.lock")
with open(lock, "w", encoding="utf-8") as f:
    f.write("")
old = time.time() - 120
os.utime(lock, (old, old))
claimed = cq.claim("old")
ok(bool(claimed) and os.path.basename(claimed) == "old.json", "stale lock >30s снят, claim прошёл")
ok(not os.path.exists(lock), "stale lock удалён после claim")

# 2. lock мёртвого PID снимается сразу
cq.put({"task_id": "deadpid"})
lock = os.path.join(TEST_QUEUE, "processing", "deadpid.lock")
with open(lock, "w", encoding="utf-8") as f:
    json.dump({"pid": 999999, "ts": time.time()}, f)
claimed = cq.claim("deadpid")
ok(bool(claimed), "lock мёртвого PID снят, claim прошёл")

# 3. живой PID + свежий lock не снимается
cq.put({"task_id": "livepid"})
lock = os.path.join(TEST_QUEUE, "processing", "livepid.lock")
with open(lock, "w", encoding="utf-8") as f:
    json.dump({"pid": os.getpid(), "ts": time.time()}, f)
blocked = cq.claim("livepid")
ok(blocked is None, "живой свежий lock блокирует claim")
ok(os.path.exists(lock), "живой lock не удалён")
os.remove(lock)
claimed = cq.claim("livepid")
ok(bool(claimed), "после снятия lock claim прошёл")

# 4. битый JSON старого lock -> stale по возрасту
cq.put({"task_id": "badjson"})
lock = os.path.join(TEST_QUEUE, "processing", "badjson.lock")
with open(lock, "w", encoding="utf-8") as f:
    f.write("{not json")
old = time.time() - 90
os.utime(lock, (old, old))
claimed = cq.claim("badjson")
ok(bool(claimed), "битый старый lock снят по возрасту")

print("провалов:", fails)
sys.exit(1 if fails else 0)
