import json
import os

MAX_GENERATIONS = 3
ROOT = os.environ.get("SESSION_MANAGER_QUEUE") or r"D:\AI\tools\session_manager\queue"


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
        task = json.load(open(src, encoding="utf-8"))
    except Exception:
        return None
    lock = os.path.join(_dir("processing"), task_id + ".lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except OSError:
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
            try:
                os.replace(src, dst)
                won = dst
            except OSError:
                won = None
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass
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
