# -*- coding: utf-8 -*-
r"""paths.py — единый модуль корней session_manager по образцу AUDIT_PROGRAMM\check\_paths.py.

Все корни вычисляются от расположения файла (репо -> tools -> корень дома),
литералов дисков в коде нет. Дом чисел не трогается (config\key_rule.json).
Использование:
    from paths import AI_ROOT, TMP_LOG_DIR, URN_DIR, ESTAFETA_DIR, QUEUE_DIR, ...
"""
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent           # tools\session_manager
TOOLS_DIR = REPO_DIR.parent                          # tools
AI_ROOT = TOOLS_DIR.parent                           # корень дома

TMP_DIR = AI_ROOT / "tmp"
TMP_LOG_DIR = TMP_DIR / "log"
URN_DIR = TMP_LOG_DIR / "urn"
URN_CLINE = URN_DIR / "cline"
URN_SESSION = URN_DIR / "session_manager"

HANDOVER_LOG = URN_SESSION / "handover.log"
HANDOVER_STATE = URN_SESSION / "handover.state.json"
RETENTION_FILE = TMP_LOG_DIR / "retention.json"

AGENT_DIR = TOOLS_DIR / "agent"
REPO_SKILL_DIR = AI_ROOT / "repo"
SKILL_INDEX = REPO_SKILL_DIR / "SKILL_index.md"
ESTAFETA_DIR = AI_ROOT / "ЭСТАФЕТЫ"
CODE_EXE = AI_ROOT / "VSCode" / "Code.exe"
QUEUE_DIR = REPO_DIR / "queue"

KILO_DB = Path.home() / ".local" / "share" / "kilo" / "kilo.db"
