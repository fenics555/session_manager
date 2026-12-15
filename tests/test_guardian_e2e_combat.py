import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "core"))
sys.path.insert(0, os.path.join(HERE, ".."))

SANDBOX = tempfile.mkdtemp(prefix="guardian_e2e_")
QUEUE = os.path.join(SANDBOX, "queue")
WS = os.path.join(SANDBOX, "ws")
os.environ["SESSION_MANAGER_QUEUE"] = QUEUE
import breaker  # noqa: E402
import claim_queue as cq  # noqa: E402
import packet  # noqa: E402
import ralph_runner  # noqa: E402

fails = 0


def ok(cond, label):
    global fails
    if cond:
        print("OK   " + label)
    else:
        print("FAIL: " + label)
        fails += 1


def fresh():
    shutil.rmtree(QUEUE, ignore_errors=True)
    for d in ("incoming", "processing", "archive", "error"):
        os.makedirs(os.path.join(QUEUE, d), exist_ok=True)


MODE = {"mode": "work", "estafeta": ""}
PROMPTS = []


def fake_leg(cmd, workspace, timeout_sec, visible=True):
    prompt = cmd[2]
    PROMPTS.append(prompt)
    est = MODE["estafeta"]
    if MODE["mode"] == "noop":
        return {"pid": 0, "code": 0, "timeout": False, "seconds": 0.05}
    pkt = packet.load(est)
    _, unchecked = packet.counts(pkt)
    if unchecked == 0:
        if MODE["mode"] == "move_and_finalize":
            old = os.path.join(SANDBOX, "old_estafetas")
            os.makedirs(old, exist_ok=True)
            os.rename(est, os.path.join(old, os.path.basename(est)))
    else:
        for item in pkt["checklist"]:
            if not item["checked"]:
                item["checked"] = True
                break
        leg = len(PROMPTS)
        packet.add_line(pkt, "facts", "leg%d-evidence: check ok" % leg)
        packet.add_line(pkt, "pitfalls", "leg%d-deadend: no repeat" % leg)
        if "(заполнить)" in packet.section_text(pkt, "leg_health").lower():
            packet.set_section_text(pkt, "leg_health", "- [НОГА: старт 09:00:00]")
        packet.save(est, pkt)
        if MODE["mode"] == "move_and_finalize" and packet.counts(pkt)[1] == 0:
            old = os.path.join(SANDBOX, "old_estafetas")
            os.makedirs(old, exist_ok=True)
            os.rename(est, os.path.join(old, os.path.basename(est)))
    return {"pid": 0, "code": 0, "timeout": False, "seconds": 0.05}


def run_main(argv):
    buf = io.StringIO()
    code = None
    with contextlib.redirect_stdout(buf):
        try:
            code = ralph_runner.main(argv)
        except SystemExit as exc:
            code = int(exc.code)
    return code, buf.getvalue()


ralph_runner.run_leg = fake_leg
os.makedirs(WS, exist_ok=True)

# ── 1. Сквозной цикл 3 поколения + накопление разделов 2/6 эстафеты ──
fresh()
est1 = os.path.join(SANDBOX, "ESTAFETA_E2E.md")
pkt1 = packet.new_packet("E2E COMBAT", "три поколения",
                          ["Шаг 1", "Шаг 2", "Шаг 3"], session="ses_e2e_combat", instance="guardian_e2e")
packet.add_line(pkt1, "facts", "seed evidence: авторская проверка")
packet.add_line(pkt1, "pitfalls", "seed deadend: авторская заметка")
packet.save(est1, pkt1)
MODE.update(mode="work", estafeta=est1)
PROMPTS.clear()
code, out = run_main(["--estafeta", est1, "--json", "--workspace", WS,
                      "--queue-root", QUEUE, "--disable-window-stop", "--max-legs", "4"])
data = json.loads(out.strip().splitlines()[-1])
ok(code == 0 and data["reason"] == "complete", "цикл 3 поколений: exit 0, complete")
ok(len(data["legs"]) == 3, "цикл: 3 шага = 3 ноги (без маркера/finalize)")
seq = [d["step"] for d in data["legs"]]
ok(seq == ["Шаг 1", "Шаг 2", "Шаг 3"], "шаги закрывались последовательно")
ok("ESTAFETA_E2E.md" in PROMPTS[0] and "Шаг 2" in PROMPTS[1] and "Шаг 3" in PROMPTS[2],
   "промпты ссылаются на эстафету и текущий шаг")
ok("mode=ПОШАГОВО]" in PROMPTS[0] and "D:\\AI\\.clinerules" in PROMPTS[0],
   "промпт: mode из шапки + ссылка на закон")
final = packet.load(est1)
ok(all(i["checked"] for i in final["checklist"]) and packet.is_complete(final),
   "итог: чек-лист закрыт (is_complete)")
