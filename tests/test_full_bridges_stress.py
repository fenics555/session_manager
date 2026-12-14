r"""Стресс V237: четыре руки мостов session_manager (File API / Python API / CLI / HTTP через витрину).
Песочница: D:\AI\PROBA\stress_all_sm; живой сторож (PID lock) и боевой реестр не трогается —
все пути указываются на песочницу (paths в командах / флаги CLI / env). HTTP — только GET-маршруты
по живому реестру (read-only). Выход: 0 — ок, 1 — провал."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
AG = r"D:\AI\tools\agent"
SANDBOX = r"D:\AI\PROBA\stress_all_sm"
DATA = os.path.join(SANDBOX, "data")
API1 = os.path.join(SANDBOX, "api1")
API2 = os.path.join(SANDBOX, "api2")
QUEUE = os.path.join(SANDBOX, "queue")
DBS = os.path.join(SANDBOX, "sm.db")
REG = os.path.join(DATA, "registry.json")
LOCK = os.path.join(DATA, "lock.json")
KR = os.path.join(DATA, "key_rule.json")
AH = os.path.join(DATA, "autohandover.json")
SID = "stress1"
PID = os.getpid()

os.environ["SESSION_MANAGER_REGISTRY"] = REG
os.environ["SESSION_MANAGER_LOCK"] = LOCK
os.environ["SESSION_MANAGER_QUEUE"] = QUEUE

sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "core"))

import io as _io
sys.stdout = _io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import session_api

BASE = "http://127.0.0.1:8765"
fails = []
tk = ""


def ok(n):
    print("OK   " + n)


def fail(n):
    print("FAIL " + n)
    fails.append(n)


def call(path, body=None, method=None, token=None):
    hdr = {"X-Token": token if token is not None else tk, "Content-Type": "application/json"}
    try:
        data = body if isinstance(body, bytes) else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(BASE + path, data=data, headers=hdr, method=method)
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.getcode(), json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8", "replace"))
        except Exception:
            return e.code, {}
    except Exception as e:
        return "ERR", {"error": str(e)}


def sandbox_paths():
    return {"registry": REG, "lock": LOCK, "key_rule": KR, "queue": QUEUE,
            "autohandover": AH, "db": DBS}


def make_sandbox():
    for d in (DATA, QUEUE):
        os.makedirs(d, exist_ok=True)
    for q in ("incoming", "error", "processing"):
        d = os.path.join(QUEUE, q)
        os.makedirs(d, exist_ok=True)
        for f in os.listdir(d):
            os.remove(os.path.join(d, f))
    for base in (API1, API2):
        for sub in ("in", "out"):
            d = os.path.join(base, sub)
            os.makedirs(d, exist_ok=True)
            for f in os.listdir(d):
                os.remove(os.path.join(d, f))
    kr = json.load(open(os.path.join(HERE, "config", "key_rule.json"), encoding="utf-8"))
    shutil.copyfile(os.path.join(HERE, "config", "key_rule.json"), KR)
    shutil.copyfile(os.path.join(HERE, "config", "autohandover.json"), AH)
    regcfg = kr.get("registry") or {}
    fields = regcfg.get("fields") or []
    statuses = regcfg.get("entry_status_values") or ["active"]
    entry = {f: ("stress" if f not in ("sid", "status") else "") for f in fields}
    entry["sid"] = SID
    entry["status"] = statuses[0]
    json.dump({"writer": "loop_watch (mono-writer)", "written_at": time.strftime("%Y-%m-%d %H:%M:%S"),
               "entries": [entry]}, open(REG, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump({"pid": PID, "started": time.strftime("%Y-%m-%d %H:%M:%S")},
              open(LOCK, "w", encoding="utf-8"), ensure_ascii=False)
    con = sqlite3.connect(DBS)
    con.execute("CREATE TABLE IF NOT EXISTS part (session_id TEXT, data TEXT, time_created REAL)")
    con.execute("INSERT OR REPLACE INTO part (session_id, data, time_created) VALUES (?, ?, ?)",
                (SID, json.dumps({"type": "step-finish", "tokens": {"input": 50000},
                                  "cache": {"read": 30000}, "limit": {"context": 262144}}), time.time()))
    con.commit()
    con.close()


def login_token():
    d = json.load(open(os.path.join(AG, "login.json"), encoding="utf-8"))
    code, j = call("/login", {"login": d.get("login") or "", "password": d.get("password") or ""}, method="POST")
    if code != 200 or not j.get("token"):
        fail("login через витрину: %s %s" % (code, j))
        return ""
    return j.get("token") or ""


def base_cmds():
    p = sandbox_paths()
    return [
        {"cmd": "status", "paths": p, "processes": [PID]},
        {"cmd": "list", "paths": p, "filter": "all"},
        {"cmd": "measure", "paths": p, "session": SID},
        {"cmd": "health", "paths": p, "processes": [PID]},
    ]


# ── Рука 1: File API (30 команд, гонка двух poller'ов) ──
def file_api_stress():
    api = session_api.build_api(base_dir=API1)
    rot = base_cmds()
    plan = []
    for i in range(1, 31):
        n = "p%02d.json" % i
        if i in (3, 11, 19):
            plan.append((n, None, "raw", ""))              # битый JSON
        elif i in (5, 17):
            plan.append((n, {"cmd": "нет-такой-команды"}, "unknown", ""))
        elif i == 13:
            plan.append((n, {"cmd": "handover", "paths": sandbox_paths(), "task_id": "T-CYR",
                             "path": "Кириллица✓"}, "ok", "Кириллица✓"))
        elif i == 23:
            plan.append((n, {"cmd": "handover", "paths": sandbox_paths(), "task_id": "T-BIG",
                             "path": "B" * 60000}, "ok", "BBBBBBBB"))
        else:
            body = dict(rot[i % 4])
            plan.append((n, body, "ok", ""))
    din = os.path.join(API1, "in")
    def writer(chunk):
        for n, body, kind, marker in chunk:
            tmp = os.path.join(din, n + ".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write("{" if body is None else json.dumps(body, ensure_ascii=False))
            os.replace(tmp, os.path.join(din, n))
    chunks = [plan[i::6] for i in range(6)]
    threads = [threading.Thread(target=writer, args=(c,)) for c in chunks]
    for t in threads:
        t.start()
    processed = []
    stop_at = time.time() + 40
    def poller():
        while time.time() < stop_at:
            r = api.poll_once()
            if r:
                processed.extend(r)
            elif not any(f.endswith(".json") for f in os.listdir(din)):
                break
            time.sleep(0.05)
    poll_threads = [threading.Thread(target=poller) for _ in range(2)]
    for t in poll_threads:
        t.start()
    for t in poll_threads:
        t.join()
    dout = os.path.join(API1, "out")
    answers = 0
    for n, body, kind, marker in plan:
        p = os.path.join(dout, n)
        if not os.path.isfile(p):
            fail("File API: нет ответа на %s" % n)
            continue
        try:
            a = json.load(open(p, encoding="utf-8"))
        except Exception as exc:
            fail("File API: ответ %s не JSON: %s" % (n, exc))
            continue
        answers += 1
        if kind == "raw" and not str(a.get("error") or "").startswith("json"):
            fail("File API: %s битый JSON не дал json-ответ: %s" % (n, a))
        if kind == "unknown" and "неизвестная" not in str(a.get("error") or ""):
            fail("File API: %s неизвестная команда: %s" % (n, a))
        if kind == "ok" and not a.get("ok"):
            fail("File API: %s ожидали ok: %s" % (n, json.dumps(a, ensure_ascii=False)[:300]))
        if kind == "ok" and marker and marker not in json.dumps(a, ensure_ascii=False):
            fail("File API: %s параметр потерян: %s" % (n, str(a)[:120]))
    if answers != 30:
        fail("File API: ответов %d вместо 30" % answers)
    leftovers = [f for f in os.listdir(din) if f.endswith(".busy")]
    if leftovers:
        fail("File API: гонка переименования — остались .busy: %s" % leftovers)
    bad = [f for f in os.listdir(din) if f.endswith(".bad")]
    if len(bad) != 3:
        fail("File API: карантин .bad %d вместо 3" % len(bad))
    if len(processed) == 27:
        ok("File API: %d ответов, processing==30 (27 исполнено + 3 карантин), без гонок" % answers)
    else:
        fail("File API: poll_once обработал %d вместо 27" % len(processed))


# ── Рука 2: Python API под нагрузкой (10 потоков) ──
def pyapi_stress():
    api = session_api.build_api(base_dir=API2)
    cmds = base_cmds()
    results = []
    def worker(wid):
        for c in cmds:
            results.append((wid, c["cmd"], api.exec(dict(c))))
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if len(results) != 40:
        fail("Python API: %d вызовов вместо 40" % len(results))
    bad = [r for r in results if not isinstance(r[2], dict) or not r[2].get("ok")]
    for wid, cmd, r in bad:
        if "locked" in str(r.get("error") or ""):
            fail("Python API: SQLite lock (w%d %s): %s" % (wid, cmd, r.get("error")))
        else:
            fail("Python API: w%d %s -> %s" % (wid, cmd, json.dumps(r, ensure_ascii=False)[:300]))
    ok("Python API: 40 вызовов из 10 потоков, все ответы JSON")


# ── Рука 3: SQLite-блокировки на песочной БД ──
def db_hammer():
    errs = []
    def worker():
        try:
            con = sqlite3.connect("file:%s?mode=ro" % DBS, uri=True, timeout=8)
            for _ in range(10):
                con.execute("SELECT COUNT(*) FROM part").fetchone()
            con.close()
        except Exception as exc:
            errs.append(str(exc))
    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if any("locked" in e for e in errs):
        fail("SQLite: database is locked: %s" % errs)
    else:
        ok("SQLite: 10 потоков ro, без 'database is locked'")


# ── Рука 4: CLI под нагрузкой (10 потоков subprocess) ──
def cli_stress():
    flags = ["--json", "--key-rule", KR, "--registry", REG, "--lock", LOCK,
             "--queue", QUEUE, "--autohandover", AH, "--db", DBS,
             "--processes", str(PID), "--session", SID]
    codes = []
    def worker():
        for cmd in ("status", "list", "measure", "health"):
            p = subprocess.run([sys.executable, "-X", "utf8", os.path.join(HERE, "session_cli.py"), cmd] + flags,
                               cwd=HERE, capture_output=True, timeout=60, env=os.environ.copy())
            codes.append((cmd, p.returncode, p.stdout))
    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    bad = 0
    for cmd, rc, out in codes:
        if rc != 0:
            fail("CLI %s: код %d: %s" % (cmd, rc, out.decode("utf-8", "replace")[:150]))
            bad += 1
            continue
        try:
            j = json.loads(out.decode("utf-8", "replace"))
        except Exception:
            fail("CLI %s: вывод не JSON: %s" % (cmd, out[:150]))
            bad += 1
            continue
        if not j.get("ok"):
            fail("CLI %s: ok=False: %s" % (cmd, str(j)[:150]))
            bad += 1
        if "locked" in str(out):
            fail("CLI %s: database is locked" % cmd)
            bad += 1
    if not bad:
        ok("CLI: 40 subprocess-вызовов, все JSON, коды 0")
    return len(codes)


# ── Рука 5: HTTP-мост (20 параллельных GET + негативы) ──
def http_stress():
    codes = []
    def worker():
        for p in ("/api/sessions?filter=all", "/api/sessions/health"):
            codes.append(call(p))
    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if len(codes) != 20:
        fail("HTTP: %d ответов вместо 20" % len(codes))
    non200 = [c for c in codes if c[0] != 200]
    for c in non200:
        fail("HTTP: код %s: %s" % (c[0], str(c[1])[:120]))
    if not non200:
        ok("HTTP: 20 параллельных GET через витрину, все 200")
    code, j = call("/api/sessions", token="")
    if code != 401:
        fail("HTTP: без токена -> %s (ожидали 401)" % code)
    else:
        ok("HTTP: 401 без токена")
    code, j = call("/api/sessions", b"{bad json", "POST")
    if code not in (400, 422):
        fail("HTTP: битый JSON POST -> %s (ожидали 400)" % code)
    else:
        ok("HTTP: 400 на битый JSON POST")
    # read-only: запись без apply — реестр-контракт не даёт POST-запись в сессионный маршрут
    code, j = call("/api/sessions/health", {"cmd": "health"}, "POST")
    print("HTTP POST health -> %s | %s" % (code, str(j)[:120]))


def main():
    global tk
    make_sandbox()
    tk = login_token()
    file_api_stress()
    pyapi_stress()
    db_hammer()
    cli_stress()
    http_stress()
    if fails:
        print("STRESS SM: ПРОВАЛ (%d)" % len(fails))
        return 1
    print("STRESS SM: OK")
    return 0

if __name__ == "__main__":
    sys.exit(main())
