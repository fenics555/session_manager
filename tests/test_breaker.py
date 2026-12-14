import json
import os
import shutil
import sys
import time

TEST_QUEUE = r"D:\AI\PROBA\sm_breaker_test"
os.environ["SESSION_MANAGER_QUEUE"] = TEST_QUEUE
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))
import breaker  # noqa: E402

if os.path.isdir(TEST_QUEUE):
    shutil.rmtree(TEST_QUEUE, ignore_errors=True)
os.makedirs(TEST_QUEUE, exist_ok=True)
STATE = os.path.join(TEST_QUEUE, "breaker.json")
fails = 0


def ok(cond, label):
    global fails
    if cond:
        print("OK   " + label)
    else:
        print("FAIL: " + label)
        fails += 1


def fresh():
    return breaker.blank_state()


# 1. CLOSED -> HALF_OPEN -> OPEN за два поколения без прогресса
s = fresh()
s, d1 = breaker.update(s, 1, False)
ok(d1["state"] == breaker.HALF_OPEN and not d1["halt"], "1-е поколение без прогресса -> HALF_OPEN")
s, d2 = breaker.update(s, 2, False)
ok(d2["state"] == breaker.OPEN and d2["halt"], "2-е поколение без прогресса -> OPEN + halt")
ok(s["total_opens"] == 1 and s["opened_at"], "OPEN фиксирует opened_at и счётчик")
breaker.write_pause(d2["reason"], queue_root=TEST_QUEUE, generation=2)
ok(os.path.exists(os.path.join(TEST_QUEUE, "dead_letter.flag")), "write_pause создаёт dead_letter.flag")
ok(os.path.exists(os.path.join(TEST_QUEUE, "breaker_notice.log")), "write_pause пишет breaker_notice.log")

# 2. Прогресс восстанавливает цепь
s = fresh()
s, _ = breaker.update(s, 1, False)
s, d = breaker.update(s, 2, True)
ok(d["state"] == breaker.CLOSED and not d["halt"], "прогресс -> CLOSED")
ok(s["no_progress"] == 0 and s["last_progress_generation"] == 2, "прогресс сбрасывает no_progress")

# 3. Одинаковая ошибка 2 раза -> OPEN (даже если файл менялся)
s = fresh()
s, _ = breaker.update(s, 1, True, error_signature="exit:1")
s, d = breaker.update(s, 2, True, error_signature="exit:1")
ok(d["state"] == breaker.OPEN and d["halt"], "одинаковая ошибка x2 -> OPEN")
ok("same error" in d["reason"], "причина OPEN содержит same error")

# 4. Разные ошибки не открывают цепь
s = fresh()
s, _ = breaker.update(s, 1, True, error_signature="exit:1")
s, d = breaker.update(s, 2, True, error_signature="exit:2")
ok(not d["halt"] and s["same_error"] == 1, "разные ошибки -> счётчик перезапущен, halt нет")

# 5. observe: git / чек-лист / evidence
g1 = {"ok": True, "sha": "a", "status_hash": "1"}
g2 = {"ok": True, "sha": "b", "status_hash": "2"}
ok(breaker.observe(g1, g2, 3, 3) is True, "observe: смена HEAD = прогресс")
ok(breaker.observe(g1, g1, 3, 2) is True, "observe: чек-лист продвинулся = прогресс")
ok(breaker.observe(g1, g1, 3, 3, evidence_added=True) is True, "observe: Evidence добавлен = прогресс")
ok(breaker.observe(g1, g1, 3, 3) is False, "observe: без изменений = нет прогресса")
ok(breaker.observe({"ok": False}, {"ok": False}, 3, 3) is False, "observe: нет git -> только явные признаки")
ok(breaker.git_progressed(g1, g2) and not breaker.git_progressed(g1, dict(g1)), "git_progressed по sha/status")

# 6. gate/cooldown
s = fresh()
s.update({"state": breaker.OPEN, "opened_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 5))})
old_cd = breaker.COOLDOWN_SEC
breaker.COOLDOWN_SEC = 10
s2, halted = breaker.gate(s, TEST_QUEUE)
ok(halted and s2["state"] == breaker.OPEN, "gate: свежий OPEN держит паузу")
s.update({"opened_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 3600))})
s3, halted3 = breaker.gate(s, TEST_QUEUE)
ok(not halted3 and s3["state"] == breaker.HALF_OPEN, "gate: истёк cooldown -> HALF_OPEN")
breaker.COOLDOWN_SEC = old_cd

# 7. reset
s = fresh()
s, _ = breaker.update(s, 1, False)
s = breaker.reset(s)
ok(s["state"] == breaker.CLOSED and s["no_progress"] == 0, "reset возвращает CLOSED")

print("провалов:", fails)
sys.exit(1 if fails else 0)
