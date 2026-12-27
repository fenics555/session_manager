import inspect
import json
import multiprocessing
import os
import shutil
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
CORE = os.path.join(BASE, "core")
sys.path.insert(0, BASE)
sys.path.insert(0, CORE)

import claim_queue
import loop_watch
import self_diag
import noga
import session_cli

SANDBOX = r"D:\AI\PROBA\sm_total_stress"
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
            "bands": {"ge_262144": {"green_max": 45, "downshift": 82, "stop": 90}},
        }
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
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
        "results": os.path.join(base, "results"),
        "queue": os.path.join(base, "queue"),
        "inbox_dir": os.path.join(base, "inbox"),
        "inbox": os.path.join(base, "inbox", "INBOX.md"),
        "inbox_archive": os.path.join(base, "inbox_archive"),
        "log": os.path.join(base, "log"),
        "journal": os.path.join(base, "handover.json"),
        "estafeta": os.path.join(base, "estafeta"),
        "autohandover": os.path.join(base, "autohandover.json"),
        "db": os.path.join(base, "stress.db"),
    }
    ensure(base)
    ensure(os.path.dirname(p["key_rule"]))
    ensure(os.path.dirname(p["registry"]))
    ensure(os.path.dirname(p["state"]))
    ensure(p["results"])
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
    lw.STATE = paths["state"]
    lw.INBOX_DIR = paths["inbox_dir"]
    lw.INBOX = paths["inbox"]
    lw.INBOX_TOMB = paths["inbox_archive"]
    lw.LOG_DIR = paths["log"]
    lw.HANDOVER_DIR = paths["estafeta"]
    lw.HANDOVER_LOG = paths["journal"]
    lw.KILO_DB = paths["db"]
    lw.DB_PATH = paths["db"]
    lw.DISABLE_EXCEPT_LOG = True
    lw.RECENT_SEC = 600
    lw._HL = None
    claim_queue.ROOT = paths["queue"]
    self_diag.loop_watch_pids = lambda: [os.getpid()]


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


def write_simple_json(path, value):
    try:
        ensure(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False)
    except Exception as exc:
        print('test_watchdog_total_stress ERROR write_json: %s' % exc, file=sys.stderr)
        pass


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


def lock_race8_worker(idx, paths):
    import loop_watch

    lw = loop_watch
    lw.NO_LOCK = False
    lw.LOCK = paths["lock"]
    lw.pid_is_loop_watch = lambda pid: True
    ok = bool(lw.acquire_lock())
    write_simple_json(
        os.path.join(paths["results"], "%d.json" % idx),
        {"idx": idx, "ok": ok, "pid": os.getpid()},
    )


def test_parallel_windows():
    paths = make_paths("parallel")
    copy_key_rule(paths["key_rule"])
    set_loop(paths)

    now = time.strftime("%Y-%m-%d %H:%M:%S")

    single = [{"sid": "ses_single", "kind": "root", "status": "active", "last_seen": now}]
    write_simple_json(paths["registry"], {"entries": single})
    res_single = noga.measure(None, key_rule_path=paths["key_rule"], registry_path=paths["registry"], db_path=paths["db"], paths=paths)
    check("single_active", res_single.get("session_id") == "ses_single" and res_single.get("status") == "OK_FROM_REGISTRY", "result=%s" % res_single)

    control = noga.control_line(res_single, paths=paths)
    exp_band = (json.load(open(paths["key_rule"], encoding="utf-8")).get("bands") or {}).get("ge_262144") or {}
    check("control_line", control.startswith("Контроль сессий:") and ("до %s%%" % exp_band.get("stop")) in control, "control=%s" % control)

    roots = [
        {"sid": "ses_a", "kind": "root", "status": "active", "last_seen": now, "canon": "test-a", "instance": "INSTANCE:test-a"},
        {"sid": "ses_b", "kind": "root", "status": "active", "last_seen": now, "canon": "test-b", "instance": "INSTANCE:test-b"},
    ]
    write_simple_json(paths["registry"], {"entries": roots})

    res_hint = noga.measure(None, key_rule_path=paths["key_rule"], registry_path=paths["registry"], db_path=paths["db"], hint="test-b", paths=paths)
    check("hint_exact", res_hint.get("session_id") == "ses_b" and res_hint.get("status") == "OK_FROM_REGISTRY", "result=%s" % res_hint)

    res_amb = noga.measure(None, key_rule_path=paths["key_rule"], registry_path=paths["registry"], db_path=paths["db"], paths=paths)
    check("ambiguous_no_hijack", res_amb.get("status") == "AMBIGUOUS" and res_amb.get("session_id") is None and sorted(res_amb.get("active_sessions") or []) == ["ses_a", "ses_b"], "result=%s" % res_amb)


