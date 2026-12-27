import json, glob, os, time, sys, hashlib, re, datetime, urllib.request, urllib.error, sqlite3, subprocess, shutil, traceback, ctypes

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import paths  # noqa: E402 — единый модуль корней репо (paths.py)
import claim_queue as cq
import guards
import providers

SESS = os.path.join(os.path.expanduser("~"), ".cline", "data", "sessions")
# S-2 (25.12.2026): жёсткого пути нет — корень urn через _paths (AUDIT_PROGRAMM\check\
# _paths.py, дом-паттерн navigator_api_adapter:32-35); нет модуля — канон home
# (CULTURE_files §1: tmp\log\urn), корень вычислен от файла. Имя файла сохранено.
def _home_urn():
    try:
        check_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "AUDIT_PROGRAMM", "check")
        if check_dir not in sys.path:
            sys.path.insert(0, check_dir)
        import _paths  # noqa: E402 — единый корень дома
        return str(_paths.URN_DIR)
    except Exception:  # noqa: BLE001
        ai_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        return os.path.join(ai_root, "tmp", "log", "urn")

URN_DIR = _home_urn()
ALERT = os.path.join(URN_DIR, "cline", "LOOP_ALERT.txt")
LOG = os.path.join(os.path.expanduser("~"), ".cline", "data", "logs", "code.log")
THRESHOLD = 2
ERR_SIG_THRESHOLD = 3
FAIL_THRESHOLD = 3
WINDOW = 12
TXT_WINDOW = 6
TXT_REPEAT = 3
CYCLE_PAIRS = 2
ERR_MAX_LEN = 4000
# 26.11.2026 (владелец): было 20 — сторож «бибикал» каждые 20 сек на одном и том же
# fail-loop в живой сессии. 300 сек = один сигнал на 5 минут, чтобы не спамить владельца.
COOLDOWN_SEC = 300
ERR_KEYS = ("error", "not found", "too large", "no replacement",
            "\u043d\u0435 \u043d\u0430\u0439\u0434\u0435\u043d", "\u043e\u0448\u0438\u0431\u043a")
BACKEND_PROBES = (
    ("llama.cpp", "http://127.0.0.1:8080/health", "health"),
    ("vllm", "http://127.0.0.1:8000/health", "health"),
    ("vllm_stall", "http://127.0.0.1:8000/health/decode", "stall"),
    ("ollama", "http://127.0.0.1:11434/api/ps", "ps"),
    ("lmstudio", "http://127.0.0.1:1234/v1/models", "health"),
    ("textgen", "http://127.0.0.1:5000/v1/models", "health"),
)
POLL_SEC = 4
STALL_SEC = 110
RECENT_SEC = 300
ACTIVE_SEC = 600
SPIKE_BYTES = 65536
PROBE_TIMEOUT = 1.5
# PLAN_LOOP_WATCH_UPGRADE Этап 1–2 (08.12.2026): Kilo-контур, строго mode=ro.
KILO_DB = str(paths.KILO_DB)
KILO_LIMIT_DEFAULT = 262144   # limit.context из config-дома Kilo (~\.config\kilo\kilo.jsonc)
PCT_DOWNSHIFT = 78            # .clinerules §2.1 / SKILL_ide_noga_health.md §2.1 (подготовка эстафеты)
PCT_HANDOVER = 82             # критический порог автоэстафеты — вызов auto_handover.py
PCT_STOP = 85                 # жёсткий стоп сторожа (запас до автосжатия Kilo на 88%)
# 23.11.2026: АВТОУДАЛЕНИЕ ПО ВРЕМЕНИ (не кнопкой). Срок — из дома: paths.RETENTION_FILE (tmp\log\retention.json),
#   ключ "urn" (сигналы лежат в urn-папке: log\urn\cline\). По умолчанию 14 дней.
RETENTION_FILE = str(paths.RETENTION_FILE)

# Мягкий необязательный мост в home_log; нет модуля — сторож работает как раньше.
try:
    if str(paths.AGENT_DIR) not in sys.path:
        sys.path.insert(0, str(paths.AGENT_DIR))
    import home_log as _HL  # noqa: E402
except ImportError:
    _HL = None
except Exception:  # noqa: BLE001
    _HL = None
KEEP_DAYS_DEFAULT = 14
MAX_ALERT_BYTES = 1000000        # страховка: даже внутри срока файл не растёт больше 1 МБ


def keep_days_file():
    """Срок хранения из retention.json (ключ 'urn'); при сбое — 14 дней."""
    try:
        with open(RETENTION_FILE, encoding="utf-8") as f:
            return int(json.load(f).get("urn", KEEP_DAYS_DEFAULT))
    except Exception:
        return KEEP_DAYS_DEFAULT


def prune_alert(path, days):
    """Удаляет записи старше `days` дней. Новый формат строки — с датой 'YYYY-MM-DD HH:MM:SS'.
    Старые строки без даты судятся по дате файла (mtime) — чтобы не удалить свежий файл целиком.
    Возвращает число удалённых строк."""
    if not path or not os.path.exists(path):
        return 0
    days = int(days or KEEP_DAYS_DEFAULT)
    cutoff = datetime.date.today() - datetime.timedelta(days=days)
    try:
        legacy_date = datetime.date.fromtimestamp(os.path.getmtime(path))
    except Exception:
        legacy_date = datetime.date.today()
    kept, dropped = [], 0
    changed = False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except Exception:
        return 0
    for ln in lines:
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2}) ", ln)
        if m:
            d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        else:
            # миграция 23.11.2026: строка без даты получает дату файла (иначе не состарится никогда)
            d = legacy_date
            ln = legacy_date.isoformat() + " " + ln
            changed = True
        if d >= cutoff:
            kept.append(ln)
        else:
            dropped += 1
    while kept and len("\n".join(kept).encode("utf-8")) > MAX_ALERT_BYTES:
        kept.pop(0)
        dropped += 1
    if dropped or changed:
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(kept) + ("\n" if kept else ""))
        except Exception:
            return 0
    return dropped


def arg(name, default=None):
    if name in sys.argv:
        i = sys.argv.index(name)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return default


SESSION_ID = arg("--session")
SESS = arg("--sess-dir", SESS)
LOG = arg("--log", LOG)
ALERT = arg("--alert", ALERT)
# 25.11.2026 (владелец): INBOX — файл-инъекция КРАХА для модели (см. emit()).
INBOX = arg("--inbox", r"D:\AI\INBOX.md")
# 26.11.2026: статистика срабатываний (ответ на «сколько раз помог»). hits++ в emit().
STATS = arg("--stats", os.path.join(URN_DIR, "cline", "loop_watch_stats.json"))
# 23.11.2026: срок хранения записей (дней). Перебивается ключом --keep-days, иначе из retention.json.
KEEP_DAYS = int(arg("--keep-days", "0")) or keep_days_file()
WINDOW = int(arg("--window", WINDOW))
TXT_WINDOW = int(arg("--txt-window", TXT_WINDOW))
TXT_REPEAT = int(arg("--txt-repeat", TXT_REPEAT))
# Пороги OpenHands stuck.py (15.12.2026): чередующаяся петля 6 шагов и монолог без наблюдения.
ALT_PAIRS = int(arg("--alt-pairs", 3))
NO_OBS = int(arg("--no-obs", 3))
STALL_ENABLED = "--stall" in sys.argv
SPIKE_ENABLED = "--spike" in sys.argv
STALL_SEC = int(arg("--stall-sec", STALL_SEC))
RECENT_SEC = int(arg("--recent-sec", RECENT_SEC))
ACTIVE_SEC = int(arg("--active-sec", ACTIVE_SEC))
SPIKE_BYTES = int(arg("--spike-bytes", SPIKE_BYTES))
PREV_SIZE = arg("--prev-size")
PROBE_REACHABLE = arg("--probe-reachable")
# PLAN_LOOP_WATCH_UPGRADE Этап 4 (08.12.2026): авто-передача эстафеты — по умолчанию ВКЛ
# (слово владельца 20.12.2026): снимается --no-autohandover или config {"enabled": false}.
# --autohandover остаётся явным включением. Кириллица в код не входит: маркер — ASCII-safe ниже.
DRY_RUN = "--dry-run" in sys.argv
AUTOHANDOVER = "--no-autohandover" not in sys.argv
HOME = r"D:\AI\tools\session_manager"
HANDOVER_CONF = arg("--autohandover-conf", os.path.join(HOME, "config", "autohandover.json"))
HANDOVER_DIR = arg("--estafeta-dir", r"D:\AI\ЭСТАФЕТЫ")
HANDOVER_LOG = r"D:\AI\tmp\log\urn\cline\loop_watch_handover.json"
PROBE_WARN_STEPS = int(arg("--probe-warn-steps", "15"))
CREATE = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # SKILL_python_hidden_run.md §3
PROBE_TIMEOUT = float(arg("--probe-timeout", PROBE_TIMEOUT))
# 10.12.2026 (консилиум 25 раундов, слово владельца §4.10/§4.1): сторож — единственный писатель
# реестра и персональных inbox; key_rule.json — дом канонизации и зон bands(limit).
KEY_RULE_FILE = arg("--key-rule", os.path.join(HOME, "config", "key_rule.json"))
REGISTRY = arg("--registry", r"D:\AI\tmp\log\urn\cline\sessions_registry.json")
INBOX_DIR = arg("--inbox-dir", os.path.dirname(ALERT))
INBOX_TOMB = os.path.join(INBOX_DIR, "inbox_archive")
INBOX_VIEW_RARE_SEC = int(arg("--inbox-view-sec", "600"))
VIEW_STATE = {}
NEWEST_APPROX = False


