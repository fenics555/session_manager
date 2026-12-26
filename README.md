# session_manager — центральный узел сессий

Ссылки на закон (не пересказ): `.clinerules` §КРАСНЫЕ ЛИНИИ, §5; профильные скиллы —
`CORE\SKILL_core_watchdog_inbox.md`, `IDE\SKILL_ide_noga_health.md`, `IDE\SKILL_ide_window_measure.md`,
`IDE\SKILL_ide_handover.md`. Паспорт: `tool.json`. Дом чисел окон: `config\key_rule.json`
(единственный дом чисел; порядок зон — `IDE\SKILL_ide_noga_health.md` §2.1).

## Состав
- `core\loop_watch.py` — сторож (монописатель реестра; lock вне каталога — `log\urn\cline`;
  `pid_alive` handle-based OpenProcess).
- `core\claim_queue.py` — атомарная очередь эстафет: put через `O_CREAT|O_EXCL`, claim через
  `os.rename` (один том `D:`), `MAX_GENERATIONS=3` → `error/` + `dead_letter.flag` (пауза для владельца).
- `auto_handover.py` — 1-командная автоэстафета (V1, 19.12.2026): `--estafeta <путь> --topic "<тема>" [--dry-run] [--json] [--force] [--visible] [--owner-ack]`; проверяет файл (не пустой, 11 разделов, свежесть), строит короткий русский стартовый промпт, открывает новое чистое окно Kilo (проверенный путь дома: `Code.exe --new-window` + палитра + вставка буфером + Enter; фолбэк `cli_open` `kilo.exe run --auto`, затем URI), пишет `log\urn\session_manager\handover.log` + `handover.state.json` (анти-цикл ≤3 по теме; паузу снимает только владелец `--owner-ack`); подтверждение приёма — по `kilo.db` (`mode=ro`). Регламент — `IDE\SKILL_ide_handover.md` §3.1.
- `noga.py` — замер окна Kilo; путь `key_rule` — параметр (`--key-rule`/`SESSION_MANAGER_KEY_RULE`).
- `launch.bat` — единственный launch-origin (ASCII, скрытный запуск по `Python\SKILL_python_hidden_run.md` §3).
- `session_cli.py` — CLI-мост: `status`, `list`, `measure`, `handover`, `ack`, `health`; `--json`, `--processes`, `--paths`.
- `session_api.py` / `session_api_adapter.py` — файловый API `api\in\*.json` → `api\out\*.json`, `build_api()`.
- `session_engine.py` — Python-мост и текстовый формат вывода, тот же разбор данных, что CLI/API.
- `core\breaker.py` — Circuit Breaker поколений: реальный прогресс (git / чек-лист / изменения
  разделов 2, 5, 6 эстафеты); пороги — `config\autohandover.json` → `breaker`
  (`max_no_progress`, `max_same_error`, `cooldown_sec`; env `SESSION_MANAGER_BREAKER_*` — override),
  при срабатывании → `dead_letter.flag` + `breaker_notice.log`.
- `core\packet.py` — пакет эстафеты по `IDE\SKILL_ide_handover.md` §3: 11 обязательных разделов
  + поле `mode:` в шапке; parse/render (lossless: неизвестные разделы сохраняются) и validate.
- `core\ralph_runner.py` — автономный внешний цикл `kilo.exe run --auto`: свежий процесс на шаг,
  компактный промпт по `IDE\SKILL_ide_start_prompt.md` §7 со ссылками на закон и скиллы, `mode:` из
  шапки эстафеты; интеграция с `breaker.py` и `noga.py` (`--dry-run` без запуска LLM).
