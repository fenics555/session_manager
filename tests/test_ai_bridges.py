import io
import json
import os
import sys
import time

HOME = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CORE = os.path.join(HOME, "core")
for p in (HOME, CORE):
    if p not in sys.path:
        sys.path.insert(0, p)

import self_diag
import session_engine
import session_api
import session_cli
import packet as packet_mod
import breaker

TEST = r"D:\AI\PROBA\sm_ai_bridges"
os.makedirs(TEST, exist_ok=True)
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

paths = {
    "key_rule": os.path.join(TEST, "key_rule.json"),
    "registry": os.path.join(TEST, "sessions_registry.json"),
    "lock": os.path.join(TEST, "loop_watch.lock"),
    "autohandover": os.path.join(TEST, "autohandover.json"),
    "queue": os.path.join(TEST, "queue"),
    "estafeta_dir": os.path.join(TEST, "estafetas"),
    "base": os.path.join(TEST, "api"),
}
json.dump({"canonicalization": {"steps": ["NFKC", "casefold", "NFC"], "join": "-", "marker": "INSTANCE:",
                                "token_min_len": 2, "first_tokens": 3, "max_len": 64},
           "bands": {"ge_262144": {"green_max": 45, "downshift": 82, "stop": 90}}},
          open(paths["key_rule"], "w", encoding="utf-8"), ensure_ascii=False)
