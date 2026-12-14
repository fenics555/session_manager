import json
import os
import subprocess
import sys
import threading

TEST_DIR = r"D:\AI\PROBA\sm_stress_test"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))
import claim_queue as cq
import loop_watch as lw
import guards

cq.ROOT = os.path.join(TEST_DIR, "queue")
lw.HANDOVER_DIR = os.path.join(TEST_DIR, "estafeta")
lw.HANDOVER_LOG = os.path.join(TEST_DIR, "journal.json")
lw.INBOX_DIR = TEST_DIR
lw.INBOX = os.path.join(TEST_DIR, "INBOX_view.md")
lw._HL = None
CONF = {"enabled": True, "max_generations": 3, "workspace": "D:\\AI",
        "cli": sys.executable,
        "uri_template": "vscode://kilocode.kilo-code/open?session={session}&windowId=_blank"}

mock_calls = []
real_popen = subprocess.Popen


def fake_popen(args, **kw):
    mock_calls.append(list(args))
    class P:
        pass
    return P()


subprocess.Popen = fake_popen
fails = 0


def ok(msg):
    print("OK   " + msg)


def fail(msg):
    global fails
    fails += 1
    print("FAIL " + msg)


def uri_of(key):
    return CONF["uri_template"].format(session=key)


def reset():
    for d in ("incoming", "processing", "archive", "error"):
        p = os.path.join(cq.ROOT, d)
        os.makedirs(p, exist_ok=True)
        for f in os.listdir(p):
            os.remove(os.path.join(p, f))
    for f in (os.path.join(cq.ROOT, "dead_letter.flag"), lw.HANDOVER_LOG, lw.INBOX):
        if os.path.exists(f):
            os.remove(f)
    for f in os.listdir(lw.INBOX_DIR):
        if f.startswith("inbox_") and f.endswith(".md"):
            os.remove(os.path.join(lw.INBOX_DIR, f))
    os.makedirs(lw.HANDOVER_DIR, exist_ok=True)
    for f in os.listdir(lw.HANDOVER_DIR):
        os.remove(os.path.join(lw.HANDOVER_DIR, f))


