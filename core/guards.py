CONSEC_ERRORS = 3
IDLE_MIN_CALLS = 6
IDLE_TEXT_AGE_SEC = 120


def forecast(used, den, rate, band):
    if not den or rate <= 0:
        return None
    to_down = (den * band["downshift"] / 100.0 - used) / rate
    to_stop = (den * band["stop"] / 100.0 - used) / rate
    return {"rate": rate, "steps_to_downshift": int(to_down), "steps_to_stop": int(to_stop)}


def retry_guard(calls, consec=CONSEC_ERRORS):
    if len(calls) < consec:
        return None
    tail = calls[-consec:]
    if all(err for _, err in tail) and len({key.split(":")[0] for key, _ in tail}) == 1:
        return tail[-1][0].split(":")[0]
    return None


def idle_guard(tool_calls, last_text_age_sec, min_calls=IDLE_MIN_CALLS, min_age=IDLE_TEXT_AGE_SEC):
    if len(tool_calls) >= min_calls and last_text_age_sec > min_age:
        return True
    return False


def step_rate(series):
    if len(series) < 2:
        return 0
    return (series[0] - series[-1]) / (len(series) - 1)


def supersede(prev, sid, canon):
    for e in prev.values():
        if e.get("canon") == canon and e.get("sid") != sid and e.get("status") != "archived":
            return e.get("sid")
    return None