def newest():
    global NEWEST_APPROX
    NEWEST_APPROX = False
    if SESSION_ID:
        d = os.path.join(SESS, SESSION_ID)
        return d if os.path.isdir(d) else None
    # 10.12.2026 (консилиум): max(getmtime) — только fallback наблюдения сторожа, с пометкой approx;
    # самоидентификация ноги по getmtime запрещена (сам идентифицирует себя на первом ходу).
    ds = [d for d in glob.glob(os.path.join(SESS, "*"))
          if os.path.isdir(d) and "__agent_" not in os.path.basename(d)]
    if not ds:
        return None
    NEWEST_APPROX = True
    return max(ds, key=os.path.getmtime)


def calls_with_results(msgs):
    calls = []
    pending = None
    for m in msgs:
        role = m.get("role")
        c = m.get("content")
        if role == "assistant" and isinstance(c, list):
            for b in c:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    key = str(b.get("name", "")) + "|" + json.dumps(b.get("input", {}), sort_keys=True, ensure_ascii=False)
                    pending = hashlib.md5(key.encode("utf-8")).hexdigest()[:10]
        elif role == "user" and isinstance(c, list):
            rt = ""
            for b in c:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    rc = b.get("content")
                    if isinstance(rc, list):
                        rt = " ".join(str(x.get("result", "")) + " " + str(x.get("query", "")) for x in rc if isinstance(x, dict))
                    else:
                        rt = str(rc)
            if pending is not None:
                calls.append((pending, rt))
                pending = None
    return calls


def assistant_texts(msgs):
    texts = []
    for m in msgs:
        if m.get("role") != "assistant":
            continue
        c = m.get("content")
        if isinstance(c, list):
            t = " ".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
        elif isinstance(c, str):
            t = c
        else:
            t = ""
        t = re.sub(r"\s+", " ", t).strip()
        if t:
            texts.append(t)
    return texts


def norm(t):
    return re.sub(r"[^0-9a-z\u0400-\u04ff]+", " ", t.lower()).strip()


def is_error_result(rt):
    """26.11.2026 (K1/K2): провал подтверждается СТРУКТУРНО, а не словом где угодно.
    Было: `any(k in low for k in ERR_KEYS)` — «error» как подстрока ловил слово
    в ЗАПРОСЕ (движок склеивает result+query), в выводе команды, в тексте файла
    при read_files → ложные fail-loop на нормальной работе.
    Стало: три формы реального провала (по замеру сессий: 43+6+1+1 из 577):
      1) код возврата:  [Command exited with code N] при N != 0;
      2) ошибки-классы: Traceback / PathNotFound / text not found / no replacement;
      3) явный префикс: строка начинается с Error:/ERROR: (после отступа).
    Слово «error» внутри текста БОЛЬШЕ НЕ считается провалом само по себе.
    """
    low = rt.lower()
    # 1) код возврата (основная форма: 43 из 577)
    for m in re.finditer(r"\[command exited with code (\d+)", low):
        if m.group(1) != "0":
            return True
    # 2) ошибки-классы (структурные маркеры инструментов)
    if any(k in low for k in ("traceback (most recent call last)",
                              "pathnotfound", "text not found",
                              "no replacement performed", "no replacement was performed")):
        return True
    # 3) явный префикс ошибки в начале строки (не где угодно)
    for line in low.splitlines():
        s = line.lstrip()
        if s.startswith("error:") or s.startswith("error "):
            return True
    return False


def err_signature(rt):
    s = re.sub(r"\d+", "", rt.lower())
    return re.sub(r"\s+", " ", s).strip()[:120]


def cycle_loop(calls):
    sigs = [h for h, _ in calls]
    n = CYCLE_PAIRS * 2
    if len(sigs) < n:
        return None
    tail = sigs[-n:]
    if tail[0] != tail[1] and tail == [tail[0], tail[1]] * CYCLE_PAIRS:
        return "%s<->%s" % (tail[0], tail[1])
    return None


def norm_key(t):
    """Пид-независимый ключ шага (как `_eq_no_pid` в OpenHands): цифры -> `#`."""
    return re.sub(r"\d+", "#", norm(t))


def alt_loop(calls, start_idx=0):
    """Чередующаяся петля из 6 шагов (OpenHands stuck.py): A0=A2=A4 и A1=A3=A5, A != B.

    Сравнение — по пид-независимому ключу. Возвращает (A, B, index старта петли) или None.
    """
    n = ALT_PAIRS * 2
    if len(calls) < n:
        return None
    tail = calls[-n:]
    keys = [norm_key(h) for h, _ in tail]
    if keys[0] != keys[1] and all(keys[i] == keys[i % 2] for i in range(n)):
        return keys[0], keys[1], len(calls) - n + start_idx
    return None


def no_observation_streak(msgs):
    """Монолог без наблюдения: ≥ NO_OBS сообщений assistant подряд без наблюдений между ними.

    Наблюдение — tool-результат (роль `tool`) или ответ системы/пользователя; tool_use в тексте
    assistant тоже сбрасывает серию (шаг ждёт наблюдение, это не монолог)."""
    streak = 0
    best = 0
    for m in msgs:
        role = m.get("role")
        if role == "assistant":
            c = m.get("content")
            has_tool = isinstance(c, list) and any(
                isinstance(b, dict) and b.get("type") in ("tool_use", "tool_call") for b in c)
            streak += 1
            best = max(best, streak)
            if has_tool:
                streak = 0
        else:
            streak = 0
    return best


# 25.11.2026 (владелец): НОВЫЕ ПРИЗНАКИ из крах-скиллов (все — только ФАКТ, без рекомендаций).
PATTERNS = {
    "edit-miss": ("text not found", "editor-mismatch"),        # SKILL_crash-editor-mismatch
    "edit-big": ("too large", "editor_too_large"),             # SKILL_editor_too_large
    "plan-loop": ("план", "plan-loop-replan-no-exec"),         # повтор плана без вызовов
    "migration": ("[migration]", "searchcodebase-migration"),  # маркер миграции
    "path-guess": ("pathnotfound", "path-guessed-by-analogy"), # путь по аналогии
    "buffer": ("(пусто)", "probe-buffer-swallows-output"),     # пустой вывод прогона
    "context-death": ("context length", "cline_longsession_context_death"),
}


def _edit_miss_streak(calls):
    """26.11.2026: считает «text not found» ПОДРЯД (между ними нет успешного editor).
    Точнее ловит «модель долбится в один якорь», отсекает ложные на разных файлах."""
    streak = 0
    best = 0
    for _h, rt in calls:
        low = (rt or "").lower()
        if "text not found" in low or "no replacement performed" in low:
            streak += 1
            best = max(best, streak)
        elif "successfully" in low or "file created" in low or "edited" in low:
            streak = 0  # успешная правка — сброс серии
    return best


def pattern_loop(calls, msgs):
    """Ищет признаки крах-скиллов в результатах вызовов и текстах. Возвращает (kind, key) или None."""
    hits = {}
    for _h, rt in calls:
        low = (rt or "").lower()
        for kind, (mark, _skill) in PATTERNS.items():
            if mark in low:
                hits[kind] = hits.get(kind, 0) + 1
    # 26.11.2026: edit-miss — серия подряд (не «2 в окне»), проверяем ПЕРВОЙ.
    if _edit_miss_streak(calls) >= 2:
        return "edit-miss", PATTERNS["edit-miss"][1]
    for kind, c in hits.items():
        if c >= 2:
            return kind, PATTERNS[kind][1]
    # plan-loop: текст-план повторён 3 раза без вызовов (уже есть text_loop, но с ключом плана)
    txts = assistant_texts(msgs)[-TXT_WINDOW:]
    plans = sum(1 for t in txts if "план" in t.lower() and "вызов" not in t.lower())
    if plans >= 3:
        return "plan-loop", "plan-loop-replan-no-exec"
    return None


def session_messages_path(s):
    p = os.path.join(s, os.path.basename(s) + ".messages.json")
    if os.path.exists(p):
        return p
    meta = os.path.join(s, os.path.basename(s) + ".json")
    try:
        d = json.load(open(meta, encoding="utf-8"))
        mp = d.get("messages_path")
        if mp:
            if not os.path.isabs(mp):
                mp = os.path.join(s, mp)
            if os.path.exists(mp):
                return mp
    except Exception:
        pass
    return None


def _http_get(url):
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=PROBE_TIMEOUT) as r:
            return r.status, r.read(256)
    except urllib.error.HTTPError as e:
        return e.code, b""
    except Exception:
        return None, b""


def probe_backends():
    if PROBE_REACHABLE == "yes":
        return {"alive": True, "stall": False, "active_model": "forced", "hits": []}
    if PROBE_REACHABLE == "no":
        return {"alive": False, "stall": False, "active_model": None, "hits": []}
    res = {"alive": False, "stall": False, "active_model": None, "hits": []}
    for name, url, kind in BACKEND_PROBES:
        status, body = _http_get(url)
        if status is None:
            continue
        res["alive"] = True
        res["hits"].append((name, kind, status))
        if kind == "stall" and status == 503:
            res["stall"] = True
        elif kind == "ps":
            try:
                data = json.loads(body.decode("utf-8", errors="replace"))
                models = data.get("models") or []
                if models:
                    res["active_model"] = models[0].get("name") or models[0].get("model")
            except Exception:
                pass
    return res


