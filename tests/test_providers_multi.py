import json
import os
import sqlite3
import sys
import time

HOME = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CORE = os.path.join(HOME, "core")
for p in (HOME, CORE):
    if p not in sys.path:
        sys.path.insert(0, p)

import providers
import session_engine

TEST = r"D:\AI\PROBA\sm_providers"
os.makedirs(TEST, exist_ok=True)
fails = []

def ok(name):
    print("OK   " + name)

def fail(name):
    print("FAIL " + name)
    fails.append(name)


# --- фиксированные данные Kilo ---
db = os.path.join(TEST, "kilo.db")
if os.path.exists(db):
    os.remove(db)
con = sqlite3.connect(db)
con.execute("CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT, title TEXT, "
            "time_created INTEGER, time_updated INTEGER, time_archived INTEGER)")
con.execute("CREATE TABLE part (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, data TEXT)")
now_ms = int(time.time() * 1000)
con.execute("INSERT INTO session VALUES (?,?,?,?,?,NULL)",
            ("ses_test", None, "провайдеры", now_ms - 60000, now_ms))
con.execute("INSERT INTO part VALUES (?,?,?,?)", ("p1", "ses_test", now_ms, json.dumps({
    "type": "step-finish",
    "tokens": {"input": 12000, "cache": {"read": 3000}},
    "limit": {"context": 262144},
})))
con.commit()
con.close()

fake_exe = os.path.join(TEST, "fake_kilo.exe")
open(fake_exe, "w", encoding="utf-8").close()

# --- фиксированные данные Cline (стандартный путь через config, портативный через env) ---
cline_tasks = os.path.join(TEST, "cline_tasks", "1788872178583_test1")
os.makedirs(cline_tasks, exist_ok=True)
messages = [
    {"role": "user", "text": "шаг"},
    {"role": "assistant", "usage": {"inputTokens": 20000, "cacheReadTokens": 10000}},
]
json.dump(messages, open(os.path.join(cline_tasks, "ui_messages.json"), "w", encoding="utf-8"), ensure_ascii=False)
history = [{"role": "assistant", "usage": {"inputTokens": 20500, "cacheReadTokens": 10500}}]
json.dump(history, open(os.path.join(cline_tasks, "api_conversation_history.json"), "w", encoding="utf-8"), ensure_ascii=False)
cline_data = os.path.join(TEST, "cline_data")
os.makedirs(cline_data, exist_ok=True)
json.dump({"actModeOpenAiModelInfo": {"contextWindow": 262144}},
          open(os.path.join(cline_data, "globalState.json"), "w", encoding="utf-8"), ensure_ascii=False)

key_rule = os.path.join(TEST, "key_rule.json")
json.dump({"canonicalization": {"steps": ["NFKC", "casefold", "NFC"], "join": "-", "marker": "INSTANCE:"},
           "bands": {"ge_262144": {"green_max": 45, "downshift": 82, "stop": 90}}},
          open(key_rule, "w", encoding="utf-8"), ensure_ascii=False)

cfg = {"cli": fake_exe, "provider": "auto", "cline_storage": os.path.join(TEST, "cline_tasks"),
       "cline_data": cline_data}
paths = {"key_rule": key_rule, "db": db, "autohandover": None}

# --- Kilo ---
prov = providers.get_provider(cfg=cfg, paths=paths, session_id="ses_test")
if getattr(prov, "name", "") != "kilo":
    fail("kilo: auto-select по sid ses_")
else:
    ok("kilo: auto-select по sid ses_")
usage = prov.read_usage("ses_test")
if not usage.get("ok") or usage.get("used") != 15000 or usage.get("den") != 262144 or usage.get("pct") != 5.7:
    fail("kilo: used/den/pct: %s" % usage)
else:
    ok("kilo: used/den/pct")
sessions = prov.list_sessions()
if not sessions or sessions[0].get("id") != "ses_test" or sessions[0].get("provider") != "kilo":
    fail("kilo: list_sessions")
else:
    ok("kilo: list_sessions")
cmd = prov.launch_command("промпт", "title", "D:\\AI")
if not cmd or cmd[0] != fake_exe or "run" not in cmd:
    fail("kilo: launch_command")
else:
    ok("kilo: launch_command")
from providers import base as base_mod
if getattr(base_mod, "CREATE_NO_WINDOW", 0) == 0:
    fail("kilo: CREATE_NO_WINDOW отсутствует")
else:
    ok("kilo: CREATE_NO_WINDOW")
dry = prov.launch_next("промпт", "t", "D:\\AI", run=False)
if not dry.get("ok") or dry.get("dry_run") is not True:
    fail("kilo: launch_next dry")
else:
    ok("kilo: launch_next dry")

# --- Cline ---
prov = providers.get_provider(cfg=cfg, paths=paths, session_id="1788872178583_test1")
if getattr(prov, "name", "") != "cline":
    fail("cline: auto-select по форме task-id")
else:
    ok("cline: auto-select по форме task-id")
usage = prov.read_usage("1788872178583_test1")
exp_pct = round(31000 * 100.0 / 262144, 1)
if not usage.get("ok") or usage.get("used") != 31000 or usage.get("den") != 262144 or usage.get("pct") != exp_pct:
    fail("cline: used/den/pct (api_conversation_history): %s" % usage)
else:
    ok("cline: used/den/pct")
prov2 = providers.get_provider(name="cline", cfg=cfg, paths=paths)
if prov2.name != "cline":
    fail("cline: явный провайдер")
else:
    ok("cline: явный провайдер")
listed = prov2.list_sessions()
if not listed or listed[0].get("id") != "1788872178583_test1":
    fail("cline: list_tasks")
else:
    ok("cline: list_tasks")

# --- env-override провайдера ---
os.environ["SESSION_MANAGER_PROVIDER"] = "cline"
try:
    if providers.get_provider(cfg=cfg, paths=paths, session_id="ses_test").name != "cline":
        fail("auto: env override SESSION_MANAGER_PROVIDER")
    else:
        ok("auto: env override SESSION_MANAGER_PROVIDER")
finally:
    del os.environ["SESSION_MANAGER_PROVIDER"]

# --- интеграция engine/noga (field-пакет: pct, zone, steps_left, provider) ---
queue = os.path.join(TEST, "queue")
for state in ("incoming", "processing", "archive", "error"):
    os.makedirs(os.path.join(queue, state), exist_ok=True)
paths2 = dict(paths)
paths2.update({"queue": queue, "autohandover": None})
result = session_engine.call("measure", {"session": "ses_test"}, paths2)
if not result.get("ok") or result.get("pct") != 5.7 or result.get("provider") != "kilo":
    fail("engine measure: pct/provider: %s" % result)
else:
    ok("engine measure: pct/provider")
if result.get("zone") != "ЗЕЛЁНАЯ":
    fail("engine measure: zone=%s" % result.get("zone"))
else:
    ok("engine measure: zone")
if "steps_left" not in result:
    fail("engine measure: steps_left отсутствует")
else:
    ok("engine measure: steps_left")

print("провалов:", len(fails))
sys.exit(1 if fails else 0)
