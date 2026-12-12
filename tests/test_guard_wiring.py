import os
import sys

TEST_DIR = r"D:\AI\PROBA\sm_guard_test"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))
import guards
import loop_watch as lw

os.makedirs(TEST_DIR, exist_ok=True)
lw.INBOX_DIR = TEST_DIR
lw.INBOX = os.path.join(TEST_DIR, "INBOX_view.md")
lw._HL = None
for f in (lw.INBOX, os.path.join(TEST_DIR, "inbox_ses_wiringtest.md"),
          os.path.join(TEST_DIR, "inbox_ses_wiringidle.md")):
    if os.path.exists(f):
        os.remove(f)

fails = 0
sid = "ses_wiringtest"
p = os.path.join(TEST_DIR, "inbox_%s.md" % sid)
calls = [("editor:a", ""), ("editor:b", "err1"), ("editor:c", "err2"), ("editor:d", "err3")]
tool = guards.retry_guard(calls)
if tool != "editor":
    print("FAIL: retry_guard не увидел 3 ошибки подряд")
    fails += 1
state = {}
line = lw.guard_line("RETRY-GUARD", "wiring", "D:/AI",
                     "подряд %d ошибок на %s" % (guards.CONSEC_ERRORS, tool), sid)
lw.once(state, "guard|" + sid, "retry:" + tool, line, sid)
if not os.path.exists(p):
    print("FAIL: персональный inbox_<sid>.md не записан")
    fails += 1
else:
    t = open(p, encoding="utf-8").read()
    if "ЗАЩИТА RETRY-GUARD" not in t or "ранняя эстафета" not in t or sid not in t:
        print("FAIL: сигнал ЗАЩИТА не в персональном inbox:", t.strip()[:120])
        fails += 1
    else:
        print("OK   wiring once -> inbox_%s.md (3 ошибки подряд)" % sid)
    lw.once(state, "guard|" + sid, "retry:" + tool, line, sid)
    if open(p, encoding="utf-8").read() != t:
        print("FAIL: дедуп once не сработал")
        fails += 1
    else:
        print("OK   дедуп: повторный сигнал не пишет")
    v = open(lw.INBOX, encoding="utf-8").read() if os.path.exists(lw.INBOX) else ""
    if "[VIEW]" not in v:
        print("FAIL: редкий производный view не записан")
        fails += 1
    else:
        print("OK   view-строка в INBOX (редкий, тестовый файл PROBA)")

sid2 = "ses_wiringidle"
p2 = os.path.join(TEST_DIR, "inbox_%s.md" % sid2)
state2 = {}
lw.once(state2, "guard|" + sid2, "idle",
        lw.guard_line("IDLE", "wiring", "D:/AI",
                      "холостая серия tool-вызовов без ответа модели", sid2), sid2)
if not os.path.exists(p2) or "ЗАЩИТА IDLE" not in open(p2, encoding="utf-8").read():
    print("FAIL: idle-wiring не записан")
    fails += 1
else:
    print("OK   idle-wiring -> inbox_%s.md" % sid2)

print("провалов:", fails)
sys.exit(1 if fails else 0)
