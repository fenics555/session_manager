# session_manager — центральный узел сессий

Ссылки на закон (не пересказ): `.clinerules` §КРАСНЫЕ ЛИНИИ, §5; профильные скиллы —
`CORE\SKILL_core_watchdog_inbox.md`, `IDE\SKILL_ide_noga_health.md`, `IDE\SKILL_ide_window_measure.md`,
`IDE\SKILL_ide_handover.md`. Паспорт: `tool.json`. Дом чисел окон: `config\key_rule.json`
(ge_262144: downshift 90 / стоп 95 — утверждено владельцем 12.12.2026).

## Состав
- `core\loop_watch.py` — сторож (монописатель реестра; lock вне каталога — `log\urn\cline`;
  `pid_alive` handle-based OpenProcess).
- `core\claim_queue.py` — атомарная очередь эстафет: put через `O_CREAT|O_EXCL`, claim через
  `os.rename` (один том `D:`), `MAX_GENERATIONS=3` → `error/` + `dead_letter.flag` (пауза для владельца).
- `noga.py` — замер окна Kilo; путь `key_rule` — параметр (`--key-rule`/`SESSION_MANAGER_KEY_RULE`).
- `launch.bat` — единственный launch-origin (ASCII, скрытный запуск по `Python\SKILL_python_hidden_run.md` §3).
- `tests\` — канонизация, claim-очередь, shims, паттерны, SKILL_MAP ast.

## Переходники (страховка, снимаются после подтверждения)
- `D:\AI\tools\agent\loop_watch\loop_watch.py` → `core\loop_watch.py`
- `D:\AI\tools\chrome_kilo_bridge\noga.py` → `noga.py`
Оригиналы — `D:\AI\log\urn\kilo\session_manager_arch\backup\`.

## Запуск тестов
`python -X utf8 tests\test_key_rule.py` · `test_claim_queue.py` · `test_shims.py` · `test_patterns.py` · `check_skillmap_ast.py core\loop_watch.py`
