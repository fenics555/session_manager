import io
import json
import os
import sqlite3
import shutil
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
CORE = os.path.join(BASE, "core")
AGENT = r"D:\AI\tools\agent"
sys.path.insert(0, BASE)
sys.path.insert(0, CORE)
sys.path.insert(0, AGENT)

import claim_queue
import loop_watch
import noga
import self_diag
import session_cli

try:
    from web import routes_sessions
except Exception:
    routes_sessions = None

SANDBOX = r"D:\AI\PROBA\sm_extreme_chaos"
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


def write_json(path, value):
    try:
        ensure(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False)
    except Exception as exc:
        print('test_watchdog_extreme_chaos ERROR write_json: %s' % exc, file=sys.stderr)
        pass


def copy_key_rule(dest):
    ensure(os.path.dirname(dest))
    try:
        data = json.load(open(KEY_RULE_SRC, encoding="utf-8"))
    except Exception:
        data = {"bands": {"ge_262144": {"green_max": 45, "downshift": 82, "stop": 90}}}
    write_json(dest, data)
    return data


def make_paths(name):
    base = sp(name)
    shutil.rmtree(base, ignore_errors=True)
    p = {
        "base": base,
        "key_rule": os.path.join(base, "key_rule.json"),
        "registry": os.path.join(base, "registry.json"),
        "lock": os.path.join(base, "lock.json"),
        "state": os.path.join(base, "state.json"),
        "queue": os.path.join(base, "queue"),
        "inbox_dir": os.path.join(base, "inbox"),
        "inbox": os.path.join(base, "inbox", "INBOX.md"),
        "inbox_archive": os.path.join(base, "inbox_archive"),
        "log": os.path.join(base, "log"),
        "journal": os.path.join(base, "handover.json"),
        "estafeta": os.path.join(base, "estafeta"),
        "autohandover": os.path.join(base, "autohandover.json"),
        "db": os.path.join(base, "kilo.db"),
        "pids": os.path.join(base, "pids"),
        "results": os.path.join(base, "results"),
    }
    ensure(base)
    ensure(os.path.dirname(p["key_rule"]))
    ensure(os.path.dirname(p["registry"]))
    ensure(os.path.dirname(p["state"]))
    ensure(os.path.dirname(p["lock"]))
    ensure(p["queue"])
    ensure(p["inbox_dir"])
    ensure(p["inbox_archive"])
    ensure(os.path.dirname(p["log"]))
    ensure(os.path.dirname(p["journal"]))
    ensure(p["estafeta"])
    ensure(p["pids"])
    ensure(p["results"])
    return p


def set_loop_for_process(paths, worker="main"):
    p = dict(paths)
    p["lock"] = os.path.join(p["pids"], worker + ".json")
    write_json(p["lock"], {"pid": os.getpid(), "started": time.strftime("%Y-%m-%d %H:%M:%S")})
    lw = loop_watch
    lw.NO_LOCK = False
    lw.LOCK = p["lock"]
    lw.KEY_RULE_FILE = p["key_rule"]
    lw.REGISTRY = p["registry"]
    lw.STATE = p["state"]
    lw.INBOX_DIR = p["inbox_dir"]
    lw.INBOX = p["inbox"]
    lw.INBOX_TOMB = p["inbox_archive"]
    lw.LOG_DIR = p["log"]
    lw.HANDOVER_DIR = p["estafeta"]
    lw.HANDOVER_LOG = p["journal"]
    lw.KILO_DB = p["db"]
    lw.DB_PATH = p["db"]
    lw.DISABLE_EXCEPT_LOG = True
    lw.RECENT_SEC = 600
    lw._HL = None
    claim_queue.ROOT = p["queue"]
    self_diag.loop_watch_pids = lambda: [os.getpid()]
    self_diag.default_paths = lambda: p
    write_json(p["autohandover"], {"enabled": False, "cli": "kilo.exe"})
    return p


def create_db(path):
    if os.path.exists(path):
        os.remove(path)
    con = sqlite3.connect(path, timeout=10)
    con.execute("PRAGMA busy_timeout=10000")
    con.execute("PRAGMA journal_mode=WAL")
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