def text_loop(msgs):
    texts = assistant_texts(msgs)[-TXT_WINDOW:]
    norms = [n for n in (norm(t) for t in texts) if len(n) >= 20]
    if len(norms) < TXT_REPEAT:
        return None
    counts = {}
    for n in norms:
        counts[n] = counts.get(n, 0) + 1
    n, c = max(counts.items(), key=lambda kv: kv[1])
    if c >= TXT_REPEAT:
        return texts[-1][:60]
    return None


def check_log(session_id):
    if not os.path.exists(LOG):
        return None
    try:
        lines = open(LOG, encoding="utf-8", errors="replace").read().splitlines()[-5000:]
    except Exception:
        return None
    last = None
    for ln in lines:
        if "Desktop chat prompt completed" in ln and session_id in ln:
            last = ln
    if last and '"finishReason":"aborted"' in last:
        return True
    return None


def check(prev_size=None):
    s = newest()
    if not s:
        return None
    p = session_messages_path(s)
    if not p:
        return None
    if SPIKE_ENABLED and prev_size is not None:
        size = os.path.getsize(p)
        if size - prev_size >= SPIKE_BYTES:
            return (os.path.basename(s), size - prev_size, "SPIKE", True, "context-spike")
    try:
        data = json.load(open(p, encoding="utf-8"))
    except Exception:
        return None
    msgs = data.get("messages", [])
    calls = calls_with_results(msgs)[-WINDOW:]
    if len(calls) >= 2:
        err = {}
        for h, rt in calls:
            if is_error_result(rt):
                err[h] = err.get(h, 0) + 1
        for h, c in err.items():
            if c >= THRESHOLD:
                return (os.path.basename(s), c, h, True, "tool-loop")
        sigs = {}
        for h, rt in calls:
            if is_error_result(rt):
                k = err_signature(rt)
                sigs[k] = sigs.get(k, 0) + 1
        for k, c in sigs.items():
            if c >= ERR_SIG_THRESHOLD:
                return (os.path.basename(s), c, k[:40], True, "error-loop")
        fails = sum(1 for h, rt in calls if is_error_result(rt))
        if fails >= FAIL_THRESHOLD:
            return (os.path.basename(s), fails, "FAILS", True, "fail-loop")
    cyc = cycle_loop(calls)
    if cyc:
        return (os.path.basename(s), CYCLE_PAIRS * 2, "CYCLE", True, "cycle-loop")
    alt = alt_loop(calls)
    if alt:
        return (os.path.basename(s), ALT_PAIRS * 2, "ALT-CYCLE", True, "alt-loop")
    obs = no_observation_streak(msgs)
    if obs >= NO_OBS:
        return (os.path.basename(s), obs, "MONOLOGUE", True, "no-observation")
    pl = pattern_loop(calls, msgs)
    if pl:
        return (os.path.basename(s), 2, pl[1], True, pl[0])
    tl = text_loop(msgs)
    if tl:
        return (os.path.basename(s), TXT_REPEAT, "TEXT-LOOP", True, "text-loop")
    if STALL_ENABLED:
        idle = time.time() - os.path.getmtime(p)
        if STALL_SEC <= idle < RECENT_SEC:
            pr = probe_backends()
            if pr["alive"] or pr["stall"]:
                return (os.path.basename(s), int(idle), "STALL:" + str(pr["active_model"] or "backend"), True, "generation-stall")
    if check_log(os.path.basename(s)):
        return (os.path.basename(s), 0, "ABORTED", True, "aborted")
    return None


def sub_verdict(con, sid):
    # CR-001 (владелец, 08.12.2026): завершённый субагент != зависший — по part:
    # ПОСЛЕДОВАТЕЛЬНЫЙ повтор tool+input >= THRESHOLD = петля; последний part Tool при stale = зависание;
    # последний part — step-finish без петли = завершён (факт структуры part: state.input, 08.12.2026).
    last_type = None
    sigs = []
    for raw in con.execute("SELECT data FROM part WHERE session_id=? ORDER BY rowid DESC LIMIT 50", (sid,)).fetchall():
        s = raw[0] if isinstance(raw[0], str) else raw[0].decode("utf-8", "replace")
        try:
            d = json.loads(s)
        except Exception:
            continue
        t = d.get("type")
        if last_type is None:
            last_type = t
        if t == "tool":
            sigs.append((d.get("tool"), json.dumps((d.get("state") or {}).get("input"), sort_keys=True)))
    if sigs:
        sigs.reverse()
        run = 1
        for i in range(1, len(sigs)):
            if sigs[i] == sigs[i - 1]:
                run += 1
                if run >= THRESHOLD:
                    return "loop"
            else:
                run = 1
    return "hang" if last_type == "tool" else "completed"

def handover_enabled():
    if not AUTOHANDOVER:
        return False
    try:
        return bool((json.load(open(HANDOVER_CONF, encoding="utf-8")) or {}).get("enabled", True))
    except Exception:
        return True

def find_launcher():
    # Этап 4 усил. (владелец, 08.12.2026): поиск запуска не только по PATH — стандартные пути установки.
    try:
        c = json.load(open(HANDOVER_CONF, encoding="utf-8")) or {}
    except Exception:
        c = {}
    ws = c.get("workspace") or r"D:\AI"
    la = os.environ.get("LOCALAPPDATA", "")
    for x in [c.get("cli"), "kilo", "kilocode",
              os.path.join(la, "Programs", "Kilo", "kilo.exe"),
              os.path.join(la, "Programs", "kilo", "kilo.exe"),
              "code", os.path.join(la, "Programs", "Microsoft VS Code", "bin", "code.cmd")]:
        if not x:
            continue
        f = x if os.path.isabs(x) else shutil.which(x)
        if f and os.path.exists(f):
            return f, ws
    return None, ws

def estafeta_prompt(sid=None):
    # 15.12.2026 (Вариант C): жёсткая привязка к session=<ses_>, без слепого первого glob.
    # Нет sid — файл не выбираем (авто-запуск невозможен без точной пары).
    for p in sorted(glob.glob(os.path.join(HANDOVER_DIR, "ESTAFETA_*.md"))):
        try:
            text = open(p, encoding="utf-8").read()
        except Exception:  # noqa: BLE001
            continue
        m = re.search(r"session=(ses_[\w]+)", text)
        if not m:
            continue
        fsid = m.group(1)
        if sid and fsid != sid:
            continue
        claim = cq.peek(fsid)
        if claim is not None:
            want = str(claim.get("file") or "").strip()
            if want and os.path.basename(want) != os.path.basename(p):
                continue  # квитанция привязана к другому файлу — пара не эта
        for ln in text.splitlines():
            if ln.startswith("АВТОСТАРТ:"):
                return p, ln.split(":", 1)[1].strip()
    return None, None


def blind_estafeta(sid, title, estafeta_dir=None):
    # В3 (слово владельца 22.12.2026): если окно >= 82% и файла эстафеты нет,
    # сторож сам создаёт минимальный скелет 11 разделов с session=<sid> и АВТОСТАРТ:,
    # чтобы передача состоялась даже со слепой ногой. Дедуп — журнал launch_handover.
    c = handover_conf()
    if not c.get("blind_estafeta", True):
        return None, None
    d = estafeta_dir or HANDOVER_DIR
    slug = re.sub(r"[^\w\-]+", "_", str(sid or ""))[:60]
    p = os.path.join(d, "ESTAFETA_%s.md" % slug)
    prompt = ("Прими эстафету из %s (минимальный скелет создан сторожем loop_watch: "
              "слепая нога, KEY_ABSENT) и продолжи работу по разделам; "
              "Режим продолжения: ПОШАГОВО — не менять без команды владельца." % os.path.basename(p))
    if not os.path.exists(p):
        names = ("ЧТО ЧИТАТЬ ПЕРВЫМ", "ФАКТЫ О СИСТЕМЕ", "СТОП-ЛИСТ",
                 "ПОРЯДОК ЗАВЕРШЕНИЯ / ТЕКУЩИЙ ПЛАН", "ЧТО СДЕЛАНО И СКИЛЛЫ",
                 "ГРАБЛИ И СПОСОБЫ ИЗБЕГАНИЯ", "НАСТРОЙКИ/КЛЮЧИ", "КОМАНДЫ",
                 "ПРОВАЛЫ СЕССИИ + ССЫЛКИ НА ЗАКОНЫ", "СТРОКА ЖИЗНИ НОГИ",
                 "РЕЖИМ РАБОТЫ НОГИ (Ф-2)")
        body = ("# ЭСТАФЕТА (минимальная, сторож loop_watch)\n\n"
                "session=%s\nАВТОСТАРТ:%s\nТема: %s\n\n" % (sid, prompt, title or sid))
        body += "\n".join("| %d | %s | сторож: нет данных от ноги (NO_MEASURE, KEY_ABSENT) |"
                          % (i, n) for i, n in enumerate(names, 1)) + "\n"
        try:
            open(p, "w", encoding="utf-8").write(body)
        except Exception:  # noqa: BLE001
            return None, None
    return p, prompt


def handover_conf():
    try:
        return json.load(open(HANDOVER_CONF, encoding="utf-8")) or {}
    except Exception:
        return {}


