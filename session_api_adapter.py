from session_api import build_api, CommandError, AgentApi

def main(argv=None):
    try:
        import sys
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    base = None
    if "--base" in argv:
        i = argv.index("--base")
        if i + 1 < len(argv):
            base = argv[i + 1]
    api = build_api(base_dir=base)
    print("session_manager API adapter:", len(api.schema()))
    for c in api.schema():
        print("  %-12s %s" % (c["cmd"], c["doc"]))
    if "--once" in argv:
        print("ok:", api.exec({"cmd": "health", "paths": {}}))

if __name__ == "__main__":
    main()
