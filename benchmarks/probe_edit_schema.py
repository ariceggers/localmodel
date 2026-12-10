"""Replay the first incomplete edit, changing only the wire response constraint."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import time

b = runpy.run_path(str(Path(__file__).with_name("compare_aider.py")))
app = b["app"]
parser = argparse.ArgumentParser()
parser.add_argument("trial", type=Path)
parser.add_argument("format", choices=["json", "schema"])
parser.add_argument("out", type=Path)
args = parser.parse_args()
issue = next(i for i in b["ISSUES"] if i.name == "resume-operations")
parent, baseline, tests = b["inputs"](issue)
source = (args.trial / "focus.py").read_text()
assert hashlib.sha256(source.encode()).hexdigest() == "8cc437fcbf3b29e28bc2e3d7169435cff4cf26d7207bc0c248b2b56c1258bf96"
events = map(json.loads, (args.trial / "inference.jsonl").read_text().splitlines())
messages = next(e["messages"] for e in events if e.get("messages") and e["messages"][-1]["content"].startswith("No edit applied."))
failed = json.loads(messages[-2]["content"])
assert failed["action"] == "edit" and failed["path"] == "focus.py" and "new" not in failed and source.count(failed["old"]) == 1
model = os.environ["MODEL"]
gpu = app.prepare("ollama:" + model, allow_cpu=True)
assert gpu["digest"] == "e33b59c26042cdde2bb5ba2e26ed1d76f7747fdcc5c230217d18c816c26ff8ba"
edit = {"type": "object", "properties": {key: {"type": "string", "enum": [value]} for key, value in failed.items()},
        "required": ["action", "path", "old", "new"], "additionalProperties": False}
edit["properties"]["new"] = {"type": "string"}
decline = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"], "additionalProperties": False}
fmt = {"anyOf": [edit, decline]} if args.format == "schema" else "json"
payload = {"model": model, "messages": messages, "stream": False, "think": False, "keep_alive": "5m",
           "format": fmt, "options": {"num_ctx": app.CONTEXT, "num_predict": 2048, "temperature": 0}}
args.out.mkdir()
(args.out / "request.json").write_text(json.dumps(payload))
start = time.monotonic()
result = app.api("chat", payload, timeout=300)
reply = app.assistant_content(result.get("message"), result.get("done_reason"))
(args.out / "reply.txt").write_text(reply)
report = {"seconds": round(time.monotonic() - start, 2), "model": model, "gpu": gpu, "format": args.format,
          "proposed": False, "changed": False, "finish_reason": result.get("done_reason")}
with app.bench_workspace({"focus.py": source}) as root:
    try:
        call = app.parse_action_reply(reply)
        if call.get("action") == "edit" and all(call.get(k) == v for k, v in failed.items()):
            report["proposed"] = True
            target = app.RepairTarget("focus.py")
            report["tool_result"] = app.file_tool(root, call, {}, target)
        else:
            report["other_response"] = call
    except (ValueError, OSError, app.LauncherError) as exc:
        report["error"] = str(exc)
    draft = app.bench_read(root, "focus.py")
report["changed"] = draft != source
(args.out / "focus.py").write_text(draft)
try:
    submitted = b["apply_edit"](baseline, draft, issue.symbols)
    report["public"], log = b["public_example"](submitted, issue)
    (args.out / "public.log").write_text(log)
    report["private"], log = b["grade"](submitted, tests, issue.tests)
    (args.out / "private.log").write_text(log)
except (ValueError, SyntaxError, RecursionError) as exc:
    report["grading_error"] = str(exc)
(args.out / "probe.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report))
