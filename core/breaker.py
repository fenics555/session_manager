"""Circuit Breaker поколений эстафеты (по мотивам frankbria/ralph-claude-code).

Контроль реального прогресса между поколениями:
  - смена HEAD / рабочего дерева по git status;
  - продвижение чек-листа эстафеты;
  - изменения разделов 2, 5, 6 эстафеты (content_changed).
Два поколения подряд без прогресса ИЛИ два одинаковых сбоя -> OPEN:
  dead_letter.flag в корне очереди + запись в breaker_notice.log.
Состояние: CLOSED -> HALF_OPEN -> OPEN (cooldown -> HALF_OPEN, если задан).
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from paths import QUEUE_DIR

CLOSED = "CLOSED"
HALF_OPEN = "HALF_OPEN"
OPEN = "OPEN"

def _autohandover_path():
    return os.environ.get("SESSION_MANAGER_AUTOHANDOVER_CONFIG") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "autohandover.json")


def _breaker_config():
    try:
        with open(_autohandover_path(), encoding="utf-8") as f:
            data = json.load(f)
        conf = data.get("breaker") if isinstance(data, dict) else None
        return conf if isinstance(conf, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _threshold(conf, key, env_name, default):
    raw = os.environ.get(env_name)
    if raw is not None and str(raw).strip() != "":
        try:
            return int(raw)
        except (TypeError, ValueError):
            pass
    raw = (conf or {}).get(key, default)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


_BREAKER_CONF = _breaker_config()
MAX_NO_PROGRESS = _threshold(_BREAKER_CONF, "max_no_progress", "SESSION_MANAGER_BREAKER_NO_PROGRESS", 2)
MAX_SAME_ERROR = _threshold(_BREAKER_CONF, "max_same_error", "SESSION_MANAGER_BREAKER_SAME_ERROR", 2)
COOLDOWN_SEC = _threshold(_BREAKER_CONF, "cooldown_sec", "SESSION_MANAGER_BREAKER_COOLDOWN", 1800)
# Пороги OpenHands stuck.py (15.12.2026): чередующаяся петля (6 шагов) и монолог без наблюдения.
MAX_ALT_WINDOW = _threshold(_BREAKER_CONF, "alt_loop_steps", "SESSION_MANAGER_BREAKER_ALT_LOOP", 6)
MAX_NO_OBS = _threshold(_BREAKER_CONF, "max_no_obs", "SESSION_MANAGER_BREAKER_NO_OBS", 3)
CREATE = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def default_queue_root():
    return os.environ.get("SESSION_MANAGER_QUEUE") or str(QUEUE_DIR)


def state_path(queue_root=None):
    return os.path.join(queue_root or default_queue_root(), "breaker.json")


def dead_letter_path(queue_root=None):
    return os.path.join(queue_root or default_queue_root(), "dead_letter.flag")


def notice_path(queue_root=None):
    return os.path.join(queue_root or default_queue_root(), "breaker_notice.log")


def blank_state():
    return {
        "state": CLOSED,
        "generation": 0,
        "no_progress": 0,
        "same_error": 0,
        "last_error": None,
        "last_reason": "",
        "opened_at": None,
        "total_opens": 0,
        "last_progress_generation": 0,
        "sig_window": [],
        "no_obs": 0,
        "loop_start_idx": None,
        "updated_at": "",
    }


def load(path=None):
    path = path or state_path()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return blank_state()
    state = blank_state()
    state.update(data if isinstance(data, dict) else {})
    return state


def save(state, path=None):
    path = path or state_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def _now_iso():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _git(repo, args, timeout=10):
    proc = subprocess.run(
        ["git", "-C", repo] + list(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
        creationflags=CREATE,
    )
    return proc.stdout.decode("utf-8", "replace")


def git_snapshot(repo):
    """Снимок состояния git. ok=False -> прогресс по git не определяется."""
    if not repo or not os.path.isdir(repo):
        return {"ok": False, "error": "no repo", "at": _now_iso()}
    try:
        sha = _git(repo, ["rev-parse", "HEAD"]).strip()
        status = _git(repo, ["status", "--porcelain=v1"]).strip()
        return {
            "ok": True,
            "sha": sha or None,
            "dirty": bool(status),
            "status_hash": hashlib.sha1(status.encode("utf-8")).hexdigest(),
            "at": _now_iso(),
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc), "at": _now_iso()}


def git_progressed(before, after):
    if not (isinstance(before, dict) and isinstance(after, dict)):
        return False
    if not before.get("ok") or not after.get("ok"):
        return False
    if before.get("sha") != after.get("sha"):
        return True
    return before.get("status_hash") != after.get("status_hash")


def observe(before_git, after_git, before_unchecked, after_unchecked, evidence_added=False):
    """Есть ли реальный прогресс за поколение (любой из независимых признаков)."""
    if git_progressed(before_git, after_git):
        return True
    try:
        if int(after_unchecked) < int(before_unchecked):
            return True
    except Exception:  # noqa: BLE001
        pass
    return bool(evidence_added)


def gate(state, queue_root=None, now=None):
    """Перед запуском поколения: OPEN + истёк cooldown -> HALF_OPEN (одна проба)."""
    if state.get("state") != OPEN:
        return state, False
    if COOLDOWN_SEC <= 0:
        return state, True
    opened = state.get("opened_at")
    if not opened:
        return state, True
    try:
        opened_ts = time.mktime(time.strptime(opened, "%Y-%m-%d %H:%M:%S"))
    except Exception:  # noqa: BLE001
        return state, True
    now_ts = now if now is not None else time.time()
    if now_ts - opened_ts < COOLDOWN_SEC:
        return state, True
    state = dict(state)
    state["state"] = HALF_OPEN
    state["last_reason"] = "cooldown expired, half-open probe"
    state["opened_at"] = None
    state["updated_at"] = _now_iso()
    return state, False


def norm_key(t):
    """Пид-независимый ключ шага (как `_eq_no_pid` в OpenHands): цифры -> `#`."""
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", str(t or "").lower())).strip()[:120]


def update(state, generation, progressed, error_signature=None, completed=False,
          call_key=None, observed=None):
    """Вернуть (new_state, decision): decision = {halt, progress, state, reason}."""
    state = dict(state)
    state["generation"] = int(generation)
    state["updated_at"] = _now_iso()

    if completed:
        state.update({"state": CLOSED, "no_progress": 0, "same_error": 0,
                      "last_error": None, "last_reason": "completed", "opened_at": None})
        state["last_progress_generation"] = int(generation)
        return state, {"halt": False, "progress": True, "state": CLOSED, "reason": "completed"}

    if error_signature:
        if state.get("last_error") == error_signature:
            state["same_error"] = int(state.get("same_error") or 0) + 1
        else:
            state["same_error"] = 1
        state["last_error"] = error_signature
    else:
        state["same_error"] = 0
        state["last_error"] = None

    if progressed:
        state["no_progress"] = 0
        state["last_progress_generation"] = int(generation)
        if state.get("state") in (HALF_OPEN, OPEN):
            state["state"] = CLOSED
            state["last_reason"] = "progress detected, circuit recovered"
        elif not state.get("last_reason") or state.get("state") == CLOSED:
            state["last_reason"] = "progress"
    else:
        state["no_progress"] = int(state.get("no_progress") or 0) + 1
        if state.get("state") == CLOSED:
            state["state"] = HALF_OPEN
            state["last_reason"] = "no progress, monitoring"

    loop_hit = False
    if call_key is not None:
        window = list(state.get("sig_window") or [])
        window.append(norm_key(call_key))
        state["sig_window"] = window[-MAX_ALT_WINDOW:]
        w = state["sig_window"]
        if len(w) >= MAX_ALT_WINDOW and w[0] != w[1] and all(w[i] == w[i % 2] for i in range(len(w))):
            loop_hit = True
            state["loop_start_idx"] = int(generation) - MAX_ALT_WINDOW + 1
    if observed is not None:
        state["no_obs"] = 0 if observed else int(state.get("no_obs") or 0) + 1

    halt = False
    reason = state.get("last_reason") or ""
    if int(state.get("no_progress") or 0) >= MAX_NO_PROGRESS:
        halt = True
        reason = "no progress in %d consecutive generations" % state["no_progress"]
    elif int(state.get("same_error") or 0) >= MAX_SAME_ERROR:
        halt = True
        reason = "same error in %d consecutive generations: %s" % (
            state["same_error"], state.get("last_error") or "?")
    elif loop_hit:
        halt = True
        reason = "alternating loop A0=A2=A4 / A1=A3=A5 (window %d)" % MAX_ALT_WINDOW
    elif int(state.get("no_obs") or 0) >= MAX_NO_OBS:
        halt = True
        reason = "no new observation in %d consecutive generations" % state["no_obs"]

    if halt:
        if state.get("state") != OPEN:
            state["total_opens"] = int(state.get("total_opens") or 0) + 1
        state["state"] = OPEN
        state["opened_at"] = state.get("opened_at") or _now_iso()
        state["last_reason"] = reason

    return state, {"halt": halt, "progress": bool(progressed), "state": state["state"], "reason": reason}


def reset(state=None):
    state = dict(state or blank_state())
    state.update({"state": CLOSED, "no_progress": 0, "same_error": 0, "last_error": None,
                  "last_reason": "manual reset", "opened_at": None, "updated_at": _now_iso()})
    return state


def write_pause(reason, note=None, queue_root=None, generation=None):
    """Пауза для владельца: dead_letter.flag + строка в breaker_notice.log."""
    root = queue_root or default_queue_root()
    os.makedirs(root, exist_ok=True)
    flag = dead_letter_path(root)
    try:
        with open(flag, "a", encoding="utf-8"):
            pass
    except Exception as exc:  # noqa: BLE001
        print("breaker ERROR dead_letter.flag: %s" % exc, file=sys.stderr, flush=True)
    line = "[BREAKER] %s | generation=%s | %s%s\n" % (
        _now_iso(), generation if generation is not None else "-", reason, (" | " + note) if note else "")
    try:
        with open(notice_path(root), "a", encoding="utf-8") as f:
            f.write(line)
    except Exception as exc:  # noqa: BLE001
        print("breaker ERROR breaker_notice.log: %s" % exc, file=sys.stderr, flush=True)
    return flag


def status_line(state):
    return "breaker=%s gen=%s no_progress=%s same_error=%s reason=%s" % (
        state.get("state"), state.get("generation"), state.get("no_progress"),
        state.get("same_error"), state.get("last_reason") or "-")
