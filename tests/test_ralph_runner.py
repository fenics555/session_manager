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
pkt["evidence"] = ["`git status --porcelain` -> clean"]
pkt["dead_ends"] = ["повторять старый парсер"]
path = os.path.join(TEST_DIR, "ESTAFETA_RUN.md")
packet.save(path, pkt)

code, out = run(["--estafeta", path, "--dry-run", "--json", "--workspace", WS, "--queue-root", QUEUE])
data = json.loads(out.strip().splitlines()[-1])
ok(code == 0 and data["reason"] == "dry-run", "dry-run: exit 0, без запуска LLM")
ok(data["legs"][0]["step"] == "шаг A", "dry-run: взят первый незакрытый пункт")
preview = data["legs"][0]["prompt_preview"]
ok("шаг A" in preview and "Dead-ends" in preview, "prompt: шаг + dead-ends")
full_prompt = ralph_runner.build_prompt(packet.load(path), "шаг A", path, WS, 1)
ok(packet.MARKER in full_prompt, "prompt: маркер завершения")
ok(data["legs"][0]["command"][1] == "run" and data["legs"][0]["command"][-1] == "--auto", "command: kilo run --auto")

# уже завершённая эстафета
done = packet.new_packet("RUN", "готово", ["сделано"], session="ses_test")
done["checklist"][0]["checked"] = True
done["marker"] = True
done["evidence"] = ["проверено"]
done["dead_ends"] = ["нет"]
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

# build_prompt finalize
prompt = ralph_runner.build_prompt(packet.parse(open(done_path, encoding="utf-8").read()),
                                   "", done_path, WS, 1, finalize=True)
ok(packet.MARKER in prompt and "Чек-лист закрыт" in prompt, "finalize prompt просит маркер")

print("провалов:", fails)
sys.exit(1 if fails else 0)
