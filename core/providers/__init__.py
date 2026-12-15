"""Пакет провайдеров сессий (мультипровайдерность Kilo + Cline).

Единый интерфейс (`providers.base.Provider`): `list_sessions`, `read_usage`, `launch_next`.
Автовыбор `"provider": "auto"` — по конфигу `config\\autohandover.json` или env
`SESSION_MANAGER_PROVIDER`; для конкретной сессии — по форме id (`ses_...` — Kilo,
`<ts>_<rand>` / живая папка задач — Cline)."""

import os
import re

from providers.base import Provider

CLINE_ID_RE = re.compile(r"^\d{10,}_\w+$")


def load_config(paths=None):
    import json
    base = os.path.dirname(os.path.abspath(__file__))          # core\providers
    base = os.path.dirname(os.path.dirname(base))               # корень session_manager
    path = (paths or {}).get("autohandover") or os.path.join(base, "config", "autohandover.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def _providers(cfg, paths):
    from providers.kilo import KiloProvider
    from providers.cline import ClineProvider
    return KiloProvider(cfg, paths), ClineProvider(cfg, paths)


def get_provider(name=None, cfg=None, paths=None, session_id=None):
    cfg = cfg or load_config(paths)
    name = str(name or os.environ.get("SESSION_MANAGER_PROVIDER") or cfg.get("provider") or "auto").lower()
    kilo, cline = _providers(cfg, paths)
    if name in ("kilo", "cline"):
        return kilo if name == "kilo" else cline
    if name != "auto":
        raise ValueError("неизвестный провайдер: %s" % name)
    if session_id:
        if CLINE_ID_RE.match(str(session_id)) or any(
                os.path.isdir(os.path.join(root, str(session_id))) for root in cline.roots()):
            return cline
        if str(session_id).startswith("ses_"):
            return kilo
    for provider in (kilo, cline):
        if provider.available():
            return provider
    return kilo


__all__ = ["Provider", "get_provider", "load_config"]
