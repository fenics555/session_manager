"""Драйвер Cline: живые задачи VS Code (`globalStorage\\saoudrizwan.claude-dev\\tasks\\<id>`)
в стандартном и портативном VS Code + файлы `ui_messages.json` / `api_conversation_history.json`.

Точный расчёт `used / limit / pct`: used = input + cache read (канон `noga.py`),
limit = `contextWindow` из globalState Cline (`.cline\\data\\globalState.json` или настройки),
крайний fallback — 131072 (`.clinerules` §1.7). Запуск ноги — `CREATE_NO_WINDOW`."""

import json
import os
import shutil
import time

from providers.base import Provider

EXT = "saoudrizwan.claude-dev"
FALLBACK_DEN = 131072
ACTIVE_WINDOW_SEC = 120


def _roots(cfg, paths):
    env = os.environ.get("SESSION_MANAGER_CLINE_STORAGE") or (paths or {}).get("cline_storage")
    if env:
        return [env]
    base = cfg.get("cline_storage") or ""
    if base:
        return [base]
    out = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        out.append(os.path.join(appdata, "Code", "User", "globalStorage", EXT, "tasks"))
    for portable in (r"D:\AI\VSCode\data\user-data\globalStorage",
                     r"D:\AI\data\user-data\globalStorage"):
        out.append(os.path.join(portable, EXT, "tasks"))
    return [p for p in out if p]


def _cli_data_root(cfg, paths):
    env = os.environ.get("SESSION_MANAGER_CLINE_DATA")
    if env:
        return env
    if cfg.get("cline_data"):
        return cfg.get("cline_data")
    userprofile = os.environ.get("USERPROFILE")
    if userprofile:
        return os.path.join(userprofile, ".cline", "data")
    return ""


def _read_json(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return None


def _usage_tokens(usage):
    tokens = usage.get("tokens") or usage
    used = int(tokens.get("inputTokens") or tokens.get("input") or tokens.get("promptTokens") or 0)
    used += int(tokens.get("cacheReadTokens") or (usage.get("cache") or {}).get("read") or 0)
    return used


def _collect_usages(obj):
    out = []
    if isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict):
                u = item.get("usage")
                if isinstance(u, dict):
                    out.append(u)
    elif isinstance(obj, dict):
        u = obj.get("usage") or obj.get("aggregateUsage")
        if isinstance(u, dict):
            out.append(u)
    return out


class ClineProvider(Provider):
    name = "cline"

    def roots(self):
        return _roots(self.cfg, self.paths)

    def cli_data(self):
        return _cli_data_root(self.cfg, self.paths)

    def available(self):
        for root in self.roots():
            if os.path.isdir(root):
                return True
        cli = self.cfg.get("cline_cli") or "cline"
        return bool(shutil.which(cli))

    def context_window(self):
        if self.cli_data():
            gs = _read_json(os.path.join(self.cli_data(), "globalState.json"))
            if isinstance(gs, dict):
                for key in ("actModeOpenAiModelInfo", "actModeOpenRouterModelInfo"):
                    cw = int((gs.get(key) or {}).get("contextWindow") or 0)
                    if cw:
                        return cw
        for root in self.roots():
            settings = _read_json(os.path.join(root, "settings.json"))
            if isinstance(settings, dict):
                cw = int((settings.get("apiConfiguration") or {}).get("contextWindow") or 0)
                if cw:
                    return cw
        return FALLBACK_DEN

    def read_usage(self, session_id, window=20):
        res = {"ok": False, "provider": self.name, "session_id": session_id,
               "used": 0, "den": 0, "pct": 0.0, "series": [], "status": "NO_MEASURE"}
        if not session_id:
            return res
        usages = []
        for root in self.roots():
            for name in ("ui_messages.json", "api_conversation_history.json"):
                path = os.path.join(root, session_id, name)
                if os.path.isfile(path):
                    usages.extend(_collect_usages(_read_json(path)))
            if usages:
                break
        if not usages and self.cli_data():
            meta = _read_json(os.path.join(self.cli_data(), "sessions", session_id, "%s.json" % session_id))
            if isinstance(meta, dict):
                usages.extend(_collect_usages(meta))
        if not usages:
            return res
        last = usages[-1]
        used = _usage_tokens(last)
        window_den = int(last.get("contextWindow") or 0) or self.context_window()
        res.update({
            "ok": True,
            "used": used,
            "den": window_den,
            "pct": round(used * 100.0 / window_den, 1) if window_den else 0.0,
            "series": [_usage_tokens(u) for u in reversed(usages[:int(window)])],
            "status": "OK_FROM_BOARD",
            "src": "cline_tasks",
        })
        return res

    def list_sessions(self, limit=100):
        out = []
        now = time.time()
        for root in self.roots():
            if not os.path.isdir(root):
                continue
            entries = []
            for name in os.listdir(root):
                full = os.path.join(root, name)
                if os.path.isdir(full):
                    entries.append((os.path.getmtime(full), name))
            entries.sort(reverse=True)
            for mtime, name in entries[:int(limit)]:
                status = "active" if now - mtime <= ACTIVE_WINDOW_SEC else "idle"
                meta = _read_json(os.path.join(root, name, "settings.json")) or {}
                out.append({
                    "id": name,
                    "provider": self.name,
                    "src": "cline_tasks",
                    "status": status,
                    "last_seen": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime)),
                    "model": (meta.get("apiConfiguration") or {}).get("modelId") or "",
                })
            if out:
                break
        return out

    def launch_command(self, prompt, title="", workspace=""):
        cli = self.cfg.get("cline_cli") or "cline"
        if not (shutil.which(cli) or os.path.isfile(cli)):
            return []
        cmd = [cli, "run", prompt]
        if workspace:
            cmd += ["--dir", workspace]
        return cmd

    def launch_next(self, prompt, title="", workspace="", run=True):
        cmd = self.launch_command(prompt, title=title, workspace=workspace)
        if not cmd:
            return {"ok": False, "provider": self.name,
                    "error": "Cline CLI не найден (нужен `cline` в PATH или config\\autohandover.json: cline_cli)"}
        return super().launch_next(prompt, title=title, workspace=workspace, run=run)
