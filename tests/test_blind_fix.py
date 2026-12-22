import hashlib
import json
import os
import re
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "core"))
sys.path.insert(0, os.path.join(HERE, ".."))
import guards
import loop_watch as lw
import noga

kr = json.load(open(os.path.join(HERE, "..", "config", "key_rule.json"), encoding="utf-8"))
cc = kr.get("canonicalization") or {}
fails = 0

# В1: маяк исключён; параллельные ноги с одним dir, но разной ТЕМАЙ не сталкиваются.
a = lw.canonize("[START: dir=FIX_A, mode=ПОШАГОВО]\nТЕМА: Отзывы партнёров")
b = lw.canonize("[START: dir=FIX_A, mode=ПОШАГОВО]\nТЕМА: Разведка блока")
if a[1] != "отзывы-партнёров" or b[1] != "разведка-блока":
    print("FAIL В1 canon:", a, b)
    fails += 1
if a[2] == b[2] or not a[2].startswith("INSTANCE:") or len(a[2]) != len("INSTANCE:") + int(cc.get("hash_len") or 10):
    print("FAIL В1 collision/hash:", a[2], b[2])
    fails += 1
na = noga._canonical_hint("INSTANCE:[START: dir=FIX_A, mode=ПОШАГОВО]\nТЕМА: Отзывы партнёров", cc)
nb = noga._canonical_hint("INSTANCE:[START: dir=FIX_A, mode=ПОШАГОВО]\nТЕМА: Разведка блока", cc)
if na[2] != a[2] or nb[2] != b[2]:
    print("FAIL В1 noga != loop_watch:", na[2], a[2], nb[2], b[2])
    fails += 1
if lw.canonize("Привет, мир") != ("привет-мир", "привет-мир", "INSTANCE:привет-мир"):
    print("FAIL В1 legacy (без маяка) изменилось")
    fails += 1

# В2: blind_stop в доме чисел; env-канал ноги.
if ((kr.get("bands") or {}).get("counter_fallback") or {}).get("blind_stop") != 25:
    print("FAIL В2 blind_stop")
    fails += 1
os.environ["KILO_SESSION_ID"] = "ses_envtest_blind"
r = noga.measure(paths={"registry": os.path.join(HERE, "_no_registry.json"),
                        "key_rule": os.path.join(HERE, "..", "config", "key_rule.json"),
                        "inbox_dir": tempfile.gettempdir(),
                        "db": os.path.join(tempfile.gettempdir(), "нет.db")})
if r.get("session_id") != "ses_envtest_blind" or r.get("src") != "env_channel" or r.get("status") != "OK_FROM_ENV":
    print("FAIL В2 env channel:", r.get("session_id"), r.get("src"), r.get("status"))
    fails += 1
del os.environ["KILO_SESSION_ID"]

# В3: минимальный скелет эстафеты со сторожа (session= + АВТОСТАРТ: + 11 разделов).
tmp = tempfile.mkdtemp()
p, prompt = lw.blind_estafeta("ses_test_blind", "Тест В3", estafeta_dir=tmp)
text = open(p, encoding="utf-8").read() if p else ""
if not p or not re.search(r"session=(ses_[\w]+)", text) or "АВТОСТАРТ:" not in text or text.count("| 11 |") != 1:
    print("FAIL В3 skeleton:", p)
    fails += 1
else:
    print("OK   В3:", os.path.basename(p))

print("провалов:", fails)
sys.exit(1 if fails else 0)
