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

print("провалов:", fails)
sys.exit(1 if fails else 0)
