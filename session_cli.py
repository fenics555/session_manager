import argparse
import json
import sys

import session_api
import session_engine
import noga

COMMANDS = ("status", "list", "measure", "handover", "ack", "health",
            "handover_emit", "ralph_trigger", "breaker_check")

def run(argv=None, stdout=None, paths=None):
    try:
        if stdout is None:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="SESSION MANAGER CLI")
    ap.add_argument("command", choices=COMMANDS)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--session")
    ap.add_argument("--filter", default="active24")
    ap.add_argument("--task-id")
    ap.add_argument("--path")
    ap.add_argument("--note")
    ap.add_argument("--hint")
    ap.add_argument("--processes")
    ap.add_argument("--key-rule")
    ap.add_argument("--registry")
    ap.add_argument("--lock")
    ap.add_argument("--queue")
    ap.add_argument("--autohandover")
    ap.add_argument("--db")
    ap.add_argument("--title")
    ap.add_argument("--goal")
    ap.add_argument("--steps")
    ap.add_argument("--provider")
    ap.add_argument("--max-legs", type=int)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--hidden", action="store_true")
    a = ap.parse_args(argv)

    p = dict(session_engine.default_paths())
    if paths:
        p.update(paths)
    for name in ("key_rule", "registry", "lock", "queue", "autohandover", "db"):
        value = getattr(a, name)
        if value:
            p[name] = value

    params = {
        "session": a.session,
        "filter": a.filter,
        "task_id": a.task_id,
        "path": a.path,
        "note": a.note,
        "hint": a.hint,
        "title": a.title,
        "goal": a.goal,
        "steps": [s.strip() for s in (a.steps or "").split(";") if s.strip()],
        "provider": a.provider,
        "max_legs": a.max_legs,
        "force": a.force,
        "hidden": a.hidden,
    }
    if a.processes:
        params["processes"] = [int(x) for x in str(a.processes).split(",") if str(x).strip()]
    result = session_api.command(a.command, params, p)
    control = noga.control_line(paths=p, hint=a.hint)
    if isinstance(result, dict):
        result["control"] = control
    out = stdout or sys.stdout
    if a.json:
        out.write(json.dumps(result, ensure_ascii=False) + "\n")
    else:
        out.write(session_engine.format_text(a.command, result, p) + "\n")
        out.write(control + "\n")
    if hasattr(out, "getvalue"):
        return out.getvalue()
    return result

def main(argv=None):
    r = run(argv)
    return 0 if isinstance(r, str) or (isinstance(r, dict) and r.get("ok")) else 1

if __name__ == "__main__":
    sys.exit(main())
