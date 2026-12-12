import json
import os
import sys

TEST_QUEUE = r"D:\AI\PROBA\sm_queue_test"
os.environ["SESSION_MANAGER_QUEUE"] = TEST_QUEUE
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))
import claim_queue as cq

for d in ("incoming", "processing", "archive", "error"):
    p = os.path.join(TEST_QUEUE, d)
    os.makedirs(p, exist_ok=True)
    for f in os.listdir(p):
        os.remove(os.path.join(p, f))
flag = os.path.join(TEST_QUEUE, "dead_letter.flag")
if os.path.exists(flag):
    os.remove(flag)

fails = 0

cq.put({"task_id": "t1"})
try:
    cq.put({"task_id": "t1"})
    print("FAIL: повторный put прошёл (нет O_EXCL)")
    fails += 1
except FileExistsError:
    print("OK   put атомарен (O_EXCL)")

claimed = cq.claim("t1")
if not claimed or "processing" not in claimed:
    print("FAIL: claim не забрал задачу")
    fails += 1
else:
    print("OK   claim забрал через rename:", os.path.basename(claimed))
if cq.claim("t1") is not None:
    print("FAIL: второй consumer получил ту же задачу")
    fails += 1
else:
    print("OK   второй consumer отступил")

cq.put({"task_id": "t2", "generation": 4})
if cq.claim("t2") is not None or not os.path.exists(os.path.join(TEST_QUEUE, "error", "t2.json")):
    print("FAIL: dead-letter не сработал")
    fails += 1
else:
    print("OK   generation>3 -> error/ + флаг")
if not os.path.exists(flag):
    print("FAIL: флаг паузы не создан")
    fails += 1

print("провалов:", fails)
sys.exit(1 if fails else 0)
