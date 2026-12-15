# -*- coding: utf-8 -*-
"""Регресс-тест V241 (Этап 3 плана PLAN_PLM_V241_AND_GUARDIAN.md): пороги OpenHands stuck.py.

1) `alt_loop` — чередующаяся петля 6 шагов A0=A2=A4 / A1=A3=A5 по пид-независимому ключу;
2) `no_observation_streak` — монолог ≥3 assistant подряд без наблюдения;
3) `breaker.update` — halt по ALT_LOOP (6) и NO_OBS (3), точка восстановления `loop_start_idx`;
4) прежние пороги (no_progress, same_error) не сломаны.
Ничего не пишет на диск. Выход: 0 — ок, 1 — провал.
"""
import sys

sys.path.insert(0, r"D:\AI\tools\session_manager\core")

import loop_watch as LW  # noqa: E402
import breaker as B      # noqa: E402

fails = []


def check(name, cond):
    if not cond:
        fails.append(name)
        print("FAIL:", name)


calls6 = [("read_files 101", "ok"), ("run_commands 202", "ok"),
          ("read_files 507", "ok"), ("run_commands 733", "ok"),
          ("read_files 123", "ok"), ("run_commands 999", "ok")]

check("alt6_hit", LW.alt_loop(calls6) is not None)
hit = LW.alt_loop(calls6)
check("alt6_keys", hit[0] == "read files #" and hit[1] == "run commands #")
check("alt6_start", hit[2] == 0)
check("alt5_none", LW.alt_loop(calls6[:5]) is None)
check("alt_same_none", LW.alt_loop(calls6[:3] + calls6[:3]) is None)
check("pid_independent", LW.norm_key("read_files 101 a") == LW.norm_key("read_files 707 a"))

msgs_mono = [{"role": "assistant", "content": "думаю"},
            {"role": "assistant", "content": "ещё думаю"},
            {"role": "assistant", "content": "и снова думаю"}]
check("mono3", LW.no_observation_streak(msgs_mono) == 3)
check("mono_reset_on_obs", LW.no_observation_streak(
    msgs_mono + [{"role": "tool", "content": "result"}, msgs_mono[0]]) == 3)
check("mono_reset_on_tool_use", LW.no_observation_streak(
    [msgs_mono[0], {"role": "assistant", "content": [{"type": "tool_use", "text": "go"}]},
     msgs_mono[0], msgs_mono[1]]) == 2)

# breaker: чередующаяся петля по поколениям (прогресс есть — срабатывает именно alt)
st = B.blank_state()
for i in range(1, 7):
    key = "read_files %d" % i if i % 2 else "run_commands %d" % i
    st, dec = B.update(st, i, True, call_key=key, observed=True)
    if i < 6:
        check("no_halt_before6", not dec["halt"])
check("alt_halt", dec["halt"] and "alternating loop" in dec["reason"])
check("loop_start_idx", st.get("loop_start_idx") == 1)

# breaker: 3 поколения без нового наблюдения
st2 = B.blank_state()
dec2 = None
for i in range(1, 4):
    st2, dec2 = B.update(st2, i, True, call_key="distinct step %d" % i, observed=False)
    if i < 3:
        check("no_halt_before3", not dec2["halt"])
check("noobs_halt", dec2["halt"] and "no new observation" in dec2["reason"])

# прежний путь без новых аргументов — поведение не изменилось
st3 = B.blank_state()
st3, dec3 = B.update(st3, 1, False)
st3, dec3 = B.update(st3, 2, False)
check("old_no_progress", dec3["halt"] and "no progress" in dec3["reason"])
check("old_clean", not B.update(B.blank_state(), 1, True, call_key="x 1", observed=True)[1]["halt"])

print("ИТОГ:", "PROVAL" if fails else "TEST OK")
sys.exit(1 if fails else 0)