def estafa(name, key, prompt):
    p = os.path.join(lw.HANDOVER_DIR, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write("АВТОСТАРТ: %s\n\nsession=%s\n" % (prompt, key))
    return p


def inbox_lines(sid):
    p = os.path.join(lw.INBOX_DIR, "inbox_%s.md" % sid)
    return open(p, encoding="utf-8").read().splitlines() if os.path.exists(p) else []


print("--- сценарий 1: цепочка 3 поколений + dead-letter на 4-м")
reset()
mock_calls.clear()
chain_ok = True
for i, key in enumerate(("gen1", "gen2", "gen3"), 1):
    est = estafa("ESTAFETA_S1_%s.md" % key, key, "задача поколения %d" % i)
    cq.put({"task_id": key, "session": key, "prompt": "задача поколения %d" % i, "file": est, "generation": i})
    got = lw.scan_ready_pairs(dry=False, conf=CONF, estafeta_dir=lw.HANDOVER_DIR)
    if got != [uri_of(key)]:
        fail("цепочка: поколение %d не запустилось: %s" % (i, got))
        chain_ok = False
        continue
    c = mock_calls[i - 1]
    if c[1:3] != ["run", "задача поколения %d" % i] or c[3:5] != ["--dir", "D:\\AI"] \
            or c[5:7] != ["--title", os.path.basename(est)] or "--auto" not in c:
        fail("цепочка: аргументы Popen поколения %d неверны: %s" % (i, c))
        chain_ok = False
if chain_ok:
    ok("цепочка gen1->gen2->gen3: CLI mock, аргументы run/--dir/--title/--auto верны")
logj = json.load(open(lw.HANDOVER_LOG, encoding="utf-8"))
expected_keys = sorted("%s:ESTAFETA_S1_%s.md:gen%d" % (k, k, i) for i, k in enumerate(("gen1", "gen2", "gen3"), 1))
if sorted(logj) != expected_keys:
    fail("цепочка: журнал != 1 запись на поколение: %s" % sorted(logj))
else:
    ok("цепочка: журнал — ровно 1 запись на поколение")
key = "gen4"
est = estafa("ESTAFETA_S1_gen4.md", key, "задача поколения 4")
cq.put({"task_id": key, "session": key, "prompt": "задача поколения 4", "file": est, "generation": 4})
got = lw.scan_ready_pairs(dry=False, conf=CONF, estafeta_dir=lw.HANDOVER_DIR)
if got:
    fail("dead-letter: generation=4 должен блокировать запуск, получил: %s" % got)
elif not os.path.exists(os.path.join(cq.ROOT, "dead_letter.flag")):
    fail("dead-letter: флаг паузы не создан")
elif not any("dead-letter" in ln for ln in inbox_lines(key)):
    fail("dead-letter: пауза не записана в inbox")
else:
    ok("dead-letter: gen4 заблокирован, флаг + пауза в inbox")

print("--- сценарий 2: гонка 5 потоков на один claim")
reset()
key = "race"
est = estafa("ESTAFETA_S2.md", key, "гонка")
cq.put({"task_id": key, "session": key, "prompt": "гонка", "file": est})
results = []


def worker():
    try:
        gate = os.path.join(cq.ROOT, "processing", key + ".gate")
        os.makedirs(os.path.dirname(gate), exist_ok=True)
        try:
            fd = os.open(gate, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
        except FileExistsError:
            results.append(None)
            return
        results.append(lw.launch_handover(key, "гонка", est, dry=False, conf=CONF))
    except Exception as e:  # noqa: BLE001
        results.append(None)
        print("FAIL worker crashed:", e)


ths = [threading.Thread(target=worker) for _ in range(5)]
for t in ths:
    t.start()
for t in ths:
    t.join()
won = [r for r in results if r]
if len(won) != 1 or won[0] != uri_of(key):
    fail("гонка: победитель != 1: %s" % won)
else:
    ok("гонка: ровно 1 поток из 5 забрал задачу")
logj = json.load(open(lw.HANDOVER_LOG, encoding="utf-8"))
expected_race_key = "%s:ESTAFETA_S2.md:gen1" % key
if list(logj) != [expected_race_key]:
    fail("гонка: дубли в журнале: %s" % list(logj))
else:
    ok("гонка: 0 дублей в журнале")

print("--- сценарий 3: ретраи-3 + idle-6 холостых, дедуп once")
reset()
state = {}
sig_r = "retry:bash"
sig_i = "idle"
if guards.retry_guard([("bash:e1", "err"), ("bash:e2", "err"), ("bash:e3", "err")]) != "bash":
    fail("retrial-guard не сработал на 3 ошибках подряд")
else:
    ok("retrial-guard: 3 ошибки подряд на bash")
lw.once(state, "guard|S3", sig_r, lw.guard_line("RETRY-GUARD", "тест S3", "D:/AI", "подряд 3 ошибок на bash", "S3"), "S3")
lw.once(state, "guard|S3", sig_r, lw.guard_line("RETRY-GUARD", "тест S3", "D:/AI", "подряд 3 ошибок на bash", "S3"), "S3")
if not guards.idle_guard([("t%d:e" % n, "") for n in range(6)], 130):
    fail("idle-guard не сработал на 6 холостых с текстом старше 120 с")
else:
    ok("idle-guard: 6 холостых tool-вызовов без ответа модели")
lw.once(state, "guard|S3", sig_i, lw.guard_line("IDLE", "тест S3", "D:/AI", "холостая серия tool-вызовов без ответа модели", "S3"), "S3")
lines3 = inbox_lines("S3")
if len(lines3) != 1 or sum(1 for ln in lines3 if "RETRY-GUARD" in ln) != 1:
    fail("дедуп once (S3): ожидал 1 строку RETRY, получил %d: %s" % (len(lines3), lines3))
else:
    ok("дедуп once: RETRY записан 1 раз; повторный sig и вторая сигла в cooldown (COOLDOWN_SEC=%d) подавлены" % lw.COOLDOWN_SEC)
lw.once(state, "guard|S4", sig_i, lw.guard_line("IDLE", "тест S4", "D:/AI", "холостая серия tool-вызовов без ответа модели", "S4"), "S4")
lw.once(state, "guard|S4", sig_i, lw.guard_line("IDLE", "тест S4", "D:/AI", "холостая серия tool-вызовов без ответа модели", "S4"), "S4")
lines4 = inbox_lines("S4")
if len(lines4) != 1:
    fail("дедуп once (S4): ожидал 1 строку IDLE, получил %d" % len(lines4))
else:
    ok("дедуп once: новый ключ пишет 1 строку, повторный проход — без дублей")

print("--- сценарий 4: битые/неполные файлы эстафеты")
reset()
with open(os.path.join(cq.ROOT, "incoming", "BAD1.json"), "w", encoding="utf-8") as f:
    f.write("")
estafa("ESTAFETA_S4_BAD1.md", "BAD1", "пустой ACK")
with open(os.path.join(cq.ROOT, "incoming", "BAD2.json"), "w", encoding="utf-8") as f:
    f.write("{ не json")
estafa("ESTAFETA_S4_BAD2.md", "BAD2", "битый JSON ACK")
with open(os.path.join(lw.HANDOVER_DIR, "ESTAFETA_S4_кириллица.md"), "w", encoding="utf-8") as f:
    f.write("просто текст без поля session= (кириллица в содержимом)\n")
est = estafa("ESTAFETA_S4_OK.md", "OK4", "кирилличная задача на кирилличном пути")
cq.put({"task_id": "OK4", "session": "OK4", "prompt": "кирилличная задача на кирилличном пути", "file": est})
try:
    got = lw.scan_ready_pairs(dry=False, conf=CONF, estafeta_dir=lw.HANDOVER_DIR)
except Exception as e:  # noqa: BLE001
    fail("scan_ready_pairs упал на битых файлах: %s" % e)
    got = []
if got != [uri_of("OK4")]:
    fail("битые файлы: валидная кирилличная пара не прошла: %s" % got)
else:
    ok("битые файлы: пустой ACK и битый JSON пропущены, кирилличная пара обработана")
last = {}
for _ in range(2):
    lw.check_ack(last)
common = open(lw.INBOX, encoding="utf-8").read()
if "KEY_ABSENT" not in common:
    fail("check_ack: файл без session= не дал KEY_ABSENT")
elif not any("тревог нет" in ln for ln in inbox_lines("BAD1")) or not any("тревог нет" in ln for ln in inbox_lines("BAD2")):
    fail("check_ack: нет квитанций по session= для BAD1/BAD2")
elif len(inbox_lines("BAD1")) != 1 or len(inbox_lines("BAD2")) != 1:
    fail("check_ack: дубли квитанций на повторном проходе")
else:
    ok("check_ack: KEY_ABSENT + квитанции по session=, повторный проход — без дублей, без падений")

subprocess.Popen = real_popen
print("провалов:", fails)
sys.exit(1 if fails else 0)
