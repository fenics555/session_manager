"""Структурированный пакет передачи эстафеты.

Стандартные секции (по мотивам continuous-claude):
  1. `## [ ] Чек-лист`            — `- [ ]` / `- [x]`
  2. `## Факты/доказательства (Evidence)` — что перепроверить следующей ноге
  3. `## Тупики и грабли (Dead-ends)`     — что НЕ повторять
  4. `## Следующие шаги (Next)`           — опционально
  5. `## Указатели (Pointers)`            — опционально
Стоп-маркер: `<promise>COMPLETE</promise>` (пишется только когда чек-лист закрыт).

Модуль без побочных эффектов: только parse/render/validate/progress.
"""

import json
import os
import re
import sys

MARKER = "<promise>COMPLETE</promise>"
SECTION_CHECKLIST = "Чек-лист"
SECTION_EVIDENCE = "Факты/доказательства (Evidence)"
SECTION_DEAD_ENDS = "Тупики и грабли (Dead-ends)"
SECTION_NEXT = "Следующие шаги (Next)"
SECTION_POINTERS = "Указатели (Pointers)"

_HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_ITEM = re.compile(r"^\s*[-*+]\s*\[([ xX])\]\s*(.*?)\s*$")
_BULLET = re.compile(r"^\s*[-*+]\s+(.*?)\s*$")
_SESSION = re.compile(r"session[=:]\s*(ses_[\w]+)")
_INSTANCE = re.compile(r"^\s*INSTANCE:\s*(.+?)\s*$", re.M)
_GOAL = re.compile(r"^\s*(?:GOAL|Цель)\s*[:=]\s*(.+?)\s*$", re.M | re.I)

HOME_RULES_TITLE = "Главные правила дома (.clinerules)"
HOME_RULES = [
    "полный закон — D:\\AI\\.clinerules, карта скиллов — D:\\AI\\repo\\SKILL_index.md; язык чата — русский",
    "перед чтением — разведка и только релевантное по карте; чтение ≤120 строк/ход, профильный скилл — 20–40 строк",
    "правка редактором ≤5 КБ, insert_line запрещён; после каждой правки — проверка (Select-String)",
    "при сбое/ошибке инструмента — строка «КРАХ — признак <kind>» в D:\\AI\\INBOX.md, дальше REVIVE по §5.1; неразобранную КРАХ не чистить",
    "Z: не трогать; .clinerules и SKILL_*.md — только по прямому слову владельца",
    "замер окна — только по IDE\\SKILL_ide_window_measure (своя сессия; ORDER BY time_updated DESC запрещён); каждый стоп — с футером [НОГА: …]",
]


def start_block(workspace=r"D:\AI"):
    """Обязательный стартовый блок правил дома для каждой новой ноги."""
    lines = ["## %s" % HOME_RULES_TITLE]
    for rule in HOME_RULES:
        lines.append("- " + rule)
    return "\n".join(lines)


def _kind(title):
    low = title.lower()
    if "чек-лист" in low or "checklist" in low or "план" in low:
        return "checklist"
    if "evidence" in low or "доказательств" in low:
        return "evidence"
    if "dead" in low or "тупик" in low or "грабли" in low:
        return "dead_ends"
    if "правила дома" in low or "home_rules" in low:
        return "home_rules"
    if "next" in low or "следующие" in low or "шаги" in low:
        return "next_steps"
    if "pointers" in low or "указател" in low or "файлы" in low:
        return "pointers"
    return None


def blank():
    return {
        "title": "",
        "instance": "",
        "session": "",
        "goal": "",
        "home_rules": [],
        "checklist": [],
        "evidence": [],
        "dead_ends": [],
        "next_steps": [],
        "pointers": [],
        "marker": False,
        "sections": [],
    }


