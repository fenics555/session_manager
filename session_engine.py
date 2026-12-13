import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(HERE, "core")
if CORE not in sys.path:
    sys.path.insert(0, CORE)

import self_diag
import noga
import claim_queue as cq

VERSION = "V1"

def default_paths():
    return self_diag.default_paths()

def maxgen(paths=None):
    cfg = self_diag.read_json((paths or default_paths()).get("autohandover"), {})
    return int(cfg.get("max_generations") or getattr(cq, "MAX_GENERATIONS", 3))

def entries(reg, default=None):
    if isinstance(reg, dict):
        return reg.get("entries") or default or []
    return reg or default or []

def _write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False)

def status(params=None, paths=None):
    params = params or {}
    paths = paths or default_paths()
    reg = self_diag.read_json(paths.get("registry"), {})
    reg_entries = entries(reg, [])
    pids = params.get("processes") or self_diag.loop_watch_pids()
    lock_pid = self_diag.read_lock(paths.get("lock"))
    active = active24 = total = 0
    now = time.time()
    for e in reg_entries:
        total += 1
        if e.get("status") == "active":
            active += 1
            seen = self_diag.parse_ts(e.get("last_seen") or e.get("measured_at") or e.get("created_at"))
            if seen is not None and now - seen <= 86400:
                active24 += 1
    return {
        "ok": bool(lock_pid) and lock_pid in pids,
        "lock": {"path": paths.get("lock"), "pid": lock_pid, "alive": bool(lock_pid) and lock_pid in pids},
        "processes": pids,
        "registry_writer": reg.get("writer"),
        "registry_written_at": reg.get("written_at"),
        "entries": {"total": total, "active": active, "active24": active24},
    }

def list_entries(params=None, paths=None):
    params = params or {}
    paths = paths or default_paths()
    reg = self_diag.read_json(paths.get("registry"), {})
    reg_entries = entries(reg, [])
    filt = params.get("filter") or "active24"
    now = time.time()
    out = []
    for e in reg_entries:
        if filt == "all" or (filt == "active" and e.get("status") == "active"):
            out.append(e)
        elif filt == "active24" and e.get("status") == "active":
            seen = self_diag.parse_ts(e.get("last_seen") or e.get("measured_at") or e.get("created_at"))
            if seen is not None and now - seen <= 86400:
                out.append(e)
    return {"ok": True, "filter": filt, "count": len(out), "items": out}

def measure(params=None, paths=None, runner=None):
    params = params or {}
    paths = paths or default_paths()
    sid = params.get("session") or params.get("session_id") or os.environ.get("SESSION_ID")
    if runner:
        return runner(sid, params, paths)
    try:
        return noga.measure(sid, paths.get("key_rule"), paths.get("registry"), paths.get("db"), hint=params.get("hint"))
    except TypeError:
        try:
            return noga.measure(sid, paths.get("key_rule"), paths.get("registry"), paths.get("db"))
        except Exception as exc:
            return {"ok": False, "session_id": sid, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "session_id": sid, "error": str(exc)}

def peek(task_id, paths=None):
    paths = paths or default_paths()
    root = paths.get("queue")
    for state in ("incoming", "processing", "archive", "error"):
        path = os.path.join(root, state, task_id + ".json")
        if os.path.exists(path):
            task = self_diag.read_json(path, {})
            task["_state"] = state
            task["_path"] = path
            return task
    return None

def claim(task_id, paths=None, max_gen=None):
    paths = paths or default_paths()
    root = paths.get("queue")
    limit = int(max_gen or maxgen(paths))
    src = os.path.join(root, "incoming", task_id + ".json")
    if not os.path.exists(src):
        return None
    task = self_diag.read_json(src, {})
    if int(task.get("generation") or 1) > limit:
        dst = os.path.join(root, "error", task_id + ".json")
        try:
            os.rename(src, dst)
        except OSError:
            return None
        flag = os.path.join(root, "dead_letter.flag")
        if not os.path.exists(flag):
            os.makedirs(os.path.dirname(flag), exist_ok=True)
            open(flag, "a", encoding="utf-8").close()
        return None
    dst = os.path.join(root, "processing", task_id + ".json")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        os.rename(src, dst)
        return dst
    except OSError:
        return None

