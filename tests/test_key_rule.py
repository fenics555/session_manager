import hashlib
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))
import loop_watch as lw

kr = lw.key_rule()
if not kr:
    print("FAIL: key_rule.json не читается")
    sys.exit(1)

fails = 0
for v in kr.get("test_vectors", []):
    nf, canon, inst = lw.canonize(v["input"])
    exp = (v.get("norm_fragment"), v.get("canon"), v.get("instance"))
    if exp[2] == "INSTANCE:<hash>":
        cc = kr.get("canonicalization") or {}
        exp = (exp[0], exp[1], (cc.get("marker") or "INSTANCE:") +
               hashlib.md5(exp[0].encode("utf-8")).hexdigest()[: int(cc.get("hash_len") or 10)])
    got = (nf, canon, inst)
    ok = got == exp
    print(("OK   " if ok else "FAIL ") + json.dumps(v["input"], ensure_ascii=False) + " -> " + canon)
    if not ok:
        print("   ожидалось:", json.dumps(exp, ensure_ascii=False))
        print("   получено:  ", json.dumps(got, ensure_ascii=False))
        fails += 1

b1 = lw.bands_for_limit(131072)
b2 = lw.bands_for_limit(262144)
print("bands le_131072:", json.dumps(b1, ensure_ascii=False))
print("bands ge_262144:", json.dumps(b2, ensure_ascii=False))
if b1 != {"green_max": 45, "downshift": 78, "handover": 82, "stop": 85, "compress": 88}:
    print("FAIL bands le_131072")
    fails += 1
if b2 != {"green_max": 45, "downshift": 78, "handover": 82, "stop": 85, "compress": 88}:
    print("FAIL bands ge_262144")
    fails += 1

print("векторов:", len(kr.get("test_vectors", [])), "провалов:", fails)
sys.exit(1 if fails else 0)
