import json
import os
import sys

AGENT = r"D:\AI\tools\agent"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AGENT)
from web import routes_sessions

TEST = r"D:\AI\PROBA\sm_sessions_test"
os.makedirs(TEST, exist_ok=True)
regp = os.path.join(TEST, "sessions_registry.json")
json.dump({"writer": "loop_watch (mono-writer)", "written_at": "2026-12-12 21:00:00",
           "entries": [
               {"sid": "ses_red", "canon": "c1", "instance": "inst-red", "kind": "root",
                "status": "active", "last_seen": "2026-12-12 21:00:00", "pct": 96, "rate": 900,
                "forecast": {"steps_to_downshift": 3, "steps_to_stop": 5},
                "protection": "forecast", "limit": 262144},
               {"sid": "ses_yellow", "canon": "c2", "instance": "inst-yellow", "kind": "sub",
                "status": "idle", "last_seen": "2026-12-12 20:55:00", "pct": 91, "rate": 400,
                "forecast": {"steps_to_downshift": 12, "steps_to_stop": 20},
                "protection": "retry-guard", "limit": 262144},
               {"sid": "ses_green", "canon": "c3", "instance": "inst-green", "kind": "root",
                "status": "active", "last_seen": "2026-12-12 20:59:00", "pct": 40, "rate": 120,
                "forecast": None, "protection": "ok", "limit": 262144},
           ]}, open(regp, "w", encoding="utf-8"), ensure_ascii=False)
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


fails = 0
h = FakeHandler()
routes_sessions.handle_get(h, "/api/sessions", {})
if h.code != 200 or not h.body or not h.body.get("ok"):
    print("FAIL: /api/sessions ответ", h.code, h.body)
    fails += 1
else:
    colors = {i["sid"]: i["color"] for i in h.body["items"]}
    if colors != {"ses_red": "red", "ses_yellow": "yellow", "ses_green": "green"}:
        print("FAIL: цвета полоски", colors)
        fails += 1
    else:
        print("OK   /api/sessions: green/yellow(90)/red(95) из key_rule.json")
    th = h.body.get("thresholds") or {}
    if th.get("downshift") != 90 or th.get("stop") != 95:
        print("FAIL: пороги не из key_rule.json:", th)
        fails += 1
    else:
        print("OK   пороги взяты из key_rule.json (90/95)")
    top = h.body["items"][0]
    if top["sid"] != "ses_red" or top.get("steps_to_downshift") != 3 or top.get("protection") != "forecast":
        print("FAIL: прогноз/защита не в ответе:", top)
        fails += 1
    else:
        print("OK   прогноз шагов и статус защиты в ответе")
    h2 = FakeHandler()
    routes_sessions.handle_get(h2, "/api/sessions", {"limit": ["2"]})
    if h2.body.get("shown") != 2 or h2.body.get("count") != 3 or len(h2.body.get("items") or []) != 2:
        print("FAIL: компактный лимит не работает:", h2.body.get("shown"), h2.body.get("count"))
        fails += 1
    else:
        print("OK   компактный виджет: limit=2, count=3 (витрина не плодит 500+ строк)")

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
else:
    print("OK   компактный виджет подключен (index.html + app.js)")

print("провалов:", fails)
sys.exit(1 if fails else 0)
