"""Автономный внешний цикл эстафеты поверх `kilo.exe run --auto`.

Один шаг = один свежий процесс Kilo (новый контекст). Состояние между ногами —
только файл эстафеты (`packet.py`, 11 разделов `IDE/SKILL_ide_handover.md` §3).
Защита — `breaker.py` (2 поколения без прогресса / 2 одинаковых сбоя -> пауза).
Контроль окна — `noga.py` (если удалось однозначно определить сессию).

CLI:
  python core\\ralph_runner.py --estafeta D:\\AI\\ЭСТАФЕТЫ\\ESTAFETA_X.md [--max-legs 10]
      [--dry-run] [--json] [--session ses_...] [--disable-window-stop]

Коды выхода: 0 — чек-лист закрыт, 2 — остановка без завершения (лимит/окно/формат),
3 — circuit breaker OPEN (пауза), 4 — ошибка конфигурации/файла.
"""

import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PARENT = os.path.dirname(HERE)
for _p in (HERE, PARENT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import breaker  # noqa: E402
import packet as packet_mod  # noqa: E402
import providers  # noqa: E402

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
MAX_PROMPT_CHARS = 12000


def resolve_visible(cfg, hidden):
    """Видимость окна ноги: конфиг `visible_console` минус флаг --hidden."""
    return bool(cfg.get("visible_console", True)) and not hidden


def default_config():
    path = os.path.join(PARENT, "config", "autohandover.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def measure_window(session_id=None):
    """Мягкая интеграция с noga: NO_MEASURE не блокирует цикл."""
    try:
        import noga  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": "NO_MEASURE", "error": str(exc)}
    try:
        return noga.measure(session_id or None, src="argv" if session_id else "registry")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": "NO_MEASURE", "error": str(exc)}


def _short(lines, limit=6, width=300):
    out = []
    for line in (lines or [])[:limit]:
        text = str(line).strip()
        if len(text) > width:
            text = text[:width] + "…"
        out.append("- " + text)
    return "\n".join(out) if out else "- (нет)"


def build_prompt(pkt, step, estafeta_path, workspace, leg):
    """Компактный стартовый промпт по `IDE/SKILL_ide_start_prompt.md` §7/§9 (Вариант A, 13 строк)."""
    pkt = pkt or {}
    mode = pkt.get("mode") or "ПОШАГОВО"
    dir_val = pkt.get("instance") or "none"
    model = pkt.get("model") or "НЕТ ДАННЫХ (см. LLM\\SKILL_llm_ollama_index.md)"
    prof = [ln.strip().lstrip("-*+ ").strip()
            for ln in packet_mod.section_text(pkt, "read_first").splitlines()
            if ln.strip()][:3]
    prof_line = "; ".join(prof) if prof else "НЕТ ДАННЫХ (раздел 1 не заполнен)"
    prompt = "\n".join([
        "[START: dir=%s, mode=%s] Эстафета: %s, шаг %d." % (
            dir_val, mode, os.path.basename(estafeta_path or ""), leg),
        "Правила дома: D:\\AI\\.clinerules (Kilo через AGENTS.md — прочти первым); "
        "карта скиллов: D:\\AI\\repo\\SKILL_index.md.",
        "Задача: выполни шаг «%s» по эстафете %s. Рабочая папка: %s." % (
            step or "-", estafeta_path, workspace),
        "Целевая модель: %s." % model,
        "Режим: %s — продолжать строго в нём; смена только по команде владельца "
        "(D:\\AI\\repo\\IDE\\SKILL_ide_handover.md §3 п.11)." % mode,
        "Скиллы к прочтению (базовые): D:\\AI\\.clinerules; D:\\AI\\repo\\CORE\\SKILL_core_recon.md; "
        "D:\\AI\\repo\\CORE\\SKILL_core_edit_gotchas.md; "
        "D:\\AI\\repo\\CORE\\SKILL_core_anti_hallucination.md.",
        "Профильные скиллы (2–3, раздел 1 эстафеты): %s" % prof_line,
        "Красные линии: .clinerules §КРАСНЫЕ ЛИНИИ.",
        "Развилка среды: D:\\AI\\repo\\IDE\\SKILL_ide_start_prompt.md §4; "
        "нарезка субагентов: D:\\AI\\repo\\IDE\\SKILL_ide_subagent_orchestration.md.",
        "Поэтапный план: раздел 4 «ПОРЯДОК ЗАВЕРШЕНИЯ / ТЕКУЩИЙ ПЛАН» эстафеты; "
        "критерий приёмки — там же.",
        "НЕ трогать: раздел 3 «СТОП-ЛИСТ» эстафеты и файлы вне темы.",
        "Критерий приёмки: отметь [x] в разделе 4, обнови разделы 2, 5, 6 и 10 эстафеты "
        "(строка жизни ноги [НОГА: …], без «(заполнить)») фактами с диска "
        "(Select-String/чтение/тест).",
        "Телеметрия: стартовый паспорт и футер — .clinerules §1.7.",
    ])
    return prompt[:MAX_PROMPT_CHARS]


def build_command(cfg, prompt, title, workspace, provider=None):
    if provider is not None:
        cmd = provider.launch_command(prompt, title=title, workspace=workspace)
        if cmd:
            return cmd
    cli = cfg.get("cli") or ""
    return [cli, "run", prompt, "--dir", workspace, "--title", title, "--auto"]


def run_leg(cmd, workspace, timeout_sec, visible=True):
    flags = CREATE_NEW_CONSOLE if visible else CREATE_NO_WINDOW
    started = time.time()
    proc = subprocess.Popen(cmd, cwd=workspace, creationflags=flags)
    try:
        code = proc.wait(timeout=timeout_sec)
        timed_out = False
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=CREATE_NO_WINDOW, timeout=20)
        except Exception:  # noqa: BLE001
            proc.kill()
        code = None
    return {"pid": proc.pid, "code": code, "timeout": timed_out,
            "seconds": round(time.time() - started, 1)}


def _read_packet(path):
    with open(path, encoding="utf-8") as f:
        return packet_mod.parse(f.read())


def _summary(**kw):
    base = {"runner": "ralph_runner", "estafeta": None, "legs": [], "breaker": None,
            "exit_code": 0, "reason": "", "provider": None}
    base.update(kw)
    return base


def _emit(summary, as_json):
    if as_json:
        print(json.dumps(summary, ensure_ascii=False))
    else:
        print("ralph_runner: exit=%s reason=%s legs=%d" % (
            summary["exit_code"], summary["reason"], len(summary["legs"])))
        if summary.get("breaker"):
            print("  " + breaker.status_line(summary["breaker"]))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Ralph loop over kilo.exe run --auto")
    ap.add_argument("--estafeta", required=True)
    ap.add_argument("--workspace", default=None)
    ap.add_argument("--max-legs", type=int, default=10)
    ap.add_argument("--max-steps", type=int, default=None)
    ap.add_argument("--timeout-sec", type=int, default=1800)
    ap.add_argument("--session", default=None)
    ap.add_argument("--queue-root", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--hidden", action="store_true")
    ap.add_argument("--disable-window-stop", action="store_true")
    ap.add_argument("--provider", default=None)
    args = ap.parse_args(argv)

    cfg = default_config()
    provider = providers.get_provider(name=args.provider, cfg=cfg)
    workspace = args.workspace or cfg.get("workspace") or r"D:\AI"
    queue_root = args.queue_root or cfg.get("queue_root") or breaker.default_queue_root()
    estafeta = os.path.abspath(args.estafeta)
    if not os.path.isfile(estafeta):
        _emit(_summary(estafeta=estafeta, exit_code=4, reason="estafeta not found"), args.json)
        return 4

    pkt = _read_packet(estafeta)
    conflict = packet_mod.mode_conflict(pkt)
    if conflict:
        _emit(_summary(estafeta=estafeta, exit_code=4,
                       reason="mode mismatch: header=%s, section11=%s" % conflict), args.json)
        return 4
    state = breaker.load(os.path.join(queue_root, "breaker.json"))
    state, halted = breaker.gate(state, queue_root)
    if halted:
        breaker.write_pause("circuit open before run: %s" % state.get("last_reason"),
                            queue_root=queue_root, generation=state.get("generation"))
        _emit(_summary(estafeta=estafeta, breaker=state, exit_code=3,
                       reason="circuit open: %s" % state.get("last_reason")), args.json)
        return 3

    if packet_mod.is_complete(pkt):
        state, decision = breaker.update(state, state.get("generation") or 0, True, completed=True)
        breaker.save(state, os.path.join(queue_root, "breaker.json"))
        _emit(_summary(estafeta=estafeta, breaker=state, exit_code=0, reason="already complete"), args.json)
        return 0

    summary = _summary(estafeta=estafeta)
    code = 2
    for leg in range(1, max(1, args.max_steps or args.max_legs) + 1):
        before_pkt = _read_packet(estafeta)
        _, before_unchecked = packet_mod.counts(before_pkt)
        step = packet_mod.next_step(before_pkt)
        if not step:
            summary["reason"] = "no checklist items"
            code = 2
            break
        prompt = build_prompt(before_pkt, step, estafeta, workspace, leg)
        cmd = build_command(cfg, prompt, "ralph-%s-leg%d" % (before_pkt.get("instance") or "estafeta", leg), workspace, provider=provider)
        entry = {"leg": leg, "step": step,
                 "prompt_preview": prompt[:500],
                 "command": [cmd[0], "run", "<prompt>"] + cmd[3:]}
        if args.dry_run:
            summary["legs"].append(entry)
            summary["reason"] = "dry-run"
            summary["exit_code"] = 0
            summary["breaker"] = state
            _emit(summary, args.json)
            return 0

        before_git = breaker.git_snapshot(workspace)
        result = run_leg(cmd, workspace, args.timeout_sec, visible=resolve_visible(cfg, args.hidden))
        try:
            after_pkt = _read_packet(estafeta)
        except Exception as exc:  # noqa: BLE001
            summary["reason"] = "estafeta lost after leg %d: %s" % (leg, exc)
            code = 4
            break
        after_git = breaker.git_snapshot(workspace)
        _, after_unchecked = packet_mod.counts(after_pkt)
        content_changed = any(
            packet_mod.section_text(after_pkt, key) != packet_mod.section_text(before_pkt, key)
            for key in ("facts", "done_skills", "pitfalls"))
        progressed = breaker.observe(before_git, after_git, before_unchecked, after_unchecked, content_changed)
        error_sig = None if result["code"] == 0 else ("timeout" if result["timeout"] else "exit:%s" % result["code"])
        state, decision = breaker.update(state, leg, progressed, error_sig,
                                         completed=packet_mod.is_complete(after_pkt))
        breaker.save(state, os.path.join(queue_root, "breaker.json"))
        entry.update({"pid": result["pid"], "code": result["code"], "timeout": result["timeout"],
                      "seconds": result["seconds"], "progress": progressed,
                      "unchecked_before": before_unchecked, "unchecked_after": after_unchecked,
                      "content_changed": content_changed, "breaker": state.get("state")})
        summary["legs"].append(entry)

        if decision["halt"]:
            breaker.write_pause(decision["reason"], queue_root=queue_root, generation=leg,
                                note="estafeta=%s" % os.path.basename(estafeta))
            summary.update({"breaker": state, "exit_code": 3,
                            "reason": "breaker OPEN: %s" % decision["reason"]})
            code = 3
            break

        if packet_mod.is_complete(after_pkt):
            code = 0
            summary["reason"] = "complete"
            break

        if not args.disable_window_stop:
            measured = measure_window(args.session)
            entry["window"] = {k: measured.get(k) for k in ("ok", "status", "pct", "den", "src", "band")}
            if measured.get("ok") and measured.get("pct") is not None:
                band = measured.get("band") or {}
                stop = band.get("stop")
                if stop is not None and measured["pct"] > stop:
                    breaker.write_pause("window %s%% > stop %s%%" % (measured["pct"], stop),
                                        queue_root=queue_root, generation=leg,
                                        note="estafeta=%s" % os.path.basename(estafeta))
                    summary.update({"breaker": state, "exit_code": 2,
                                    "reason": "window %s%% > stop %s%%" % (measured["pct"], stop)})
                    code = 2
                    break

    if not summary.get("reason"):
        summary["reason"] = "max legs reached without completion"
        code = 2

    summary["breaker"] = state
    summary["exit_code"] = code
    _emit(summary, args.json)
    return code


if __name__ == "__main__":
    sys.exit(main())
