import glob
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import multiprocessing

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
CORE = os.path.join(BASE, "core")
sys.path.insert(0, BASE)
sys.path.insert(0, CORE)

import claim_queue
import loop_watch
import self_diag
import noga

SANDBOX = r"D:\AI\PROBA\sm_watchdog_max"
KEY_RULE_SRC = os.path.join(BASE, "config", "key_rule.json")
FAILS = []


def sp(*parts):
    return os.path.join(SANDBOX, *parts)


def ensure(path):
    os.makedirs(path, exist_ok=True)


def check(name, ok, evidence=""):
    if ok:
        print("PASS " + name)
    else:
        line = "FAIL " + name
        if evidence:
            line += " | " + evidence
        print(line)
        FAILS.append(name)


def copy_key_rule(dest):
    ensure(os.path.dirname(dest))
    try:
        data = json.load(open(KEY_RULE_SRC, encoding="utf-8"))
    except Exception:
        data = {
            "canonicalization": {},
            "bands": {"ge_262144": {"green_max": 45, "downshift": 90, "stop": 95}},
        }
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return data


def make_paths(name):
    base = sp(name)
    p = {
        "base": base,
        "key_rule": os.path.join(base, "key_rule.json"),
        "registry": os.path.join(base, "registry.json"),
        "lock": os.path.join(base, "lock.json"),
        "queue": os.path.join(base, "queue"),
        "inbox_dir": os.path.join(base, "inbox"),
        "inbox": os.path.join(base, "inbox", "INBOX.md"),
        "inbox_archive": os.path.join(base, "inbox_archive"),
        "log": os.path.join(base, "loop_watch.log"),
        "journal": os.path.join(base, "handover.json"),
        "estafeta": os.path.join(base, "estafeta"),
        "db": os.path.join(base, "stress.db"),
    }
    ensure(base)
    ensure(os.path.dirname(p["key_rule"]))
    ensure(os.path.dirname(p["registry"]))
    ensure(p["queue"])
    ensure(p["inbox_dir"])
    ensure(p["inbox_archive"])
    ensure(os.path.dirname(p["log"]))
    ensure(os.path.dirname(p["journal"]))
    ensure(p["estafeta"])
    return p


def set_loop(paths):
    lw = loop_watch
    lw.NO_LOCK = False
    lw.LOCK = paths["lock"]
    lw.KEY_RULE_FILE = paths["key_rule"]
    lw.REGISTRY = paths["registry"]
    lw.INBOX_DIR = paths["inbox_dir"]
    lw.INBOX = paths["inbox"]
    lw.INBOX_TOMB = paths["inbox_archive"]
    lw.LOG = paths["log"]
    lw.HANDOVER_DIR = paths["estafeta"]
    lw.HANDOVER_LOG = paths["journal"]
    lw.KILO_DB = paths["db"]
    lw.RECENT_SEC = 600
    lw._HL = None
    self_diag.loop_watch_pids = lambda: [4242]


