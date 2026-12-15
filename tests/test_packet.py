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
mode: ПОШАГОВО
INSTANCE: plm-upgrade
session=ses_d8b1cc404ffef5Ptp0UPWmW7TL
GOAL: закрыть все шаги
MODEL: plm-model

## 1. ЧТО ЧИТАТЬ ПЕРВЫМ
- D:\\AI\\.clinerules
- D:\\AI\\repo\\SKILL_index.md

### 1.1. Подраздел
- вложенный пункт

## 2. ФАКТЫ О СИСТЕМЕ
- `git status --porcelain` -> clean

## 3. СТОП-ЛИСТ
- ничего не удалять

## 4. ПОРЯДОК ЗАВЕРШЕНИЯ / ТЕКУЩИЙ ПЛАН
- [x] шаг 1
- [ ] шаг 2
- [ ] шаг 3

## 5. ЧТО СДЕЛАНО И СКИЛЛЫ
- сделано: парсер

## 6. ГРАБЛИ И СПОСОБЫ ИЗБЕГАНИЯ
- симптом -> причина -> обход -> путь

## 7. НАСТРОЙКИ/КЛЮЧИ
- mode=cli

## 8. КОМАНДЫ
```
# комментарий внутри блока кода
python -X utf8 tests\\run_all_tests.py
```
- `Select-String` проверка

## 9. ПРОВАЛЫ СЕССИИ + ССЫЛКИ НА ЗАКОНЫ
- нарушений нет

## 10. СТРОКА ЖИЗНИ НОГИ
- [НОГА: старт 09:00:00]

## 11. РЕЖИМ РАБОТЫ НОГИ (Ф-2)
- [START: dir=none, mode=ПОШАГОВО] — продолжать в том же режиме.