def run_phase1_worker(kind, idx, paths):
    try:
        p = set_loop_for_process(paths, "%s%d" % (kind, idx))
        ok = True
        detail = "ok"
        if kind == "db":
            con = sqlite3.connect(paths["db"], timeout=10)
            con.execute("PRAGMA busy_timeout=10000")
            con.execute("PRAGMA journal_mode=WAL")
            now = int(time.time() * 1000)
            for i in range(25):
                sid = "ses_db_%d_%d" % (idx, i)
                con.execute(
                    "INSERT INTO session (id, title, directory, parent_id, time_updated, time_created, time_archived) "
                    "VALUES (?, ?, ?, ?, ?, ?, NULL)",
                    (sid, "DB storm " + str(i), "D:\\sandbox", None, now, now),
                )
                add_part(con, sid, {"type": "step-finish", "tokens": {"input": i * 1000, "cache": {"read": 0}}, "limit": {"context": 262144}}, now + i)
                con.commit()
            con.close()
        elif kind == "queue":
            ensure(os.path.join(p["queue"], "incoming"))
            ensure(os.path.join(p["queue"], "processing"))
            ensure(os.path.join(p["queue"], "archive"))
            ensure(os.path.join(p["queue"], "error"))
            for i in range(25):
                sid = "storm_%d_%d" % (idx, i)
                try:
                    claim_queue.put({"task_id": sid, "generation": (i % 5) + 1, "session": sid, "note": "хаос кириллица"})
                except FileExistsError:
                    pass
                claim_queue.claim(sid)
            open(os.path.join(p["queue"], "incoming", "bad.json"), "w", encoding="utf-8").write("{bad")
            loop_watch.journal_add("extreme_journal_key")
        elif kind == "api":
            exact = noga.measure(None, key_rule_path=p["key_rule"], registry_path=p["registry"], db_path=p["db"], hint="extreme_chaos_api", paths=p)
            if not exact.get("ok") or exact.get("session_id") != "ses_api_current":
                ok = False
                detail = "exact=%s" % exact
            else:
                for command in ("health", "status", "list"):
                    out = io.StringIO()
                    session_cli.run([command, "--json", "--hint", "extreme_chaos_api"], out, p)
                    data = json.loads(out.getvalue())
                    if not isinstance(data, dict):
                        ok = False
                        detail = "cli %s=%s" % (command, str(data)[:120])
                        break
                    if command == "health" and not data.get("checks"):
                        ok = False
                        detail = "cli health=%s" % str(data)[:120]
                        break
                    if command != "health" and not data.get("ok"):
                        ok = False
                        detail = "cli %s=%s" % (command, str(data)[:120])
                        break
        write_json(os.path.join(paths["results"], "%s_%d.json" % (kind, idx)), {"kind": kind, "idx": idx, "ok": bool(ok), "detail": str(detail)})
    except Exception as exc:
        write_json(os.path.join(paths["results"], "%s_%d.json" % (kind, idx)), {"kind": kind, "idx": idx, "ok": False, "detail": str(exc)})


class FakeHandler:
    def __init__(self):
        self.code = None
        self.body = None

    def send_response(self, code):
        self.code = code

    def send_header(self, k, v):
        pass

    def end_headers(self):
        pass

    def write(self, b):
        self.body = json.loads(b.decode("utf-8", "replace"))

    @property
    def wfile(self):
        return self


