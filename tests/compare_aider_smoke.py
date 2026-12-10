"""Integration check for the actual two clients. No model weights or GPU results are involved."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from threading import Thread
from unittest.mock import patch

bench = runpy.run_path(str(Path(__file__).resolve().parents[1] / "benchmarks/compare_aider.py"))


def check_worker_timeout():
    app = bench["app"]
    def request(*args, trace, **kwargs):
        trace.append({"action": "read", "path": "focus.py"})
        return app.api("chat", {})

    with tempfile.TemporaryDirectory() as temp, patch.object(app, "run_turn", request), \
            patch.object(app, "api", side_effect=TimeoutError("timed out")) as api, \
            patch("sys.stdin", io.StringIO("repair focus.py")):
        trace = Path(temp) / "trace.json"
        assert bench["local_worker"]("test", trace, 1800) == 1
        api.assert_called_once_with("chat", {}, timeout=1800)
        record = json.loads(trace.read_text())
        assert record["outcome"] == "failed: timed out" and record["events"][0]["action"] == "read"


def check_worker_kill():
    app = bench["app"]
    def abrupt_exit(*args, trace, **kwargs):
        trace.append({"event": "repair region", "symbol": "parse"})
        os._exit(42)

    with tempfile.TemporaryDirectory() as temp:
        trace = Path(temp) / "trace.json"
        pid = os.fork()
        if pid == 0:
            try:
                with patch.object(app, "run_turn", abrupt_exit), patch("sys.stdin", io.StringIO("repair focus.py")):
                    bench["local_worker"]("test", trace, 100)
            finally:
                os._exit(1)
        _, status = os.waitpid(pid, 0)
        assert os.waitstatus_to_exitcode(status) == 42
        record = json.loads(trace.read_text())
        assert record["partial"] and record["events"] == [{"event": "repair region", "symbol": "parse"}]


def main(aider):
    check_worker_timeout()
    check_worker_kill()
    issue = bench["ISSUES"][0]
    _, baseline, _ = bench["inputs"](issue)
    old = bench["focus"](baseline, issue.symbols).rstrip()
    new = bench["focus"](bench["git"]("show", issue.fix + ":localmodel"), issue.symbols).rstrip()
    model = "qwen2.5-coder:7b"
    requests = []
    budget = next(i for i in bench["ISSUES"] if i.name == "context-budget")
    reference = bench["focus"](bench["git"]("show", budget.fix + ":localmodel"), budget.symbols)
    revision_prompts = []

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
                system = payload["messages"][0]["content"]
                if "Return only the complete corrected Python function" in system:
                    answer = 'def excerpt(text, limit):\n    return text.encode("utf-8")[:limit].decode("utf-8", "ignore")'
                elif "The editor supplies the outer" in system:
                    answer = '{"edits":[]}'
                elif payload.get("format") == "json":
                    messages = payload["messages"]
                    prompt = messages[-1]["content"]
                    action = {"answer": "Finished."}
                    if budget.request in prompt and not prompt.startswith("Tool result:"):
                        revision_prompts.append(prompt)
                        header = "def excerpt(text, limit):\n"
                        if "Review the draft" not in prompt:
                            number, = [int(line.split("|", 1)[0]) for line in prompt.splitlines()
                                       if line.endswith("|" + header.rstrip())]
                            action = {"action": "submit", "edits": [{"start": number, "end": number,
                                      "text": header + "    # Shared draft."}]}
                        elif bench["PUBLIC_EXAMPLE"] in prompt:
                            if sum(bench["PUBLIC_EXAMPLE"] in p for p in revision_prompts) == 1:
                                # This repairs only the public example, leaving private cases broken.
                                action = {"action": "edit", "path": "focus.py", "old": header,
                                          "new": header + '    if limit == 0:\n        return ""\n'}
                            else:
                                action = {"action": "write", "path": "focus.py", "text": reference}
                    elif len(requests) == 1:
                        action = {"action": "write", "path": "focus.py", "text": new + "\n"}
                    answer = json.dumps(action)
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
                saved = folder / (issue.name + "-" + tool) / "focus.py"
                before = saved.read_bytes()
                request_count = len(requests)
                subprocess.run([sys.executable, str(bench["SCRIPT"]), "--case", issue.name,
                                "--regrade", str(saved)], check=True)
                assert saved.read_bytes() == before and len(requests) == request_count
                calls = requests[start:]
                assert calls and all(p["model"] == model and p["options"]["num_ctx"] == 8192
                                     and p["options"]["temperature"] == 0 and p["options"]["num_predict"] == 2048
                                     for p in calls), [(p["model"], p.get("options")) for p in calls]
                print(f"{tool}: same model parameters; reference patch passed")
            folder = Path(temp) / "paired"
            subprocess.run([sys.executable, str(bench["SCRIPT"]), "--feedback-pairs", "2", "--pair-start", "2",
                            "--aider", "/no-such-aider", "--output", str(folder)], check=True)
            report = json.loads((folder / "report.json").read_text())
            trials = report["trials"]
            assert [t["condition"] for t in trials] == ["draft", "feedback", "control", "draft", "control", "feedback"]
            assert [t["public_passed"] for t in trials] == [False, True, False, False, False, True]
            assert report["pair_outcomes"] == {"both": 0, "control_only": 0, "feedback_only": 1, "neither": 1, "incomplete": 0}
            recovery = report["failed_example_drafts"]
            assert recovery["pairs"] == [2, 3] and recovery["public"]["feedback_only"] == 2
            assert recovery["private"] == report["pair_outcomes"]
            assert len(revision_prompts) == len(trials)
            assert all(t["numbered_source"] and t["submitted_ranges"] == 1 for t in trials if t["condition"] == "draft")
            for entry, prompt in zip(trials, revision_prompts):
                assert all(test.split(".")[-1] not in prompt for test in budget.tests)
                feedback = entry["condition"] == "feedback"
                assert (bench["PUBLIC_EXAMPLE"] in prompt) == feedback
                assert ("expected an empty string, got" in prompt and "Exit 1" in prompt) == feedback
                if entry["condition"] != "draft":
                    assert prompt.endswith("Fix remaining problems before submission.")
                    assert entry["changed"] == feedback
                    if not feedback:
                        assert entry["outcome"] == "unchanged" and entry["recovery_read"]
                    draft = folder / f"context-budget-localmodel-{entry['pair']:02d}-draft" / "focus.py"
                    assert b"# Shared draft." in draft.read_bytes()
                    assert hashlib.sha256(draft.read_bytes()).hexdigest() == entry["initial_sha256"]
            print("Paired revisions used identical drafts and isolated public feedback from private grading.")
            # Start from a prior edit whose runtime error differs from the original failing assertion.
            saved = Path(temp) / "saved.py"
            text = (folder / "context-budget-localmodel-02-draft" / "focus.py").read_text()
            text = text.replace("if len(raw) <= limit:", "if len(raw) <= limit - len(marker):", 1)
            original = text.replace("\n", "\r\n").encode()
            saved.write_bytes(original)
            result = subprocess.run([sys.executable, str(bench["SCRIPT"]), "--case", budget.name,
                                     "--regrade", str(saved)], capture_output=True, text=True)
            assert result.returncode == 1 and saved.read_bytes() == original
            assert all(mark in result.stdout for mark in ("Public example: FAIL", "UnboundLocalError", "Private tests: FAIL"))
            replay = Path(temp) / "replay"
            start = len(revision_prompts)
            subprocess.run([sys.executable, str(bench["SCRIPT"]), "--feedback-pairs", "1", "--replay-draft", str(saved),
                            "--output", str(replay)], check=True)
            report = json.loads((replay / "report.json").read_text())
            seed = report["replay_draft"]
            assert saved.read_bytes() == (replay / "replay-draft" / "focus.py").read_bytes() == original
            assert seed["sha256"] == hashlib.sha256(original).hexdigest() and not seed["public_passed"] and not seed["passed"]
            assert [t["condition"] for t in report["trials"]] == ["control", "feedback"]
            assert all(t["initial_sha256"] == seed["sha256"] for t in report["trials"])
            assert report["pair_outcomes"]["feedback_only"] == 1 and report["failed_example_drafts"]["pairs"] == [1]
            control, feedback = revision_prompts[start:]
            assert "UnboundLocalError" not in control and "UnboundLocalError" in feedback
            assert bench["PUBLIC_EXAMPLE"] not in control and bench["PUBLIC_EXAMPLE"] in feedback
            assert all(name.split(".")[-1] not in control + feedback for name in budget.tests)
            print("Replay checked the saved patch, preserved its bytes and isolated its new runtime failure.")
            checked = Path(temp) / "checked"
            start = len(requests)
            result = subprocess.run([sys.executable, str(bench["SCRIPT"]), "--checked-repair", str(saved),
                                     "--output", str(checked)])
            entry, = json.loads((checked / "report.json").read_text())["trials"]
            assert result.returncode == 1 and entry["public_passed"] and not entry["passed"], entry
            assert entry["outcome"] == "verified" and saved.read_bytes() == original
            trace = json.loads((checked / "checked-repair" / "agent-trace.json").read_text())
            assert [e["passed"] for e in trace["events"] if e.get("event") == "repair check"] == [False, True]
            assert all(name.split(".")[-1] not in str(requests[start:]) for name in budget.tests)
            print("Checked repair verified the public example and reported the independent private failure.")
            paired_check = Path(temp) / "paired-check"
            subprocess.run([sys.executable, str(bench["SCRIPT"]), "--check-feedback", "--feedback-pairs", "1",
                            "--replay-draft", str(saved), "--output", str(paired_check)], check=True)
            report = json.loads((paired_check / "report.json").read_text())
            control, feedback = report["trials"]
            assert report["checked_feedback"] and control["condition"] == "control" and not control["public_passed"]
            assert feedback["outcome"] == "verified" and feedback["public_passed"] and not feedback["passed"]
            assert control["initial_sha256"] == feedback["initial_sha256"] == seed["sha256"]
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main(sys.argv[1])
