"""Пакет эстафеты по `IDE/SKILL_ide_handover.md` §3.

Формат: 11 обязательных разделов (заголовки уровня `##`) и поле `mode:` в шапке.
Модуль без побочных эффектов: parse/render/validate/counts/next_step/progress.
`parse()` -> `render()` сохраняет все строки, включая пользовательские и неизвестные
разделы, поэтому round-trip не теряет данных.
"""

import json
import os
import re
import sys

SECTIONS = [
    ("read_first", "ЧТО ЧИТАТЬ ПЕРВЫМ"),
    ("facts", "ФАКТЫ О СИСТЕМЕ"),
    ("stop_list", "СТОП-ЛИСТ"),
    ("plan", "ПОРЯДОК ЗАВЕРШЕНИЯ / ТЕКУЩИЙ ПЛАН"),
    ("done_skills", "ЧТО СДЕЛАНО И СКИЛЛЫ"),
    ("pitfalls", "ГРАБЛИ И СПОСОБЫ ИЗБЕГАНИЯ"),
    ("settings", "НАСТРОЙКИ/КЛЮЧИ"),
    ("commands", "КОМАНДЫ"),
    ("failures", "ПРОВАЛЫ СЕССИИ + ССЫЛКИ НА ЗАКОНЫ"),
    ("leg_health", "СТРОКА ЖИЗНИ НОГИ"),
    ("leg_mode", "РЕЖИМ РАБОТЫ НОГИ"),
]
SECTION_TITLES = dict(SECTIONS)
SECTION_KEYS = [key for key, _ in SECTIONS]

_MODE_RE = re.compile(r"^\s*mode:\s*(\S.*?)\s*$")
_MODE_VALUES = re.compile(r"^(ПОШАГОВО|АВТОНОМНО)(\+ДИСПЕТЧЕР)?$")
_START_MODE = re.compile(r"\[START:[^\]]*?\bmode=\s*([^\],\s]+)")
_MODEL = re.compile(r"^\s*(?:целевая\s+модель|модель|model)\s*[:=]\s*(.+?)\s*$", re.M | re.I)
_SESSION = re.compile(r"session[=:]\s*(ses_[\w]+)")
_INSTANCE = re.compile(r"^\s*INSTANCE:\s*(.+?)\s*$", re.M)
_GOAL = re.compile(r"^\s*(?:GOAL|Цель)\s*[:=]\s*(.+?)\s*$", re.M | re.I)
_HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_ITEM = re.compile(r"^(\s*)[-*+]\s*\[([ xX])\]\s*(.*?)\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")

_SECTION_HINTS = [
    ("read_first", ("ЧТО ЧИТАТЬ ПЕРВЫМ", "ЧТО ПРОЧИТАТЬ ПЕРВЫМ")),
    ("facts", ("ФАКТЫ О СИСТЕМЕ",)),
    ("stop_list", ("СТОП-ЛИСТ", "СТОП ЛИСТ")),
    ("plan", ("ПОРЯДОК ЗАВЕРШЕНИЯ", "ТЕКУЩИЙ ПЛАН")),
    ("done_skills", ("ЧТО СДЕЛАНО",)),
    ("pitfalls", ("ГРАБЛИ",)),
    ("settings", ("НАСТРОЙКИ",)),
    ("commands", ("КОМАНДЫ",)),
    ("failures", ("ПРОВАЛЫ СЕССИИ",)),
    ("leg_health", ("СТРОКА ЖИЗНИ НОГИ",)),
    ("leg_mode", ("РЕЖИМ РАБОТЫ НОГИ",)),
]


def section_key(title):
    low = (title or "").upper()
    for key, hints in _SECTION_HINTS:
        for hint in hints:
            if hint in low:
                return key
    return None


def blank():
    return {
        "title": "",
        "mode": "",
        "session": "",
        "instance": "",
        "goal": "",
        "model": "",
        "mode_section": "",
        "header_lines": [],
        "sections": [],
        "checklist": [],
        "_checklist_src": [],
    }


