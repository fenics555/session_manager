import hashlib
import json
import os
import sys
import threading
import time
import traceback

import session_engine

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_BASE = os.path.join(HERE, "api")

class CommandError(Exception):
    def __init__(self, msg, code="bad_request"):
        super().__init__(msg)
        self.code = code

class AgentApi:
    def __init__(self, name="session_manager", version="V1", base_dir=None, poll=0.02, log=None, keep_out=200, idle_max=0.5):
        self.name = name
        self.version = version
        self.base = base_dir or DEFAULT_BASE
        self.din = os.path.join(self.base, "in")
        self.dout = os.path.join(self.base, "out")
        self.poll = float(poll)
        self.idle_max = float(idle_max)
        self._log_fn = log
        self._cmds = {}
        self._stop = False
        self._thread = None
        self._seq = 0
        self._lock = threading.Lock()
        self._idem = {}
        self.idem_ttl = 86400
        self._journal = os.path.join(self.dout, "_api_journal.log")
        self.keep_out = int(keep_out or 200)
        self._last_purge = 0.0
        self._ensure_dirs()

    def _ensure_dirs(self):
        try:
            os.makedirs(self.din, exist_ok=True)
            os.makedirs(self.dout, exist_ok=True)
        except OSError:
            pass

    def _log(self, text, kind="info"):
        line = "%s %s %s" % (time.strftime("%H:%M:%S"), kind, text)
        try:
            with open(self._journal, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError as exc:
            print("session_api ERROR журнал: %s" % exc, file=sys.stderr, flush=True)
        if self._log_fn:
            try:
                self._log_fn(line)
            except Exception:
                pass

    def add(self, cmd, fn, doc="", read=True, meta=None):
        self._cmds[str(cmd)] = {"fn": fn, "doc": doc, "read": bool(read), "meta": meta or {}}
        return self

    def schema(self):
        out = []
        for cmd in sorted(self._cmds):
            c = self._cmds[cmd]
            out.append({"cmd": cmd, "doc": c["doc"], "write": not c["read"], "params": c["meta"]})
        return out

    def _params_hash(self, params):
        body = {k: v for k, v in (params or {}).items() if k != "idem_key"}
        raw = json.dumps(body, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _idem_begin(self, idem_key, params):
        """Эталон V3 §5: lookup идемпотентности — строго под with self._lock.

        (None, None) — нет записи, помечено in_flight -> исполняем;
        (1003, msg)  — params mismatch или in_flight конфликт;
        ('hit', res) — done -> вернуть сохранённый ответ;
        ('failed', error) — вернуть сохранённую ошибку."""
        h = self._params_hash(params)
        now = time.time()
        with self._lock:
            stale = [k for k, v in self._idem.items() if now - v.get("start", now) > self.idem_ttl]
            for k in stale:
                self._idem.pop(k, None)
            ent = self._idem.get(idem_key)
            if ent is None:
                self._idem[idem_key] = {"state": "in_flight", "params_hash": h, "result": None,
                                        "error": None, "start": now, "end": None}
                return (None, None)
            if ent.get("params_hash") != h:
                return (1003, "idem params mismatch")
            state = ent.get("state")
            if state == "in_flight":
                return (1003, "idem in-flight conflict")
            if state == "done":
                return ("hit", ent.get("result"))
            return ("failed", ent.get("error"))

    def _idem_finish(self, idem_key, ok, result=None, error=None):
        """Эталон V3 §5: store идемпотентности — строго под with self._lock."""
        now = time.time()
        with self._lock:
            ent = self._idem.get(idem_key)
            if ent is None:
                return
            ent["state"] = "done" if ok else "failed"
            ent["result"] = dict(result) if isinstance(result, dict) else result
            ent["error"] = None if ok else str(error)
            ent["end"] = now

    def _trace_id(self, act, cmd):
        with self._lock:
            self._seq += 1
        raw = "%s|%s|%d" % (act, json.dumps(cmd, sort_keys=True, default=str), self._seq)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]

    def start(self):
        if self._thread and self._thread.is_alive():
            return self
        self._ensure_dirs()
        self._stop = False
        self._thread = threading.Thread(target=self._loop, name="session_api", daemon=True)
        self._thread.start()
        self._log("api start: %s %s in=%s" % (self.name, self.version, self.din))
        return self

    def stop(self):
        self._stop = True
        self._log("api stop: %s" % self.name)

    def _loop(self):
        idle = self.poll
        while not self._stop:
            try:
                if time.time() - self._last_purge > 60:
                    self._last_purge = time.time()
                    self._purge_stale_in()
                got = self.poll_once()
            except Exception as exc:
                self._log("LOOP ERR %s: %s" % (type(exc).__name__, exc), "err")
                got = []
            idle = self.poll if got else min(self.idle_max, idle * 1.5) if idle > self.poll else self.poll
            time.sleep(idle)

    def poll_once(self):
        results = []
        if not os.path.isdir(self.din):
            return results
        for name in sorted(os.listdir(self.din)):
            if not name.endswith(".json"):
                continue
            src = os.path.join(self.din, name)
            busy = os.path.join(self.din, name + ".busy")
            try:
                fd = os.open(busy, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
            except OSError:
                continue
            try:
                os.replace(src, busy)
            except OSError:
                try:
                    os.remove(busy)
                except OSError:
                    pass
                continue
            try:
                with open(busy, encoding="utf-8") as fh:
                    cmd = json.load(fh)
            except Exception as exc:
                self._answer(name, {"ok": False, "cmd": None, "error": "json: %s" % exc})
                try:
                    os.replace(busy, src + ".bad")
                except OSError:
                    pass
                continue
            res = self.exec(cmd)
            self._answer(name, res)
            results.append(res)
            try:
                os.remove(busy)
            except OSError:
                pass
        return results

    def exec(self, cmd):
        act = str((cmd or {}).get("cmd") or "").lower()
        if not act:
            return {"ok": False, "cmd": act, "error": "нет поля cmd"}
        if act == "schema":
            return {"ok": True, "cmd": act, "name": self.name, "version": self.version, "commands": self.schema()}
        if act == "ping":
            return {"ok": True, "cmd": act, "name": self.name, "version": self.version, "alive": True}
        spec = self._cmds.get(act)
        if spec is None:
            return {"ok": False, "cmd": act, "error": "неизвестная команда: %s" % act}
        meta = spec.get("meta") or {}
        idem_key = cmd.get("idem_key")
        # W2-1 (26.12.2026): закон дома — write-команда требует apply/idem_key/trace_id
        # (Эталон V3 §5, образец batch_params_api.py:201-231). Gate включён для команд с
        # meta apply_required (settings_set); исторические write-ручки не ломаются.
        if not spec["read"] and meta.get("apply_required") and not bool(cmd.get("apply")):
            return {"ok": False, "cmd": act, "dry_run": True,
                    "error": 'write-команда: нужен флаг "apply": true', "code": "apply_required"}
        if idem_key:
            state, cached = self._idem_begin(idem_key, cmd)
            if state == "hit":
                replay = dict(cached or {})
                replay["idempotent_replay"] = True
                return replay
            if state == "failed":
                return {"ok": False, "cmd": act, "error": cached, "code": 1003,
                        "idempotent_replay": True}
            if state == 1003:
                return {"ok": False, "cmd": act, "error": cached, "code": 1003}
        try:
            res = spec["fn"](cmd, self)
            if not isinstance(res, dict):
                res = {"result": res}
            res.setdefault("ok", True)
            res.setdefault("cmd", act)
            if meta.get("apply_required"):
                res.setdefault("trace_id", cmd.get("trace_id") or self._trace_id(act, cmd))
            if idem_key:
                self._idem_finish(idem_key, ok=bool(res.get("ok")), result=res)
            return res
        except CommandError as exc:
            if idem_key:
                self._idem_finish(idem_key, ok=False, error=str(exc))
            return {"ok": False, "cmd": act, "error": str(exc), "code": exc.code}
        except Exception as exc:
            if idem_key:
                self._idem_finish(idem_key, ok=False, error=str(exc))
            self._log("EXEC ERR %s: %s" % (act, exc), "err")
            return {"ok": False, "cmd": act, "error": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc(limit=3)}

    def _answer(self, name, res):
        name = os.path.basename(name)
        path = os.path.join(self.dout, name)
        tmp = path + ".tmp"
        try:
            os.makedirs(self.dout, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError as exc:
            self._log("[API] ответ %s не записан: %s" % (name, exc), "err")
            return
        ok = res.get("ok")
        self._log("[API] %-12s -> %s" % (res.get("cmd"), "OK" if ok else res.get("error")), "ok" if ok else "err")
        self._rotate_out()

    def _rotate_out(self):
        try:
            files = [f for f in os.listdir(self.dout) if f.endswith(".json")]
        except OSError:
            return
        if len(files) <= self.keep_out:
            return
        files.sort(key=lambda f: os.path.getmtime(os.path.join(self.dout, f)))
        for f in files[:max(0, len(files) - self.keep_out)]:
            try:
                os.remove(os.path.join(self.dout, f))
            except OSError:
                pass

    def _purge_stale_in(self, max_age=600):
        """Закон Писаря: зависшие следы in старше max_age убирает сам каркас."""
        try:
            names = os.listdir(self.din)
        except OSError:
            return
        now = time.time()
        for name in names:
            if not name.endswith((".json", ".busy", ".bad", ".tmp")):
                continue
            p = os.path.join(self.din, name)
            try:
                if now - os.path.getmtime(p) > max_age:
                    os.remove(p)
                    self._log("[API] stale in removed: %s" % name, "err")
            except OSError:
                pass

def resolve_paths(cmd, api=None):
    p = session_engine.default_paths()
    if api is not None:
        p["base"] = api.base
    if cmd and cmd.get("paths"):
        p.update(cmd.get("paths"))
    return p

def command(cmd, params=None, paths=None, runner=None):
    return session_engine.call(cmd, params, paths, runner)

def build_api(base_dir=None, log=None):
    api = AgentApi(name="session_manager", version=session_engine.VERSION, base_dir=base_dir, log=log)
    docs = {
        "status": "живой сторож/lock и число активных/всех окон",
        "list": "фильтр active24/active/all",
        "measure": "замер окна провайдером (Kilo/Cline, auto): pct, zone, steps_left, provider",
        "handover": "постановка эстафеты в claim_queue",
        "ack": "подтверждение задачи",
        "handover_emit": "сборка/обновление эстафеты по 11 разделам packet.py + ACK в queue\\incoming",
        "ralph_trigger": "фоновый запуск ralph_runner.py на PLAN_*.md / ESTAFETA_*.md (CREATE_NO_WINDOW)",
        "breaker_check": "состояние предохранителя (CLOSED/OPEN/HALF_OPEN) + очередь",
        "health": "самодиагностика узла",
    }
    for cmd in ("status", "list", "measure", "handover", "ack", "health",
                "handover_emit", "ralph_trigger", "breaker_check"):
        api.add(cmd, (lambda name: lambda c, a: session_engine.call(name, c, resolve_paths(c, a)))(cmd), doc=docs[cmd])
    # W2-1 (26.12.2026): settings_get (read; key опционален) + settings_set (write, apply_required).
    docs["settings_get"] = "чтение config\\key_rule.json (дом settings); key опционален — весь файл"
    docs["settings_set"] = "правка config\\key_rule.json: apply:true, только существующие ключи, бэкап *.pre_<stamp>, атомарная UTF-8 без BOM"
    api.add("settings_get", lambda c, a: session_engine.call("settings_get", c, resolve_paths(c, a)),
            doc=docs["settings_get"])
    api.add("settings_set", lambda c, a: session_engine.call("settings_set", c, resolve_paths(c, a)),
            doc=docs["settings_set"], read=False, meta={"apply_required": True})
    return api

if __name__ == "__main__":
    api = build_api()
    print("SESSION API: команд ->", len(api.schema()))
    for c in api.schema():
        print("  %-12s %s%s" % (c["cmd"], c["doc"], "  [WRITE]" if c["write"] else ""))
