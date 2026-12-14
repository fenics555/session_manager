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

gui_calls = []
orig_windows = lw._code_windows
orig_foreground = lw._foreground
orig_combo = lw._combo
orig_type = lw._type
orig_tap = lw._tap
orig_popen = lw.subprocess.Popen
orig_gui_open = lw.gui_open


class FakeProc:
    def wait(self, timeout=None):
        return 0


state = {"n": 0}


def fake_windows():
    state["n"] += 1
    return set() if state["n"] == 1 else {1234}


def fake_popen(*a, **k):
    gui_calls.append(("popen", list(a)))
    return FakeProc()


lw._code_windows = fake_windows
lw._foreground = lambda hwnd: gui_calls.append(("foreground", int(hwnd))) or True
lw._combo = lambda vks, hold=0.05: gui_calls.append(("combo", list(vks))) or True
lw._type = lambda text, delay=0.04: gui_calls.append(("type", text)) or True
lw._tap = lambda vk: gui_calls.append(("tap", int(vk))) or True
lw.subprocess.Popen = fake_popen

GUI_CONF = {"enabled": True, "max_generations": 3, "workspace": "D:\\AI",
            "mode": "vscode_gui", "code_exe": sys.executable,
            "palette_command": "Kilo Code: New Task", "gui_settle_sec": 0,
            "uri_template": "vscode://kilocode.kilo-code/open?session={session}&windowId=_blank"}
if lw.gui_open(GUI_CONF, "t", "ESTAFETA_TEST.md", dry=True) != "gui-dry-run" or gui_calls:
    print("FAIL: gui dry не должен дёргать окно")
    fails += 1
else:
    print("OK   gui dry-run: Popen не вызывается")
got = lw.gui_open(GUI_CONF, "[START: dir=D:\\AI, mode=ПОШАГОВО] Прими эстафету X и продолжай.", "ESTAFETA_TEST.md")
seq = [c[0] for c in gui_calls]
want = ["popen", "foreground", "combo", "type", "tap", "type", "tap"]
if got != "gui-opened" or seq != want:
    print("FAIL: gui-последовательность:", got, seq)
    fails += 1
else:
    print("OK   gui-последовательность:", seq)
args = gui_calls[0][1][0]
if "--new-window" not in args or "D:\\AI" not in args:
    print("FAIL: gui не открывает новое окно:", args)
    fails += 1
else:
    print("OK   gui: Code.exe --new-window D:\\AI")
if gui_calls[1][1] != 1234 or gui_calls[2][1] != [17, 16, 80]:
    print("FAIL: foreground/палитра не те:", gui_calls[1], gui_calls[2])
    fails += 1
else:
    print("OK   gui: SetForegroundWindow + Ctrl+Shift+P")
if gui_calls[3][1] != "Kilo Code: New Task" or gui_calls[5][1] != "[START: dir=D:\\AI, mode=ПОШАГОВО] Прими эстафету X и продолжай.":
    print("FAIL: палитра/промпт не те:", gui_calls[3], gui_calls[5])
    fails += 1
else:
    print("OK   gui: палитра Kilo Code: New Task + промпт + Enter")

gui_calls.clear()
state["n"] = 0
est3 = os.path.join(lw.HANDOVER_DIR, "ESTAFETA_TEST3.md")
open(est3, "w", encoding="utf-8").write("session=ses_testpair\n")
cq.put({"task_id": "ses_testpair", "session": "ses_testpair", "file": est3})
lw.gui_open = lambda c, prompt, title, dry=None: gui_calls.append(prompt) or "gui-dry-run"
got3 = lw.scan_ready_pairs(dry=True, conf=GUI_CONF, estafeta_dir=lw.HANDOVER_DIR)
if got3 != [
        "vscode://kilocode.kilo-code/open?session=ses_testpair&windowId=_blank"]:
    print("FAIL: mode vscode_gui не проходит через launch_handover:", got3)
    fails += 1
elif gui_calls[0] != "[START: dir=D:\\AI, mode=ПОШАГОВО] Прими эстафету %s и продолжай." % est3:
    print("FAIL: промпт режима vscode_gui собран неверно:", gui_calls[0])
    fails += 1
else:
    print("OK   launch_handover -> vscode_gui, промпт по формату владельца")
lw.gui_open = orig_gui_open
lw._code_windows = orig_windows
lw._foreground = orig_foreground
lw._combo = orig_combo
lw._type = orig_type
lw._tap = orig_tap
lw.subprocess.Popen = orig_popen

print("провалов:", fails)
sys.exit(1 if fails else 0)