## 12. ПРИЛОЖЕНИЕ ВЛАДЕЛЬЦА (неизвестный раздел)
произвольный текст пользователя
#### подзаголовок уровня 4
- пользовательский пункт без чекбокса
"""

pkt = packet.parse(SAMPLE)
ok(pkt["title"] == "PLM upgrade", "parse: title")
ok(pkt["mode"] == "ПОШАГОВО", "parse: mode из шапки")
ok(pkt["instance"] == "plm-upgrade", "parse: INSTANCE")
ok(pkt["session"] == "ses_d8b1cc404ffef5Ptp0UPWmW7TL", "parse: session")
ok(pkt["goal"] == "закрыть все шаги", "parse: GOAL")
ok(pkt["model"] == "plm-model", "parse: MODEL из шапки")
ok(pkt["mode_section"] == "ПОШАГОВО" and packet.mode_conflict(pkt) is None,
   "parse: mode= раздела 11 совпадает с mode: шапки")
ok(len(pkt["checklist"]) == 3, "parse: 3 пункта чек-листа")
ok(packet.counts(pkt) == (1, 2), "counts: 1 checked / 2 unchecked")
ok(packet.next_step(pkt) == "шаг 2", "next_step: первый [ ]")
ok(not packet.is_complete(pkt), "is_complete: рано")
ok(packet.validate(pkt) == [], "validate: 11 разделов + mode валидны")

# round-trip не теряет ни одной строки (включая неизвестный раздел и подразделы)
norm = SAMPLE.replace("\r\n", "\n")
rendered = packet.render(pkt)
ok(rendered == norm, "round-trip: render(parse(text)) == text (без потерь)")
pkt2 = packet.parse(rendered)
ok(packet.render(pkt2) == norm, "round-trip: повторный parse/render без потерь")
unknown = [s for s in pkt["sections"] if s["key"] is None]
ok(len(unknown) == 1 and "ПРИЛОЖЕНИЕ ВЛАДЕЛЬЦА" in unknown[0]["heading"]
   and any("произвольный текст пользователя" in ln for ln in unknown[0]["lines"]),
   "неизвестный раздел сохранён в sections")
known = [s for s in pkt["sections"] if s["key"]]
ok(len(known) == 11, "распознаны все 11 обязательных разделов")
ok(any("### 1.1. Подраздел" in ln for ln in pkt["sections"][0]["lines"]),
   "вложенные ### остаются внутри раздела")
ok(len(pkt["sections"]) == 12, "строка # внутри блока кода не создаёт раздел")

# изменение чек-листа отражается в тексте, остальные строки не тронуты
pkt3 = packet.parse(SAMPLE)
pkt3["checklist"][1]["checked"] = True
changed = packet.render(pkt3)
ok("- [x] шаг 2" in changed and packet.counts(packet.parse(changed)) == (2, 1),
   "render: изменение чек-листа применено")
diff = [i for i, (a, b) in enumerate(zip(norm.split("\n"), changed.split("\n"))) if a != b]
ok(len(diff) == 1 and norm.split("\n")[diff[0]] == "- [ ] шаг 2", "render: изменена ровно одна строка")

# завершение = все пункты закрыты (маркера больше нет)
done = packet.parse(SAMPLE.replace("[ ] шаг 2", "[x] шаг 2").replace("[ ] шаг 3", "[x] шаг 3"))
ok(packet.is_complete(done), "is_complete: закрытый чек-лист")
ok(not hasattr(packet, "MARKER") and "<promise>COMPLETE</promise>" not in packet.render(pkt),
   "маркер <promise>COMPLETE</promise> удалён")
ok(not hasattr(packet, "HOME_RULES") and not hasattr(packet, "HOME_RULES_TITLE")
   and not hasattr(packet, "start_block"), "HOME_RULES/start_block удалены")

# неполный пакет и mode
thin = packet.blank()
thin["checklist"] = [{"checked": False, "text": "x"}]
missing = packet.validate(thin)
ok("mode" in missing and set(missing) == set(["mode"] + packet.SECTION_KEYS),
   "validate: находит отсутствие mode и всех 11 разделов")
bad_mode = packet.parse(SAMPLE.replace("mode: ПОШАГОВО", "mode: КАК-ТО"))
ok("mode" in packet.validate(bad_mode), "validate: недопустимый mode")
auto_mode = packet.parse(SAMPLE.replace("mode: ПОШАГОВО", "mode: АВТОНОМНО+ДИСПЕТЧЕР"))
ok("mode" not in packet.validate(auto_mode) and auto_mode["mode"] == "АВТОНОМНО+ДИСПЕТЧЕР",
   "validate: АВТОНОМНО+ДИСПЕТЧЕР допустим")
no_mode = packet.parse("\n".join(ln for ln in norm.split("\n") if not ln.startswith("mode:")))
ok(no_mode["mode"] == "" and "mode" in packet.validate(no_mode), "parse: без mode -> missing mode")

# new_packet + save/load + add_line
fresh = packet.new_packet("T", "G", ["a", "b"], session="ses_abc")
ok(packet.validate(fresh) == [], "new_packet: валиден (11 разделов + mode)")
ok(fresh["mode"] == "ПОШАГОВО", "new_packet: mode по умолчанию ПОШАГОВО")
ok(len([s for s in fresh["sections"] if s["key"]]) == 11, "new_packet: 11 разделов")
ok(packet.add_line(fresh, "facts", "новый факт") and "новый факт" in packet.section_text(fresh, "facts"),
   "add_line: строка добавлена в раздел 2")
path = os.path.join(TEST_DIR, "e.md")
packet.save(path, fresh)
loaded = packet.load(path)
ok(packet.counts(loaded) == (0, 2) and loaded["session"] == "ses_abc"
   and packet.validate(loaded) == [] and "новый факт" in packet.section_text(loaded, "facts"),
   "save/load: цикл сохранён")
ok(packet.progress(pkt, done) == 2, "progress: количество закрытых пунктов")
auto_new = packet.new_packet("T2", "G2", ["x"], mode="АВТОНОМНО")
ok(auto_new["mode"] == "АВТОНОМНО" and packet.validate(auto_new) == [], "new_packet: mode передан в шапку")
ok(packet.new_packet("M", "G", ["a"], model="qwen-test")["model"] == "qwen-test",
   "new_packet: model передан в шапку")

# нестандартные маркеры * / + и их канонизация только у изменённого пункта
SAMPLE_MARKS = SAMPLE.replace("- [ ] шаг 2", "* [ ] шаг 2").replace("- [ ] шаг 3", "+  [x] шаг 3")
SAMPLE_MARKS = SAMPLE_MARKS.replace("- [x] шаг 1", "* [x] шаг 1")
pkt_m = packet.parse(SAMPLE_MARKS)
marks_norm = SAMPLE_MARKS.replace("\r\n", "\n")
ok(packet.render(pkt_m) == marks_norm, "round-trip: маркеры * и + сохраняются без изменений")
pkt_m["checklist"][1]["checked"] = True
out_m = packet.render(pkt_m)
ok("* [ ] шаг 2" not in out_m and "- [x] шаг 2" in out_m and "+  [x] шаг 3" in out_m,
   "render: изменённый пункт канонизирован, остальные строки с * и + сохранены")

# CRLF -> LF (намеренная нормализация)
crlf = SAMPLE.replace("\r\n", "\n").replace("\n", "\r\n")
ok(packet.render(packet.parse(crlf)) == norm, "CRLF→LF: parse нормализует переводы строк, render возвращает LF")

# фильтр чекбоксов: очередь собирается только из раздела 4 (key="plan")
sample_extra = SAMPLE.replace("- D:\\AI\\repo\\SKILL_index.md\n",
                               "- D:\\AI\\repo\\SKILL_index.md\n- [ ] чужой чекбокс\n")
pkt_e = packet.parse(sample_extra)
ok(packet.counts(pkt_e) == (1, 2) and packet.next_step(pkt_e) == "шаг 2"
   and len(pkt_e["checklist"]) == 3, "фильтр: чекбоксы вне раздела 4 не попадают в очередь")
ok(packet.render(pkt_e) == sample_extra.replace("\r\n", "\n"),
   "фильтр: чужой чекбокс сохраняется в тексте lossless")

# mode-mismatch: шапка ПОШАГОВО, раздел 11 АВТОНОМНО
mism = packet.parse(SAMPLE.replace("- [START: dir=none, mode=ПОШАГОВО]",
                                   "- [START: dir=none, mode=АВТОНОМНО]"))
ok(mism["mode_section"] == "АВТОНОМНО" and packet.mode_conflict(mism) == ("ПОШАГОВО", "АВТОНОМНО"),
   "mode_conflict: расхождение шапки и раздела 11 обнаружено")

# заглушка (заполнить) в разделе 10 запрещает is_complete
ph = packet.new_packet("PH", "G", ["a"])
ph["checklist"][0]["checked"] = True
ok(not packet.is_complete(ph), "is_complete: заглушка (заполнить) в разделе 10 запрещает завершение")
ok(packet.set_section_text(ph, "leg_health", "- [НОГА: старт 09:00:00]"),
   "set_section_text: раздел 10 обновлён")
ok(packet.is_complete(ph), "is_complete: после валидной строки жизни завершение разрешено")

print("провалов:", fails)
sys.exit(1 if fails else 0)
