import os
import sys

HOME = r"D:\AI\tools\session_manager"
fails = 0
for name, shim, target in (
    ("loop_watch", r"D:\AI\tools\agent\loop_watch\loop_watch.py", os.path.join(HOME, "core", "loop_watch.py")),
    ("noga", r"D:\AI\tools\chrome_kilo_bridge\noga.py", os.path.join(HOME, "noga.py")),
):
    if not os.path.exists(shim) or not os.path.exists(target):
        print(f"FAIL: {name} shim или цель не найдены")
        fails += 1
        continue
    body = open(shim, encoding="utf-8").read()
    if "runpy" not in body or target not in body:
        print(f"FAIL: {name} shim не делегирует")
        fails += 1
    else:
        print(f"OK   {name} shim делегирует в новый дом")

new_noga = open(os.path.join(HOME, "noga.py"), encoding="utf-8").read()
if "SESSION_MANAGER_KEY_RULE" not in new_noga:
    print("FAIL: путь key_rule в noga не параметризирован")
    fails += 1
else:
    print("OK   noga читает key_rule из нового дома")

print("провалов:", fails)
sys.exit(1 if fails else 0)
