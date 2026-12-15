import os
import shutil
import sys

TEST_DIR = r"D:\AI\PROBA\sm_packet_test"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))
import packet  # noqa: E402

if os.path.isdir(TEST_DIR):
    shutil.rmtree(TEST_DIR, ignore_errors=True)
os.makedirs(TEST_DIR, exist_ok=True)
fails = 0


def ok(cond, label):
    global fails
    if cond:
        print("OK   " + label)
    else:
        print("FAIL: " + label)
        fails += 1


SAMPLE = """# ЭСТАФЕТА: PLM upgrade
INSTANCE: plm-upgrade
session=ses_d8b1cc404ffef5Ptp0UPWmW7TL
GOAL: закрыть все шаги

## Главные правила дома (.clinerules)
- читать закон перед работой; Z: не трогать

## [ ] Чек-лист
- [x] шаг 1
- [ ] шаг 2
- [ ] шаг 3

## Факты/доказательства (Evidence)
- `pytest -q` -> 12 passed

## Тупики и грабли (Dead-ends)
- прямой UPDATE без бэкапа

## Следующие шаги (Next)
- шаг 2
"""

pkt = packet.parse(SAMPLE)
ok(pkt["title"] == "PLM upgrade", "parse: title")
ok(pkt["instance"] == "plm-upgrade", "parse: INSTANCE")
ok(pkt["session"] == "ses_d8b1cc404ffef5Ptp0UPWmW7TL", "parse: session")
ok(pkt["goal"] == "закрыть все шаги", "parse: GOAL")
ok(len(pkt["checklist"]) == 3, "parse: 3 пункта чек-листа")
ok(packet.counts(pkt) == (1, 2), "counts: 1 checked / 2 unchecked")
ok(packet.next_step(pkt) == "шаг 2", "next_step: первый [ ]")
ok(not packet.is_complete(pkt), "is_complete: рано")
ok(not packet.is_complete(pkt, require_marker=False), "is_complete: unchecked держит")

# round-trip
text = packet.render(pkt)
pkt2 = packet.parse(text)
ok(pkt2["checklist"] == pkt["checklist"], "render/parse: чек-лист")
ok(pkt2["evidence"] == pkt["evidence"], "render/parse: evidence")
ok(pkt2["dead_ends"] == pkt["dead_ends"], "render/parse: dead-ends")
ok(pkt2["next_steps"] == pkt["next_steps"], "render/parse: next")
ok(packet.validate(pkt2) == [], "validate: полный пакет валиден")
ok(pkt.get("home_rules") == ["читать закон перед работой; Z: не трогать"], "parse: секция правил дома")
block = packet.start_block("D:\\AI")
ok(packet.HOME_RULES_TITLE in block and "120 строк" in block and "КРАХ" in block and "Z:" in block,
   "start_block: лимиты/триггер КРАХ/Z: в блоке")

# complete только с маркером и закрытым чек-листом
done = packet.parse(SAMPLE.replace("[ ] шаг 2", "[x] шаг 2").replace("[ ] шаг 3", "[x] шаг 3"))
ok(not packet.is_complete(done), "closed checklist без маркера != complete")
done_text = packet.render(done) + "\n" + packet.MARKER + "\n"
done2 = packet.parse(done_text)
ok(packet.is_complete(done2), "маркер + closed checklist = complete")

# неполный пакет
thin = packet.blank()
thin["checklist"] = [{"checked": False, "text": "x"}]
missing = packet.validate(thin)
ok("evidence" in missing and "dead_ends" in missing and "session" in missing, "validate: находит пропуски")
ok("home_rules" in missing, "validate: стартовый блок правил обязателен")

# new_packet + save/load
fresh = packet.new_packet("T", "G", ["a", "b"], session="ses_abc")
ok(fresh["home_rules"] == packet.HOME_RULES, "new_packet: обязательный блок правил дома")
path = os.path.join(TEST_DIR, "e.md")
packet.save(path, fresh)
loaded = packet.load(path)
ok(packet.counts(loaded) == (0, 2) and loaded["session"] == "ses_abc", "save/load")
ok(packet.progress(pkt, done) == 2, "progress: количество закрытых пунктов")

print("провалов:", fails)
sys.exit(1 if fails else 0)