def provider_for(session_id=None):
    # Автовыбор провайдера ("provider": "auto" в config/autohandover.json): Kilo или Cline.
    try:
        return providers.get_provider(cfg=handover_conf(), paths={"autohandover": HANDOVER_CONF}, session_id=session_id)
    except Exception:
        return None


def journal_read():
    try:
        return json.load(open(HANDOVER_LOG, encoding="utf-8")) if os.path.exists(HANDOVER_LOG) else {}
    except Exception:
        return {}


def journal_add(key):
    logj = journal_read()
    if key in logj:
        return logj
    logj[key] = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        os.makedirs(os.path.dirname(HANDOVER_LOG), exist_ok=True)
        tmp = HANDOVER_LOG + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(logj, f, ensure_ascii=False)
        os.replace(tmp, HANDOVER_LOG)
    except Exception as exc:
        print("loop_watch ERROR HANDOVER_LOG запись: %s" % exc, file=sys.stderr, flush=True)
    return logj


def journal_key(sid, estafeta_file, gen):
    return "%s:%s:gen%d" % (sid, os.path.basename(estafeta_file), int(gen))


def except_log(where, e):
    # Живой тест 12.12.2026: молчаливый except pass = потерянная причина отказа.
    tb = traceback.format_exc()
    try:
        if _HL is not None:
            _HL.emit("SYS", "ERROR", "loop_watch", "except", "%s: %s" % (where, tb))
    except Exception:  # noqa: BLE001
        pass
    inbox_write("[ИСКЛЮЧЕНИЕ] %s: %s\n" % (where, tb.strip().splitlines()[-1] if tb.strip() else e), None)


def build_uri(conf, sid):
    # 12.12.2026 (проба D:\AI\PROBA\sm_uri_coldstart_probe.py): HKCR vscode: -> обработчик
    # kilocode.kilo-code; windowId=_blank = новое чистое окно (cold-start), а не переиспользование.
    tpl = conf.get("uri_template") or "vscode://kilocode.kilo-code/open?session={session}&windowId=_blank"
    return tpl.format(session=sid)


def uri_open(uri, dry=None):
    if dry if dry is not None else DRY_RUN:
        return "dry-run"
    try:
        os.startfile(uri)
        return "opened"
    except Exception as e:
        return "error: %s" % e


def first_prompt_of(text):
    for ln in text.splitlines():
        if ln.startswith("АВТОСТАРТ:"):
            return ln.split(":", 1)[1].strip()
    for ln in text.splitlines():
        if ln.strip():
            return ln.strip()
    return ""


def cli_open(c, prompt, title, dry=None):
    # Вариант A (владелец, 12.12.2026): чистый новый чат через CLI run; без cli — фолбэк на URI.
    cli = c.get("cli")
    if not cli or not prompt:
        return None
    exe = cli if os.path.isabs(cli) else shutil.which(cli)
    if not exe or not os.path.exists(exe):
        return None
    if dry:
        return "cli-dry-run"
    ws = c.get("workspace") or r"D:\AI"
    # 14.12.2026 (visible_console): видимое окно поколения — CREATE_NEW_CONSOLE, без DEVNULL.
    kw = {"creationflags": getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if c.get("visible_console") else CREATE}
    try:
        subprocess.Popen([exe, "run", prompt, "--dir", ws, "--title", title, "--auto"], **kw)
        return "cli-opened"
    except Exception as e:  # noqa: BLE001
        return "error: %s" % e


VK_CONTROL, VK_SHIFT, VK_MENU, VK_RETURN, VK_P, VK_V = 17, 16, 18, 13, 0x50, 0x56
CF_UNICODETEXT, GMEM_MOVEABLE, PROCESS_QUERY_LIMITED, TOKEN_QUERY, TOKEN_ELEVATION = 13, 2, 0x1000, 8, 20
KEYEVENTF_UNICODE, KEYEVENTF_KEYUP = 4, 2


class _KEYINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_ulong)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("ki", _KEYINPUT)]


def _send(entries):
    n = len(entries)
    arr = (_INPUT * n)(*entries)
    return ctypes.windll.user32.SendInput(n, ctypes.byref(arr), ctypes.sizeof(_INPUT))


def _tap(vk):
    down = _INPUT()
    down.type = 1
    down.ki.wVk = vk
    up = _INPUT()
    up.type = 1
    up.ki.wVk = vk
    up.ki.dwFlags = KEYEVENTF_KEYUP
    return _send([down, up])


def _combo(vks, hold=0.05):
    for vk in vks:
        down = _INPUT()
        down.type = 1
        down.ki.wVk = vk
        _send([down])
        time.sleep(hold)
    for vk in reversed(vks):
        up = _INPUT()
        up.type = 1
        up.ki.wVk = vk
        up.ki.dwFlags = KEYEVENTF_KEYUP
        _send([up])


def _type(text, delay=0.04):
    for ch in text:
        code = ord(ch)
        down = _INPUT()
        down.type = 1
        down.ki.wScan = code
        down.ki.dwFlags = KEYEVENTF_UNICODE
        up = _INPUT()
        up.type = 1
        up.ki.wScan = code
        up.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
        _send([down, up])
        time.sleep(delay)


def _clipboard_text(text):
    # 14.12.2026 (владелец): длинный текст — вставкой через буфер обмена, не посимвольным SendInput.
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    u32.OpenClipboard.restype = ctypes.c_bool
    u32.EmptyClipboard.restype = ctypes.c_bool
    u32.SetClipboardData.restype = ctypes.c_void_p
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalLock.restype = ctypes.c_void_p
    if not u32.OpenClipboard(None):
        return False
    try:
        u32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        h = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return False
        p = k32.GlobalLock(h)
        if not p:
            return False
        ctypes.memmove(p, data, len(data))
        k32.GlobalUnlock(h)
        return bool(u32.SetClipboardData(CF_UNICODETEXT, h))
    finally:
        u32.CloseClipboard()


def _is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def _pid_of(hwnd):
    pid = ctypes.c_uint32(0)
    ctypes.windll.user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
    return int(pid.value)


def _window_elevated(pid):
    k32, adv = ctypes.windll.kernel32, ctypes.windll.advapi32
    k32.OpenProcess.restype = ctypes.c_void_p
    adv.OpenProcessToken.restype = ctypes.c_bool
    adv.GetTokenInformation.restype = ctypes.c_bool
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED, False, int(pid))
    if not h:
        return None
    try:
        tok = ctypes.c_void_p(0)
        if not adv.OpenProcessToken(h, TOKEN_QUERY, ctypes.byref(tok)):
            return True  # токен чужого elevated-процесса не открывается — это и есть UIPI-блок
        info = ctypes.c_uint32(0)
        size = ctypes.c_uint32(4)
        if adv.GetTokenInformation(tok, TOKEN_ELEVATION, ctypes.byref(info), 4, ctypes.byref(size)):
            return bool(info.value)
        return None
    finally:
        k32.CloseHandle(int(h))


def _uipi_blocked(titles):
    if _is_admin():
        return False
    for hwnd, title in titles.items():
        if "[Администратор]" in (title or "") or _window_elevated(_pid_of(hwnd)):
            return True
    return False


def _code_window_titles():
    u = ctypes.windll.user32
    out = {}

    def proc(hwnd, lparam):
        if u.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(hwnd, buf, 256)
            if "Visual Studio Code" in (buf.value or ""):
                out[int(hwnd)] = buf.value
        return True

    u.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_long)(proc), 0)
    return out


def _code_windows():
    u = ctypes.windll.user32
    found = set()

    def proc(hwnd, lparam):
        if u.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(hwnd, buf, 256)
            if "Visual Studio Code" in (buf.value or ""):
                found.add(int(hwnd))
        return True

    u.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_long)(proc), 0)
    return found


def _foreground(hwnd):
    u = ctypes.windll.user32
    u.AllowSetForegroundWindow(-1)
    _tap(VK_MENU)
    time.sleep(0.4)
    return bool(u.SetForegroundWindow(int(hwnd)))


def _code_exe(c):
    cfg = c.get("code_exe")
    exe = cfg if cfg and os.path.isabs(cfg) else (shutil.which(cfg) if cfg else None)
    return exe or shutil.which("Code.exe") or shutil.which("code")