facts = packet.section_text(final, "facts")
pitfalls = packet.section_text(final, "pitfalls")
ok("seed evidence" in facts and all(("leg%d-evidence" % n) in facts for n in (1, 2, 3)),
   "раздел 2 (факты) накапливается между ногами")
ok("seed deadend" in pitfalls and all(("leg%d-deadend" % n) in pitfalls for n in (1, 2, 3)),
   "раздел 6 (грабли) накапливается между ногами")
ok(data["breaker"]["state"] == "CLOSED" and not os.path.exists(os.path.join(QUEUE, "dead_letter.flag")),
   "штатный цикл: breaker CLOSED, без dead_letter")

# ── 2. Боевое срабатывание Circuit Breaker: 2 холостых шага ──
fresh()
est2 = os.path.join(SANDBOX, "ESTAFETA_BRK.md")
pkt2 = packet.new_packet("BRK", "холостые ноги", ["Шаг A", "Шаг B"], session="ses_brk", instance="guardian_e2e")
packet.save(est2, pkt2)
MODE.update(mode="noop", estafeta=est2)
PROMPTS.clear()
code, out = run_main(["--estafeta", est2, "--json", "--workspace", WS,
                      "--queue-root", QUEUE, "--disable-window-stop", "--max-legs", "4"])
data = json.loads(out.strip().splitlines()[-1])
ok(code == 3 and "breaker OPEN" in data["reason"], "2 холостых шага: exit 3, breaker OPEN")
ok(len(data["legs"]) == 2 and all(not d["progress"] for d in data["legs"]),
   "прерывание ровно после 2 холостых ног")
ok(data["breaker"]["state"] == "OPEN" and data["breaker"]["no_progress"] == 2
   and data["breaker"]["total_opens"] == 1, "счётчик no_progress = 2, total_opens = 1")
ok(os.path.exists(os.path.join(QUEUE, "dead_letter.flag")), "поднят dead_letter.flag")
notice = open(os.path.join(QUEUE, "breaker_notice.log"), encoding="utf-8").read()
ok("[BREAKER]" in notice and "no progress in 2 consecutive generations" in notice,
   "диагностика записана в breaker_notice.log")

# ── 3. Хаос очереди: осиротевший lock, битый JSON, гонка воркеров ──
fresh()
cq.put({"task_id": "chaos_stale"})
lock = os.path.join(QUEUE, "processing", "chaos_stale.lock")
with open(lock, "w", encoding="utf-8") as f:
    f.write("")
old = time.time() - 120
os.utime(lock, (old, old))
claimed = cq.claim("chaos_stale")
ok(bool(claimed) and os.path.basename(claimed) == "chaos_stale.json", "осиротевший lock >30 с: claim прошёл")
ok(not os.path.exists(lock), "осиротевший lock авто-снят")

with open(os.path.join(QUEUE, "incoming", "chaos_bad.json"), "w", encoding="utf-8") as f:
    f.write("{битый json")
res = cq.claim("chaos_bad")
ok(res is None, "битый JSON не доставляется")
ok(not os.path.exists(os.path.join(QUEUE, "incoming", "chaos_bad.json"))
   and os.path.exists(os.path.join(QUEUE, "error", "chaos_bad.json")),
   "битый артефакт авто-очисткой ушёл в error/")

cq.put({"task_id": "chaos_race"})
results = []
def worker():
    results.append(cq.claim("chaos_race"))
threads = [threading.Thread(target=worker) for _ in range(8)]
for t in threads:
    t.start()
for t in threads:
    t.join()
winners = [r for r in results if r]
ok(len(winners) == 1, "гонка 8 воркеров: ровно один получил задачу")
ok(not any(f.endswith(".lock") for f in os.listdir(os.path.join(QUEUE, "processing"))),
   "после гонки locks чистые")

valid = ["v%02d" % i for i in range(1, 11)]
for tid in valid:
    cq.put({"task_id": tid})
delivered = {}
for tid in ("v02", "v07"):
    lk = os.path.join(QUEUE, "processing", tid + ".lock")
    with open(lk, "w", encoding="utf-8") as f:
        f.write("")
    past = time.time() - 60
    os.utime(lk, (past, past))
def race_all():
    for tid in valid:
        r = cq.claim(tid)
        if r:
            delivered.setdefault(tid, []).append(r)
threads = [threading.Thread(target=race_all) for _ in range(4)]
for t in threads:
    t.start()
for t in threads:
    t.join()
ok(len(delivered) == 10 and all(len(v) == 1 for v in delivered.values()),
   "100% валидных задач доставлены, каждая ровно один раз")
ok(not any(f.endswith(".lock") for f in os.listdir(os.path.join(QUEUE, "processing"))),
   "битые артефакты очереди очищены, доставка 100%")

# ── 4. Разграничение loop_watch (claim-конвейер) и ralph_runner ──
fresh()
cq.put({"task_id": "ses_watch1", "session": "ses_watch1", "prompt": "приими эстафету",
        "file": "ESTAFETA_WATCH.md"})
