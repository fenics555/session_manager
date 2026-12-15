"""Единый интерфейс провайдера сессий (Закон №7, «Четыре руки»):
list_sessions / read_usage / launch_next. Тихий запуск — только CREATE_NO_WINDOW
(стандарт `Python\\SKILL_python_hidden_run.md`).
"""

import os
import subprocess
import time

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Provider:
    name = ""

    def __init__(self, cfg=None, paths=None):
        self.cfg = cfg or {}
        self.paths = paths or {}

    def available(self):
        return False

    def list_sessions(self, limit=100):
        return []

    def read_usage(self, session_id, window=20):
        return {
            "ok": False,
            "provider": self.name,
            "session_id": session_id,
            "used": 0,
            "den": 0,
            "pct": 0.0,
            "series": [],
            "status": "NO_MEASURE",
            "measured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    def launch_command(self, prompt, title="", workspace=""):
        return []

    def launch_next(self, prompt, title="", workspace="", run=True):
        cmd = self.launch_command(prompt, title=title, workspace=workspace)
        if not cmd:
            return {"ok": False, "provider": self.name, "error": "нет команды запуска"}
        if not run:
            return {"ok": True, "provider": self.name, "cmd": cmd, "dry_run": True}
        try:
            proc = subprocess.Popen(cmd, cwd=workspace or None, creationflags=CREATE_NO_WINDOW)
            return {"ok": True, "provider": self.name, "pid": proc.pid, "cmd": cmd}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "provider": self.name, "cmd": cmd, "error": str(exc)}


def usage_from_dict(d, provider_name=""):
    """Нормализация usage-записи Cline/Kilo к (used, den): input + cache read."""
    usage = d.get("usage") or d.get("aggregateUsage") or {}
    tokens = usage.get("tokens") or usage
    used = int(tokens.get("inputTokens") or tokens.get("input") or tokens.get("promptTokens") or 0)
    used += int(tokens.get("cacheReadTokens") or tokens.get("cache") or
                (usage.get("cache") or {}).get("read") or 0)
    den = int(usage.get("contextWindow") or d.get("contextWindow") or
             (d.get("limit") or {}).get("context") or 0)
    return used, den
