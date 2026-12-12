import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))
import guards

fails = 0
band = {"green_max": 45, "downshift": 90, "stop": 95}

f = guards.forecast(202360, 262144, 8000, band)
if f["steps_to_downshift"] != 4 or f["steps_to_stop"] != 5:
    print("FAIL: forecast", f)
    fails += 1
else:
    print("OK   forecast 77.2% rate 8000 -> downshift 4, stop 5")
if guards.forecast(100, 262144, 0, band) is not None or guards.forecast(100, 0, 5, band) is not None:
    print("FAIL: forecast guard rate/den")
    fails += 1
if guards.step_rate([1000, 900, 800]) != 100.0 or guards.step_rate([1000]) != 0:
    print("FAIL: step_rate")
    fails += 1
else:
    print("OK   step_rate")

# Этап 3: калибровка — прогрев кэша отсечён, окно 20 шагов
warm = list(reversed([1000, 9000, 9100, 9200, 9300, 9400]))
if guards.step_rate(warm) != 100.0:
    print("FAIL: step_rate не отсек прогрев кэша", guards.step_rate(warm))
    fails += 1
else:
    print("OK   step_rate: прогрев отсечён (наивный дал бы ~1680)")
win = list(reversed([1000, 1050, 1100, 2000, 2900] + [3000 + 100 * i for i in range(20)]))
if guards.step_rate(win) != 100.0:
    print("FAIL: step_rate окно 20 шагов", guards.step_rate(win))
    fails += 1
else:
    print("OK   step_rate: окно 20 (наивный дал бы ~162.5)")
if guards.step_rate(list(reversed([5000, 4000, 3000, 2000, 1000]))) != 0:
    print("FAIL: step_rate на убывающей серии должен давать 0")
    fails += 1
cal = guards.forecast(202360, 262144, guards.step_rate(list(reversed([1000, 9000, 9100, 9200, 9300, 9400]))), band)
if cal["steps_to_downshift"] != 335 or cal["steps_to_stop"] != 466:
    print("FAIL: forecast на калиброванном rate", cal)
    fails += 1
else:
    print("OK   forecast на калиброванном rate 100 -> downshift 335, stop 466 (наивный rate завысил бы)")

calls = [("bash:x", ""), ("bash:y", "err1"), ("bash:z", "err2"), ("bash:w", "err3")]
if guards.retry_guard(calls) != "bash":
    print("FAIL: retry_guard")
    fails += 1
else:
    print("OK   retry_guard: 3 подряд ошибки одного инструмента")
if guards.retry_guard([("bash:a", "e"), ("grep:b", "e"), ("bash:c", "e")]) is not None:
    print("FAIL: retry_guard не отличает разные инструменты")
    fails += 1
if guards.retry_guard([("bash:a", ""), ("bash:b", "e"), ("bash:c", "e")]) is not None:
    print("FAIL: retry_guard сработал на 2 ошибках")
    fails += 1

if not guards.idle_guard([("k", "")] * 6, 130):
    print("FAIL: idle_guard")
    fails += 1
else:
    print("OK   idle_guard: 6 холостых + текст старше 120 с")
if guards.idle_guard([("k", "")] * 5, 130) or guards.idle_guard([("k", "")] * 6, 119):
    print("FAIL: idle_guard пороги")
    fails += 1

prev = {"ses_old": {"sid": "ses_old", "canon": "start-dir-ai", "status": "active"},
        "ses_arch": {"sid": "ses_arch", "canon": "start-dir-ai", "status": "archived"}}
if guards.supersede(prev, "ses_new", "start-dir-ai") != "ses_old":
    print("FAIL: supersede (archived не должен подменяться)")
    fails += 1
else:
    print("OK   supersede: активная неархивная, без перезаписи")
if guards.supersede(prev, "ses_old", "start-dir-ai") is not None:
    print("FAIL: supersede на себя")
    fails += 1

print("провалов:", fails)
sys.exit(1 if fails else 0)