def parse(text):
    """Разобрать эстафету, сохранив все строки (включая неизвестные разделы)."""
    norm = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = norm.split("\n") if norm else []
    pkt = blank()
    header = pkt["header_lines"]
    sections = pkt["sections"]
    current = header
    seen_h1 = False
    in_fence = False

    for line in lines:
        if _FENCE.match(line):
            current.append(line)
            in_fence = not in_fence
            continue
        h = None if in_fence else _HEADING.match(line)
        if h:
            level = len(h.group(1))
            title = h.group(2).strip()
            if level == 1 and not seen_h1 and not sections:
                seen_h1 = True
                header.append(line)
                current = header
                continue
            if level in (1, 2):
                sec = {"key": section_key(title), "level": level, "heading": line, "lines": []}
                sections.append(sec)
                current = sec["lines"]
                continue
        current.append(line)

    if seen_h1:
        first = next((ln for ln in header if ln.startswith("# ")), "")
        pkt["title"] = re.sub(r"^#\s*(?:эстафета\s*[:：]\s*)?", "", first, flags=re.I).strip()
    for ln in header:
        m = _MODE_RE.match(ln)
        if m:
            pkt["mode"] = m.group(1).strip()
            break
    m = _SESSION.search(norm)
    if m:
        pkt["session"] = m.group(1).strip()
    m = _INSTANCE.search(norm)
    if m:
        pkt["instance"] = m.group(1).strip()
    m = _GOAL.search(norm)
    if m:
        pkt["goal"] = m.group(1).strip()
    m = _MODEL.search("\n".join(header))
    if m:
        pkt["model"] = m.group(1).strip()
    for sec in sections:
        if sec.get("key") == "leg_mode":
            m = _START_MODE.search("\n".join(sec.get("lines") or []))
            if m:
                pkt["mode_section"] = m.group(1).strip()
            break

    for bi, sec in enumerate(sections):
        if sec.get("key") != "plan":
            continue
        in_fence = False
        for li, ln in enumerate(sec["lines"]):
            if _FENCE.match(ln):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            m = _ITEM.match(ln)
            if m:
                checked = m.group(2).lower() == "x"
                pkt["checklist"].append({"checked": checked, "text": m.group(3)})
                pkt["_checklist_src"].append({
                    "block": bi, "line": li, "indent": m.group(1),
                    "checked": checked, "text": m.group(3),
                })
    return pkt


def render(pkt):
    pkt = pkt or blank()
    out = list(pkt.get("header_lines") or [])
    sections = pkt.get("sections") or []
    body = [list(sec.get("lines") or []) for sec in sections]
    items = pkt.get("checklist") or []
    srcs = pkt.get("_checklist_src") or []

    for idx, src in enumerate(srcs):
        if idx >= len(items):
            break
        item = items[idx]
        if bool(item.get("checked")) == bool(src.get("checked")) and \
                (item.get("text") or "") == (src.get("text") or ""):
            continue
        bi, li = src.get("block"), src.get("line")
        if bi is None or li is None or bi >= len(body) or li >= len(body[bi]):
            continue
        body[bi][li] = "%s- [%s] %s" % (
            src.get("indent") or "",
            "x" if item.get("checked") else " ",
            item.get("text") or "")

    if len(items) > len(srcs):
        target = next((i for i, sec in enumerate(sections) if sec.get("key") == "plan"), None)
        if target is not None:
            tbody = body[target]
            tail = 0
            while tail < len(tbody) and not tbody[len(tbody) - 1 - tail].strip():
                tail += 1
            for item in items[len(srcs):]:
                tbody.insert(len(tbody) - tail, "- [%s] %s" % (
                    "x" if item.get("checked") else " ", item.get("text") or ""))

    for sec, lines in zip(sections, body):
        out.append(sec.get("heading") or "")
        out.extend(lines)
    return "\n".join(out)


def find_section(pkt, key):
    for sec in (pkt or {}).get("sections") or []:
        if sec.get("key") == key:
            return sec
    return None


def section_text(pkt, key):
    sec = find_section(pkt, key)
    return "\n".join(sec.get("lines") or []) if sec else ""


def add_line(pkt, key, text):
    """Добавить строку-буллет в конец содержимого раздела (перед хвостовыми пустыми строками)."""
    sec = find_section(pkt, key)
    if sec is None:
        return False
    lines = sec.setdefault("lines", [])
    tail = 0
    while tail < len(lines) and not lines[len(lines) - 1 - tail].strip():
        tail += 1
    lines.insert(len(lines) - tail, "- " + str(text))
    return True


def set_section_text(pkt, key, text):
    """Заменить содержимое раздела, сохранив хвостовые пустые строки."""
    sec = find_section(pkt, key)
    if sec is None:
        return False
    lines = sec.get("lines") or []
    tail = 0
    while tail < len(lines) and not lines[len(lines) - 1 - tail].strip():
        tail += 1
    trailing = lines[len(lines) - tail:] if tail else []
    sec["lines"] = str(text).splitlines() + trailing
    return True


def section_mode(pkt):
    sec = find_section(pkt, "leg_mode")
    if not sec:
        return ""
    m = _START_MODE.search("\n".join(sec.get("lines") or []))
    return m.group(1).strip() if m else ""