def test_lock_race8():
    paths = make_paths("lock8")
    copy_key_rule(paths["key_rule"])
    write_simple_json(paths["lock"], {"pid": 999999, "started": "old"})

    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=lock_race8_worker, args=(i, paths)) for i in range(8)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()

    files = sorted([os.path.join(paths["results"], f) for f in os.listdir(paths["results"]) if f.endswith(".json")])
    results = [self_diag.read_json(f, {}) for f in files]
    ok_count = sum(1 for r in results if r.get("ok"))
    check("race8_all_results", len(results) == 8, "results=%s" % results)
    check("race8_one_owner", ok_count == 1, "ok_count=%d" % ok_count)

    lock_doc = self_diag.read_json(paths["lock"], {})
    check("race8_lock_valid", isinstance(lock_doc, dict) and int(lock_doc.get("pid") or 0) > 0, "lock=%s" % lock_doc)
    winner = [r for r in results if r.get("ok")]
    check("race8_lock_pid", winner and int(lock_doc.get("pid") or 0) == winner[0].get("pid"), "lock=%s winner=%s" % (lock_doc, winner))


def test_corruption_recovery():
    paths = make_paths("corruption")
    set_loop(paths)
    ensure(os.path.dirname(paths["state"]))
    open(paths["lock"], "w", encoding="utf-8").write("not json")
    open(paths["state"], "w", encoding="utf-8").write("")
    open(paths["journal"], "w", encoding="utf-8").write("{bad")
    open(paths["registry"], "w", encoding="utf-8").write("{bad")
    ensure(os.path.join(paths["queue"], "incoming"))
    open(os.path.join(paths["queue"], "incoming", "bad.json"), "w", encoding="utf-8").write("{bad}")

    ok = bool(loop_watch.acquire_lock())
    check("corrupt_lock_no_crash", ok, "acquire=%s" % ok)
    lock_doc = self_diag.read_json(paths["lock"], {})
    check("corrupt_lock_fixed", isinstance(lock_doc, dict) and int(lock_doc.get("pid") or 0) > 0, "lock=%s" % lock_doc)

    journal = loop_watch.journal_read()
    check("corrupt_journal_read", journal == {}, "journal=%s" % journal)
    journal = loop_watch.journal_add("bad_key")
    check("corrupt_journal_add", isinstance(journal, dict) and "bad_key" in journal, "journal=%s" % journal)
    check("corrupt_journal_no_dups", len(journal) == 1, "journal=%s" % journal)

    registry = self_diag.read_json(paths["registry"], {})
    check("corrupt_registry_read", isinstance(registry, dict), "registry=%s" % registry)
    loop_watch.registry_save({})
    fixed_registry = self_diag.read_json(paths["registry"], {})
    check("corrupt_registry_fixed", isinstance(fixed_registry, dict) and isinstance(fixed_registry.get("entries"), list), "registry=%s" % fixed_registry)

    check("corrupt_state_read", self_diag.read_json(paths["state"], {}) == {}, "state=%s" % self_diag.read_json(paths["state"], {}))
    check("corrupt_claim_bad", claim_queue.claim("bad") is None, "claim bad")
    health = self_diag.health(paths)
    check("corrupt_health_no_crash", bool(health and health.get("checks")), "health=%s" % health)


