"""Local JSONL peer for process lifecycle tests; no network or credentials."""

import json
import sys
import time

scenario = sys.argv[1]
if "--version" in sys.argv:
    if scenario == "version_timeout":
        time.sleep(30)
    if scenario == "sandbox_failure":
        print("bwrap: fixture permission denied; secret-value", file=sys.stderr)
        raise SystemExit(1)
    versions={"wrong_version":"0.0.0", "version_0167":"0.167.0", "version_0169":"0.169.0", "version_future":"0.175.0", "version_preview":"0.169.0-beta.1", "malformed_version":"future", "missing_version":""}
    print("codex-cli " + versions.get(scenario,"0.166.0"))
    raise SystemExit(0)


def reply(data):
    wire = (json.dumps(data, ensure_ascii=False) + "\n").encode()
    if scenario == "fragmented":
        # Exercise partial JSON lines and a split UTF-8 code point.
        split = wire.find("ı".encode()) + 1 if "ı".encode() in wire else len(wire) // 2
        sys.stdout.buffer.write(wire[:split])
        sys.stdout.buffer.flush()
        time.sleep(0.02)
        wire = wire[split:]
    sys.stdout.buffer.write(wire)
    sys.stdout.buffer.flush()


for line in sys.stdin:
    data = json.loads(line)
    method = data.get("method")
    if "id" not in data:
        continue
    if method == "initialize":
        if scenario == "server_exit":
            raise SystemExit(1)
        if scenario == "initialize_timeout":
            continue
        if scenario == "malformed":
            reply({"id": data["id"], "result": None})
            continue
        if scenario == "initialize_error":
            reply({"id": data["id"], "error": {"code": -32602, "message": "fixture secret-value"}})
            continue
        result = {"codexHome": "/wrong" if scenario == "wrong_home" else "/state", "userAgent": "sınama"}
        if scenario == "missing_user_agent": result.pop("userAgent")
        if scenario == "malformed_user_agent": result["userAgent"] = []
        if scenario == "malformed_initialize": result = None
    elif method == "account/read":
        result = {"account": {"type": "chatgpt"} if scenario == "authenticated" else None}
    else:
        result = {}
    reply({"id": data["id"], "result": result})
