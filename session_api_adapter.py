import sys
import time

import session_api

# S-2 (25.12.2026): адаптер обязан вызывать start() (защита от двойного старта) и
# регистрировать сервисные ручки Эталона §4, фактически обслуживаемые ветками exec
# каркаса (session_api.py:142,144) — для паритета tool.json ↔ build_api().schema().
_GUARD = {"started": False}

def build_api(base_dir=None, log=None):
    api = session_api.build_api(base_dir=base_dir, log=log)
    api.add("schema", lambda c, a: {"ok": True, "cmd": "schema", "name": a.name,
                                    "version": a.version, "commands": a.schema()},
            doc="контракт команд (сервисная ручка Эталон §4)")
    api.add("ping", lambda c, a: {"ok": True, "cmd": "ping", "name": a.name,
                                  "version": a.version, "alive": True},
            doc="живость (сервисная ручка Эталон §4)")
    return api

def start_once(api):
    """Идемпотентный старт по факту кода: живой poll-поток не заводится второй раз
    (start() каркаса проверяет self._thread.is_alive()); повторный вызов main() —
    тот же api без второго потока."""
    if _GUARD["started"]:
        return api
    _GUARD["started"] = True
    return api.start()

def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    argv = list(sys.argv[1:] if argv is None else argv)
    base = None
    if "--base" in argv:
        i = argv.index("--base")
        if i + 1 < len(argv):
            base = argv[i + 1]
    api = build_api(base_dir=base)
    print("session_manager API adapter:", len(api.schema()))
    for c in api.schema():
        print("  %-12s %s" % (c["cmd"], c["doc"]))
    api = start_once(api)
    if "--once" in argv:
        print("ok:", api.exec({"cmd": "health", "paths": {}}))
        return
    try:
        while not api._stop:
            time.sleep(max(api.poll, 0.05))
    except KeyboardInterrupt:
        api.stop()

if __name__ == "__main__":
    main()
