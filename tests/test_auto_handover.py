"""Тест auto_handover.py: валодация эстафеты, анти-цикл, промпт (без UI и БД)."""

import json
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST = r"D:\AI\PROBA\sm_auto_handover_test"
os.makedirs(TEST, exist_ok=True)
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, "core"))

import auto_handover as ah

fails = []


def ok(name, cond, extra=""):
    if cond:
        print("OK   " + name)
    else:
        print("FAIL " + name + (" | " + extra if extra else ""))
        fails.append(name)


conf = dict(ah.conf())
conf["state"] = os.path.join(TEST, "state.json")
conf["log"] = os.path.join(TEST, "handover.log")
conf["estafeta_max_age_min"] = 45
if os.path.exists(conf["state"]):
    os.remove(conf["state"])

empty = os.path.join(TEST, "ESTAFETA_EMPTY.md")
open(empty, "w", encoding="utf-8").write("")
info, err = ah.validate(empty, conf)
ok("пустой файл отвергнут", err is not None, str(err))

good = os.path.join(TEST, "ESTAFETA_OK.md")
body = "\n".join("## " + t + "\n- факт " + t.lower() for _, t in ah.packet.SECTIONS)
body = body.replace("факт строка жизни ноги", "[НОГА: старт 12:00:00 (1м 0с) | окно: 83% | зона: КРИТИЧЕСКАЯ]")
open(good, "w", encoding="utf-8").write("mode: ПОШАГОВО\nsession=ses_testah\n" + body + "\n- [x] шаг\n")
info, err = ah.validate(good, conf)
ok("полный файл принят", info is not None and err is None, str(err))
bad = os.path.join(TEST, "ESTAFETA_BRACK.md")
open(bad, "w", encoding="utf-8").write("mode: ПОШАГОВО\nsession=ses_testah\n## ФАКТЫ О СИСТЕМЕ\n- x\n")
info2, err2 = ah.validate(bad, conf)
ok("эстафета без 11 разделов отвергнута", err2 is not None, str(err2))

st = ah.state_load(conf)[1]
for i in range(3):
    t, err3 = ah.guard_topic(conf, st, "AHT")
    if err3:
        ok("неожиданный отказ на попытке %d" % (i + 1), False, str(err3))
t, err4 = ah.guard_topic(conf, st, "AHT")
ok("4-я попытка по теме отвергнута (пауза владельца)", err4 is not None and st["topics"]["AHT"].get("owner_pause"), str(err4))

p = ah.build_prompt("AHT", good, "ПОШАГОВО", "TEST_MARK: остановись на ПАУЗЕ")
ok("промпт начинается с маяка", p.startswith("[START: dir=AHT, mode=ПОШАГОВО]"), p[:60])
ok("промпт ссылается на файл эстафеты", "ESTAFETA_OK.md" in p and "SKILL_index.md" in p, p)
ok("промпт содержит маркер теста", "TEST_MARK" in p, p)

dry = ah.main(["--estafeta", good, "--topic", "AHT2", "--dry-run"])
st2 = ah.state_load(conf)[1]
ok("dry-run не тратит счётчик поколений", (st2["topics"].get("AHT2") or {}).get("count") in (0, None) and dry == ah.EXIT_OK, str(st2))

print("провалов:", len(fails))
sys.exit(1 if fails else 0)