def parse(text):
    """Разобрать эстафету в dict. Не падает на незнакомом формате."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    pkt = blank()
    pkt["marker"] = MARKER in text
    m = _INSTANCE.search(text)
    if m:
        pkt["instance"] = m.group(1).strip()
    m = _SESSION.search(text)
    if m:
        pkt["session"] = m.group(1).strip()
    m = _GOAL.search(text)
    if m:
        pkt["goal"] = m.group(1).strip()

    current = None
    seen_title = False
    for line in text.split("\n"):
        h = _HEADING.match(line)
        if h:
            level, title = h.group(1), h.group(2).strip()
            kind = _kind(title)
            if not seen_title and level == "#" and not kind:
                pkt["title"] = re.sub(r"^\s*эстафета\s*[:：]\s*", "", title, flags=re.I).strip()
                seen_title = True
                current = None
                continue
            seen_title = True
            current = kind
            if kind and kind not in pkt["sections"]:
                pkt["sections"].append(kind)
            continue

        if current == "checklist":
            m = _ITEM.match(line)
            if m:
                pkt["checklist"].append({"checked": m.group(1).lower() == "x",
                                         "text": m.group(2).strip()})
                continue
        if current in ("evidence", "dead_ends", "next_steps", "pointers", "home_rules"):
            m = _BULLET.match(line)
            value = (m.group(1) if m else line).strip()
            if value:
                pkt[current].append(value)
    return pkt


def render(pkt):
    pkt = pkt or blank()
    out = ["# ЭСТАФЕТА: %s" % (pkt.get("title") or "без названия"), ""]
    if pkt.get("instance"):
        out.append("INSTANCE: %s" % pkt["instance"])
    if pkt.get("session"):
        out.append("session=%s" % pkt["session"])
    if pkt.get("goal"):
        out.append("GOAL: %s" % pkt["goal"])
    if pkt.get("home_rules"):
        out += ["", "## %s" % HOME_RULES_TITLE]
        for line in pkt["home_rules"]:
            out.append("- %s" % line)
    out += ["", "## [ ] %s" % SECTION_CHECKLIST]
    for item in pkt.get("checklist") or []:
        out.append("- [%s] %s" % ("x" if item.get("checked") else " ", item.get("text") or ""))
    out += ["", "## %s" % SECTION_EVIDENCE]
    for line in pkt.get("evidence") or []:
        out.append("- %s" % line)
    out += ["", "## %s" % SECTION_DEAD_ENDS]
    for line in pkt.get("dead_ends") or []:
        out.append("- %s" % line)
    if pkt.get("next_steps"):
        out += ["", "## %s" % SECTION_NEXT]
        for line in pkt["next_steps"]:
            out.append("- %s" % line)
    if pkt.get("pointers"):
        out += ["", "## %s" % SECTION_POINTERS]
        for line in pkt["pointers"]:
            out.append("- %s" % line)
    if pkt.get("marker"):
        out += ["", MARKER]
    return "\n".join(out).rstrip() + "\n"


def new_packet(title, goal, steps, session="", instance=""):
    pkt = blank()
    pkt.update({
        "title": title,
        "goal": goal,
        "session": session,
        "instance": instance,
        "checklist": [{"checked": False, "text": s} for s in (steps or [])],
        "home_rules": list(HOME_RULES),
        "sections": ["checklist", "evidence", "dead_ends"],
    })
    return pkt


def counts(pkt):
    items = (pkt or {}).get("checklist") or []
    checked = sum(1 for i in items if i.get("checked"))
    return checked, len(items) - checked


def next_step(pkt):
    for item in (pkt or {}).get("checklist") or []:
        if not item.get("checked"):
            return item.get("text") or ""
    return ""


def is_complete(pkt, require_marker=True):
    checked, unchecked = counts(pkt)
    if checked == 0 or unchecked != 0:
        return False
    return bool(pkt.get("marker")) if require_marker else True


def validate(pkt):
    """Вернуть список отсутствующих/пустых обязательных частей."""
    missing = []
    if not (pkt or {}).get("checklist"):
        missing.append("checklist")
    if not (pkt or {}).get("evidence"):
        missing.append("evidence")
    if not (pkt or {}).get("dead_ends"):
        missing.append("dead_ends")
    if not (pkt or {}).get("home_rules"):
        missing.append("home_rules")
    if not (pkt or {}).get("session"):
        missing.append("session")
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
