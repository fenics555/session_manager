r"""AUTO_HANDOVER — 1-командная автономная эстафета (V1, 19.12.2026).

Дом порогов: config/key_rule.json -> 78 подготовка, 82 критический (этот инструмент),
85 жёсткий стоп сторожа, 88 — внутреннее автосжатие Kilo. Чисел здесь нет.
Лог: D:\AI\tmp\log\urn\session_manager\handover.log
Анти-цикл: D:\AI\tmp\log\urn\session_manager\handover.state.json (не более 3 подряд по теме).
Lock: D:\AI\tmp\log\urn\session_manager\auto_handover.lock (файловый lock, cooldown 30 с).

Вызов: python auto_handover.py --estafeta <путь.md> --topic "<тема>" [--dry-run]
"""

import argparse
import json
import os
import shutil
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(HERE, "core")
if CORE not in sys.path:
    sys.path.insert(0, CORE)

import claim_queue as cq
import packet
import loop_watch as lw
import noga
import self_diag

EXIT_OK = 0
EXIT_VALIDATE = 2
EXIT_GUARD = 3
EXIT_OPEN = 4

LOCK_NAME = "auto_handover.lock"
LOCK_COOLDOWN_SEC = 30


def conf():
    return self_diag.read_json(os.path.join(HERE, "config", "autohandover.json"), {}) or {}


def log_line(c, what):
    path = c.get("log") or r"D:\AI\tmp\log\urn\session_manager\handover.log"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    line = "%s | %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), what)
    with open(path, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line)
    return line


def state_load(c):
    path = c.get("state") or r"D:\AI\tmp\log\urn\session_manager\handover.state.json"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    st = self_diag.read_json(path, {}) or {}
    st.setdefault("topics", {})
    return path, st


def state_save(path, st):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    os.replace(tmp, path)


def lock_path(c):
    state = c.get("state") or r"D:\AI\tmp\log\urn\session_manager\handover.state.json"
    return os.path.join(os.path.dirname(state), LOCK_NAME)


def acquire_lock(c, topic):
    path = lock_path(c)
    os.makedirs(os.path.dirname(path), exist_ok=True)

    def create():
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return None
        try:
            body = json.dumps({
                "pid": os.getpid(),
                "topic": topic,
                "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                "lock_file": path,
                "cooldown_sec": LOCK_COOLDOWN_SEC,
            }, ensure_ascii=False)
            os.write(fd, body.encode("utf-8"))
        finally:
            os.close(fd)
        log_line(c, "LOCK | тема %s | %s | cooldown %d с" % (topic, path, LOCK_COOLDOWN_SEC))
        return path

    created = create()
    if created:
        return created

    age = time.time() - os.path.getmtime(path)
    if age <= LOCK_COOLDOWN_SEC:
        log_line(c, "ЗАЩИТА | тема %s | lock активен: %s (%d с, cooldown %d с)" % (
            topic, path, int(age), LOCK_COOLDOWN_SEC))
        return None

    try:
        os.remove(path)
    except OSError:
        log_line(c, "ЗАЩИТА | тема %s | lock удалён не был: %s" % (topic, path))
        return None
    created = create()
    if not created:
        log_line(c, "ЗАЩИТА | тема %s | гонка по lock: %s" % (topic, path))
        return None
    return created


def validate(path, c):
    if not os.path.exists(path):
        return None, "файл эстафеты не найден: %s" % path
    if os.path.getsize(path) == 0:
        return None, "файл эстафеты пустой"
    pkt = packet.load(path)
    missing = packet.validate(pkt)
    if missing:
        return None, "нет обязательных разделов/поля: %s (IDE\\SKILL_ide_handover.md §3)" % ", ".join(missing)
    leg = "\n".join((packet.find_section(pkt, "leg_health") or {}).get("lines") or [])
    if "[НОГА:" not in leg or "(заполнить)" in leg.lower():
        return None, "«Строка жизни ноги» (§3 п.10) — заглушка, эстафета бракованная"
    sid = pkt.get("session") or ""
    if not sid:
        return None, "нет session=ses_... — пара для приёмки не опознаётся"
    age_min = (time.time() - os.path.getmtime(path)) / 60.0
    limit = int(c.get("estafeta_max_age_min") or 45)
    if age_min > limit:
        return None, "эстафета несвежая: %d мин > %d мин (нужны свежие факты)" % (int(age_min), limit)
    return {"packet": pkt, "sid": sid, "mode": pkt.get("mode"), "age_min": round(age_min, 1)}, None


def build_prompt(topic, path, mode, marker=""):
    topic = (topic or "none").strip().upper().replace(" ", "_")
    plan = os.path.join(r"D:\AI\ЭСТАФЕТЫ", "PLAN_%s.md" % topic)
    lines = [
        "[START: dir=%s, mode=%s]" % (topic, mode or "ПОШАГОВО"),
        "Прими эстафету из %s и продолжай по %s" % (path, plan if os.path.exists(plan) else "плану темы (PLAN_%s.md нет)" % topic),
        "Режим: %s — не менять без команды владельца; первое чтение — раздел 1 эстафеты по карте %s" % (
            mode or "ПОШАГОВО", r"D:\AI\repo\SKILL_index.md"),
    ]
    if marker:
        lines.append(marker)
    else:
        lines.append("Подтверди приём строкой [ПРИНЯТО: ...] и держи футер [НОГА: ...] по .clinerules §1.7")
    return "\n".join(lines)


