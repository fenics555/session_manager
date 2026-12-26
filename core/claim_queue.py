import ctypes
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from paths import QUEUE_DIR

MAX_GENERATIONS = 3
LOCK_STALE_SEC = 30
PROCESS_QUERY_LIMITED = 0x1000
ROOT = os.environ.get("SESSION_MANAGER_QUEUE") or str(QUEUE_DIR)


def _pid_alive(pid):
    if not pid:
        return False
    if int(pid) == os.getpid():
        return True
    try:
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED, False, int(pid))
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(handle, ctypes.byref(code))
        k32.CloseHandle(handle)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    except Exception:  # noqa: BLE001
        return True  # не смогли проверить — считаем живым, lock не трогаем


def _lock_stale(path):
    # Отсутствующий lock — не повод удалять: его уже снял владелец (гонка O_EXCL).
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    age = time.time() - st.st_mtime
    pid = None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            pid = int(data.get("pid") or 0)
    except Exception:  # noqa: BLE001
        pass
    if pid is not None and pid > 0 and not _pid_alive(pid):
        return True
    return age > LOCK_STALE_SEC


def _acquire_lock(path):
    """Создать lock и вернуть ownership-token (None — не удалось)."""
    token = "%d:%d:%d" % (os.getpid(), time.time_ns(), threading.get_ident())
    for attempt in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "ts": time.time(), "token": token}, f)
            return token
        except OSError:
            if attempt == 0 and _lock_stale(path):
                try:
                    os.remove(path)
                except OSError:
                    pass
                continue
            return None
    return None


def _release_lock(path, token):
    """Снять только СВОЙ lock (чужой не трогаем: иначе каскад удалений)."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or data.get("token") != token:
            return False
    except FileNotFoundError:
        return False
    except Exception:  # noqa: BLE001
        return False
    for _ in range(5):
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return False
        except OSError:
            time.sleep(0.01)  # Windows: читатель ещё держит handle
    return False


def _dir(name):
    path = os.path.join(ROOT, name)
    os.makedirs(path, exist_ok=True)
    return path


def put(task):
    task.setdefault("generation", 1)
    path = os.path.join(_dir("incoming"), task["task_id"] + ".json")
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(task, f, ensure_ascii=False)
    return path


def claim(task_id, max_gen=None):
    limit = int(max_gen or MAX_GENERATIONS)
    src = os.path.join(ROOT, "incoming", task_id + ".json")
    if not os.path.exists(src):
        return None
    try:
        with open(src, encoding="utf-8") as f:
            task = json.load(f)
    except Exception:
        try:
            os.replace(src, os.path.join(_dir("error"), task_id + ".json"))
        except OSError:
            pass
        return None
    lock = os.path.join(_dir("processing"), task_id + ".lock")
    token = _acquire_lock(lock)
    if token is None:
        return None
    try:
        if task.get("generation", 1) > limit:
            try:
                os.replace(src, os.path.join(_dir("error"), task_id + ".json"))
            except OSError:
                won = None
            flag = os.path.join(ROOT, "dead_letter.flag")
            try:
                fd = os.open(flag, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
            except OSError:
                pass
            won = None
        else:
            dst = os.path.join(_dir("processing"), task_id + ".json")
            won = None
            for _ in range(5):
                try:
                    os.replace(src, dst)
                    won = dst
                    break
                except FileNotFoundError:
                    break
                except OSError:
                    time.sleep(0.01)  # Windows: читатель ещё держит handle
    finally:
        _release_lock(lock, token)
    return won


def peek(task_id):
    # Read-only взгляд на задачу (готовая пара ESTAFETA + ACK); перемещения не делает.
    for d in ("incoming", "processing", "archive", "error"):
        p = os.path.join(ROOT, d, task_id + ".json")
        if os.path.exists(p):
            try:
                task = json.load(open(p, encoding="utf-8"))
            except Exception:  # noqa: BLE001
                return None
            task["_state"] = d
            return task
    return None


def archive(task_path):
    dst = os.path.join(_dir("archive"), os.path.basename(task_path))
    try:
        os.replace(task_path, dst)
        return dst
    except OSError:
        return None


def bump(task_path):
    task = json.load(open(task_path, encoding="utf-8"))
    task["generation"] = task.get("generation", 1) + 1
    with open(task_path, "w", encoding="utf-8") as f:
        json.dump(task, f, ensure_ascii=False)
    return task["generation"]
