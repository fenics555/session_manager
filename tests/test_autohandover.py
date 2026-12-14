import os
import subprocess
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
expected_key = "ses_testpair:ESTAFETA_TEST.md:gen1"
if sorted(lw.journal_read()) != [expected_key]:
    print("FAIL: журнал должен использовать composite-ключ:", sorted(lw.journal_read()))
    fails += 1
else:
    print("OK   journal key: <ses_>:<basename(estafeta_file)>:gen<N>")
if lw.scan_ready_pairs(dry=True, conf=CONF_CLI, estafeta_dir=lw.HANDOVER_DIR) != []:
    print("FAIL: дедуп по журналу не сработал (риск бесконечного цикла)")
    fails += 1
else:
    print("OK   дедуп: второй прогон того же composite-ключа не запускает")

new_est = os.path.join(lw.HANDOVER_DIR, "ESTAFETA_TEST2.md")
open(new_est, "w", encoding="utf-8").write("session=ses_testpair\n")
cq.put({"task_id": "ses_testpair", "session": "ses_testpair", "file": new_est})
got_new = lw.scan_ready_pairs(dry=True, conf=CONF_CLI, estafeta_dir=lw.HANDOVER_DIR)
expected_new = sorted([expected_key, "ses_testpair:ESTAFETA_TEST2.md:gen1"])
if got_new != [uri] or sorted(lw.journal_read()) != expected_new:
    print("FAIL: новая эстафета того же окна не прошла composite-дедуп:", got_new, sorted(lw.journal_read()))
    fails += 1
else:
    print("OK   новая эстафета того же окна запускается, старый composite-ключ остаётся:")
    print("     ", sorted(lw.journal_read()))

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

orig_popen = lw.subprocess.Popen
captured = []
lw.subprocess.Popen = lambda *a, **k: captured.append((a, k))
CONF_VIS = dict(CONF_CLI)
CONF_VIS["visible_console"] = True
res_vis = lw.cli_open(CONF_VIS, "t", "ESTAFETA_TEST.md")
res_hid = lw.cli_open(dict(CONF_CLI), "t", "ESTAFETA_TEST.md")
lw.subprocess.Popen = orig_popen
if res_vis != "cli-opened" or len(captured) < 1:
    print("FAIL: visible_console должен давать Popen")
    fails += 1
elif captured[0][1].get("creationflags") != subprocess.CREATE_NEW_CONSOLE:
    print("FAIL: visible_console -> CREATE_NEW_CONSOLE, получено:", captured[0][1].get("creationflags"))
    fails += 1
elif captured[0][1].get("stdout") is subprocess.DEVNULL or captured[0][1].get("stderr") is subprocess.DEVNULL:
    print("FAIL: DEVNULL запрещён при видимом окне")
    fails += 1
else:
    print("OK   visible_console -> CREATE_NEW_CONSOLE, stdout/stderr не DEVNULL")
if len(captured) < 2 or captured[1][1].get("creationflags") != lw.CREATE:
    print("FAIL: без visible_console остаётся скрытый флаг CREATE")
    fails += 1
else:
    print("OK   без visible_console -> фолбэк на скрытый флаг")

print("провалов:", fails)
sys.exit(1 if fails else 0)
