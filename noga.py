import json
import os
import sqlite3
import sys
import time

from paths import KILO_DB

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(HERE, "core")
if CORE not in sys.path:
    sys.path.insert(0, CORE)

import guards
import providers
import self_diag

DB_DEFAULT = os.environ.get("KILO_DB") or str(KILO_DB)
CFG = os.path.join(HERE, "bridge_session.json")
ATTEMPTS = 2
PAUSE = 1.5
KEY_RULE_ENV = "SESSION_MANAGER_KEY_RULE"
REGISTRY_ENV = "SESSION_MANAGER_REGISTRY"

def registry_entry(sid, registry_path=None):
    registry_path = registry_path or os.environ.get(REGISTRY_ENV) or self_diag.default_paths().get("registry")
    if not sid or not registry_path or not os.path.exists(registry_path):
        return None
    reg = self_diag.read_json(registry_path, {})
    entries = reg.get("entries") or reg if isinstance(reg, list) else []
    for r in entries:
        if r.get("sid") == sid:
            return r
    return None

def _registry_entries(registry_path):
    reg = self_diag.read_json(registry_path, {})
    entries = reg.get("entries") if isinstance(reg, dict) else reg
    return list(entries or [])

ACTIVE_WINDOW_SEC = 120


def _canonical_hint(text, kr):
    # В1 (слово владельца 22.12.2026): исполнитель формулы — guards.canonize_key
    # (маяк "[START: …]" исключён, ключ по строке ТЕМА:/хешу) — одна реализация со сторожем.
    return guards.canonize_key(text, kr)


def current_resolution(registry_path=None, db_path=None, key_rule_path=None, hint=None):
    kr = self_diag.read_json(key_rule_path, {})
    entries = _registry_entries(registry_path)
    roots = [e for e in entries if e.get("kind") == "root"]

    def latest(e):
        try:
            return int(self_diag.parse_ts(e.get("last_seen")) or 0)
        except Exception:
            return 0

    def is_active(e):
        seen = self_diag.parse_ts(e.get("last_seen"))
        return seen is not None and time.time() - seen <= ACTIVE_WINDOW_SEC

    def db_active_roots():
        if not db_path or not os.path.isfile(db_path):
            return []
        try:
            con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True, timeout=8)
            now_ms = int(time.time() * 1000)
            rows = con.execute(
                "SELECT id, time_updated FROM session "
                "WHERE parent_id IS NULL AND time_archived IS NULL ORDER BY time_updated DESC LIMIT 100"
            ).fetchall()
            con.close()
            return [row for row in rows if int(row[1]) >= now_ms - ACTIVE_WINDOW_SEC * 1000]
        except Exception:
            return []

    if hint:
        _, canon, instance = _canonical_hint(hint, kr)
        exact = [e for e in roots if e.get("instance") == instance or e.get("canon") == canon]
        if exact:
            return max(exact, key=latest), "OK_FROM_REGISTRY", "hint", []

    active = [e for e in roots if is_active(e)]
    if len(active) == 1:
        return active[0], "OK_FROM_REGISTRY", "registry_single", []
    if len(active) >= 2:
        return None, "AMBIGUOUS", "current", sorted(set([e.get("sid") for e in active]))

    active_db = db_active_roots()
    if len(active_db) == 1:
        row = active_db[0]
        entry = {
            "sid": row[0],
            "kind": "root",
            "status": "active",
            "src": "kilo_db_single",
            "last_seen": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(row[1]) / 1000)),
        }
        return entry, "OK_FROM_REGISTRY", "kilo_db_single", []
    if len(active_db) >= 2:
        return None, "AMBIGUOUS", "current", sorted(set([row[0] for row in active_db]))

    if len(roots) == 1:
        return roots[0], "OK_FROM_REGISTRY", "registry", []
    if len(roots) >= 2:
        return None, "AMBIGUOUS", "current", sorted(set([e.get("sid") for e in roots]))
    return None, "KEY_ABSENT", "current", []

def _queue_counts(queue_path):
    counts = {"in": 0, "done": 0, "dead": 0, "protection": "OK"}
    if not queue_path:
        return counts
    for key, name in (("in", "incoming"), ("done", "archive"), ("dead", "error")):
        path = os.path.join(queue_path, name)
        try:
            counts[key] = len([f for f in os.listdir(path) if f.endswith(".json")])
        except Exception:
            pass
    if os.path.exists(os.path.join(queue_path, "dead_letter.flag")):
        counts["protection"] = "dead-letter"
    return counts