def handover(params=None, paths=None):
    params = params or {}
    paths = paths or default_paths()
    task_id = params.get("task_id") or params.get("id")
    if not task_id:
        return {"ok": False, "error": "нет task_id"}
    task = {
        "task_id": task_id,
        "session_id": params.get("session") or params.get("session_id") or os.environ.get("SESSION_ID"),
        "path": params.get("path") or params.get("file"),
        "generation": int(params.get("generation") or 1),
        "status": "new",
        "ack": False,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    incoming = os.path.join(paths["queue"], "incoming")
    path = os.path.join(incoming, task_id + ".json")
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(task, f, ensure_ascii=False)
        return {"ok": True, "state": "incoming", "path": path, "task": task}
    except FileExistsError:
        return {"ok": False, "code": "duplicate", "existing": peek(task_id, paths)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

def ack(params=None, paths=None):
    params = params or {}
    paths = paths or default_paths()
    task_id = params.get("task_id") or params.get("id")
    if not task_id:
        return {"ok": False, "error": "нет task_id"}
    task = peek(task_id, paths)
    if not task:
        return {"ok": False, "error": "задача не найдена"}
    state = task.get("_state")
    if state == "archive":
        return {"ok": True, "state": "archive", "duplicate": bool(task.get("ack")), "task": task}
    if state == "error":
        return {"ok": False, "state": "error", "error": "dead-letter"}
    if state == "incoming":
        path = claim(task_id, paths)
        if not path:
            return {"ok": False, "state": "incoming", "error": "claim не выполнен"}
        task = self_diag.read_json(path, {})
    else:
        path = task.get("_path")
        task = self_diag.read_json(path, {})
    task["ack"] = True
    task["acked_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    task["note"] = params.get("note") or ""
    _write_json(path, task)
    archive = os.path.join(paths["queue"], "archive", os.path.basename(path))
    os.rename(path, archive)
    task["_state"] = "archive"
    task["_path"] = archive
    return {"ok": True, "state": "archive", "path": archive, "task": task}

def call(cmd, params=None, paths=None, runner=None):
    cmd = str(cmd or "").lower()
    if cmd == "status":
        return status(params, paths, )
    if cmd == "list":
        return list_entries(params, paths)
    if cmd == "measure":
        return measure(params, paths, runner)
    if cmd == "handover":
        return handover(params, paths)
    if cmd == "ack":
        return ack(params, paths)
    if cmd == "health":
        return self_diag.health(paths, params.get("processes"))
    return {"ok": False, "cmd": cmd, "error": "неизвестная команда"}

def format_text(cmd, result, paths=None):
    cmd = str(cmd or "").lower()
    lines = []
    if cmd == "status":
        lines.append("lock_pid=%s alive=%s processes=%s" % (
            result.get("lock", {}).get("pid"), result.get("lock", {}).get("alive"), result.get("processes")
        ))
        e = result.get("entries") or {}
        lines.append("entries: active24=%s active=%s all=%s" % (e.get("active24"), e.get("active"), e.get("total")))
    elif cmd == "list":
        lines.append("filter=%s count=%s" % (result.get("filter"), result.get("count")))
        for item in result.get("items") or []:
            lines.append("%s %s %s %s" % (item.get("sid"), item.get("status"), item.get("canon"), item.get("pct")))
    elif cmd == "measure":
        lines.append("session=%s status=%s pct=%s src=%s" % (
            result.get("session_id"), result.get("status"), result.get("pct"), result.get("src")
        ))
    elif cmd == "handover":
        lines.append("handover ok=%s state=%s path=%s" % (result.get("ok"), result.get("state"), result.get("path")))
    elif cmd == "ack":
        lines.append("ack ok=%s state=%s path=%s" % (result.get("ok"), result.get("state"), result.get("path")))
    elif cmd == "health":
        lines.append("health ok=%s issues=%s" % (result.get("ok"), ",".join(result.get("issues") or [])))
    else:
        lines.append(json.dumps(result, ensure_ascii=False))
    return "\n".join(lines)
