import os
import sys

TEST_DIR = r"D:\AI\PROBA\sm_autohandover_test"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))
import claim_queue as cq
import loop_watch as lw

cq.ROOT = os.path.join(TEST_DIR, "queue")
lw.HANDOVER_DIR = os.path.join(TEST_DIR, "estafeta")
lw.HANDOVER_LOG = os.path.join(TEST_DIR, "journal.json")
lw.INBOX_DIR = TEST_DIR
lw.INBOX = os.path.join(TEST_DIR, "INBOX_view.md")
lw._HL = None
for d in ("incoming", "processing", "archive", "error"):
    p = os.path.join(cq.ROOT, d)
    os.makedirs(p, exist_ok=True)
    for f in os.listdir(p):
        os.remove(os.path.join(p, f))
for f in (os.path.join(cq.ROOT, "dead_letter.flag"), lw.HANDOVER_LOG, lw.INBOX):
    if os.path.exists(f):
        os.remove(f)
os.makedirs(lw.HANDOVER_DIR, exist_ok=True)
for f in os.listdir(lw.HANDOVER_DIR):
    os.remove(os.path.join(lw.HANDOVER_DIR, f))

CONF = {"enabled": True, "max_generations": 3, "uri_template":
        "vscode://kilocode.kilo-code/open?session={session}&windowId=_blank"}
fails = 0

est = os.path.join(lw.HANDOVER_DIR, "ESTAFETA_TEST.md")
open(est, "w", encoding="utf-8").write("[START: dir=D:/AI, mode=АВТОНОМНО]\nАВТОСТАРТ: тест авто-передачи\nsession=ses_testpair\n")

if lw.scan_ready_pairs(dry=True, conf=CONF, estafeta_dir=lw.HANDOVER_DIR) != []:
    print("FAIL: пара без ACK в claim_queue не должна запускаться")
    fails += 1
else:
    print("OK   нет ACK -> пара не готова")

cq.put({"task_id": "ses_testpair", "session": "ses_testpair", "file": est})
uri = "vscode://kilocode.kilo-code/open?session=ses_testpair&windowId=_blank"
CONF_CLI = dict(CONF)
CONF_CLI["cli"] = r"D:\AI\vscode_ext\kilocode.kilo-code-7.8.40-win32-x64\bin\kilo.exe"
got = lw.scan_ready_pairs(dry=True, conf=CONF_CLI, estafeta_dir=lw.HANDOVER_DIR)
if got != [uri]:
    print("FAIL: cli dry (без Popen) должен дать URI cold-start:", got)
    fails += 1
else:
    print("OK   cli dry-run (Popen не вызывается) -> URI:", uri)
if lw.scan_ready_pairs(dry=True, conf=CONF_CLI, estafeta_dir=lw.HANDOVER_DIR) != []:
    print("FAIL: дедуп по журналу не сработал (риск бесконечного цикла)")
    fails += 1
else:
    print("OK   дедуп: второй прогон того же ключа не запускает")

task = cq.peek("ses_testpair")
if not task or task.get("generation", 1) > CONF["max_generations"]:
    print("FAIL: нормальная пара не должна превышать лимит поколений")
    fails += 1
else:
    print("OK   generation в пределах лимита:", task.get("generation", 1))

cq.put({"task_id": "ses_gen4", "session": "ses_gen4", "file": est, "generation": 4})
open(os.path.join(lw.HANDOVER_DIR, "ESTAFETA_GEN.md"), "w", encoding="utf-8").write(
    "session=ses_gen4\n")
before = open(lw.INBOX, encoding="utf-8").read()
got2 = lw.scan_ready_pairs(dry=True, conf=CONF, estafeta_dir=lw.HANDOVER_DIR)
after = open(lw.INBOX, encoding="utf-8").read()
if got2:
    print("FAIL: generation>3 должен давать dead-letter, а не запуск")
    fails += 1
else:
    print("OK   generation>3 -> dead-letter, пауза (без запуска)")
if not os.path.exists(os.path.join(cq.ROOT, "dead_letter.flag")):
    print("FAIL: флаг паузы не создан")
    fails += 1
else:
    print("OK   dead_letter.flag создан")
if "dead-letter" not in after[len(before):]:
    print("FAIL: пауза не записана в inbox")
    fails += 1
else:
    print("OK   пауза записана в персональный inbox")

print("провалов:", fails)
sys.exit(1 if fails else 0)