def control_line(r=None, paths=None, sid=None, hint=None, registry_path=None, queue_path=None, db_path=None):
    paths = paths or self_diag.default_paths()
    if r is None:
        try:
            r = measure(sid, hint=hint, paths=paths)
        except TypeError:
            try:
                r = measure(sid, hint=hint)
            except TypeError:
                r = measure(sid)
    if not r:
        r = {}
    sid = r.get("session_id") or sid or "-"
    entries = _registry_entries(registry_path or paths.get("registry"))
    active_windows = len([e for e in entries if e.get("status") == "active"])
    lock_pid = self_diag.read_lock(paths.get("lock"))
    if not lock_pid or not self_diag.pid_is_loop_watch_image(lock_pid):
        pids = self_diag.loop_watch_pids()
        if pids:
            lock_pid = pids[0]
    q = _queue_counts(queue_path or paths.get("queue") or os.environ.get("SESSION_MANAGER_QUEUE"))
    band = r.get("band") or {}
    forecast = r.get("forecast") or {}
    pct = int(float(r.get("pct") or 0))
    stop = int(band.get("stop") or 85)
    steps = forecast.get("steps_to_stop")
    if steps is None:
        steps = "н/д"
    else:
        steps = str(int(steps))
    return "Контроль сессий: сессия %s под контролем (%s%%, прогноз ~%s шагов до %s%%) | сторож PID %s, активных окон: %s, очередь эстафет: in=%s / done=%s / dead=%s, защита: %s" % (
        sid,
        pct,
        steps,
        stop,
        int(lock_pid) if lock_pid else "н/д",
        active_windows,
        q["in"],
        q["done"],
        q["dead"],
        q["protection"],
    )

def measure(sid=None, key_rule_path=None, registry_path=None, db_path=None, src="argv", paths=None, hint=None):
    paths = paths or self_diag.default_paths()
    key_rule_path = key_rule_path or os.environ.get(KEY_RULE_ENV) or paths.get("key_rule")
    registry_path = registry_path or os.environ.get(REGISTRY_ENV) or paths.get("registry")
    db_path = db_path or os.environ.get("KILO_DB") or paths.get("db") or DB_DEFAULT

    # В2 (слово владельца 22.12.2026): первичный канал ноги — env KILO_SESSION_ID
    # (свой id без SQL и без глобального выбора «последней»).
    kr = self_diag.read_json(key_rule_path, {})
    env_sid = (os.environ.get("KILO_SESSION_ID") or "").strip()
    if not sid and env_sid:
        sid = env_sid
        src = "env_channel"

    entry = None
    current_status = "KEY_ABSENT"
    active_sessions = []
    for attempt in range(1, ATTEMPTS + 1):
        if sid:
            entry = registry_entry(sid, registry_path)
            if entry:
                src = src or "argv"
                current_status = "OK_FROM_REGISTRY"
            elif env_sid and sid == env_sid:
                # Ключ — свой (env), записи сторожа ещё нет: замер по part (ro) разрешён,
                # но нога не пишет «est» — только факт этого замера.
                entry = {"sid": sid, "kind": "root", "status": "active", "src": "env_channel"}
                current_status = "OK_FROM_ENV"
                src = "env_channel"
            else:
                current_status = "KEY_ABSENT"
        else:
            entry, current_status, src, active_sessions = current_resolution(registry_path, db_path, key_rule_path, hint)

        if entry:
            sid = entry.get("sid") or sid
            break
        if attempt < ATTEMPTS and not sid:
            time.sleep(PAUSE)

    status = current_status
    blind_stop = int(((kr.get("bands") or {}).get("counter_fallback") or {}).get("blind_stop") or 25)
    if status in ("KEY_ABSENT", "UNKNOWN"):
        # В2: немедленная тревога [ЗАЩИТА BLIND] — нога не идёт вслепую.
        inbox_dir = paths.get("inbox_dir")
        if inbox_dir:
            try:
                open(os.path.join(inbox_dir, "INBOX.md"), "a", encoding="utf-8").write(
                    "%s %s [ЗАЩИТА BLIND | dir: ключ ноги не подтверждён | замер из UI запрещён, "
                    "est в первом футере запрещён | стоп на %d вызовах] | ses: UNKNOWN\n"
                    % (time.strftime("%Y-%m-%d"), time.strftime("%H:%M:%S"), blind_stop))
            except Exception as exc:  # noqa: BLE001
                print("noga ERROR INBOX запись: %s" % exc, file=sys.stderr, flush=True)
    used = den = 0
    band = None
    rate = 0
    forecast = None
    series = []

    pview = dict(paths)
    pview["db"] = db_path
    cfg = self_diag.read_json(paths.get("autohandover"), {})
    provider = providers.get_provider(cfg=cfg, paths=pview, session_id=sid)
    kr = self_diag.read_json(key_rule_path, {})
    bands = kr.get("bands") or {}
    usage = provider.read_usage(sid, guards.STEP_WINDOW) if sid else {}

    if usage.get("ok"):
        used = int(usage.get("used") or 0)
        den = int(usage.get("den") or 0)
        series = list(usage.get("series") or [])
        if den:
            if den >= 262144:
                band = bands.get("ge_262144")
            else:
                band = bands.get("le_131072")
            rate = guards.step_rate(series)
            if band and rate > 0:
                forecast = guards.forecast(used, den, rate, band)
        pct = round(used * 100.0 / den, 1) if den else 0.0
    else:
        entry = entry or {}
        used = int(entry.get("pct") or 0) if entry else 0
        den = int(entry.get("limit") or 262144) if entry else 262144
        pct = float(entry.get("pct") or 0) if entry else 0.0
        if den >= 262144:
            band = bands.get("ge_262144")
        else:
            band = bands.get("le_131072")
        rate = float(entry.get("rate") or 0) if entry else 0
        forecast = entry.get("forecast") if entry else None

    den, limit_src, model_id = resolve_model_limit(db_path, sid, kr, den)
    if usage.get("ok") and den:
        pct = round(used * 100.0 / den, 1)
        band = bands.get("ge_262144") if den >= 262144 else bands.get("le_131072")
        if band and rate > 0:
            forecast = guards.forecast(used, den, rate, band)

    result = {
        "ok": bool(sid),
        "session_id": sid,
        "src": src,
        "status": status,
        "blind_stop": blind_stop if status in ("KEY_ABSENT", "UNKNOWN") else None,
        "active_sessions": active_sessions,
        "used": used,
        "den": den,
        "pct": pct,
        "limit_src": limit_src,
        "model": model_id,
        "band": band,
        "rate": rate,
        "forecast": forecast,
        "provider": provider.name,
        "zone": guards.zone(pct, band),
        "steps_left": (forecast or {}).get("steps_to_stop"),
        "measured_at": (entry or {}).get("measured_at") or "-",
    }
    result["control"] = control_line(result, paths=paths)
    return result