def test_phase1_db_queue_storm():
    paths = make_paths("storm")
    copy_key_rule(paths["key_rule"])
    p = set_loop_for_process(paths, "main")

    con = create_db(paths["db"])
    loop_watch.kilo_con = lambda: con
    now = int(time.time() * 1000)
    sid = "ses_api_current"
    con.execute(
        "INSERT INTO session (id, title, directory, parent_id, time_updated, time_created, time_archived) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL)",
        (sid, "Extreme current", "D:\\sandbox", None, now, now),
    )
    add_part(con, sid, {"type": "text", "text": "recon"}, now)
    add_part(con, sid, {"type": "step-finish", "tokens": {"input": 1000, "cache": {"read": 0}}, "limit": {"context": 262144}}, now)
    con.commit()
    write_json(p["registry"], {"writer": "test", "written_at": time.strftime("%Y-%m-%d %H:%M:%S"), "entries": [{"sid": sid, "kind": "root", "status": "active", "last_seen": time.strftime("%Y-%m-%d %H:%M:%S"), "instance": "INSTANCE:extreme_chaos_api"}]})

    env_base = dict(os.environ)
    env_base["WORKER_PATHS"] = json.dumps(paths)
    threads = []
    for idx in range(4):
        env = dict(env_base)
        env["WORKER_KIND"] = "db"
        env["WORKER_ID"] = str(idx)
        env["CHAOS_WORKER"] = "1"
        subprocess.Popen([sys.executable, __file__], env=env)
    for idx in range(4):
        env = dict(env_base)
        env["WORKER_KIND"] = "queue"
        env["WORKER_ID"] = str(idx)
        env["CHAOS_WORKER"] = "1"
        subprocess.Popen([sys.executable, __file__], env=env)
    for idx in range(4):
        threads.append(threading.Thread(target=run_phase1_worker, args=("api", idx, paths)))
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    time.sleep(5)

    results = [self_diag.read_json(os.path.join(paths["results"], "%s_%d.json" % (k, i)), {}) for k in ("db", "queue", "api") for i in range(4)]
    check("storm_results12", len(results) == 12 and all(isinstance(r, dict) for r in results), "results=%s" % str(results)[:1200])
    check("storm_no_exceptions", all(r.get("ok") for r in results), "results=%s" % str(results)[:1200])
    check("storm_no_db_lock", not any("database is locked" in str(r.get("detail")).lower() for r in results), "results=%s" % str(results)[:1200])

    journal = loop_watch.journal_read()
    check("storm_journal_no_dups", len(journal) == 1 and "extreme_journal_key" in journal, "journal=%s" % journal)

    bad_claim = claim_queue.claim("bad")
    check("storm_claim_bad_json_none", bad_claim is None, "bad=%s" % bad_claim)

    loop_watch.kilo_pass({})
    health = self_diag.health(p)
    check("storm_registry_integrity", (health.get("checks") or {}).get("registry", {}).get("ok"), "health=%s" % str(health)[:1200])

    registry = self_diag.read_json(p["registry"], {})
    entries = registry.get("entries") or []
    check("storm_registry_valid", isinstance(entries, list) and len(entries) >= 1, "registry=%s" % str(registry)[:120])
    con.close()


def test_phase2_double_crisis():
    paths = make_paths("crisis")
    copy_key_rule(paths["key_rule"])
    p = set_loop_for_process(paths, "main")
    loop_watch.handover_enabled = lambda: False

    con = create_db(paths["db"])
    loop_watch.kilo_con = lambda: con
    used = int(262144 * 83 / 100) + 1
    sid = "ses_double"
    now = int(time.time() * 1000)
    con.execute(
        "INSERT INTO session (id, title, directory, parent_id, time_updated, time_created, time_archived) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL)",
        (sid, "Double crisis", "D:\\sandbox", None, now, now),
    )
    add_part(con, sid, {"type": "text", "text": "recon"}, now)
    for value in [used, used, used, used]:
        add_part(con, sid, {"type": "step-finish", "tokens": {"input": int(value), "cache": {"read": 0}}, "limit": {"context": int(262144)}}, now)
    for i in range(3):
        add_part(con, sid, {"type": "tool", "tool": "bad", "state": {"status": "error", "error": "bad", "input": {"x": 1}}}, now)
    con.commit()

    last = {}
    loop_watch.kilo_pass(last)
    loop_watch.kilo_pass(last)

    inbox = os.path.join(p["inbox_dir"], "inbox_%s.md" % sid)
    text = open(inbox, encoding="utf-8").read() if os.path.exists(inbox) else ""
    lines = [x for x in text.splitlines() if x.strip()]
    check("crisis_window_line", "83%" in text and "КРИТИЧЕСКАЯ" in text and "auto_handover.py" in text, "text=%s" % text[:180])
    check("crisis_retry_line", "RETRY-GUARD" in text, "text=%s" % text[:180])
    check("crisis_no_spam", len(lines) <= 3 and "tool-loop" in text, "lines=%s" % lines)
    check("crisis_no_deadlock", bool(last.get("state")) and len(lines) <= 3, "state=%s lines=%s" % (str(last.get("state"))[:120], lines))
    common = open(p["inbox"], encoding="utf-8").read() if os.path.exists(p["inbox"]) else ""
    check("crisis_no_exceptions", "[ИСКЛЮЧЕНИЕ]" not in text and "[ИСКЛЮЧЕНИЕ]" not in common, text[:120])
    con.close()