def create_db(path):
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE IF NOT EXISTS session ("
        "id TEXT PRIMARY KEY, title TEXT, directory TEXT, parent_id TEXT, "
        "time_updated INTEGER, time_created INTEGER, time_archived INTEGER)"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS part ("
        "session_id TEXT, data TEXT, time_created INTEGER)"
    )
    return con


def add_part(con, sid, payload, ts=None, raw=None):
    text = raw if raw is not None else json.dumps(payload, ensure_ascii=False)
    con.execute(
        "INSERT INTO part (session_id, data, time_created) VALUES (?, ?, ?)",
        (sid, text, ts or int(time.time() * 1000)),
    )


def add_session(con, sid, title, directory, used, den, steps, time_updated=None):
    now = int(time.time() * 1000)
    upd = time_updated or now
    con.execute(
        "INSERT INTO session (id, title, directory, parent_id, time_updated, time_created, time_archived) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL)",
        (sid, title, directory, None, upd, now),
    )
    add_part(con, sid, {"type": "text", "text": "recon"}, now)
    for i, u in enumerate(steps):
        add_part(
            con,
            sid,
            {
                "type": "step-finish",
                "tokens": {"input": int(u), "cache": {"read": 0}},
                "limit": {"context": int(den)},
            },
            now + i + 1,
        )


def lock_race_worker(lock_path, q, stop_event):
    sys.path.insert(0, CORE)
    import loop_watch as lw

    lw.NO_LOCK = False
    lw.LOCK = lock_path
    ok = bool(lw.acquire_lock())
    q.put((os.getpid(), ok))
    stop_event.wait(5)


def claim_race_worker(queue_path, task_id, key, journal_path, barrier, q):
    sys.path.insert(0, CORE)
    import claim_queue as cq
    import loop_watch as lw

    cq.ROOT = queue_path
    lw.HANDOVER_LOG = journal_path
    try:
        put_ok = bool(cq.put({"task_id": task_id, "generation": 1}))
    except FileExistsError:
        put_ok = False
    barrier.wait(5)
    gate = os.path.join(queue_path, "processing", task_id + ".gate")
    os.makedirs(os.path.dirname(gate), exist_ok=True)
    try:
        fd = os.open(gate, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        claim_ok = bool(cq.claim(task_id))
    except FileExistsError:
        claim_ok = False
    log = lw.journal_add(key)
    q.put((os.getpid(), put_ok, claim_ok, sorted(list(log.keys()))))


def test_lock_race(ctx):
    paths = make_paths("lock_race")
    lock_path = paths["lock"]
    with open(lock_path, "w", encoding="utf-8") as f:
        json.dump({"pid": 999999, "started": "2026-12-13 00:00:00"}, f, ensure_ascii=False)
    q = ctx.Queue()
    stop = ctx.Event()
    procs = [ctx.Process(target=lock_race_worker, args=(lock_path, q, stop)) for _ in range(4)]
    for p in procs:
        p.start()
    results = [q.get() for _ in range(4)]
    stop.set()
    for p in procs:
        p.join()
    winners = [r for r in results if r[1]]
    check("lock_race_one_winner", len(winners) == 1, "winners=%d results=%s" % (len(winners), results))
    if len(winners) == 1:
        data = json.load(open(lock_path, encoding="utf-8"))
        check("lock_race_lock_owner", data.get("pid") == winners[0][0], "lock=%s winner=%s" % (data, winners[0]))
    check("lock_race_no_marker", not os.path.exists(lock_path + ".takeover"), "marker=%s" % (lock_path + ".takeover"))


def test_50_sessions(ctx):
    paths = make_paths("sessions50")
    copy_key_rule(paths["key_rule"])
    set_loop(paths)
    con = create_db(paths["db"])
    den = 262144
    now = int(time.time() * 1000)
    current_sid = "ses_current"

    for i in range(50):
        if i == 0:
            sid = current_sid
            pct = 25
            used = int(den * pct / 100)
            steps = [used - 3000, used - 2000, used - 1000, used]
            upd = now + 10000
            title = "current"
        elif i == 1:
            sid = "ses_jump91"
            pct = 91
            used = int(den * pct / 100) + 1
            steps = [int(den * 85 / 100), int(den * 88 / 100), int(den * 90 / 100), used]
            upd = now - 130000
            title = "jump"
        elif i == 2:
            sid = "ses_jump96"
            pct = 96
            used = int(den * pct / 100) + 1
            steps = [int(den * 90 / 100), int(den * 93 / 100), int(den * 95 / 100), used]
            upd = now - 130000
            title = "jump"
        else:
            sid = "ses_%03d" % i
            pct = 25
            used = int(den * pct / 100)
            steps = [int(den * 24 / 100), int(den * 25 / 100), int(den * 26 / 100), int(den * 27 / 100)]
            upd = now - 130000
            title = "task %d" % i
        add_session(con, sid, title, "D:\\AI", used, den, steps, upd)
    con.commit()

    loop_watch.kilo_pass({})
    reg = json.load(open(paths["registry"], encoding="utf-8"))
    entries = reg.get("entries") or []
    check("registry_count_50", len(entries) == 50, "count=%d" % len(entries))

    common = ""
    if os.path.exists(paths["inbox"]):
        common = open(paths["inbox"], encoding="utf-8").read()
    check("sessions_no_exception", "[ИСКЛЮЧЕНИЕ]" not in common, common[:120])

    files = sorted(glob.glob(os.path.join(paths["inbox_dir"], "inbox_*.md")))
    expected = sorted([
        os.path.join(paths["inbox_dir"], "inbox_ses_jump91.md"),
        os.path.join(paths["inbox_dir"], "inbox_ses_jump96.md"),
    ])
    check("inbox_personal_names", files == expected, "files=%s" % files)

    for sid, pct in (("ses_jump91", 91), ("ses_jump96", 96)):
        p = os.path.join(paths["inbox_dir"], "inbox_%s.md" % sid)
        text = open(p, encoding="utf-8").read() if os.path.exists(p) else ""
        check("inbox_contains_%d" % pct, bool(text) and "%d%%" % pct in text, "file=%s text=%s" % (p, text[:120]))
        sids = sorted(set(re.findall(r"ses_[A-Za-z0-9]+", text)))
        check("inbox_no_leak_%s" % sid, sids == [sid], "sids=%s" % sids)

    res = noga.measure(sid=None, key_rule_path=paths["key_rule"], registry_path=paths["registry"], db_path=paths["db"], paths=paths)
    check("noga_current_root", res.get("session_id") == current_sid and res.get("status") == "OK_FROM_REGISTRY",
          "result=%s" % res)
    control = res.get("control") or ""
    check("control_format", control.startswith("Контроль сессий:") and "прогноз ~" in control and "защита: OK" in control,
          "control=%s" % control)
    check("control_queue_in", "in=0" in control and "done=0" in control and "dead=0" in control,
          "control=%s" % control)


def test_chaos(ctx):
    paths = make_paths("chaos")
    copy_key_rule(paths["key_rule"])
    set_loop(paths)
    con = create_db(paths["db"])
    now = int(time.time() * 1000)

    for sid in ("ses_badjson", "ses_zero", "ses_neg"):
        con.execute(
            "INSERT INTO session (id, title, directory, parent_id, time_updated, time_created, time_archived) "
            "VALUES (?, ?, ?, ?, ?, ?, NULL)",
            (sid, "chaos", "D:\\AI", None, now, now),
        )
        add_part(con, sid, None, now, raw="not json")

    add_part(con, "ses_zero", None, now + 1, raw=json.dumps({"type": "step-finish", "tokens": {"input": 0, "cache": {"read": 0}}, "limit": {"context": 0}}, ensure_ascii=False))
    add_part(con, "ses_neg", None, now + 1, raw=json.dumps({"type": "step-finish", "tokens": {"input": -10, "cache": {"read": -5}}, "limit": {"context": -1}}, ensure_ascii=False))
    con.commit()

    ensure(paths["estafeta"])
    open(os.path.join(paths["estafeta"], "ESTAFETA_no_session.md"), "w", encoding="utf-8").close()

    loop_watch.kilo_pass({})
    common = open(paths["inbox"], encoding="utf-8").read() if os.path.exists(paths["inbox"]) else ""
    check("chaos_no_exception", "[ИСКЛЮЧЕНИЕ]" not in common, common[:120])
    check("chaos_key_absent_ack", "KEY_ABSENT" in common, common[:120])

    incoming = os.path.join(paths["queue"], "incoming")
    ensure(incoming)
    open(os.path.join(incoming, "stale.tmp"), "w", encoding="utf-8").write("x")
    open(os.path.join(incoming, "stale.lock"), "w", encoding="utf-8").write("x")
    open(os.path.join(incoming, "bad.json"), "w", encoding="utf-8").write("{bad}")

    claim_queue.ROOT = paths["queue"]
    check("chaos_claim_bad_json", claim_queue.claim("bad") is None, "claim bad")
    check("chaos_claim_stale", claim_queue.claim("stale") is None, "claim stale")
    health = self_diag.health(paths)
    check("chaos_health_no_crash", bool(health and health.get("checks")), "health=%s" % health)


def test_claim_race(ctx):
    paths = make_paths("claim_race")
    set_loop(paths)
    q = ctx.Queue()
    barrier = ctx.Barrier(4)
    procs = [
        ctx.Process(target=claim_race_worker, args=(paths["queue"], "race_task", "race_key", paths["journal"], barrier, q))
        for _ in range(4)
    ]
    for p in procs:
        p.start()
    results = [q.get() for _ in range(4)]
    for p in procs:
        p.join()

    put_count = sum(1 for r in results if r[1])
    claim_count = sum(1 for r in results if r[2])
    check("claim_race_put_one", put_count == 1, "results=%s" % results)
    check("claim_race_claim_one", claim_count == 1, "results=%s" % results)
    journal = json.load(open(paths["journal"], encoding="utf-8")) if os.path.exists(paths["journal"]) else {}
    check("journal_no_dups", len(journal) == 1 and "race_key" in journal, "journal=%s" % journal)
    check("journal_no_tmp", not os.path.exists(paths["journal"] + ".tmp"), "tmp=%s" % (paths["journal"] + ".tmp"))


def main():
    shutil.rmtree(SANDBOX, ignore_errors=True)
    ensure(SANDBOX)
    ctx = multiprocessing.get_context("spawn")
    test_lock_race(ctx)
    test_50_sessions(ctx)
    test_chaos(ctx)
    test_claim_race(ctx)
    if FAILS:
        print("SUMMARY: failures=%d" % len(FAILS))
        sys.exit(1)
    print("SUMMARY: failures=0")


if __name__ == "__main__":
    main()