def gui_open(c, prompt, title, dry=None):
    # Режим vscode_gui (владелец, 14.12.2026): окно VS Code -> палитра -> новый чат -> вставка -> Enter.
    # Правка 14.12.2026: длинный текст — вставкой через буфер обмена (Ctrl+V); если --new-window не даёт
    # второе окно (single-instance elevated), активируется существующее окно, иначе честная ошибка
    # UIPI_ELEVATED_BLOCKED — и launch_handover уходит в рабочий cli_open.
    exe = _code_exe(c)
    if not exe or not prompt or not os.path.exists(exe):
        return None
    if dry:
        return "gui-dry-run"
    ws = c.get("workspace") or r"D:\AI"
    palette = c.get("palette_command") or "Kilo Code: New Task"
    settle = float(c.get("gui_settle_sec") or 2.5)
    wait = float(c.get("gui_window_timeout") or 10)
    paste = c.get("gui_paste", True)
    try:
        proc = subprocess.Popen([exe, "--new-window", ws], creationflags=CREATE)
    except Exception as e:  # noqa: BLE001
        return "error: %s" % e
    before = _code_windows()
    try:
        proc.wait(timeout=wait)
    except Exception:  # noqa: BLE001
        pass
    hwnd, new_window = None, False
    end = time.time() + wait
    while time.time() < end:
        fresh = _code_windows() - before
        if fresh:
            hwnd, new_window = sorted(fresh)[0], True
            break
        time.sleep(0.5)
    if not hwnd:
        if c.get("gui_new_window_only"):
            return "error: новое окно не создано за %s с (new-window-only)" % wait
        existing = _code_window_titles()
        if not existing:
            return "error: окно VS Code не найдено"
        if _uipi_blocked(existing):
            return "UIPI_ELEVATED_BLOCKED"
        hwnd = sorted(existing)[0]
    if not _foreground(hwnd):
        return "error: окно VS Code не активировано"
    _combo([VK_CONTROL, VK_SHIFT, VK_P])
    time.sleep(settle)
    if paste and _clipboard_text(palette):
        _combo([VK_CONTROL, VK_V])
    else:
        _type(palette)
    _tap(VK_RETURN)
    time.sleep(settle)
    if paste and _clipboard_text(prompt):
        _combo([VK_CONTROL, VK_V])
    else:
        _type(prompt)
    _tap(VK_RETURN)
    return "gui-opened" if new_window else "gui-opened-existing"


def launch_handover(sid, prompt, pfile, dry=None, conf=None):
    # Этап 3 (12.12.2026): готовая пара = ESTAFETA_<ТЕМА>.md с точным session= + ACK-задача в
    # claim_queue. Дедуп по журналу урны ДО всего; generation <= 3, иначе dead-letter + пауза.
    # 14.12.2026: журнал строит ключ <ses_>:<basename(estafeta_file)>:gen<N>, чтобы одно окно
    # могло штатно передавать новые эстафеты без ложного блокирования по одному <ses_>.
    c = conf or handover_conf()
    task = cq.peek(sid)
    if task is None:
        try:
            cq.put({"task_id": sid, "session": sid, "prompt": prompt, "file": pfile})
        except FileExistsError:
            return None
        task = cq.peek(sid)
    gen = int(task.get("generation", 1) or 1)
    jkey = journal_key(sid, pfile, gen)
    limit = int(c.get("max_generations") or cq.MAX_GENERATIONS)
    logj = journal_read()
    if jkey in logj:
        return None  # дедуп ДО claim: уже запускали — не повторяем (защита от цикла)
    if task.get("_state") != "incoming":
        return None  # пара уже разобрана (processing/archive)
    claimed = cq.claim(sid, limit)
    if claimed is None:
        inbox_write("[ЭСТАФЕТА] key: %s — лимит поколений %d, dead-letter, пауза для владельца\n" % (jkey, limit), sid)
        return None
    uri = build_uri(c, sid)
    inbox_write("[ЭСТАФЕТА] URI: %s | gen %d | файл: %s\n" % (uri, gen, os.path.basename(pfile)), sid)
    mode = c.get("mode") or "cli"
    if mode == "vscode_gui":
        # Пропуск готового стартового промпта (auto_handover.py); иначе — формат владельца 14.12.2026.
        gui_prompt = prompt if (prompt or "").startswith("[START:") else (
            "[START: dir=%s, mode=ПОШАГОВО] Прими эстафету %s и продолжай." % (
                c.get("workspace") or r"D:\AI", pfile))
        res = gui_open(c, gui_prompt, os.path.basename(pfile), dry)
        # 14.12.2026 (владелец): причину отказа — честно в inbox_<ses_>.md; эстафета не теряется:
        # фолбэк — проверенный cli_open (kilo.exe run --auto, CREATE_NEW_CONSOLE), и только затем URI.
        if res and res != "gui-dry-run" and not res.endswith("opened"):
            inbox_write("[ЭСТАФЕТА] key: %s — gui_open: %s → фолбэк cli_open\n" % (jkey, res), sid)
            res = cli_open(c, gui_prompt, os.path.basename(pfile), dry) or res
    else:
        res = cli_open(c, prompt, os.path.basename(pfile), dry)
    res = res or uri_open(uri, dry)
    if res not in ("dry-run", "cli-dry-run", "gui-dry-run") and not res.endswith("opened"):
        exe, ws = find_launcher()
        try:
            if exe:
                subprocess.Popen([exe, ws], creationflags=CREATE)
                res = "fallback-opened"
        except Exception as e:
            res = "error: %s" % e
        if not res.endswith("opened"):
            inbox_write("[ЭСТАФЕТА] key: %s — URI не открыт: %s\n" % (jkey, res), sid)
            cq.bump(claimed)
            return None
    journal_add(jkey)
    cq.archive(claimed)
    return uri


def scan_ready_pairs(dry=None, conf=None, estafeta_dir=None):
    c = conf or handover_conf()
    if not c.get("enabled"):
        return []
    launched = []
    for p in glob.glob(os.path.join(estafeta_dir or HANDOVER_DIR, "ESTAFETA_*.md")):
        try:
            text = open(p, encoding="utf-8").read()
        except Exception:
            continue
        m = re.search(r"session=([\w]+)", text) or re.search(r"(\bses_[\w]+\b)", text)
        if not m:
            continue
        sid = m.group(1)
        claim = cq.peek(sid)
        if claim is None:
            continue  # ACK в claim_queue нет — пара не готова
        want = str(claim.get("file") or "").strip()
        if want and os.path.basename(want) != os.path.basename(p):
            continue  # квитанция привязана к другому файлу эстафеты — пара не эта
        uri = launch_handover(sid, first_prompt_of(text), p, dry=dry, conf=c)
        if uri:
            launched.append(uri)
    return launched


def inbox_write(line, sid=None):
    # 10.12.2026 (консилиум): первичный — персональный inbox_<ses_>.md; общий INBOX.md —
    # только редкий производный view (не чаще раза в INBOX_VIEW_RARE_SEC на ключ).
    if sid:
        inbox_personal(sid, line)
    try:
        if _HL is not None:
            _HL.emit("SYS", "WARN", "loop_watch", "inbox", line)
    except Exception:  # noqa: BLE001
        pass
    key = sid or "common"
    if time.time() - VIEW_STATE.get(key, 0.0) >= INBOX_VIEW_RARE_SEC:
        VIEW_STATE[key] = time.time()
        try:
            if os.path.exists(INBOX) and os.path.getsize(INBOX) > 2048:
                open(INBOX, "w", encoding="utf-8").write("")
            open(INBOX, "a", encoding="utf-8").write("[VIEW] " + line)
        except Exception as exc:
            print("loop_watch ERROR INBOX view запись: %s" % exc, file=sys.stderr, flush=True)

