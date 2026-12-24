# AGENTS.md — указатель (закон здесь не дублируется)

Живой закон дома: `D:\AI\.clinerules`. Карта скиллов: `D:\AI\repo\SKILL_index.md`.

Этот репозиторий — `session_manager`: центральный узел жизненного цикла сессий
(сторож, замер окна, прогноз, Auto-Handover). Правила — по ссылкам:
- профильные скиллы: `CORE\SKILL_core_watchdog_inbox.md`, `IDE\SKILL_ide_noga_health.md`,
  `IDE\SKILL_ide_window_measure.md`, `IDE\SKILL_ide_handover.md`, `IDE\SKILL_ide_chrome_bridge.md`;
- паспорт инструмента: `tool.json`; пороги окон: `config\key_rule.json` (единственный дом чисел);
- пороги окон — только `config\key_rule.json` (единственный дом чисел); автоэстафета — `auto_handover.py`, регламент `D:\AI\repo\IDE\SKILL_ide_handover.md` §3.1.

Данные узла (не в этом репозитории): `D:\AI\tmp\log\urn\cline\` (lock, реестр, inbox),
`D:\AI\ЭСТАФЕТЫ\` (вне гита).
