import os
import sys
import threading

TEST_DIR = r"D:\AI\PROBA\sm_claim_lock_200"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "core"))
sys.path.insert(0, os.path.join(HERE, ".."))
import claim_queue as cq
import session_api

QUEUE = os.path.join(TEST_DIR, "queue")
API = os.path.join(TEST_DIR, "api")
DIRS = [os.path.join(QUEUE, "incoming"), os.path.join(QUEUE, "processing"),
        os.path.join(API, "in"), os.path.join(API, "out")]
for d in DIRS:
    os.makedirs(d, exist_ok=True)
api = session_api.build_api(base_dir=API)
cq.ROOT = QUEUE
fails = 0

for trial in range(200):
    for d in DIRS:
        for f in os.listdir(d):
            os.remove(os.path.join(d, f))
    cq.put({"task_id": "t", "generation": 1})
    open(os.path.join(API, "in", "p.json"), "w", encoding="utf-8").write(
        '{"cmd": "нет-такой-команды"}')
    barrier = threading.Barrier(4)
    wins = []
    results = []

    def worker():
        barrier.wait(10)
        won = cq.claim("t")
        if won:
            wins.append(won)
        results.extend(api.poll_once())

    ths = [threading.Thread(target=worker) for _ in range(4)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    if len(wins) != 1:
        fails += 1
        print("FAIL claim-lock: победителей %d" % len(wins))
    if len(results) != 1:
        fails += 1
        print("FAIL poll_once: захватов %d" % len(results))
    if any(f.endswith(".busy") for f in os.listdir(os.path.join(API, "in"))):
        fails += 1
        print("FAIL poll_once: остаток .busy")
    if any(f.endswith(".lock") for f in os.listdir(os.path.join(QUEUE, "processing"))):
        fails += 1
        print("FAIL claim-lock: остаток .lock")

print("trials=200 провалов:", fails)
sys.exit(1 if fails else 0)
