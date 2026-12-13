import os
import subprocess
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.join(BASE, "tests")
RUNNER = os.path.basename(__file__)
files = sorted([f for f in os.listdir(TESTS_DIR) if f.endswith(".py") and f != RUNNER])
fails = []

for name in files:
    path = os.path.join(TESTS_DIR, name)
    try:
        result = subprocess.run(
            [sys.executable, "-X", "utf8", path],
            cwd=BASE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=120,
        )
    except Exception as exc:
        fails.append("%s:%s" % (name, exc))
        continue
    if result.returncode != 0:
        fails.append(name)

if fails:
    print("TOTAL FAIL = %d | %s" % (len(fails), ",".join(fails)))
    sys.exit(1)

print("TOTAL FAIL = 0")