- `self_diag.py` — самодиагностика: lock-owner, `pid_alive`, целостность реестра, пороги (порядок `downshift < handover < stop < compress` только из `config\key_rule.json`), `kilo.exe`, зависшие/мёртвые задачи, доступность путей.
- `tests\` — канонизация, claim-очередь, shims, паттерны, SKILL_MAP ast, мосты и self-diag.

## Этап 3 (12.12.2026)
- `core\guards.py` `step_rate` — калибровка: окно 20 шагов (`STEP_WINDOW`) + отсечение
  начального прогрева кэша (`WARMUP_STEPS`); считаются только положительные приросты —
  прогноз шагов до 90%/95% перестал завышать.
- `core\claim_queue.py` — `peek()` (read-only взгляд на задачу для готовой пары).
- Auto-Handover (`core\loop_watch.py`): готовая пара = `ESTAFETA_<ТЕМА>.md` с точным
  `session=<ses_>` + ACK-задача в `claim_queue`; дедуп по журналу урны ДО claim,
  `generation <= 3`, иначе `error/` + `dead_letter.flag` (пауза).
  `enabled` включён владельцем, `mode` — `cli` (`kilo.exe run --auto`), `visible_console: false`;
  legacy-поля `vscode_gui` (`code_exe`, `palette_command`, `gui_settle_sec`, `uri_template`)
  из `config\autohandover.json` удалены (ручной GUI-режим берёт дефолты в `loop_watch.py`).
- Дашборд витрины (порт 8765): маршрут `/api/sessions` (`tools\agent\web\routes_sessions.py`,
  только чтение реестра) + виджет «Живые окна» (полоска зелёная / жёлтая 82% / красная 90%,
  прогноз ходов, статус защиты). Пороги — из `config\key_rule.json`, в UI не дублируются.

## Переходники (страховка, снимаются после подтверждения)
- `D:\AI\tools\agent\loop_watch\loop_watch.py` → `core\loop_watch.py`
- `D:\AI\tools\chrome_kilo_bridge\noga.py` → `noga.py`
Оригиналы — `D:\AI\tmp\log\urn\kilo\session_manager_arch\backup\`.

## Запуск тестов
`python -X utf8 tests\test_key_rule.py` · `test_claim_queue.py` · `test_shims.py` · `test_patterns.py` ·
`test_guards.py` · `test_guard_wiring.py` (wiring `once -> inbox_<ses_>.md`) · `test_autohandover.py`
(готовая пара + generation>3, dry-run в `PROBA\`) · `test_breaker.py` · `test_packet.py` ·
`test_ralph_runner.py` · `test_claim_stale_lock.py` · `test_sessions_route.py` ·
`test_session_bridges.py` · `check_skillmap_ast.py core\loop_watch.py`

## Машинные мосты для ИИ (15.12.2026, «Четыре руки»)
- Провайдеры (`core\providers\`): единый интерфейс `list_sessions` / `read_usage` / `launch_next`;
  драйверы `kilo.py` (`kilo.db` mode=ro, `kilo.exe` — `CREATE_NO_WINDOW`) и `cline.py`
  (стандартный и портативный VS Code: `globalStorage\saoudrizwan.claude-dev\tasks\<id>\ui_messages.json`
  и `api_conversation_history.json`; used = input + cache read, limit = `contextWindow`,
  крайний запас 131072). Автовыбор: `"provider": "auto"` в `config\autohandover.json`
  (env `SESSION_MANAGER_PROVIDER`); подключён в `noga.py`, `core\loop_watch.py`,
  `core\ralph_runner.py`, `self_diag.py`.
- Машинные команды (CLI `session_cli.py`, файловый API `api\in\` -> `api\out\`, `session_engine.py`):
  `measure` — JSON с `pct`, `zone`, `steps_left`, `provider`;
  `handover_emit` — атомарная сборка/обновление эстафеты по 11 разделам `packet.py` + ACK в `queue\incoming\`;
  `ralph_trigger` — фоновый запуск `core\ralph_runner.py` на `PLAN_*.md` / `ESTAFETA_*.md` (`CREATE_NO_WINDOW`);
  `breaker_check` — состояние предохранителя (CLOSED/OPEN/HALF_OPEN) + очередь.
- Контракт-гейт: `python -X utf8 D:\AI\tools\agent\dev\bridge_check.py` (класс Р, EXIT 0).
- Тесты: `tests\test_providers_multi.py`, `tests\test_ai_bridges.py` в составе `tests\run_all_tests.py`.

## Legacy write-ручки (26.12.2026, B3)

`handover`, `ack`, `handover_emit`, `ralph_trigger` — write-команды, но `apply:true` для них
не требуется: исторический контракт (зарегистрированы до гейта Эталона V3 §5, `apply` в схемах
нет). Гейт `apply_required` (`session_api.py:203-208`) действует только на команды с
`meta apply_required` (ныне `settings_set`). Пометки — в summary `tool.json`; поведение и схемы
не изменены.