def guard_topic(c, st, topic, count=True):
    limit = int(c.get("max_auto_handovers_per_topic") or 3)
    t = st["topics"].get(topic) or {"count": 0, "last_at": ""}
    if t.get("owner_pause"):
        return None, "пауза владельца по теме %s не снята (нужно слово владельца: --owner-ack)" % topic
    if int(t.get("count") or 0) >= limit:
        t["owner_pause"] = True
        st["topics"][topic] = t
        return None, "достигнут лимит %d автоэстафет по теме %s — пауза для владельца" % (limit, topic)
    if count:
        t["count"] = int(t.get("count") or 0) + 1
        t["last_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        st["topics"][topic] = t
    return t, None


def resolve_code_exe(c):
    for cand in (c.get("code_exe"), r"D:\AI\VSCode\Code.exe", shutil.which("Code.exe"), shutil.which("code")):
        if cand and os.path.exists(cand):
            return cand
    return None


def receipt(c, marker, t0, exclude=None):
    """Подтверждение приёма: маркер в новой сессии (не вызывающей), созданной после t0."""
    db = os.environ.get("KILO_DB") or lw.KILO_DB
    if not os.path.exists(db):
        return None
    t0_ms = int(t0 * 1000)
    deadline = time.time() + float(c.get("verify_receipt_sec") or 120)
    like = "%" + marker + "%"
    while time.time() < deadline:
        try:
            con = sqlite3.connect("file:%s?mode=ro" % db.replace("\\", "/"), uri=True)
        except Exception:
            return None
        try:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for tbl in ("part", "message"):
                if tbl not in tables:
                    continue
                cols = {r[1] for r in con.execute("PRAGMA table_info(%s)" % tbl)}
                txt = next((x for x in ("data", "text", "content") if x in cols), None)
                sess = "session_id" if "session_id" in cols else "id"
                tcol = next((x for x in ("time", "time_created", "created_at") if x in cols), None)
                if not txt:
                    continue
                sql = "SELECT %s FROM %s WHERE %s LIKE ?" % (sess, tbl, txt)
                args = [like]
                if tcol:
                    sql += " AND %s >= ?" % tcol
                    args.append(t0_ms)
                for row in con.execute(sql, args):
                    sid = row[0]
                    if sid and sid != exclude:
                        return sid
        finally:
            con.close()
        time.sleep(2)
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description="Автоэстафета: проверить файл, открыть новое окно Kilo, отправить стартовый промпт")
    ap.add_argument("--estafeta", required=True)
    ap.add_argument("--topic", required=True)
    ap.add_argument("--session", help="ses_ уходящей ноги (по умолчанию — из файла эстафеты)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="разрешить тестовый запуск ниже критического порога")
    ap.add_argument("--marker", default="", help="маркер живого теста (например TEST_HANDOVER)")
    ap.add_argument("--owner-ack", action="store_true", help="снять паузу темы (действие владельца)")
    ap.add_argument("--visible", action="store_true", help="новое окно поколения — видимое (CREATE_NEW_CONSOLE)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    c = conf()
    path, st = state_load(c)
    topic = a.topic.strip().upper().replace(" ", "_")
    if a.owner_ack:
        t = st["topics"].get(topic) or {}
        t["owner_pause"] = False
        t["count"] = 0
        st["topics"][topic] = t
        state_save(path, st)
        log_line(c, "OWNER_ACK | тема %s | пауза снята, счётчик обнулён" % topic)

    info, err = validate(a.estafeta, c)
    if err:
        log_line(c, "БРАК | тема %s | %s" % (topic, err))
        return EXIT_VALIDATE
    sid = a.session or info["sid"]

    band = self_diag.read_json(os.path.join(HERE, "config", "key_rule.json"), {}).get("bands", {}).get("ge_262144") or {}
    meas = noga.measure(sid)
    pct = float(meas.get("pct") or 0)
    handover = int(band.get("handover") or 0)
    if handover and pct < handover and not a.dry_run and not a.force:
        log_line(c, "СТОП-ВХОД | тема %s | ses %s | окно %.1f%% < критического порога %d%%" % (topic, sid, pct, handover))
        return EXIT_VALIDATE

    t, err = guard_topic(c, st, topic, count=not a.dry_run)
    if err:
        log_line(c, "ЗАЩИТА | тема %s | %s" % (topic, err))
        return EXIT_GUARD
    state_save(path, st)

    prompt = build_prompt(topic, a.estafeta, info["mode"], a.marker)
    run = dict(c)
    run["mode"] = "vscode_gui"
    run["code_exe"] = resolve_code_exe(c)
    if a.visible:
        run["visible_console"] = True
    if a.dry_run:
        log_line(c, "DRY-RUN | тема %s | ses %s | gen %s | файл %s" % (topic, sid, t.get("count"), a.estafeta))
        print(prompt)
        return EXIT_OK

    lockp = acquire_lock(c, topic)
    if not lockp:
        return EXIT_GUARD

    t0 = time.time()
    uri = lw.launch_handover(sid, prompt, a.estafeta, conf=run)
    if not uri:
        log_line(c, "ОТКАЗ | тема %s | ses %s | окно не открыто (ген %s)" % (topic, sid, t.get("count")))
        return EXIT_OPEN
    marker = a.marker or "Прими эстафету"
    new_sid = receipt(c, marker, t0, exclude=sid)
    log_line(c, "ПЕРЕДАНО | тема %s | от %s | gen %s | uri %s | окно %s | приём: %s" % (
        topic, sid, t.get("count"), uri, run["mode"], new_sid or "не подтверждён за %s с" % c.get("verify_receipt_sec")))
    if a.json:
        print(json.dumps({"topic": topic, "from": sid, "gen": t.get("count"), "uri": uri,
                          "new_session": new_sid, "prompt": prompt}, ensure_ascii=False))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
