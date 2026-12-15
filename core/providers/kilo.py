"""Драйвер Kilo: `kilo.db` (read-only) + `kilo.exe` (`CREATE_NO_WINDOW`).

Замер — тот же канон, что в `noga.py`: used = input + cache read, den = limit.context
(или 262144). Компактный вывод — ≤ 20 строк (правило консоли), JSON по запросу."""

import json
import os
import sqlite3
import subprocess
import time

from providers.base import Provider, CREATE_NO_WINDOW

DB_DEFAULT = os.environ.get("KILO_DB") or r"C:\Users\User\.local\share\kilo\kilo.db"
ACTIVE_WINDOW_SEC = 120


class KiloProvider(Provider):
    name = "kilo"

    def db_path(self):
        return self.paths.get("db") or os.environ.get("KILO_DB") or self.cfg.get("db") or DB_DEFAULT

    def exe_path(self):
        return self.cfg.get("cli") or ""

    def available(self):
        return bool(self.exe_path()) and os.path.isfile(self.exe_path())

    def _conn(self):
        path = self.db_path()
        if not path or not os.path.isfile(path):
            return None
        return sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=8)

    def list_sessions(self, limit=100):
        con = self._conn()
        if con is None:
            return []
        try:
            rows = con.execute(
                "SELECT id, time_created, time_updated FROM session "
                "WHERE parent_id IS NULL AND time_archived IS NULL "
                "ORDER BY time_updated DESC LIMIT ?",
                (int(limit),)
            ).fetchall()
        except Exception:  # noqa: BLE001
            rows = []
        finally:
            con.close()
        now_ms = int(time.time() * 1000)
        out = []
        for row in rows:
            sid, created, updated = row[0], row[1], row[2]
            out.append({
                "id": sid,
                "provider": self.name,
                "src": "kilo_db",
                "status": "active" if int(updated) >= now_ms - ACTIVE_WINDOW_SEC * 1000 else "idle",
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(created) / 1000)),
                "last_seen": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(updated) / 1000)),
            })
        return out

    def read_usage(self, session_id, window=20):
        res = {"ok": False, "provider": self.name, "session_id": session_id,
               "used": 0, "den": 0, "pct": 0.0, "series": [], "status": "NO_MEASURE"}
        con = self._conn()
        if con is None or not session_id:
            return res
        try:
            rows = con.execute(
                "SELECT data FROM part WHERE session_id=? AND json_extract(data,'$.type')='step-finish' "
                "ORDER BY time_created DESC LIMIT 1",
                (session_id,)
            ).fetchall()
            if not rows:
                res["status"] = "NO_MEASURE"
                return res
            d = json.loads(rows[0][0] if isinstance(rows[0][0], str) else rows[0][0].decode("utf-8", "replace"))
            tk = d.get("tokens") or {}
            used = int(tk.get("input") or 0) + int((tk.get("cache") or {}).get("read") or 0)
            den = int((d.get("limit") or {}).get("context") or 262144)
            for raw in con.execute(
                "SELECT data FROM part WHERE session_id=? AND json_extract(data,'$.type')='step-finish' "
                "ORDER BY time_created DESC LIMIT ?",
                (session_id, int(window))
            ).fetchall():
                try:
                    x = json.loads(raw[0] if isinstance(raw[0], str) else raw[0].decode("utf-8", "replace"))
                except Exception:  # noqa: BLE001
                    continue
                xtk = x.get("tokens") or {}
                xcache = x.get("cache") or {}
                if xtk:
                    res["series"].append(int(xtk.get("input") or 0) + int(xcache.get("read") or 0))
            res.update({"ok": True, "used": used, "den": den,
                        "pct": round(used * 100.0 / den, 1) if den else 0.0,
                        "status": "OK_FROM_REGISTRY"})
        except Exception as exc:  # noqa: BLE001
            res["error"] = str(exc)
        finally:
            con.close()
        return res

    def launch_command(self, prompt, title="", workspace=""):
        cli = self.exe_path()
        if not cli:
            return []
        cmd = [cli, "run", prompt, "--dir", workspace or os.environ.get("SESSION_MANAGER_WORKSPACE") or "D:\\AI"]
        if title:
            cmd += ["--title", title]
        cmd.append("--auto")
        return cmd

    def launch_next(self, prompt, title="", workspace="", run=True):
        if not self.available():
            return {"ok": False, "provider": self.name, "error": "kilo.exe не найден (config\\autohandover.json: cli)"}
        return super().launch_next(prompt, title=title, workspace=workspace, run=run)
