"""Integration check for the actual two clients. No model weights or GPU results are involved."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from threading import Thread

bench = runpy.run_path(str(Path(__file__).resolve().parents[1] / "benchmarks/compare_aider.py"))


def main(aider):
    issue = bench["ISSUES"][0]
    _, baseline, _ = bench["inputs"](issue)
    old = bench["focus"](baseline, issue.symbols).rstrip()
    new = bench["focus"](bench["git"]("show", issue.fix + ":localmodel"), issue.symbols).rstrip()
    model = "qwen2.5-coder:7b"
    requests = []

    class Server(BaseHTTPRequestHandler):
        def reply(self, body):
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.reply({"models": [{"name": model, "digest": "fixture", "size_vram": 1}], "version": "test"})

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/show":
                self.reply({"details": {"family": "qwen2"}, "model_info": {"qwen2.context_length": 8192}})
                return
            if self.path != "/api/chat":
                self.send_error(404)
                return
            if payload["options"].get("num_predict") == 128 and len(payload["messages"]) == 1:
                answer = '{"answer":"ready"}'
            else:
                requests.append(payload)
                if payload.get("format") == "json":
                    action = {"action": "write", "path": "focus.py", "text": new + "\n"}
                    answer = json.dumps(action if len(requests) == 1 else {"answer": "Updated focus.py."})
                else:
                    answer = "focus.py\n```python\n<<<<<<< SEARCH\n" + old + "\n=======\n" + new + "\n>>>>>>> REPLACE\n```"
            self.reply({"model": model, "created_at": "2025-01-01T00:00:00Z", "done": True, "done_reason": "stop",
                        "message": {"role": "assistant", "content": answer}, "prompt_eval_count": 10, "eval_count": 20})

    with HTTPServer(("127.0.0.1", 11434), Server) as server, tempfile.TemporaryDirectory() as temp:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for tool in ("localmodel", "aider"):
                start = len(requests)
                folder = Path(temp) / tool
                command = [sys.executable, str(bench["SCRIPT"]), "--tool", tool, "--model", model,
                           "--case", issue.name, "--aider", aider if tool == "aider" else "/no-such-aider",
                           "--timeout", "120", "--output", str(folder)]
                result = subprocess.run(command)
                report = json.loads((folder / "report.json").read_text())
                assert report["tools"] == [tool]
                entry, = report["trials"]
                if result.returncode or not entry["passed"] or entry["tool"] != tool:
                    log = folder / (issue.name + "-" + tool) / "agent.log"
                    raise RuntimeError(f"{tool} failed: {entry}\n{log.read_text()[-4000:]}")
                calls = requests[start:]
                assert calls and all(p["model"] == model and p["options"]["num_ctx"] == 8192
                                     and p["options"]["temperature"] == 0 and p["options"]["num_predict"] == 2048
                                     for p in calls), [(p["model"], p.get("options")) for p in calls]
                print(f"{tool}: same model parameters; reference patch passed")
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main(sys.argv[1])
