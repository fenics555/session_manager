import datetime
import json
import os
import sys

AGENT = r"D:\AI\tools\agent"
sys.path.insert(0, AGENT)
from web import routes_sessions

TEST = r"D:\AI\PROBA\sm_sessions_test"
os.makedirs(TEST, exist_ok=True)
now = datetime.datetime.now()
recent = (now - datetime.timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
old = (now - datetime.timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")

json.dump({"writer": "loop_watch (mono-writer)", "written_at": now.strftime("%Y-%m-%d %H:%M:%S"),
           "entries": [
               {"sid": "ses_red", "canon": "c1", "instance": "inst-red", "kind": "root",
                "status": "active", "last_seen": recent, "pct": 96, "rate": 900,
                "forecast": {"steps_to_downshift": 3, "steps_to_stop": 5},
                "protection": "forecast", "limit": 262144},
               {"sid": "ses_yellow", "canon": "c2", "instance": "inst-yellow", "kind": "sub",
                "status": "idle", "last_seen": old, "pct": 91, "rate": 400,
                "forecast": {"steps_to_downshift": 12, "steps_to_stop": 20},
                "protection": "retry-guard", "limit": 262144},
               {"sid": "ses_green", "canon": "c3", "instance": "inst-green", "kind": "root",
                "status": "active", "last_seen": recent, "pct": 40, "rate": 120,
                "forecast": None, "protection": "ok", "limit": 262144},
           ]}, open(regp := os.path.join(TEST, "sessions_registry.json"), "w", encoding="utf-8"),
          ensure_ascii=False)
routes_sessions.REGISTRY = regp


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
        self.body = json.loads(b.decode("utf-8"))

    @property
    def wfile(self):
        return self


def call(qs):
    h = FakeHandler()
    routes_sessions.handle_get(h, "/api/sessions", qs)
    return h


fails = 0
h = call({})
if h.code != 200 or not h.body or not h.body.get("ok"):
    print("FAIL: /api/sessions ответ", h.code, h.body)
    fails += 1
else:
    if h.body.get("filter") != "active24":
        print("FAIL: фильтр по умолчанию не active24:", h.body.get("filter"))
        fails += 1
    else:
        print("OK   фильтр по умолчанию: активные / за 24 ч")
    sids = [i["sid"] for i in h.body.get("items") or []]
    if sids != ["ses_red", "ses_green"]:
        print("FAIL: архивная сессия старше 24 ч не отфильтрована:", sids)
        fails += 1
    else:
        print("OK   старше 24 ч не шумит: total", h.body.get("total"), "count", h.body.get("count"))
    colors = {i["sid"]: i["color"] for i in h.body.get("items") or []}
    if colors != {"ses_red": "red", "ses_green": "green"}:
        print("FAIL: цвета полоски", colors)
        fails += 1
    else:
        print("OK   green/yellow(78)/red(85) из key_rule.json")
    th = h.body.get("thresholds") or {}
    kr = json.load(open(r"D:\AI\tools\session_manager\config\key_rule.json", encoding="utf-8"))
    exp = kr["bands"]["ge_262144"]
    if th.get("downshift") != exp["downshift"] or th.get("stop") != exp["stop"]:
        print("FAIL: пороги не из key_rule.json:", th)
        fails += 1
    else:
        print("OK   пороги взяты из key_rule.json (%s/%s)" % (exp["downshift"], exp["stop"]))
    if (h.body["items"][0].get("steps_to_downshift") != 3 or h.body["items"][0].get("protection") != "forecast"):
        print("FAIL: прогноз/защита не в ответе:", h.body["items"][0])
        fails += 1
    else:
        print("OK   прогноз шагов и статус защиты в ответе")

    allh = call({"f": ["all"]})
    if allh.body.get("count") != 3 or "ses_yellow" not in [i["sid"] for i in allh.body.get("items") or []]:
        print("FAIL: f=all не вернул все 3 записи:", allh.body.get("count"))
        fails += 1
    else:
        print("OK   f=all — полный список (3)")
    act = call({"f": ["active"]})
    if act.body.get("count") != 2 or any(i["status"] != "active" for i in act.body.get("items") or []):
        print("FAIL: f=active работает неверно:", act.body.get("count"))
        fails += 1
    else:
        print("OK   f=active — только активные (2)")
    lim = call({"limit": ["1"]})
    if lim.body.get("shown") != 1:
        print("FAIL: компактный limit не работает:", lim.body.get("shown"))
        fails += 1
    else:
        print("OK   компактный виджет: limit=1, count", lim.body.get("count"))

reg_txt = open(os.path.join(AGENT, "web", "registry.py"), encoding="utf-8").read()
if '"token", "sessions"' not in reg_txt or '"sessions": routes_sessions' not in reg_txt:
    print("FAIL: маршрут /api/sessions не прописан в реестре витрины")
    fails += 1
else:
    print("OK   маршрут зарегистрирован в web\\registry.py")
ui_txt = open(os.path.join(AGENT, "ui", "index.html"), encoding="utf-8").read()
js_txt = open(os.path.join(AGENT, "ui", "app.js"), encoding="utf-8").read()
if 'id="ov-sessions"' not in ui_txt or "loadSessions" not in js_txt or "/api/sessions" not in js_txt:
    print("FAIL: виджет живых окон не найден в UI")
    fails += 1
elif 'data-act="sess-filter"' not in ui_txt or "var SESS_FILTER = 'active24'" not in js_txt:
    print("FAIL: компактный фильтр не найден в UI")
    fails += 1
else:
    print("OK   виджет + фильтр (index.html + app.js), дефолт active24")

print("провалов:", fails)
sys.exit(1 if fails else 0)
