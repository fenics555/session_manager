import hashlib
import unicodedata

CONSEC_ERRORS = 3
IDLE_MIN_CALLS = 6
IDLE_TEXT_AGE_SEC = 120
STEP_WINDOW = 20
WARMUP_STEPS = 3


def forecast(used, den, rate, band):
    if not den or rate <= 0:
        return None
    to_down = (den * band["downshift"] / 100.0 - used) / rate
    to_stop = (den * band["stop"] / 100.0 - used) / rate
    out = {"rate": rate, "steps_to_downshift": int(to_down), "steps_to_stop": int(to_stop)}
    handover = band.get("handover")
    if handover:
        out["steps_to_handover"] = int((den * handover / 100.0 - used) / rate)
    return out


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


def step_rate(series, window=STEP_WINDOW, warmup=WARMUP_STEPS):
    # series — step-finish от новых к старым; калибровка (Этап 3): окно 20 шагов +
    # отсечение начального прогрева кэша, иначе прогноз шагов до 90/95 завышен.
    if len(series) < 2:
        return 0
    chrono = list(reversed(series))
    if len(chrono) > warmup + 1:
        chrono = chrono[warmup:]
    chrono = chrono[-window:]
    if len(chrono) < 2:
        return 0
    deltas = [b - a for a, b in zip(chrono, chrono[1:]) if b > a]
    if not deltas:
        return 0
    return round(sum(deltas) / len(deltas), 1)


def zone(pct, band):
    # Зоны по IDE\SKILL_ide_noga_health.md §2.1; числа — только из bands(key_rule.json).
    # 78 — подготовка (ОРАНЖЕВАЯ), 82 — критический порог автоэстафеты (КРИТИЧЕСКАЯ), 85 — стоп (КРАСНАЯ).
    if not band or pct is None:
        return ""
    green = int(band.get("green_max") or 0)
    down = int(band.get("downshift") or 0)
    handover = int(band.get("handover") or 0)
    stop = int(band.get("stop") or 0)
    if pct > stop:
        return "КРАСНАЯ"
    if handover and pct >= handover:
        return "КРИТИЧЕСКАЯ"
    if pct >= down:
        return "ОРАНЖЕВАЯ"
    if pct > green:
        return "ЖЁЛТАЯ"
    return "ЗЕЛЁНАЯ"


def supersede(prev, sid, canon):
    for e in prev.values():
        if e.get("canon") == canon and e.get("sid") != sid and e.get("status") != "archived":
            return e.get("sid")
    return None


def canonize_key(text, kr):
    # Дом формулы — config/key_rule.json. Слово владельца 22.12.2026 (В1): маяк
    # "[START: …]" из канонизации исключён; ключ — по строке ТЕМА:, иначе — по
    # содержимому после маяка; instance = хеш полного norm_fragment (параллельные
    # ноги с одинаковым dir=FIX_* больше не сталкиваются). Без маяка — прежнее поведение.
    kr = kr or {}
    t = str(text or "")
    beacon = kr.get("beacon") or "[START:"
    key_line = kr.get("key_line") or "ТЕМА:"
    lines = t.splitlines()
    beacon_hit = any(ln.strip().lower().startswith(beacon.lower()) for ln in lines)
    kl = next((ln for ln in lines if key_line.lower() in ln.lower()), None)
    src = kl.split(":", 1)[1] if kl and ":" in kl else "\n".join(
        ln for ln in lines if not ln.strip().lower().startswith(beacon.lower()))
    if not src:
        src = t
    s = src
    for step in (kr.get("steps") or ["NFKC", "casefold", "NFC"]):
        s = s.casefold() if step == "casefold" else unicodedata.normalize(step, s)
    join = kr.get("join") or "-"
    min_len = int(kr.get("token_min_len") or 2)
    first_n = int(kr.get("first_tokens") or 3)
    max_len = int(kr.get("max_len") or 64)
    marker = kr.get("marker") or "INSTANCE:"
    toks, cur = [], []
    for ch in s:
        if unicodedata.category(ch)[0] in ("L", "N"):
            cur.append(ch)
        elif cur:
            toks.append("".join(cur))
            cur = []
    if cur:
        toks.append("".join(cur))
    toks = [x for x in toks if len(x) >= min_len]
    norm_fragment = join.join(toks)
    canon = join.join(toks[:first_n])[:max_len]
    if beacon_hit or kl:
        instance = marker + hashlib.md5(norm_fragment.encode("utf-8")).hexdigest()[: int(kr.get("hash_len") or 10)]
    else:
        instance = marker + canon
    return norm_fragment, canon, instance