def emit(r):
    # 01.12.2026 (владелец): ДЕДУП ПЕРЕД записью — иначе неактивная сессия спамила INBOX/ALERT
    # одним и тем же сигналом каждые ~5 мин. Ключ = сессия|повторы|вызов.
    _key = "%s|%s|%s" % (r[0], r[1], r[2])
    try:
        _st = {}
        if os.path.exists(STATS):
            _st = json.load(open(STATS, encoding="utf-8"))
        if _key in (_st.get(r[4], {}) or {}).get("seen", {}):
            return ""
    except Exception:
        pass
    # 23.11.2026: в строку добавлена ДАТА (для автоудаления по времени), после записи — чистка старых.
    apx = " (approx)" if NEWEST_APPROX else ""
    line = "%s %s LOOP kind=%s session=%s%s repeats=%d call=%s\n" % (
        time.strftime("%Y-%m-%d"), time.strftime("%H:%M:%S"), r[4], r[0], apx, r[1], r[2])
    try:
        open(ALERT, "a", encoding="utf-8").write(line)
        prune_alert(ALERT, KEEP_DAYS)
    except Exception as exc:
        print("loop_watch ERROR ALERT запись: %s" % exc, file=sys.stderr, flush=True)
    # 25.11.2026 (владелец): ИНЪЕКЦИЯ КРАХА в INBOX. Только ФАКТ + имя крах-скилла (без рекомендаций):
    # REVIVE (§5.1-5.2) сам обяжет сверить SKILL_crash_index.md и зафиксировать сбой по конституции.
    SKILL_MAP = {
        "tool-loop": "SKILL_crash_execution-loop", "error-loop": "SKILL_crash_handling",
        "fail-loop": "SKILL_crash_handling", "cycle-loop": "SKILL_crash_execution-loop",
        "text-loop": "SKILL_crash_plan-loop-replan-no-exec", "aborted": "SKILL_crash_session-interruption",
        "stall": "SKILL_crash_cline_longsession_context_death", "context-spike": "SKILL_crash_context-limit-interruption",
        # 26.11.2026 S11: детектор возвращает kind="generation-stall", а не "stall".
        # Без этого ключа .get() не находил → дефолт SKILL_crash_handling (терялся правильный скилл).
        "generation-stall": "SKILL_crash_cline_longsession_context_death",
        # 26.11.2026: маппинг для признаков из PATTERNS (были забыты — в INBOX шёл неверный скилл).
        "edit-miss": "SKILL_crash-editor-mismatch", "edit-big": "SKILL_editor_too_large",
        "plan-loop": "SKILL_crash_plan-loop-replan-no-exec", "migration": "SKILL_crash_searchcodebase-any-pattern-migration-marker",
        "path-guess": "crash_path-guessed-by-analogy", "buffer": "SKILL_crash_probe-buffer-swallows-output",
        "context-death": "SKILL_crash_cline_longsession_context_death",
        # V241 Этап 3 (15.12.2026): пороги OpenHands stuck.py.
        "alt-loop": "SKILL_crash_execution-loop", "no-observation": "crash_loop_perception",
    }
    skill = SKILL_MAP.get(r[4], "SKILL_crash_handling")
    # 26.11.2026: было "w" (перезапись) — второй сигнал затирал первый. Теперь append,
    # но при размере > 2 КБ файл перезаписывается (защита от роста).
    inbox_write("КРАХ — признак %s (повторов %d). Крах-скилл: %s\n" % (r[4], r[1], skill), r[0])
    # 26.11.2026: счётчик срабатываний по признаку. by_session — видно «одна петля или разные»;
    # ДЕДУП между запусками (seen) — иначе при рестарте старые сигналы снова попадают в hits.
    try:
        st = {}
        if os.path.exists(STATS):
            st = json.load(open(STATS, encoding="utf-8"))
        sess = r[0]
        rec = st.setdefault(r[4], {"hits": 0, "first_ts": "", "last_ts": "",
                                   "by_session": {}, "seen": {}})
        # дедуп: ключ сигнала = сессия|повторы|вызов (не считаем один и тот же дважды)
        key = "%s|%s|%s" % (sess, r[1], r[2])
        seen = rec.setdefault("seen", {})
        if key not in seen:
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            rec["hits"] = rec.get("hits", 0) + 1
            rec["last_ts"] = now
            if not rec.get("first_ts"):
                rec["first_ts"] = now
            bs = rec.setdefault("by_session", {})
            bs[sess] = bs.get(sess, 0) + 1
            seen[key] = now
            # чистим старые ключи seen (держать не больше 200 на признак)
            if len(seen) > 200:
                for k in list(seen.keys())[:100]:
                    del seen[k]
        json.dump(st, open(STATS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    except Exception as exc:
        print("loop_watch ERROR STATS запись: %s" % exc, file=sys.stderr, flush=True)
    return line.strip()


# 23.11.2026: замок живёт РЯДОМ с файлом сигналов (тест-обвязка изолируется сама, т.к. передаёт свой --alert).
LOCK = arg("--lock", os.path.join(os.path.dirname(ALERT), "loop_watch.lock"))
NO_LOCK = "--no-lock" in sys.argv


def pid_alive(pid):
    """Жив ли процесс с таким PID (Windows: OpenProcess; иначе os.kill(pid, 0))."""
    try:
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if h:
            ctypes.windll.kernel32.CloseHandle(h)
            return True
        return False
    except Exception:
        try:
            os.kill(int(pid), 0)
            return True
        except Exception:
            return False


def pid_is_loop_watch(pid):
    """26.11.2026: замок залипал, т.к. PID переиспользован (VS Code занял PID 13248).
    Проверяем не только «жив ли PID», но и «это python/loop_watch, а не чужой процесс»."""
    try:
        import ctypes
        from ctypes import wintypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return False
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if not ctypes.windll.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return False
            exe = buf.value.lower()
            # 26.11.2026: было `"python" in exe` — слишком широко (любой путь с «python»).
            # Проверяем ИМЯ файла-образа, а не вхождение подстроки.
            base = os.path.basename(exe)
            return base in ("python.exe", "pythonw.exe", "py.exe", "python3.exe") \
                or "loop_watch" in exe
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
    except Exception:
        return False


def acquire_lock():
    """ЗАМОК ЕДИНСТВЕННОГО ЭКЗЕМПЛЯРА (23.11.2026): дом-стиль, как data\\harvest.lock.
    Второй запуск тихо выходит — иначе сигналы дублируются в LOOP_ALERT.txt.
    26.11.2026: осиротевший замок (PID переиспользован чужим процессом) теперь снимается."""
    if NO_LOCK:
        return True

    def read_pid():
        try:
            with open(LOCK, encoding="utf-8") as f:
                return int(json.load(f).get("pid", 0))
        except Exception:
            return 0

    def is_taken(pid):
        if pid == os.getpid():
            return False
        if pid and pid_alive(pid) and pid_is_loop_watch(pid):
            print("loop_watch already running: PID", pid, "- exit (lock:", LOCK + ")")
            return True
        return False

    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        print("loop_watch ERROR lock создание (гонка): %s" % exc, file=sys.stderr, flush=True)
    except Exception:
        return False
    else:
        try:
            os.makedirs(os.path.dirname(LOCK), exist_ok=True)
            os.write(fd, json.dumps({"pid": os.getpid(), "started": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False).encode("utf-8"))
        finally:
            os.close(fd)
        return True

    pid = read_pid()
    if is_taken(pid):
        return False
    pid = read_pid()
    if is_taken(pid):
        return False

    try:
        marker = LOCK + ".takeover"
        fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            os.write(fd, str(os.getpid()).encode("utf-8"))
        finally:
            os.close(fd)
    except Exception:
        return False

    pid = read_pid()
    if is_taken(pid):
        try:
            os.remove(marker)
        except Exception:
            pass
        return False

    try:
        os.remove(LOCK)
        with open(LOCK, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "started": time.strftime("%Y-%m-%d %H:%M:%S")}, f, ensure_ascii=False)
    finally:
        try:
            os.remove(marker)
        except Exception:
            pass
    return True


def release_lock():
    """Снимает замок, только если он наш (по PID)."""
    try:
        with open(LOCK, encoding="utf-8") as f:
            if int(json.load(f).get("pid", 0)) == os.getpid():
                os.remove(LOCK)
    except Exception:
        pass


def key_rule():
    try:
        return json.load(open(KEY_RULE_FILE, encoding="utf-8"))
    except Exception:
        return {}


def canonize(text):
    # Дом формулы — key_rule.json; исполнитель один для сторожа и ноги — guards.canonize_key
    # (В1, слово владельца 22.12.2026: маяк "[START: …]" исключён, ключ по ТЕМА:/хешу).
    return guards.canonize_key(text, key_rule().get("canonicalization") or {})


def bands_for_limit(limit):
    bands = key_rule().get("bands") or {}
    key = "ge_262144" if limit and limit >= 262144 else "le_131072"
    return bands.get(key) or {"green_max": 45, "downshift": 78, "handover": 82, "stop": 85, "compress": 88}


def ts_iso(ms):
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(ms) / 1000.0))
    except Exception:
        return ""


def inbox_personal(sid, line):
    if not sid:
        return
    try:
        p = os.path.join(INBOX_DIR, "inbox_%s.md" % sid)
        open(p, "a", encoding="utf-8").write(line)
    except Exception as exc:
        print("loop_watch ERROR inbox_personal запись: %s" % exc, file=sys.stderr, flush=True)


def inbox_ttl(sid):
    # TTL-уборка (10.12.2026): после архивации сессии персональный inbox_*.md
    # переносится в архив урны (свои папки), затем чистится по сроку KEEP_DAYS.
    p = os.path.join(INBOX_DIR, "inbox_%s.md" % sid)
    if not os.path.exists(p):
        return
    try:
        os.makedirs(INBOX_TOMB, exist_ok=True)
        if time.time() - os.path.getmtime(p) > KEEP_DAYS * 86400:
            os.remove(p)
            return
        t = os.path.join(INBOX_TOMB, os.path.basename(p))
        if os.path.exists(t):
            os.remove(p)
        else:
            os.rename(p, t)
        prune_alert(t, KEEP_DAYS)
    except Exception:
        pass


def registry_save(entries):
    # Монополия сторожа на реестр: tmp + os.replace (атомарно), единственный писатель.
    try:
        os.makedirs(os.path.dirname(REGISTRY), exist_ok=True)
        doc = {"writer": "loop_watch (mono-writer)",
               "written_at": time.strftime("%Y-%m-%d %H:%M:%S"),
               "key_rule": os.path.basename(KEY_RULE_FILE),
               "entries": list(entries.values())}
        tmp = REGISTRY + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        os.replace(tmp, REGISTRY)
    except Exception as exc:
        print("loop_watch ERROR реестр запись: %s" % exc, file=sys.stderr, flush=True)


def first_prompt(con, sid):
    for (raw,) in con.execute("SELECT data FROM part WHERE session_id=? ORDER BY rowid ASC LIMIT 5",
                              (sid,)).fetchall():
        s = raw if isinstance(raw, str) else raw.decode("utf-8", "replace")
        try:
            d = json.loads(s)
        except Exception:
            continue
        if d.get("type") == "text" and (d.get("text") or "").strip():
            return d.get("text")
    return ""