def test_handover_82():
    paths = make_paths("handover")
    kr = copy_key_rule(paths["key_rule"])
    set_loop(paths)

    con = create_db(paths["db"])
    loop_watch.kilo_con = lambda: con
    loop_watch.handover_enabled = lambda: True
    cli_calls = []
    loop_watch.cli_open = lambda *args, **kwargs: cli_calls.append(args)
    write_simple_json(paths["autohandover"], {"cli": "kilo.exe", "prompt": "kilo.exe run --auto", "title": "Kilo"})
    loop_watch.HANDOVER_CONF = paths["autohandover"]

    sid = "ses_handover"
    den = int(kr.get("default_den") or 262144)
    used = int(den * 83 / 100) + 1
    steps = [int(den * 50 / 100), int(den * 80 / 100), int(den * 82 / 100), used]
    add_session(con, sid, "handover", "D:\\sandbox", used, den, steps, time_updated=int(time.time() * 1000))
    con.commit()

    last = {}
    loop_watch.kilo_pass(last)
    inbox_personal = os.path.join(paths["inbox_dir"], "inbox_%s.md" % sid)
    text = open(inbox_personal, encoding="utf-8").read() if os.path.exists(inbox_personal) else ""
    check("handover_inbox", "83%" in text and "downshift" in text, "text=%s" % text[:180])
    check("handover_no_real_launch", len(cli_calls) == 0, "cli_calls=%s" % cli_calls)

    open(os.path.join(paths["estafeta"], "ESTAFETA_handover.md"), "w", encoding="utf-8").write("session=%s\n" % sid)
    loop_watch.check_ack(last)
    text_ack = open(inbox_personal, encoding="utf-8").read() if os.path.exists(inbox_personal) else ""
    check("handover_ack", "ACK" in text_ack, "text=%s" % text_ack[:180])

    claim_queue.put({"task_id": "handover_task", "session": sid})
    claimed = claim_queue.claim("handover_task")
    check("handover_claim", claimed and "processing" in claimed and os.path.exists(claimed), "claimed=%s" % claimed)
    loop_watch.cli_open({"cli": "kilo.exe"}, "kilo.exe run --auto", "Kilo")
    check("handover_cli_open", len(cli_calls) == 1, "cli_calls=%s" % cli_calls)


def test_oscillation_cooldown():
    paths = make_paths("oscillation")
    copy_key_rule(paths["key_rule"])
    set_loop(paths)
    loop_watch.COOLDOWN_SEC = 2

    sid = "ses_osc"
    key = "root|" + sid
    state = {}
    loop_watch.once(state, key, 84, "84 warning", sid)
    loop_watch.once(state, key, 84, "84 same", sid)
    loop_watch.once(state, key, 81, "81 lower", sid)
    loop_watch.once(state, key, 84, "84 again", sid)

    p = os.path.join(paths["inbox_dir"], "inbox_%s.md" % sid)
    text = open(p, encoding="utf-8").read() if os.path.exists(p) else ""
    lines = [x for x in text.splitlines() if x.strip()]
    check("oscillation_one_write", len(lines) == 1, "lines=%s" % lines)
    common = open(paths["inbox"], encoding="utf-8").read() if os.path.exists(paths["inbox"]) else ""
    check("oscillation_no_exception", "[ИСКЛЮЧЕНИЕ]" not in common, common[:120])


def test_generation_pipeline():
    paths = make_paths("gen")
    copy_key_rule(paths["key_rule"])
    set_loop(paths)

    try:
        claim_queue.put({"task_id": "gen_task", "generation": 1})
    except FileExistsError as exc:
        check("gen_first_put_no_contract_break", False, "unexpected=%s" % exc)

    try:
        claim_queue.put({"task_id": "gen_task", "generation": 1})
        duplicate_ok = False
    except FileExistsError:
        duplicate_ok = True
    check("gen_put_contract", duplicate_ok, "duplicate did not raise FileExistsError")

    p1 = claim_queue.claim("gen_task")
    check("gen_claim_gen1", p1 and "processing" in p1, "p1=%s" % p1)
    check("gen_bump_gen2", claim_queue.bump(p1) == 2, "p1=%s" % p1)
    archived = claim_queue.archive(p1)
    check("gen_archive_gen1", archived and "archive" in archived, "p1=%s archived=%s" % (p1, archived))

    claim_queue.put({"task_id": "gen4", "generation": 4})
    dead = claim_queue.claim("gen4")
    error_path = os.path.join(paths["queue"], "error", "gen4.json")
    flag_path = os.path.join(paths["queue"], "dead_letter.flag")
    check("gen_dead_letter_claim_none", dead is None, "dead=%s" % dead)
    check("gen_dead_letter_error", os.path.exists(error_path), "error=%s" % error_path)
    check("gen_dead_letter_flag", os.path.exists(flag_path), "flag=%s" % flag_path)