claimed = cq.claim("ses_watch1")
ok(bool(claimed), "конвейер сторожа: claim ACK-задачи")
ok(cq.archive(claimed) is not None, "конвейер сторожа: archive")
est4 = os.path.join(SANDBOX, "ESTAFETA_WATCH_RUN.md")
pkt4 = packet.new_packet("WATCH RUN", "один шаг", ["Шаг W"], session="ses_watch_run", instance="guardian_e2e")
packet.save(est4, pkt4)
before_ws = sorted(os.listdir(WS))
sentinel = {"called": False}
real_measure = ralph_runner.measure_window
ralph_runner.measure_window = lambda session_id=None: sentinel.__setitem__("called", True) or {"ok": False}
MODE.update(mode="work", estafeta=est4)
code, out = run_main(["--estafeta", est4, "--json", "--workspace", WS,
                      "--queue-root", QUEUE, "--disable-window-stop", "--max-legs", "3"])
data = json.loads(out.strip().splitlines()[-1])
ralph_runner.measure_window = real_measure
ok(code == 0, "нога раннера не конфликтует с конвейером сторожа (exit 0)")
ok(not sentinel["called"], "--disable-window-stop: замер live-реестра не трогается")
ok(sorted(os.listdir(WS)) == before_ws, "рабочая зона: раннер не плодит файлов")
ok(not any(os.listdir(os.path.join(QUEUE, d)) for d in ("incoming", "processing")),
   "queue-каталоги раннером не тронуты")
root_files = [f for f in os.listdir(QUEUE) if os.path.isfile(os.path.join(QUEUE, f))]
ok(set(root_files) <= {"breaker.json"}, "в корне очереди у раннера только breaker.json")
ok(os.path.exists(os.path.join(QUEUE, "archive", "ses_watch1.json")), "задача сторожа осталась в archive")
ok(not any(f == "loop_watch.lock" for _, _, fs in os.walk(SANDBOX) for f in fs),
   "lock-файл сторожа нигде не создан раннером")
breaker.write_pause("coexistence test", queue_root=QUEUE, generation=1)
cq.put({"task_id": "gen4", "generation": 4})
res = cq.claim("gen4")
ok(res is None and os.path.exists(os.path.join(QUEUE, "error", "gen4.json")),
   "dead_letter.flag переживал со-существование breaker и claim без краха")

# ── 5. Эстафета, перенесённая ногой (домашний архив), не должна ронять раннер ──
fresh()
est5 = os.path.join(SANDBOX, "ESTAFETA_MOVE.md")
pkt5 = packet.new_packet("MOVE", "перенос", ["Шаг M"], session="ses_move", instance="guardian_e2e")
packet.save(est5, pkt5)
MODE.update(mode="move_and_finalize", estafeta=est5)
try:
    code, out = run_main(["--estafeta", est5, "--json", "--workspace", WS,
                          "--queue-root", QUEUE, "--disable-window-stop", "--max-legs", "3"])
    d1 = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
    ok(code == 4 and "lost" in (d1.get("reason") or ""),
       "перенесённая ногой эстафета: раннер не крашится, exit 4 с причиной")
except Exception as exc:
    ok(False, "крах при чтении перенесённой эстафеты: %s" % exc)
moved = os.path.join(SANDBOX, "old_estafetas", "ESTAFETA_MOVE.md")
ok(os.path.exists(moved) and packet.is_complete(packet.load(moved)),
   "нога корректно закрыла и перенесла эстафету")
try:
    code2, out2 = run_main(["--estafeta", moved, "--json", "--workspace", WS,
                            "--queue-root", QUEUE, "--disable-window-stop", "--max-legs", "3"])
    d2 = json.loads(out2.strip().splitlines()[-1])
    ok(code2 == 0 and d2["reason"] == "already complete", "перенесённая эстафета: повторный прогон видит complete")
except Exception as exc:
    ok(False, "крах при чтении перенесённой эстафеты: %s" % exc)

# ── 6. --max-steps алиас (боевая команда владельца) ──
fresh()
est6 = os.path.join(SANDBOX, "ESTAFETA_ALIAS.md")
pkt6 = packet.new_packet("ALIAS", "алиас", ["Шаг A", "Шаг B"], session="ses_alias", instance="guardian_e2e")
packet.save(est6, pkt6)
MODE.update(mode="noop", estafeta=est6)
code, out = run_main(["--estafeta", est6, "--json", "--workspace", WS,
                      "--queue-root", QUEUE, "--disable-window-stop", "--max-steps", "1"])
try:
    data = json.loads(out.strip().splitlines()[-1])
    ok(code == 2 and len(data["legs"]) == 1, "алиас --max-steps принят и ограничивает ноги")
except Exception:
    ok(False, "алиас --max-steps: argparse не принимает аргумент")

print("провалов:", fails)
shutil.rmtree(SANDBOX, ignore_errors=True)
sys.exit(1 if fails else 0)
