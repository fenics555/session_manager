import csv
import datetime
import json
import os
import subprocess
import sys
import time

from paths import ESTAFETA_DIR

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(HERE, "core")
if CORE not in sys.path:
    sys.path.insert(0, CORE)

import providers

CREATE = getattr(subprocess, "CREATE_NO_WINDOW", 0)

def default_paths():
    tool = {}
    try:
        tool = json.load(open(os.path.join(HERE, "tool.json"), encoding="utf-8"))
    except Exception:
        pass
    raw = {i.get("name"): i.get("default") for i in (tool.get("inputs") or [])}
    env_map = {
        "key_rule": "SESSION_MANAGER_KEY_RULE",
        "registry": "SESSION_MANAGER_REGISTRY",
        "lock": "SESSION_MANAGER_LOCK",
        "queue": "SESSION_MANAGER_QUEUE",
    }
    p = {
        "key_rule": raw.get("key_rule") or os.path.join(HERE, "config", "key_rule.json"),
        "registry": raw.get("registry") or os.environ.get("SESSION_MANAGER_REGISTRY"),
        "lock": raw.get("lock") or os.environ.get("SESSION_MANAGER_LOCK"),
        "queue": raw.get("queue") or os.environ.get("SESSION_MANAGER_QUEUE") or os.path.join(HERE, "queue"),
        "autohandover": tool.get("settings") or os.path.join(HERE, "config", "autohandover.json"),
        "tool": os.path.join(HERE, "tool.json"),
        "base": os.path.join(HERE, "api"),
        "estafeta_dir": os.environ.get("SESSION_MANAGER_ESTAFETAS") or str(ESTAFETA_DIR),
    }
    for key, name in env_map.items():
        if os.environ.get(name):
            p[key] = os.environ[name]
    for key in ("key_rule", "registry", "lock", "queue", "autohandover"):
        val = p.get(key)
        if val:
            p[key] = os.path.abspath(val if os.path.isabs(val) else os.path.join(HERE, val))
    p["base"] = os.path.abspath(p["base"])
    return p

def read_json(path, default=None):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default

def parse_ts(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.datetime.strptime(s, fmt).timestamp()
        except ValueError:
            pass
    try:
        return float(s)
    except Exception:
        return None

def read_lock(path):
    if not path or not os.path.exists(path):
        return None
    try:
        raw = open(path, encoding="utf-8").read().strip()
    except Exception:
        return None
    try:
        val = json.loads(raw)
        return int(val.get("pid") or 0)
    except Exception:
        try:
            return int(raw)
        except Exception:
            return None

def pid_is_loop_watch_image(pid):
    try:
        import ctypes
        from ctypes import wintypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if not ctypes.windll.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return False
            exe = buf.value.lower()
            return os.path.basename(exe) in ("python.exe", "pythonw.exe", "py.exe", "python3.exe") or "loop_watch" in exe
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
    except Exception:
        return False

def loop_watch_pids():
    try:
        import psutil
        out = []
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                cmd = " ".join(proc.info.get("cmdline") or [])
                if "loop_watch.py" in cmd:
                    out.append(int(proc.info["pid"]))
            except Exception:
                pass
        return sorted(set(out))
    except Exception:
        pass
    try:
        out = subprocess.run(
            ["wmic", "process", "get", "ProcessId,CommandLine"],
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=CREATE,
        ).stdout
        pids = []
        for row in csv.DictReader(out.splitlines()):
            pid = row.get("ProcessId") or row.get("processid") or row.get("PROCESSID")
            cmd = row.get("CommandLine") or row.get("commandline") or row.get("COMMANDLINE") or ""
            if str(pid).isdigit() and "loop_watch.py" in cmd:
                pids.append(int(pid))
        return sorted(set(pids))
    except Exception:
        return []

def health(paths=None, processes=None):
    paths = paths or default_paths()
    checks = {}
    issues = []

    def add(name, ok, value, warn=False):
        checks[name] = {"ok": bool(ok), "value": value}
        if not ok or warn:
            issues.append(name)

    pids = processes if processes is not None else loop_watch_pids()
    lock_pid = read_lock(paths.get("lock"))
    add("lock_owner", lock_pid and lock_pid in pids, {"lock": paths.get("lock"), "pid": lock_pid, "pids": pids})
    add("duplicate_processes", pids == [lock_pid], {"pids": pids})

    reg = read_json(paths.get("registry"), {})
    kr = read_json(paths.get("key_rule"), {})
    canon = kr.get("canonicalization") or kr or {}
    regcfg = kr.get("registry") or {}
    fields = canon.get("fields") or regcfg.get("fields") or kr.get("fields") or []
    statuses = regcfg.get("entry_status_values") or canon.get("statuses") or regcfg.get("statuses") or kr.get("statuses") or []
    entries = reg.get("entries") or []
    bad = []
    if reg.get("writer") != "loop_watch (mono-writer)":
        bad.append("writer")
    if not reg.get("written_at"):
        bad.append("written_at")
    for e in entries:
        missing = [f for f in fields if f not in e]
        if missing:
            bad.append("%s:missing:%s" % (e.get("sid"), ",".join(missing)))
        if e.get("status") not in statuses:
            bad.append("%s:status:%s" % (e.get("sid"), e.get("status")))
    add("registry", not bad, {"entries": len(entries), "bad": bad})

    bands = kr.get("bands") or {}
    ge = bands.get("ge_262144") or {}
    le = bands.get("le_131072") or {}
    ok_t = bool(ge) and ge.get("downshift") and ge.get("handover") and ge.get("stop") and ge.get("compress") \
        and ge.get("downshift") < ge.get("handover") < ge.get("stop") < ge.get("compress")
    add("thresholds", ok_t, {"ge_262144": ge, "le_131072": le})

    cfg = read_json(paths.get("autohandover"), {})
    exe = cfg.get("cli") or ""
    add("kilo_exe", bool(exe) and os.path.isfile(exe), {"path": exe, "exists": os.path.isfile(exe) if exe else False})

    try:
        prov = providers.get_provider(cfg=cfg, paths=paths)
        add("provider", True, {"auto": True, "name": prov.name, "available": bool(prov.available())})
    except Exception as exc:  # noqa: BLE001
        add("provider", True, {"auto": True, "error": str(exc)})

    queue_root = paths.get("queue") or ""
    incoming = os.path.join(queue_root, "incoming")
    error = os.path.join(queue_root, "error")
    flag = os.path.join(queue_root, "dead_letter.flag")
    stuck = []
    malformed = []
    max_age = 0
    incoming_count = 0
    if os.path.isdir(incoming):
        for name in os.listdir(incoming):
            if not name.endswith(".json"):
                continue
            incoming_count += 1
            path = os.path.join(incoming, name)
            age = time.time() - os.path.getmtime(path)
            max_age = max(max_age, age)
            if age > 60:
                stuck.append(name)
            try:
                json.load(open(path, encoding="utf-8"))
            except Exception:
                malformed.append(name)
    error_count = len([n for n in (os.listdir(error) if os.path.isdir(error) else []) if n.endswith(".json")])
    dead_flag = os.path.exists(flag)
    add("queue", not stuck and not malformed and error_count == 0 and not dead_flag, {
        "incoming": incoming_count,
        "stuck": stuck,
        "max_age_s": round(max_age, 1),
        "malformed": malformed,
        "error_count": error_count,
        "dead_flag": dead_flag,
    })
    return {"ok": not issues, "paths": paths, "checks": checks, "issues": sorted(issues)}

if __name__ == "__main__":
    print(json.dumps(health(), ensure_ascii=False, indent=2))
