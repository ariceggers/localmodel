"""Exercise a checked repair through the interactive CLI against a running compatible server."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile


LAUNCHER = Path(__file__).resolve().parents[1] / "localmodel"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", help="Exact model ID reported by the server.")
    parser.add_argument("--base", default="http://127.0.0.1:11434/v1")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        state = Path(temp) / "state"
        project = Path(temp) / "project"
        project.mkdir()
        env = dict(os.environ, XDG_STATE_HOME=str(state), XDG_CONFIG_HOME=str(Path(temp) / "config"))
        target = project / "policy file.py"
        target.write_bytes(b"def retry_count():\r\n    return 1\r\n\r\n# keep this comment\r\n")
        target.chmod(0o751)
        checker = project / "check.py"
        script = ('import runpy, secrets\nactual = runpy.run_path("policy file.py")["retry_count"]()\n'
                  'assert actual == 3, f"expected 3 attempts, got {actual}"\n'
                  'print("receipt-" + secrets.token_hex(4))\n')
        checker.write_text(script)

        def launch(commands):
            result = subprocess.run([str(LAUNCHER)], input=commands, text=True, cwd=project,
                                    env=env, capture_output=True, check=True, timeout=600)
            print(result.stdout, flush=True)
            return result.stdout

        launch(f"/backend {args.base}\n/model {args.model}\n"
               '/repair --check "python3 -I -B check.py" "policy file.py" make retry_count return three attempts\n/exit\n')
        journal, = state.rglob("*.jsonl")
        events = [json.loads(line) for line in journal.read_text().splitlines()]
        trace = next(e for e in reversed(events) if e["kind"] == "trace")
        assert trace["outcome"] == "verified", trace
        checks = [e["passed"] for e in trace["events"] if e.get("event") == "repair check"]
        assert checks[0] is False and checks[-1] is True, checks
        assert any(e.get("action") == "submit" and e.get("changed") for e in trace["events"]), trace
        contents = target.read_bytes()
        assert contents.endswith(b"\r\n# keep this comment\r\n") and b"\n" not in contents.replace(b"\r\n", b"")
        assert target.stat().st_mode & 0o777 == 0o751 and checker.read_text() == script
        before = target.stat()
        resumed = launch("/resume latest\n/trace\n/exit\n")
        assert "Outcome: verified" in resumed
        receipt = next(e["output"].splitlines()[-1] for e in reversed(trace["events"])
                       if e.get("event") == "repair check" and e["passed"])
        assert receipt.startswith("receipt-"), receipt
        reply = launch("/resume latest\nWhat exact receipt did the passing check print? "
                       "Quote the receipt from the previous check output.\n/exit\n")
        assert receipt in reply, reply
        assert target.stat().st_ino == before.st_ino and target.stat().st_mtime_ns == before.st_mtime_ns
        print("PASS: saved edit, shell check, permissions, line endings, and check output recalled after resume", flush=True)


if __name__ == "__main__":
    main()