def check_ack(last):
    # ACK (консилиум 25 раундов, 10.12.2026): строго по точному session=<ses_> в сданном ESTAFETA_*.md.
    # Квитанция на чужой sid -> AMBIGUOUS_ACK, тревога не снимается. Нет session= -> KEY_ABSENT + NO_COMMAND.
    state = last.setdefault("state", {})
    for p in glob.glob(os.path.join(HANDOVER_DIR, "ESTAFETA_*.md")):
        try:
            text = open(p, encoding="utf-8").read()
        except Exception:
            continue
        m = re.search(r"session=([\w]+)", text) or re.search(r"(\bses_[\w]+\b)", text)
        sid = m.group(1) if m else None
        fname = os.path.basename(p)
        claim = cq.peek(sid) if sid else None
        want = str((claim or {}).get("file") or "").strip()
        if want and os.path.basename(want) != fname:
            continue  # квитанция относится к другому файлу — не путаем файлы эстафет
        key = "ack|" + fname
        sig = "KEY_ABSENT" if not sid else "session=" + sid
        if state.get(key) == sig:
            continue
        state[key] = sig
        if not sid:
            inbox_write("[ACK] %s: KEY_ABSENT — NO_COMMAND (эстафета без точного session=)\n" % fname)
            continue
        own = "root|" + sid
        if own in state:
            del state[own]  # ACK по точному session= — тревога снята
            state["acked|" + sid] = True
            inbox_write("[ACK] %s: ACK по session=%s, тревога снята\n" % (fname, sid), sid)
        else:
            pending = [k for k in state if k.startswith("root|") or k.startswith("cline|")]
            if pending:
                inbox_write("[ACK] %s: AMBIGUOUS_ACK — квитанция session=%s не для тревоги %s, тревога НЕ снята\n"
                            % (fname, sid, pending[0].split("|", 1)[1]), sid)
            else:
                inbox_write("[ЭСТАФЕТА] %s: session=%s, тревог нет\n" % (fname, sid), sid)


def kilo_con():
    try:
        return sqlite3.connect("file:" + KILO_DB.replace("\\", "/") + "?mode=ro", uri=True, timeout=1.0)
    except Exception:
        return None

def kilo_step(con, sid):
    # последний step-finish ноги (формула §2.1), по part_session_idx, без скана базы
    for raw in con.execute("SELECT data FROM part WHERE session_id=? ORDER BY rowid DESC LIMIT 5", (sid,)).fetchall():
        s = raw[0] if isinstance(raw[0], str) else raw[0].decode("utf-8", "replace")
        if "step-finish" not in s:
            continue
        try:
            d = json.loads(s)
        except Exception:
            continue
        t = d.get("tokens") or {}
        if not t:  # оборонительный guard (консилиум 10.12.2026): пропускать step-finish с пустыми tokens
            continue
        cache = t.get("cache") or {}
        return t.get("input") or 0, cache.get("read") or 0, model_limit_for(
            con, sid, (d.get("limit") or {}).get("context") or KILO_LIMIT_DEFAULT)
    return None


def model_limit_for(con, sid, default):
    """Лимит окна по фактической модели сессии: session.model -> key_rule.model_limits -> default.
    Kilo пишет в step-finish tokens без limit.context, поэтому реестр получал 262144 даже у моделей на 1 млн."""
    try:
        lim = int(default or KILO_LIMIT_DEFAULT)
    except Exception:
        lim = KILO_LIMIT_DEFAULT
    try:
        row = con.execute("SELECT model FROM session WHERE id=? LIMIT 1", (sid,)).fetchone()
        m = ""
        if row and row[0]:
            d = json.loads(row[0]) if isinstance(row[0], str) else (row[0] or {})
            m = str(d.get("id") or d.get("modelID") or "").lower()
        for k, v in (key_rule().get("model_limits") or {}).items():
            if m and str(k).lower() in m:
                return int(v)
    except Exception as exc:
        print("loop_watch ERROR model_limits: %s" % exc, file=sys.stderr, flush=True)
    return lim

def kilo_calls(con, sid, limit=WINDOW):
    # 09.12.2026: последние tool-вызовы главной сессии Kilo (part.type=tool):
    # ключ tool+input (для tool-loop) и текст state.error (для error/fail-loop).
    rows = con.execute("SELECT data FROM part WHERE session_id=? ORDER BY rowid DESC LIMIT ?",
                       (sid, limit * 4)).fetchall()
    calls = []
    for (raw,) in rows:
        s = raw if isinstance(raw, str) else raw.decode("utf-8", "replace")
        if '"type":"tool"' not in s.replace(" ", ""):
            continue
        try:
            d = json.loads(s)
        except Exception:
            continue
        st = d.get("state") or {}
        key = "%s:%s" % (d.get("tool") or "?",
                         json.dumps(st.get("input") or {}, sort_keys=True, ensure_ascii=False)[:200])
        err = st.get("error") if st.get("status") == "error" else None
        calls.append((key, str(err) if err else ""))
        if len(calls) >= limit:
            break
    calls.reverse()
    return calls

def kilo_loop(con, sid):
    # Детекция петель главной Kilo-сессии теми же порогами, что Cline-контур:
    # tool-loop / error-loop / fail-loop / text-loop / aborted.
    calls = kilo_calls(con, sid)
    if len(calls) >= 2:
        by = {}
        for k, e in calls:
            if e:
                by[k] = by.get(k, 0) + 1
        for k, c in by.items():
            if c >= THRESHOLD:
                return ("tool-loop", c)
        sigs = {}
        for k, e in calls:
            if e:
                g = err_signature(e)
                sigs[g] = sigs.get(g, 0) + 1
        for g, c in sigs.items():
            if c >= ERR_SIG_THRESHOLD:
                return ("error-loop", c)
        fails = sum(1 for k, e in calls if e)
        if fails >= FAIL_THRESHOLD:
            return ("fail-loop", fails)
    texts = []
    for (raw,) in con.execute("SELECT data FROM part WHERE session_id=? ORDER BY rowid DESC LIMIT 40",
                              (sid,)).fetchall():
        s = raw if isinstance(raw, str) else raw.decode("utf-8", "replace")
        if '"type":"text"' not in s.replace(" ", ""):
            continue
        try:
            d = json.loads(s)
        except Exception:
            continue
        t = norm(d.get("text") or "")
        if len(t) >= 20:
            texts.append(t)
        if len(texts) >= TXT_WINDOW:
            break
    if texts:
        top = max(texts.count(x) for x in set(texts))
        if top >= TXT_REPEAT:
            return ("text-loop", top)
    for (raw,) in con.execute("SELECT data FROM part WHERE session_id=? ORDER BY rowid DESC LIMIT 20",
                              (sid,)).fetchall():
        s = raw if isinstance(raw, str) else raw.decode("utf-8", "replace")
        try:
            d = json.loads(s)
        except Exception:
            continue
        if d.get("type") == "step-finish" and str(d.get("reason") or "").lower() == "aborted":
            return ("aborted", 0)
        if d.get("type") == "tool" and "aborted" in str((d.get("state") or {}).get("error") or "").lower():
            return ("aborted", 0)
    return None

def guard_line(kind, title, directory, detail, sid, command="ранняя эстафета"):
    # Один дом строки сигнала защиты — его же проверяет тест wiring (tests\test_guard_wiring.py).
    return "[ЗАЩИТА %s | Задача: %s | dir: %s | %s | команда: %s] | ses: %s" % (
        kind, title or sid, directory, detail, command, sid)


def once(state, key, sig, line, sid=None):
    if state.get(key) == sig:
        return False
    ts = state.get(key + "|ts", 0.0)
    if ts and time.time() - ts < COOLDOWN_SEC:
        return False
    state[key] = sig
    state[key + "|ts"] = time.time()
    inbox_write("%s %s %s\n" % (time.strftime("%Y-%m-%d"), time.strftime("%H:%M:%S"), line), sid)
    return True

def step_series(con, sid, n=guards.STEP_WINDOW):
    out = []
    for raw in con.execute("SELECT data FROM part WHERE session_id=? ORDER BY rowid DESC LIMIT ?",
                            (sid, n)).fetchall():
        try:
            d = json.loads(raw[0] if isinstance(raw[0], str) else raw[0].decode("utf-8", "replace"))
        except Exception:
            continue
        if d.get("type") != "step-finish":
            continue
        tk = d.get("tokens") or {}
        if tk:
            out.append((tk.get("input") or 0) + ((d.get("cache") or {}).get("read") or 0))
    return out


def last_text_age(con, sid):
    for raw in con.execute("SELECT data, time_created FROM part WHERE session_id=? ORDER BY rowid DESC LIMIT ?",
                            (sid, guards.STEP_WINDOW)).fetchall():
        try:
            d = json.loads(raw[0] if isinstance(raw[0], str) else raw[0].decode("utf-8", "replace"))
            if d.get("type") != "text" or not (d.get("text") or "").strip():
                continue
            return max(0.0, (time.time() * 1000 - int(raw[1])) / 1000.0)
        except Exception:
            continue
    return 0.0