def test_phase3_generation_and_route():
    paths = make_paths("gen")
    copy_key_rule(paths["key_rule"])
    p = set_loop_for_process(paths, "main")

    if routes_sessions is None:
        check("route_import", False, "routes_sessions not importable")
        return

    routes_sessions.REGISTRY = p["registry"]
    routes_sessions.KEY_RULE = p["key_rule"]
    self_diag.default_paths = lambda: p

    write_json(p["registry"], {"writer": "test", "written_at": time.strftime("%Y-%m-%d %H:%M:%S"), "entries": [
        {"sid": "ses_route", "canon": "route", "instance": "INSTANCE:route", "kind": "root", "status": "active", "last_seen": time.strftime("%Y-%m-%d %H:%M:%S"), "pct": 95, "protection": "ok", "limit": 262144}
    ]})

    for state in ("incoming", "processing", "archive", "error"):
        ensure(os.path.join(p["queue"], state))

    seen = []

    def chain():
        try:
            claim_queue.put({"task_id": "gen1", "generation": 1, "session": "ses_route", "note": "кириллица"})
            task1 = claim_queue.claim("gen1")
            if task1 is None or "processing" not in task1:
                seen.append(("chain", "claim_gen1=%s" % task1))
                return
            if claim_queue.bump(task1) != 2:
                seen.append(("chain", "gen2"))
                return
            archived = claim_queue.archive(task1)
            if archived is None or "archive" not in archived:
                seen.append(("chain", "archive=%s" % archived))
                return
            claim_queue.put({"task_id": "gen4", "generation": 4, "session": "ses_route", "note": "кириллица"})
            dead = claim_queue.claim("gen4")
            if dead is not None:
                seen.append(("chain", "dead_claim=%s" % dead))
                return
            if not os.path.exists(os.path.join(p["queue"], "error", "gen4.json")) or not os.path.exists(os.path.join(p["queue"], "dead_letter.flag")):
                seen.append(("chain", "dead_letter missing"))
                return
            seen.append(("chain", True, "ok"))
        except Exception as exc:
            seen.append(("chain", str(exc)))

    def poll():
        try:
            h = FakeHandler()
            routes_sessions.handle_get(h, "/api/sessions", {})
            seen.append(("route_sessions", h.body, h.code))
        except Exception as exc:
            seen.append(("route_sessions", str(exc), None))

    threads = [threading.Thread(target=chain), threading.Thread(target=poll), threading.Thread(target=poll)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    check("phase3_no_exceptions", all(not isinstance(x[1], str) for x in seen), "seen=%s" % str(seen)[:1000])
    check("phase3_gen_chain", any(x[0] == "chain" and x[1] is True for x in seen), "seen=%s" % str(seen)[:1000])
    check("phase3_dead_letter", os.path.exists(os.path.join(p["queue"], "error", "gen4.json")) and os.path.exists(os.path.join(p["queue"], "dead_letter.flag")), "seen=%s" % str(seen)[:1000])
    check("phase3_incoming_clean", all(len(os.listdir(os.path.join(p["queue"], s))) == 0 for s in ("incoming", "processing")), "incoming=%s processing=%s" % (str(os.listdir(os.path.join(p["queue"], "incoming")))[:120], str(os.listdir(os.path.join(p["queue"], "processing")))[:120]))
    route_results = [x for x in seen if x[0] == "route_sessions"]
    check("phase3_route_poll", len(route_results) == 2 and all((x[1] or {}).get("ok") for x in route_results), "route=%s" % str(route_results)[:1000])
    exp_band = (json.load(open(p["key_rule"], encoding="utf-8")).get("bands") or {}).get("ge_262144") or {}
    exp_th = {"downshift": exp_band.get("downshift"), "stop": exp_band.get("stop")}
    check("phase3_route_thresholds", all((x[1] or {}).get("thresholds") == exp_th for x in route_results), "route=%s" % str(route_results)[:1000])


def main():
    if os.environ.get("CHAOS_WORKER"):
        run_phase1_worker(os.environ["WORKER_KIND"], int(os.environ["WORKER_ID"]), json.loads(os.environ["WORKER_PATHS"]))
        return
    test_phase1_db_queue_storm()
    test_phase2_double_crisis()
    test_phase3_generation_and_route()
    if FAILS:
        print("TOTAL FAIL = %d" % len(FAILS))
        sys.exit(1)
    print("TOTAL FAIL = 0")


if __name__ == "__main__":
    main()