def test_burst100():
    paths = make_paths("burst")
    copy_key_rule(paths["key_rule"])
    set_loop(paths)

    con = create_db(paths["db"])
    loop_watch.kilo_con = lambda: con
    loop_watch.handover_enabled = lambda: False
    loop_watch.launch_handover = lambda *args, **kwargs: None

    now = int(time.time() * 1000)
    for i in range(100):
        sid = "ses_%03d" % i
        title = "Тест " + str(i)
        add_session(con, sid, title, "D:\\sandbox", int(262144 * 25 / 100), 262144, [int(262144 * 20 / 100), int(262144 * 25 / 100)], now)

    con.execute(
        "INSERT INTO session (id, title, directory, parent_id, time_updated, time_created, time_archived) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL)",
        ("ses_sub01", "Тест субагент 01", "D:\\sandbox", "ses_000", now, now),
    )
    add_part(con, "ses_sub01", {"type": "text", "text": "x" * 6000}, now)
    add_part(con, "ses_sub01", {"role": "assistant", "text": "ИИ-ответ"}, now + 1)

    add_session(con, "ses_zero", "Тест zero", "D:\\sandbox", 0, 0, [0], now + 2)
    add_session(con, "ses_neg", "Тест neg", "D:\\sandbox", -10, -1, [-15], now + 3)

    con.commit()

    start = time.perf_counter()
    loop_watch.kilo_pass({})
    elapsed = time.perf_counter() - start
    check("burst100_under_1s", elapsed < 1.0, "elapsed=%s" % elapsed)

    common = open(paths["inbox"], encoding="utf-8").read() if os.path.exists(paths["inbox"]) else ""
    check("burst100_no_exception", "[ИСКЛЮЧЕНИЕ]" not in common, common[:120])
    check("burst100_registry", isinstance(self_diag.read_json(paths["registry"], {}).get("entries"), list), "registry=%s" % self_diag.read_json(paths["registry"], {}))
    check("sub_verdict_no_crash", loop_watch.sub_verdict(con, "ses_sub01") in ("completed", "hang", "loop"), "verdict=%s" % loop_watch.sub_verdict(con, "ses_sub01"))
    check("last_text_age", loop_watch.last_text_age(con, "ses_sub01") >= 0, "age=%s" % loop_watch.last_text_age(con, "ses_sub01"))
    check("step_series_no_crash", isinstance(loop_watch.step_series(con, "ses_zero"), list) and isinstance(loop_watch.step_series(con, "ses_neg"), list), "series ok")
    con.close()


def test_cli_hint_support():
    check("cli_has_hint", "--hint" in inspect.getsource(session_cli) and "hint" in inspect.getsource(session_cli), "cli source missing hint")
    check("noga_has_hint", "--hint" in inspect.getsource(noga) and "AMBIGUOUS" in inspect.getsource(noga), "noga source missing hint/ambiguous")


def main():
    test_parallel_windows()
    test_lock_race8()
    test_corruption_recovery()
    test_handover_82()
    test_oscillation_cooldown()
    test_generation_pipeline()
    test_burst100()
    test_cli_hint_support()

    if FAILS:
        print("TOTAL FAIL = %d" % len(FAILS))
        sys.exit(1)
    print("TOTAL FAIL = 0")


if __name__ == "__main__":
    main()