json.dump({"provider": "auto"}, open(paths["autohandover"], "w", encoding="utf-8"), ensure_ascii=False)
json.dump({"writer": "loop_watch (mono-writer)", "written_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "entries": []}, open(paths["registry"], "w", encoding="utf-8"), ensure_ascii=False)
for state in ("incoming", "processing", "archive", "error"):
    d = os.path.join(paths["queue"], state)
    os.makedirs(d, exist_ok=True)
    for f in os.listdir(d):
        os.remove(os.path.join(d, f))
for junk in ("breaker.json", "breaker_notice.log", "dead_letter.flag"):
    jp = os.path.join(paths["queue"], junk)
    if os.path.isfile(jp):
        os.remove(jp)
os.makedirs(paths["estafeta_dir"], exist_ok=True)
for f in os.listdir(paths["estafeta_dir"]):
    if os.path.isfile(os.path.join(paths["estafeta_dir"], f)):
        os.remove(os.path.join(paths["estafeta_dir"], f))
os.makedirs(paths["base"], exist_ok=True)
for f in os.listdir(paths["base"]):
    fp = os.path.join(paths["base"], f)
    if os.path.isfile(fp):
        os.remove(fp)

# --- measure: zone / steps_left / provider через машинный мост ---
runner = lambda sid, params, p: {"ok": True, "session_id": sid, "pct": 85.0, "den": 262144}
result = session_engine.call("measure", {"session": "ses_test"}, paths, runner=runner)
if not result.get("ok") or result.get("pct") != 85.0 or result.get("provider") != "auto":
    fail("measure: pct/provider: %s" % result)
else:
    ok("measure: pct/provider")
if result.get("zone") != "ОРАНЖЕВАЯ" or "steps_left" not in result:
    fail("measure: zone/steps_left: %s" % result)
else:
    ok("measure: zone/steps_left")

# --- handover_emit: 11 разделов + ACK в queue\incoming ---
emit = session_engine.call("handover_emit", {
    "title": "мосты ИИ", "goal": "проверка машинных команд", "steps": ["шаг один", "шаг два"],
    "session": "ses_test",
}, paths)
if not emit.get("ok") or emit.get("missing"):
    fail("handover_emit: validate: %s" % emit)
else:
    ok("handover_emit: 11 разделов")
estafeta = emit.get("estafeta")
if not estafeta or not os.path.isfile(estafeta):
    fail("handover_emit: файл эстафеты")
else:
    pkt = packet_mod.load(estafeta)
    if len([s for s in pkt.get("sections") or [] if s.get("key")]) != 11:
        fail("handover_emit: разделов %d" % len(pkt.get("sections") or []))
    else:
        ok("handover_emit: файл на диске, round-trip")
incoming = os.path.join(paths["queue"], "incoming")
files = [f for f in os.listdir(incoming) if f.endswith(".json")]
if not files:
    fail("handover_emit: ACK в incoming")
else:
    t = json.load(open(os.path.join(incoming, files[0]), encoding="utf-8"))
    if not t.get("ack") or t.get("source") != "handover_emit":
        fail("handover_emit: ACK-флаг: %s" % t)
    else:
        ok("handover_emit: ACK в incoming")
emit2 = session_engine.call("handover_emit", {"title": "мосты ИИ", "goal": "проверка машинных команд",
                                              "steps": ["шаг три"]}, paths)
if not emit2.get("ok") or os.path.basename(emit2.get("estafeta") or "") != os.path.basename(estafeta or ""):
    fail("handover_emit: обновление в месте (копия)")
else:
    pkt2 = packet_mod.load(emit2["estafeta"])
    checked, unchecked = packet_mod.counts(pkt2)
    if unchecked != 3:
        fail("handover_emit: чек-лист после обновления: %s" % unchecked)
    else:
        ok("handover_emit: обновление в месте, чек-лист растёт")
if len(os.listdir(paths["estafeta_dir"])) != 1:
    fail("handover_emit: лишние файлы эстафеты")
else:
    ok("handover_emit: один файл на тему")

bc = session_engine.call("breaker_check", {}, paths)
if bc.get("state") != breaker.CLOSED or (bc.get("queue") or {}).get("in") != 1:
    fail("breaker_check: CLOSED + очередь: %s" % bc)
else:
    ok("breaker_check: CLOSED + очередь")

# --- ralph_trigger: фоновый запуск на эстафету (dry без живого LLM) ---
trig = session_engine.ralph_trigger({"path": estafeta, "max_legs": 3}, paths, runner=True)
if not trig.get("ok") or "ralph_runner.py" not in " ".join(trig.get("cmd") or []) or trig.get("state") != breaker.CLOSED:
    fail("ralph_trigger: dry-команда при CLOSED: %s" % trig)
else:
    ok("ralph_trigger: dry-команда при CLOSED")
state = breaker.load(breaker.state_path(paths["queue"]))
state, d1 = breaker.update(state, 1, False, "errX")
state, d2 = breaker.update(state, 2, False, "errX")
if not d2.get("halt") or state.get("state") != breaker.OPEN:
    fail("breaker_check: переход в OPEN: %s" % state)
else:
    breaker.save(state, breaker.state_path(paths["queue"]))
    bc2 = session_engine.call("breaker_check", {}, paths)
    if bc2.get("state") != breaker.OPEN or bc2.get("generation") != 2:
        fail("breaker_check: OPEN по состоянию: %s" % bc2)
    else:
        ok("breaker_check: OPEN по состоянию")
    gate = session_engine.ralph_trigger({"path": estafeta}, paths, runner=True)
    if gate.get("ok") or gate.get("state") != breaker.OPEN:
        fail("ralph_trigger: запрет при OPEN: %s" % gate)
    else:
        ok("ralph_trigger: запрет запуска при OPEN")
    trig_force = session_engine.ralph_trigger({"path": estafeta, "force": True}, paths, runner=True)
    if not trig_force.get("ok") or trig_force.get("state") != breaker.OPEN:
        fail("ralph_trigger: force через OPEN: %s" % trig_force)
    else:
        ok("ralph_trigger: force через OPEN разрешён")
    missing = session_engine.call("ralph_trigger", {"path": os.path.join(TEST, "net.md")}, paths, runner=True)
    if missing.get("ok"):
        fail("ralph_trigger: несуществующий файл")
    else:
        ok("ralph_trigger: отказ на отсутствующем файле")

# --- файловый API: api\in -> api\out (breaker_check) ---
api = session_api.build_api(base_dir=paths["base"])
cmd_file = os.path.join(paths["base"], "in", "cmd1.json")
json.dump({"cmd": "breaker_check", "paths": paths}, open(cmd_file, "w", encoding="utf-8"), ensure_ascii=False)
api.poll_once()
answer_file = os.path.join(paths["base"], "out", "cmd1.json")
if not os.path.isfile(answer_file):
    fail("api breaker_check: ответ")
else:
    ans = json.load(open(answer_file, encoding="utf-8"))
    if not ans.get("ok") or ans.get("state") != breaker.OPEN:
        fail("api breaker_check: %s" % ans)
    else:
        ok("api breaker_check: api\\in -> api\\out")

# --- CLI (машина-нога) ---
out = io.StringIO()
res = session_cli.run(["handover_emit", "--json", "--title", "CLI тест", "--goal", "g",
                       "--steps", "шаг A;шаг B"], out, paths)
r = parse_json_text(res)
if not r.get("ok") or not r.get("estafeta"):
    fail("cli handover_emit: %s" % r)
else:
    ok("cli handover_emit")
out = io.StringIO()
res = session_cli.run(["breaker_check", "--json"], out, paths)
r = parse_json_text(res)
if not r.get("ok") or r.get("state") != breaker.OPEN:
    fail("cli breaker_check: %s" % r)
else:
    ok("cli breaker_check")

# --- контракты self_diag.health (провайдер-проверка присутствует) ---
health = self_diag.health(paths, processes=[])
if "provider" not in health.get("checks", {}):
    fail("self_diag: health.provider отсутствует")
else:
    ok("self_diag: health.provider")

print("провалов:", len(fails))
sys.exit(1 if fails else 0)