def kilo_pass(last):
    con = kilo_con()
    if con is None:
        return
    try:
        now = int(time.time() * 1000)
        state = last.setdefault("state", {})
        # Реестр — по ВСЕМ активным сессиям (включая субагентные): без LIMIT 8, без parent_id IS NULL.
        prev = last.get("registry", {})
        reg = {}
        for sid, title, directory, parent, upd, created in con.execute(
                "SELECT id, title, directory, parent_id, time_updated, time_created FROM session "
                "WHERE time_archived IS NULL ORDER BY time_updated DESC"):
            nf, canon, inst = canonize(first_prompt(con, sid))
            status = "acked" if state.get("acked|" + sid) else ("active" if upd >= now - RECENT_SEC * 1000 else "idle")
            reg[sid] = {
                "norm_fragment": nf, "canon": canon, "instance": inst,
                "kind": "root" if parent is None else "sub",
                "sid": sid,
                "status": status,
                "created_at": ts_iso(created), "last_seen": ts_iso(upd),
                "supersedes": guards.supersede(prev, sid, canon),
                "measured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            t = kilo_step(con, sid)
            if t is None:
                continue
            if not t[0] and not t[1]:
                continue  # оборонительный guard: step-finish с пустыми tokens — % не считаем
            b = bands_for_limit(t[2])
            rate = guards.step_rate(step_series(con, sid))
            f = guards.forecast(t[0] + t[1], t[2], rate, b) if rate else None
            pct = int((t[0] + t[1]) * 100 / t[2])
            reg[sid]["pct"] = pct
            reg[sid]["rate"] = rate
            reg[sid]["forecast"] = f
            reg[sid]["limit"] = t[2]
            prot = "ok"
            # Петли проверяем независимо от % окна — только для активных сессий (RECENT_SEC).
            if upd >= now - RECENT_SEC * 1000:
                lp = kilo_loop(con, sid)
                if lp:
                    kind, cnt = lp
                    once(state, "loop|" + sid, "%s|%s" % (kind, cnt),
                         "[ПЕТЛЯ KILO | Задача: %s | dir: %s | kind=%s (повторов %d)]" % (title or sid, directory, kind, cnt), sid)
                calls = kilo_calls(con, sid)
                rg = guards.retry_guard(calls)
                if rg:
                    prot = "retry-guard"
                    once(state, "guard|" + sid, "retry:" + rg,
                         guard_line("RETRY-GUARD", title, directory,
                                    "подряд %d ошибок на %s" % (guards.CONSEC_ERRORS, rg), sid), sid)
                elif guards.idle_guard(calls, last_text_age(con, sid)):
                    prot = "idle-guard"
                    once(state, "guard|" + sid, "idle",
                         guard_line("IDLE", title, directory,
                                    "холостая серия tool-вызовов без ответа модели", sid), sid)
                if f and f["steps_to_downshift"] <= PROBE_WARN_STEPS:
                    if prot == "ok":
                        prot = "forecast"
                    once(state, "guard|" + sid, "forecast",
                         "[ЗАЩИТА ПРОГНОЗ | Задача: %s | dir: %s | окно %d%% | rate ~%d ток/шаг | до downshift %d шагов, до стоп %d | готовь эстафету] | ses: %s"
                         % (title or sid, directory, pct, f["rate"], f["steps_to_downshift"], f["steps_to_stop"], sid), sid)
            reg[sid]["protection"] = prot
            prov = provider_for(sid)
            reg[sid]["provider"] = prov.name if prov else "kilo"
            if pct < b["downshift"]:
                continue
            handover_pct = int(b.get("handover") or 0)
            zone = "СТОП" if pct > b["stop"] else ("КРИТИЧЕСКАЯ" if handover_pct and pct >= handover_pct else "downshift")
            reg[sid]["zone"] = zone
            hint = " — вызови auto_handover.py и остановись" if zone == "КРИТИЧЕСКАЯ" else ""
            once(state, "root|" + sid, pct,
                 "[ОКНО %d%% | Задача: %s | dir: %s | %s%s]" % (pct, title or sid, directory, zone, hint), sid)
            if handover_enabled() and upd >= now - ACTIVE_SEC * 1000:
                pfile, prompt = estafeta_prompt(sid)
                if prompt:
                    launch_handover(sid, prompt, pfile)
                elif zone in ("КРИТИЧЕСКАЯ", "СТОП"):
                    bp, bpr = blind_estafeta(sid, title)
                    if bpr and once(state, "blindwf|" + sid, "created",
                                    guard_line("BLIND-ЭСТАФЕТА", title, directory,
                                               "файл эстафеты отсутствовал на %d%%, создан минимальный скелет (В3)" % pct,
                                               sid, command="минимальная эстафета сторожа"), sid):
                        launch_handover(sid, bpr, bp)
        last["registry"] = reg
        # TTL-уборка: персональные inbox архивированных сессий -> архив урны.
        for p in glob.glob(os.path.join(INBOX_DIR, "inbox_*.md")):
            sid = os.path.basename(p)[len("inbox_"):].rsplit(".md", 1)[0]
            if sid not in {e["sid"] for e in reg.values()}:
                inbox_ttl(sid)
        for sid, title, ptitle in con.execute(
                "SELECT s.id, s.title, p.title FROM session s JOIN session p ON p.id = s.parent_id "
                "WHERE s.parent_id IS NOT NULL AND s.time_archived IS NULL "
                "AND s.time_updated < ? - ? * 1000 AND p.time_updated > ? - ? * 1000 "
                "ORDER BY s.time_updated DESC LIMIT 20", (now, STALL_SEC, now, RECENT_SEC)):
            v = sub_verdict(con, sid)
            if v == "completed":
                continue
            once(state, "sub|" + sid, v, "[ПЕТЛЯ СУБАГЕНТА | Родитель: %s | Задача: %s | %s]" % (ptitle, title or sid, v), sid)
        registry_save(reg)
        check_ack(last)
        if handover_enabled():
            scan_ready_pairs()
    except Exception as e:
        except_log("kilo_pass", e)

def cline_context():
    try:
        g = json.load(open(os.path.join(os.path.dirname(SESS), "globalState.json"), encoding="utf-8"))
        return int(((g.get("actModeOpenAiModelInfo") or {}).get("contextWindow")) or 0)
    except Exception:
        return 0

def cline_title(name):
    try:
        j = json.load(open(os.path.join(SESS, name, name + ".json"), encoding="utf-8"))
        pr = (j.get("prompt") or "").splitlines()[0]
        return pr[:60] or name
    except Exception:
        return name

def cline_window(last):
    # Симметрия Cline (владелец, 08.12.2026): % окна по metrics.inputTokens последней assistant-строки.
    # Факт 08.12.2026: api_conversation_history.json в живых сессиях отсутствует — читаем и его,
    # и fallback <id>.messages.json (metrics = inputTokens/outputTokens/cacheReadTokens/cacheWriteTokens).
    try:
        s = newest()
        if not s:
            return
        name = os.path.basename(s)
        prov = provider_for(name)
        roots = [s] + [os.path.join(r, name) for r in (prov.roots() if prov and getattr(prov, "roots", None) else [])]
        hist = None
        for root in roots:
            cand = os.path.join(root, "api_conversation_history.json")
            if os.path.exists(cand):
                hist = cand
                break
        if hist:
            recs = json.load(open(hist, encoding="utf-8"))
        else:
            p = session_messages_path(s)
            if not p:
                return
            d = json.load(open(p, encoding="utf-8"))
            recs = d.get("messages") or []
        lm = None
        for m in reversed(recs):
            if m.get("role") == "assistant" and isinstance(m.get("metrics"), dict) and m["metrics"].get("inputTokens"):
                lm = m["metrics"]
                break
        if lm is None:
            return
        ctx = cline_context()
        if not ctx:
            return
        b = bands_for_limit(ctx)
        pct = int((lm.get("inputTokens") or 0) * 100 / ctx)
        if pct < b["downshift"]:
            return
        handover_pct = int(b.get("handover") or 0)
        zone = "СТОП" if pct > b["stop"] else ("КРИТИЧЕСКАЯ" if handover_pct and pct >= handover_pct else "downshift")
        apx = " approx" if NEWEST_APPROX else ""  # max(getmtime) — только наблюдение сторожа, пометка approx
        hint = " — вызови auto_handover.py и остановись" if zone == "КРИТИЧЕСКАЯ" else ""
        once(last.setdefault("state", {}), "cline|" + name, pct,
            "[ОКНО %d%% | Задача: %s | Cline | %s%s%s]" % (pct, cline_title(name), zone, hint, apx), name)
        if handover_enabled():
            pfile, prompt = estafeta_prompt()
            if prompt:
                launch_handover(name, prompt, pfile)
    except Exception:
        pass

if __name__ == "__main__":
    # 23.11.2026: ОДИН экземпляр сторожа (pid-lock). Второй запуск выходит с сообщением.
    if not acquire_lock():
        sys.exit(0)
    import atexit
    atexit.register(release_lock)
    # 23.11.2026: автоудаление по времени — при КАЖДОМ запуске (ручном, разовом, фоновом).
    _dropped = prune_alert(ALERT, KEEP_DAYS)
    if _dropped:
        print("pruned", _dropped, "old alert line(s), keep_days =", KEEP_DAYS)
    if "--once" in sys.argv:
        prev = int(PREV_SIZE) if PREV_SIZE is not None else None
        r = check(prev_size=prev)
        print("ALERT" if (r and r[3]) else "OK", r or "")
        if r and r[3]:
            emit(r)
    else:
        print("watching", SESS, "toolwin", WINDOW, "txtwin", TXT_WINDOW, "txtrepeat", TXT_REPEAT,
              "stall", STALL_ENABLED, "spike", SPIKE_ENABLED)
        last = {"sig": None, "ts": 0.0, "size": {}, "state": {}}
        while True:
            s = newest()
            name = os.path.basename(s) if s else ""
            r = check(prev_size=last["size"].get(name))
            if r and r[3]:
                sig = "%s|%s|%s" % (r[4], r[0], r[2])
                now = time.time()
                if not (sig == last["sig"] and now - last["ts"] < COOLDOWN_SEC):
                    last["sig"] = sig
                    last["ts"] = now
                    # 26.11.2026 (владелец): убран "\a" (bell) — в фоне он бесконечно
                    # бибикал. Сигнал теперь только в LOOP_ALERT.txt + INBOX.
                    print(emit(r))
            p = session_messages_path(s) if s else None
            if p:
                last["size"][name] = os.path.getsize(p)
            kilo_pass(last)
            cline_window(last)
            time.sleep(POLL_SEC)