def resolve_model_limit(db_path, sid, kr, registry_limit):
    """Лимит окна по фактической модели сессии: env KILO_CTX_LIMIT -> key_rule.model_limits -> реестр."""
    lim, lsrc, model = int(registry_limit or 0), "registry", ""
    if db_path and sid:
        try:
            con = sqlite3.connect(db_path)
            row = con.execute("SELECT model FROM session WHERE id=? LIMIT 1", (sid,)).fetchone()
            con.close()
            if row and row[0]:
                d = json.loads(row[0]) if isinstance(row[0], str) else (row[0] or {})
                model = str(d.get("id") or d.get("modelID") or "")
        except Exception:
            model = ""
    if not model and db_path and sid:
        try:
            con = sqlite3.connect(db_path)
            row = con.execute("SELECT data FROM part WHERE session_id=? ORDER BY rowid DESC LIMIT 1", (sid,)).fetchone()
            con.close()
            if row and row[0]:
                d = json.loads(row[0])
                model = str(d.get("modelID") or d.get("model") or "")
        except Exception:
            model = ""
    ml = str(model or "").lower()
    for k, v in ((kr or {}).get("model_limits") or {}).items():
        try:
            if ml and str(k).lower() in ml:
                lim, lsrc = int(v), "model:" + str(k)
                break
        except Exception:
            continue
    env = os.environ.get("KILO_CTX_LIMIT")
    if env:
        try:
            lim, lsrc = int(env), "env"
        except Exception:
            pass
    return lim, lsrc, model


def print_human(r):
    if r.get("status") == "AMBIGUOUS":
        print("AMBIGUOUS: %s" % ", ".join(r.get("active_sessions") or []))
    elif not r.get("session_id"):
        print("ses: нет данных status=%s NO_COMMAND attempts=%d" % (r.get("status"), ATTEMPTS))
    elif r.get("band"):
        b = r.get("band") or {}
        f = r.get("forecast") or {}
        hand = b.get("handover") or b.get("downshift")
        hv = f.get("steps_to_handover") if f else None
        print("session=%s src=%s used=%s limit=%s limit_src=%s pct=%s подготовка %s%% / автоэстафета %s%% / стоп %s%% status=%s measured_at=%s | rate ~%s tok/шаг | прогноз: до подготовки %s шагов, до автоэстафеты %s шагов, до стоп %s шагов" % (
            r.get("session_id"), r.get("src"), r.get("used"), r.get("den"), r.get("limit_src"), r.get("pct"),
            b.get("downshift"), hand, b.get("stop"), r.get("status"), r.get("measured_at"), r.get("rate"),
            f.get("steps_to_downshift") if f else "н/д",
            hv if hv is not None else "н/д",
            f.get("steps_to_stop") if f else "н/д",
        ))
    else:
        print("session=%s src=%s used=%s limit=%s pct=%s status=%s approx NO_COMMAND attempts=%d" % (
            r.get("session_id"), r.get("src"), r.get("used"), r.get("den"), r.get("pct"),
            r.get("status"), ATTEMPTS
        ))
    print(r.get("control") or control_line(r))

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    json_mode = "--json" in argv
    sid = None
    hint = None
    i = 0
    while i < len(argv):
        if argv[i] == "--hint" and i + 1 < len(argv):
            hint = argv[i + 1]
            i += 2
            continue
        if not argv[i].startswith("--") and sid is None:
            sid = argv[i]
        i += 1
    src = "argv" if sid else None
    if not sid and os.path.exists(CFG):
        cfg = self_diag.read_json(CFG, {})
        sid = cfg.get("session_id")
        src = "config"
    if hint:
        src = src or "hint"
    if not sid:
        src = src or "registry"
    result = measure(sid, src=src, hint=hint)
    if json_mode:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print_human(result)

if __name__ == "__main__":
    main()
