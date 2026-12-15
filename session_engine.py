import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(HERE, "core")
if CORE not in sys.path:
    sys.path.insert(0, CORE)

import self_diag
import noga
import claim_queue as cq
import guards
import packet as packet_mod
import breaker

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

def enrich_measure(result, paths=None):
    if not isinstance(result, dict):
        return result
    kr = self_diag.read_json((paths or default_paths()).get("key_rule"), {})
    bands = kr.get("bands") or {}
    band = result.get("band") or {}
    if not band and result.get("den"):
        den = int(result.get("den") or 0)
        band = bands.get("ge_262144") if den >= 262144 else bands.get("le_131072")
    pct = float(result.get("pct") or 0)
    result.setdefault("zone", guards.zone(pct, band))
    forecast = result.get("forecast") or {}
    result.setdefault("steps_left", forecast.get("steps_to_stop"))
    result.setdefault("provider", result.get("provider") or "auto")
    return result


def handover_emit(params=None, paths=None):
    params = params or {}
    paths = paths or default_paths()
    kr = self_diag.read_json(paths.get("key_rule"), {})
    estafeta_dir = paths.get("estafeta_dir") or r"D:\AI\ЭСТАФЕТЫ"
    title = params.get("title") or ""
    goal = params.get("goal") or params.get("note") or ""
    steps = params.get("steps")
    if isinstance(steps, str):
        steps = [s.strip() for s in steps.split(";") if s.strip()]
    steps = list(steps or [])
    mode = params.get("mode") or "ПОШАГОВО"
    session = params.get("session") or params.get("session_id") or os.environ.get("SESSION_ID")
    path = params.get("path")
    if not path:
        if not title:
            return {"ok": False, "error": "нет title или path"}
        _, canon, _ = noga._canonical_hint(title, kr)
        path = os.path.join(estafeta_dir, "ESTAFETA_%s.md" % (canon or "без-названия"))
    path = os.path.abspath(path)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError:
        pass
    if os.path.exists(path):
        pkt = packet_mod.load(path)
        for key, text in (params.get("sections") or {}).items():
            if not packet_mod.set_section_text(pkt, key, text):
                packet_mod.add_line(pkt, key, text)
        for step in steps:
            packet_mod.add_line(pkt, "plan", "[ ] %s" % step)
    else:
        pkt = packet_mod.new_packet(title or goal or "эстафета", goal, steps, session=session, mode=mode)
        for key, text in (params.get("sections") or {}).items():
            packet_mod.set_section_text(pkt, key, text)
    missing = packet_mod.validate(pkt)
    saved = packet_mod.save(path, pkt)
    task_id = params.get("task_id") or params.get("id") or noga._canonical_hint(title or goal, kr)[1] or "handover_emit"
    incoming = os.path.join(paths["queue"], "incoming")
    os.makedirs(incoming, exist_ok=True)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    task = {
        "task_id": task_id,
        "session_id": session,
        "path": saved,
        "generation": int(params.get("generation") or 1),
        "status": "new",
        "ack": True,
        "acked_at": now,
        "note": params.get("note") or "",
        "source": "handover_emit",
        "created_at": now,
    }
    tpath = os.path.join(incoming, task_id + ".json")
    try:
        fd = os.open(tpath, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(task, f, ensure_ascii=False)
    except FileExistsError:
        existing = self_diag.read_json(tpath, {})
        existing["ack"] = True
        existing["acked_at"] = now
        _write_json(tpath, existing)
        task = existing
    checked, unchecked = packet_mod.counts(pkt)
    return {"ok": not missing, "estafeta": saved, "sections": 11, "missing": missing,
            "checked": checked, "unchecked": unchecked, "task_id": task_id,
            "ack": {"state": "incoming", "path": tpath, "task": task}}


def ralph_trigger(params=None, paths=None, runner=None):
    params = params or {}
    paths = paths or default_paths()
    estafeta = params.get("path") or params.get("estafeta")
    if not estafeta:
        return {"ok": False, "error": "нет path (PLAN_*.md / ESTAFETA_*.md)"}
    estafeta = os.path.abspath(estafeta)
    if not os.path.isfile(estafeta):
        return {"ok": False, "error": "файл не найден: %s" % estafeta}
    queue_root = paths.get("queue")
    state, halted = breaker.gate(breaker.load(breaker.state_path(queue_root)), queue_root)
    if halted and not params.get("force"):
        return {"ok": False, "state": state.get("state"), "error": "circuit open: %s" % state.get("last_reason")}
    cmd = [sys.executable, "-X", "utf8", os.path.join(HERE, "core", "ralph_runner.py"),
           "--estafeta", estafeta, "--max-legs", str(int(params.get("max_legs") or 10))]
    if params.get("hidden", True):
        cmd.append("--hidden")
    if runner:
        return {"ok": True, "cmd": cmd, "state": state.get("state"), "dry_run": True, "estafeta": estafeta}
    create = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(cmd, cwd=HERE, creationflags=create)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "cmd": cmd, "error": str(exc)}
    return {"ok": True, "pid": proc.pid, "cmd": cmd, "state": state.get("state"), "estafeta": estafeta}


def breaker_check(params=None, paths=None):
    params = params or {}
    paths = paths or default_paths()
    queue_root = paths.get("queue")
    state, _ = breaker.gate(breaker.load(breaker.state_path(queue_root)), queue_root)
    return {"ok": True, "state": state.get("state"), "generation": state.get("generation"),
            "no_progress": state.get("no_progress"), "same_error": state.get("same_error"),
            "last_error": state.get("last_error"), "last_reason": state.get("last_reason"),
            "cooldown_sec": breaker.COOLDOWN_SEC, "opened_at": state.get("opened_at"),
            "queue": noga._queue_counts(queue_root),
            "notice": os.path.exists(breaker.notice_path(queue_root)),
            "line": breaker.status_line(state)}


def call(cmd, params=None, paths=None, runner=None):
    cmd = str(cmd or "").lower()
    if cmd == "status":
        return status(params, paths, )
    if cmd == "list":
        return list_entries(params, paths)
    if cmd == "measure":
        return enrich_measure(measure(params, paths, runner), paths)
    if cmd == "handover":
        return handover(params, paths)
    if cmd == "ack":
        return ack(params, paths)
    if cmd == "handover_emit":
        return handover_emit(params, paths)
    if cmd == "ralph_trigger":
        return ralph_trigger(params, paths, runner)
    if cmd == "breaker_check":
        return breaker_check(params, paths)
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
