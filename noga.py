import json, os, sqlite3, sys, time

DB = r"C:\Users\User\.local\share\kilo\kilo.db"
LIMIT = 262144
HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(HERE, "bridge_session.json")
REG = r"D:\AI\log\urn\cline\sessions_registry.json"
HOME = os.environ.get("SESSION_MANAGER_HOME") or r"D:\AI\tools\session_manager"
KR = os.environ.get("SESSION_MANAGER_KEY_RULE") or os.path.join(HOME, "config", "key_rule.json")
ATTEMPTS = 2
PAUSE = 1.5
sys.path.insert(0, os.path.join(HERE, "core"))
import guards

def entries(reg):
    return reg.get("entries") or [] if isinstance(reg, dict) else reg

def registry_entry(sid):
    if not sid or not os.path.exists(REG):
        return None
    try:
        reg = json.load(open(REG, encoding="utf-8"))
    except Exception:
        return None
    for r in entries(reg):
        if r.get("sid") == sid:
            return r
    return None

sid = sys.argv[1] if len(sys.argv) > 1 else None
src = "argv" if sid else None
if not sid and os.path.exists(CFG):
    try:
        sid = json.load(open(CFG, encoding="utf-8")).get("session_id")
    except Exception:
        sid = None
src = src or "config"

entry = None
for attempt in range(1, ATTEMPTS + 1):
    entry = registry_entry(sid)
    if entry or not sid:
        break
    if attempt < ATTEMPTS:
        time.sleep(PAUSE)

status = "OK_FROM_REGISTRY" if entry else "KEY_ABSENT"
con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
row = con.execute("SELECT data FROM part WHERE session_id=? AND json_extract(data,'$.type')='step-finish' ORDER BY time_created DESC LIMIT 1", (sid,)).fetchone() if sid else None
used = den = 0
if row:
    d = json.loads(row[0])
    tk = d.get("tokens", {})
    used = tk.get("input", 0) + (tk.get("cache") or {}).get("read", 0)
    den = (d.get("limit") or {}).get("context") or LIMIT
pct = used * 100.0 / den if den else 0.0
band = None
if os.path.exists(KR):
    bands = json.load(open(KR, encoding="utf-8")).get("bands", {})
    band = bands.get("ge_262144") if den >= 262144 else bands.get("le_131072")
series = []
for raw in con.execute("SELECT data FROM part WHERE session_id=? AND json_extract(data,'$.type')='step-finish' ORDER BY time_created DESC LIMIT ?",
                       (sid, guards.STEP_WINDOW)).fetchall():
    try:
        d = json.loads(raw[0] if isinstance(raw[0], str) else raw[0].decode("utf-8", "replace"))
    except Exception:
        continue
    tk = d.get("tokens") or {}
    if tk:
        series.append((tk.get("input") or 0) + ((d.get("cache") or {}).get("read") or 0))
rate = guards.step_rate(series)
f = guards.forecast(used, den, rate, band) if band and rate > 0 else None

if not sid:
    print(f"ses: нет данных status={status} NO_COMMAND attempts={ATTEMPTS}")
elif band:
    print(f"session={sid} src={'registry' if entry else src} used={used} limit={den} pct={pct:.1f} downshift {band['downshift']}% / stop {band['stop']}% status={status} measured_at={(entry or {}).get('measured_at') or '-'} | rate ~{rate} tok/шаг | прогноз: до downshift {f['steps_to_downshift'] if f else 'н/д'} шагов, до стоп {f['steps_to_stop'] if f else 'н/д'} шагов")
else:
    print(f"session={sid} src={'registry' if entry else 'config'} used={used} limit={den} pct={pct:.1f} status={status} approx NO_COMMAND attempts={ATTEMPTS}")