def mode_conflict(pkt):
    """Вернуть (header_mode, section_mode) при расхождении mode: шапки и mode= раздела 11."""
    header = ((pkt or {}).get("mode") or "").strip()
    section = ((pkt or {}).get("mode_section") or "").strip() or section_mode(pkt)
    if header and section and header.upper() != section.upper():
        return header, section
    return None


def new_packet(title, goal, steps, session="", instance="", mode="ПОШАГОВО", model=""):
    mode = (mode or "ПОШАГОВО").strip()
    out = ["# ЭСТАФЕТА: %s" % (title or "без названия"), "", "mode: %s" % mode]
    if model:
        out.append("МОДЕЛЬ: %s" % model)
    if instance:
        out.append("INSTANCE: %s" % instance)
    if session:
        out.append("session=%s" % session)
    if goal:
        out.append("GOAL: %s" % goal)
    out.append("")
    plan_steps = [str(s) for s in (steps or [])] or ["(чек-лист пуст)"]
    bodies = {
        "read_first": [
            "- D:\\AI\\.clinerules",
            "- D:\\AI\\repo\\SKILL_index.md",
            "- D:\\AI\\repo\\IDE\\SKILL_ide_handover.md",
            "- D:\\AI\\repo\\IDE\\SKILL_ide_start_prompt.md",
        ],
        "facts": ["- (заполнить факты счётчиком с диска)"],
        "stop_list": ["- (заполнить стоп-лист)"],
        "plan": ["- [ ] %s" % s for s in plan_steps],
        "done_skills": ["- (заполнить)"],
        "pitfalls": ["- (заполнить)"],
        "settings": ["- (заполнить)"],
        "commands": ["- (заполнить)"],
        "failures": ["- (заполнить)"],
        "leg_health": ["- (заполнить)"],
        "leg_mode": [
            "- [START: dir=none, mode=%s] — продолжать строго в этом режиме; "
            "смена — только по команде владельца (`.clinerules` §2)." % mode,
        ],
    }
    for i, key in enumerate(SECTION_KEYS, 1):
        out.append("## %d. %s" % (i, SECTION_TITLES[key]))
        out.extend(bodies[key])
        out.append("")
    return parse("\n".join(out))


def counts(pkt):
    items = (pkt or {}).get("checklist") or []
    checked = sum(1 for i in items if i.get("checked"))
    return checked, len(items) - checked


def next_step(pkt):
    for item in (pkt or {}).get("checklist") or []:
        if not item.get("checked"):
            return item.get("text") or ""
    return ""


def is_complete(pkt):
    checked, unchecked = counts(pkt)
    if not (checked > 0 and unchecked == 0):
        return False
    sec = find_section(pkt, "leg_health")
    if sec is None:
        return False
    text = "\n".join(sec.get("lines") or [])
    if "(заполнить)" in text.lower():
        return False
    return True


def validate(pkt):
    """Вернуть список отсутствующих/пустых обязательных частей (11 разделов + mode)."""
    missing = []
    mode = ((pkt or {}).get("mode") or "").strip()
    if not mode or not _MODE_VALUES.match(mode):
        missing.append("mode")
    by_key = {}
    for sec in (pkt or {}).get("sections") or []:
        key = sec.get("key")
        if key and key not in by_key:
            by_key[key] = sec
    for key in SECTION_KEYS:
        sec = by_key.get(key)
        if sec is None or not any((ln or "").strip() for ln in (sec.get("lines") or [])):
            missing.append(key)
    return missing


def progress(before, after):
    """Продвижение чек-листа: (было unchecked) - (стало unchecked)."""
    _, ub = counts(before)
    _, ua = counts(after)
    return ub - ua


def load(path):
    with open(path, encoding="utf-8") as f:
        return parse(f.read())


def save(path, pkt):
    text = render(pkt)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    return path


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--check" in argv:
        argv.remove("--check")
    if not argv:
        print("usage: packet.py --check <estafeta.md>")
        return 2
    path = argv[0]
    try:
        text = open(path, encoding="utf-8").read()
    except Exception as exc:  # noqa: BLE001
        print("error: %s" % exc)
        return 2
    pkt = parse(text)
    checked, unchecked = counts(pkt)
    result = {
        "path": path,
        "title": pkt["title"],
        "mode": pkt["mode"],
        "session": pkt["session"],
        "checked": checked,
        "unchecked": unchecked,
        "next_step": next_step(pkt),
        "missing": validate(pkt),
        "complete": is_complete(pkt),
    }
    print(json.dumps(result, ensure_ascii=False))
    return 0 if not result["missing"] else 1


if __name__ == "__main__":
    sys.exit(main())
