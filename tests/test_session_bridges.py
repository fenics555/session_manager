import io
import json
import os
import sys
import time

HOME = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
AGENT = r"D:\AI\tools\agent"
TEST = r"D:\AI\PROBA\sm_session_bridges"
os.makedirs(TEST, exist_ok=True)

sys.path.insert(0, HOME)
sys.path.insert(0, AGENT)

import self_diag
import session_engine
import session_api
import session_cli
import web.auth
from web import routes_sessions

fails = []

def ok(name):
    print("OK   " + name)

def fail(name):
    print("FAIL " + name)
    fails.append(name)

def parse_json_text(text):
    try:
        return json.loads(text)
    except Exception as exc:
        fail("json parse: %s" % exc)
        return {}

def fake_auth(handler, body, code=200):
    handler.code = code
    handler.body = body
    return True

web.auth.json_response = fake_auth

class FakeHandler:
    code = None
    body = None

paths = {
    "key_rule": os.path.join(TEST, "key_rule.json"),
    "registry": os.path.join(TEST, "sessions_registry.json"),
    "lock": os.path.join(TEST, "loop_watch.lock"),
    "autohandover": os.path.join(TEST, "autohandover.json"),
    "queue": os.path.join(TEST, "queue"),
    "base": os.path.join(TEST, "api"),
}
os.makedirs(paths["queue"], exist_ok=True)
for state in ("incoming", "processing", "archive", "error"):
    state_dir = os.path.join(paths["queue"], state)
    os.makedirs(state_dir, exist_ok=True)
    for f in os.listdir(state_dir):
        os.remove(os.path.join(state_dir, f))
os.makedirs(paths["base"], exist_ok=True)
json.dump({"canonicalization": {"fields": [
    "norm_fragment", "canon", "instance", "kind", "sid", "status",
    "created_at", "last_seen", "supersedes", "measured_at"
], "statuses": ["active", "idle", "acked", "archived"]},
    "bands": {"ge_262144": {"green_max": 45, "downshift": 78, "handover": 82, "stop": 85, "compress": 88},
              "le_131072": {"green_max": 45, "downshift": 78, "handover": 82, "stop": 85, "compress": 88}}},
    open(paths["key_rule"], "w", encoding="utf-8"), ensure_ascii=False)
json.dump({"writer": "loop_watch (mono-writer)", "written_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    "entries": [{"norm_fragment": "a", "canon": "b", "instance": "i", "kind": "root",
    "sid": "ses_test", "status": "active", "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    "last_seen": time.strftime("%Y-%m-%d %H:%M:%S"), "supersedes": None,
    "measured_at": time.strftime("%Y-%m-%d %H:%M:%S"), "pct": 40, "limit": 262144}]},
    open(paths["registry"], "w", encoding="utf-8"), ensure_ascii=False)
json.dump({"pid": 1001}, open(paths["lock"], "w", encoding="utf-8"), ensure_ascii=False)
json.dump({"max_generations": 3, "cli": os.path.join(TEST, "fake_kilo.exe")}, open(paths["autohandover"], "w", encoding="utf-8"), ensure_ascii=False)
open(os.path.join(TEST, "fake_kilo.exe"), "w", encoding="utf-8").close()

status = session_engine.call("status", {"processes": [1001]}, paths)
if not status.get("ok") or status.get("lock", {}).get("pid") != 1001 or status.get("entries", {}).get("active24") != 1:
    fail("status")
else:
    ok("status")

listing = session_engine.call("list", {"filter": "active24"}, paths)
if listing.get("count") != 1 or listing.get("filter") != "active24":
    fail("list active24")
else:
    ok("list active24")

handover = session_engine.call("handover", {"task_id": "T1", "session": "ses_test", "path": "E"}, paths)
if not handover.get("ok") or handover.get("state") != "incoming":
    fail("handover")
else:
    ok("handover")

dup = session_engine.call("handover", {"task_id": "T1"}, paths)
if dup.get("code") != "duplicate":
    fail("handover duplicate")
else:
    ok("handover duplicate")

acked = session_engine.call("ack", {"task_id": "T1", "note": "test"}, paths)
if not acked.get("ok") or not (acked.get("task") or {}).get("ack") or acked.get("state") != "archive":
    fail("ack")
else:
    ok("ack")

second_ack = session_engine.call("ack", {"task_id": "T1"}, paths)
if not second_ack.get("ok") or not second_ack.get("duplicate"):
    fail("ack duplicate")
else:
    ok("ack duplicate")

session_engine.noga.measure = lambda sid, kr=None, reg=None, db=None: {"ok": True, "session_id": sid, "status": "OK_FROM_BOARD", "pct": 12.0}
measure = session_engine.call("measure", {"session": "ses_test"}, paths)
if not measure.get("ok") or measure.get("pct") != 12.0:
    fail("measure runner")
else:
    ok("measure runner")

health = self_diag.health(paths, processes=[1001])
if not health.get("ok"):
    fail("health direct")
else:
    ok("health direct")

out = io.StringIO()
result = session_cli.run(["status", "--json", "--processes", "1001"], out, paths)
if not parse_json_text(result).get("ok"):
    fail("cli status")
else:
    ok("cli status")
out = io.StringIO()
result = session_cli.run(["health", "--json", "--processes", "1001"], out, paths)
if not parse_json_text(result).get("ok"):
    fail("cli health")
else:
    ok("cli health")
out = io.StringIO()
result = session_cli.run(["handover", "--json", "--task-id", "TCLI", "--path", "X"], out, paths)
if not parse_json_text(result).get("ok"):
    fail("cli handover")
else:
    out2 = io.StringIO()
    result = session_cli.run(["ack", "--json", "--task-id", "TCLI"], out2, paths)
    if not parse_json_text(result).get("ok"):
        fail("cli ack")
    else:
        ok("cli ack")

api = session_api.build_api(base_dir=paths["base"])
res = api.exec({"cmd": "ping"})
if not res.get("ok") or res.get("name") != "session_manager":
    fail("file api ping")
else:
    ok("file api ping")
cmd_file = os.path.join(paths["base"], "in", "cmd1.json")
json.dump({"cmd": "status", "paths": paths, "processes": [1001]}, open(cmd_file, "w", encoding="utf-8"), ensure_ascii=False)
api.poll_once()
out_file = os.path.join(paths["base"], "out", "cmd1.json")
if not os.path.exists(out_file):
    fail("file api out")
else:
    answer = json.load(open(out_file, encoding="utf-8"))
    if not answer.get("ok") or answer.get("lock", {}).get("pid") != 1001:
        fail("file api status")
    else:
        ok("file api status")

self_diag.health = lambda p=None, processes=None: {"ok": True, "issues": []}
routes_sessions._self_diag = lambda: self_diag
h = FakeHandler()
if not routes_sessions.handle_get(h, "/api/sessions/health", {}):
    fail("route sessions health")
elif not (h.body or {}).get("ok"):
    fail("route sessions body")
else:
    ok("route sessions health")

print("провалов:", len(fails))
sys.exit(1 if fails else 0)
