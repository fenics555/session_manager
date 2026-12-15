import contextlib
import io
import json
import os
import shutil
import sys

TEST_DIR = r"D:\AI\PROBA\sm_runner_test"
QUEUE = os.path.join(TEST_DIR, "queue")
WS = os.path.join(TEST_DIR, "ws")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import packet  # noqa: E402
import ralph_runner  # noqa: E402

if os.path.isdir(TEST_DIR):
    shutil.rmtree(TEST_DIR, ignore_errors=True)
os.makedirs(WS, exist_ok=True)
os.makedirs(QUEUE, exist_ok=True)
fails = 0


def ok(cond, label):
    global fails
    if cond:
        print("OK   " + label)
    else:
        print("FAIL: " + label)
        fails += 1


def run(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = ralph_runner.main(argv)
    return code, buf.getvalue()


pkt = packet.new_packet("RUN", "прогнать шаги", ["шаг A", "шаг B"], session="ses_test", instance="run-test")
packet.add_line(pkt, "facts", "`git status --porcelain` -> clean")
packet.add_line(pkt, "pitfalls", "повторять старый парсер")
path = os.path.join(TEST_DIR, "ESTAFETA_RUN.md")
packet.save(path, pkt)

code, out = run(["--estafeta", path, "--dry-run", "--json", "--workspace", WS, "--queue-root", QUEUE])
data = json.loads(out.strip().splitlines()[-1])
ok(code == 0 and data["reason"] == "dry-run", "dry-run: exit 0, без запуска LLM")
ok(data["legs"][0]["step"] == "шаг A", "dry-run: взят первый незакрытый пункт")
preview = data["legs"][0]["prompt_preview"]
full_prompt = ralph_runner.build_prompt(packet.load(path), "шаг A", path, WS, 1)
ok("шаг A" in full_prompt and path in full_prompt, "prompt: шаг и путь к эстафете")
ok("dir=run-test, mode=ПОШАГОВО]" in full_prompt and "Рабочая папка: %s" % WS in full_prompt,
   "prompt: dir=INSTANCE (не workspace), workspace в строке задачи")
ok("НЕТ ДАННЫХ (см. LLM\\SKILL_llm_ollama_index.md)" in full_prompt,
   "prompt: модель без данных -> НЕТ ДАННЫХ + ссылка на LLM индекс")
ok("Профильные скиллы (2–3, раздел 1 эстафеты): D:\\AI\\.clinerules; "
   "D:\\AI\\repo\\SKILL_index.md; D:\\AI\\repo\\IDE\\SKILL_ide_handover.md" in full_prompt,
   "prompt: 2–3 строки из раздела 1 эстафеты")
ok("Поэтапный план: раздел 4" in full_prompt and "ПОРЯДОК ЗАВЕРШЕНИЯ / ТЕКУЩИЙ ПЛАН" in full_prompt,
   "prompt: Вариант A — ссылка на раздел 4 как поэтапный план")
model_pkt = packet.new_packet("RUN", "модель", ["шаг A"], instance="run-test", model="qwen-test")
model_prompt = ralph_runner.build_prompt(model_pkt, "шаг A", path, WS, 1)
ok("Целевая модель: qwen-test." in model_prompt, "prompt: модель берётся из шапки эстафеты")
ok(preview.startswith("[START:") and "mode=ПОШАГОВО]" in preview, "preview: маяк с mode из шапки (ПОШАГОВО)")
lines = [ln for ln in full_prompt.splitlines() if ln.strip()]
ok(5 <= len(lines) <= 15, "prompt: компактен (5-15 строк, факт %d)" % len(lines))
ok("D:\\AI\\.clinerules" in full_prompt and "SKILL_index.md" in full_prompt
   and "SKILL_ide_handover.md" in full_prompt and "SKILL_ide_start_prompt.md" in full_prompt,
   "prompt: ссылки на закон и целевые скиллы")
ok("Главные правила дома" not in full_prompt and "120 строк" not in full_prompt
   and "КРАХ" not in full_prompt and "<promise>COMPLETE</promise>" not in full_prompt,
   "prompt: без пересказа правил и без маркера")
auto = packet.new_packet("AUTO", "режим", ["шаг A"], mode="АВТОНОМНО+ДИСПЕТЧЕР")
auto_prompt = ralph_runner.build_prompt(auto, "шаг A", path, WS, 1)
ok("mode=АВТОНОМНО+ДИСПЕТЧЕР]" in auto_prompt, "prompt: mode из шапки (АВТОНОМНО+ДИСПЕТЧЕР)")
raw = packet.render(pkt).replace("mode: ПОШАГОВО\n", "")
no_mode_prompt = ralph_runner.build_prompt(packet.parse(raw), "шаг A", path, WS, 1)
ok("mode=ПОШАГОВО]" in no_mode_prompt, "prompt: без mode в шапке -> ПОШАГОВО")
ok(data["legs"][0]["command"][1] == "run" and data["legs"][0]["command"][-1] == "--auto", "command: kilo run --auto")
cfg = ralph_runner.default_config()
ok(cfg.get("mode") == "cli" and cfg.get("visible_console") is False, "config: mode=cli, visible_console=false")
ok(all(k not in cfg for k in ("code_exe", "palette_command", "gui_settle_sec", "uri_template")),
   "config: legacy-поля vscode_gui удалены")
ok(cfg.get("breaker") == {"max_no_progress": 2, "max_same_error": 2, "cooldown_sec": 1800},
   "config: пороги breaker в autohandover.json")
ok(ralph_runner.breaker.MAX_NO_PROGRESS == 2 and ralph_runner.breaker.MAX_SAME_ERROR == 2
   and ralph_runner.breaker.COOLDOWN_SEC == 1800, "breaker: пороги прочитаны из конфига")
mism = packet.new_packet("MISM", "режим", ["шаг A"], instance="mism-test")
packet.set_section_text(mism, "leg_mode", "- [START: dir=mism-test, mode=АВТОНОМНО] — стоп.")
mism_path = os.path.join(TEST_DIR, "ESTAFETA_MISM.md")
packet.save(mism_path, mism)
code, out = run(["--estafeta", mism_path, "--dry-run", "--json", "--workspace", WS, "--queue-root", QUEUE])
data = json.loads(out.strip().splitlines()[-1])
ok(code == 4 and data["reason"].startswith("mode mismatch:"),
   "mode mismatch: отказ запуска LLM (exit 4)")
ph = packet.new_packet("PH", "заглушка", ["сделано"], instance="ph-test")
ph["checklist"][0]["checked"] = True
ph_path = os.path.join(TEST_DIR, "ESTAFETA_PH.md")
packet.save(ph_path, ph)
code, out = run(["--estafeta", ph_path, "--dry-run", "--json", "--workspace", WS, "--queue-root", QUEUE])
data = json.loads(out.strip().splitlines()[-1])
ok(code == 2 and data["reason"] == "no checklist items",
   "заглушка (заполнить) в разделе 10: complete не объявляется")
ok(ralph_runner.resolve_visible(cfg, False) is False, "resolve_visible: скрыто из конфига")
ok(ralph_runner.resolve_visible({"visible_console": True}, False) is True, "resolve_visible: true без --hidden")
orig_popen = ralph_runner.subprocess.Popen
try:
    captured = {}

    class FakeP:
        pid = 41

        def wait(self, timeout=None):
            return 0

    ralph_runner.subprocess.Popen = lambda *a, **k: (captured.update(k) or FakeP())
    ralph_runner.run_leg(["x"], WS, 5, visible=False)
    ok(captured.get("creationflags") == ralph_runner.CREATE_NO_WINDOW, "run_leg: CREATE_NO_WINDOW при скрытом окне")
    captured.clear()
    ralph_runner.run_leg(["x"], WS, 5, visible=True)
    ok(captured.get("creationflags") == ralph_runner.CREATE_NEW_CONSOLE, "run_leg: CREATE_NEW_CONSOLE при видимом окне")
finally:
    ralph_runner.subprocess.Popen = orig_popen

# уже завершённая эстафета (закрытый чек-лист, без маркера)
done = packet.new_packet("RUN", "готово", ["сделано"], session="ses_test")
done["checklist"][0]["checked"] = True
packet.add_line(done, "facts", "проверено")
packet.set_section_text(done, "leg_health", "- [НОГА: старт 09:00:00]")
done_path = os.path.join(TEST_DIR, "ESTAFETA_DONE.md")
packet.save(done_path, done)
code, out = run(["--estafeta", done_path, "--dry-run", "--json", "--workspace", WS, "--queue-root", QUEUE])
data = json.loads(out.strip().splitlines()[-1])
ok(code == 0 and data["reason"] == "already complete", "complete: не запускает цикл")

# OPEN breaker блокирует запуск
state = {"state": "OPEN", "generation": 2, "no_progress": 2, "same_error": 0,
         "last_error": None, "last_reason": "no progress", "opened_at": "2999-01-01 00:00:00",
         "total_opens": 1, "last_progress_generation": 0, "updated_at": ""}
with open(os.path.join(QUEUE, "breaker.json"), "w", encoding="utf-8") as f:
    json.dump(state, f)
code, out = run(["--estafeta", path, "--dry-run", "--json", "--workspace", WS, "--queue-root", QUEUE])
data = json.loads(out.strip().splitlines()[-1])
ok(code == 3 and "circuit open" in data["reason"], "breaker OPEN: запуск заблокирован (exit 3)")
ok(os.path.exists(os.path.join(QUEUE, "dead_letter.flag")), "breaker OPEN: dead_letter.flag")

# window: band из noga.measure сохраняется в legs[i].window
WIN_QUEUE = os.path.join(TEST_DIR, "queue_win")
os.makedirs(WIN_QUEUE, exist_ok=True)
win = packet.new_packet("WIN", "окно", ["шаг 1", "шаг 2"], session="ses_win", instance="WIN_TEST")
win_path = os.path.join(TEST_DIR, "ESTAFETA_WIN.md")
packet.save(win_path, win)
orig_run_leg = ralph_runner.run_leg
orig_measure = ralph_runner.measure_window
try:
    def fake_run(cmd, workspace, timeout_sec, visible=True):
        p = packet.load(win_path)
        for item in p["checklist"]:
            if not item["checked"]:
                item["checked"] = True
                break
        packet.add_line(p, "facts", "leg fact")
        if packet.counts(p)[1] == 0:
            packet.set_section_text(p, "leg_health", "- [НОГА: старт 09:00:00]")
        packet.save(win_path, p)
        return {"pid": 1, "code": 0, "timeout": False, "seconds": 0.1}

    ralph_runner.run_leg = fake_run
    ralph_runner.measure_window = lambda sid=None: {
        "ok": True, "status": "ok", "pct": 10, "den": 262144, "src": "argv",
        "band": {"downshift": 82, "stop": 90}}
    code, out = run(["--estafeta", win_path, "--json", "--workspace", WS,
                    "--queue-root", WIN_QUEUE, "--max-legs", "3"])
finally:
    ralph_runner.run_leg = orig_run_leg
    ralph_runner.measure_window = orig_measure
data = json.loads(out.strip().splitlines()[-1])
ok(code == 0 and data["reason"] == "complete", "window: цикл завершён за 2 ноги")
ok(data["legs"][0].get("window", {}).get("band", {}).get("stop") == 90
   and data["legs"][0]["window"]["band"].get("downshift") == 82,
   "window: band сохранён в legs[i].window")

print("провалов:", fails)
sys.exit(1 if fails else 0)
