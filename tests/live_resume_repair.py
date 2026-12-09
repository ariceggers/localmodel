"""Interrupt a two-file repair and finish it from a fresh CLI process with a real model."""

import argparse
import http.client
import io
import json
import os
from pathlib import Path
import runpy
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
from unittest.mock import patch


LAUNCHER = Path(__file__).resolve().parents[1] / "localmodel"
ENCODER = 'def encode(value):\n    return "v1:" + value\n'
DECODER = 'def decode(packet):\n    return packet.removeprefix("v1:")\n'
COMMAND = "python3 -B check.py"
CHECK = """from encoder import encode
from decoder import decode

for value in ("", "item", "v2:nested"):
    assert encode(value) == "v2:" + value, "encoder still uses the wrong prefix"
    assert decode("v2:" + value) == value, "decoder still uses the wrong prefix"
    assert decode(encode(value)) == value, "packet did not round-trip"
print("protocol tests passed")
"""


def final_traces(journal):
    records = (json.loads(line) for line in journal.read_text().splitlines())
    return [r for r in records if r["kind"] == "trace" and "partial" not in r]


def interrupted_turn(project, env, commands):
    # Deliver Ctrl+C inside the next inference request, after the first tool result is journaled.
    request = http.client.HTTPConnection.request
    def send(conn, method, url, *args, **kwargs):
        if url.endswith("/chat/completions") and (project / "encoder.py").read_text() != ENCODER:
            signal.raise_signal(signal.SIGINT)
        return request(conn, method, url, *args, **kwargs)

    original = Path.cwd()
    try:
        os.chdir(project)
        with patch.dict(os.environ, env), patch.object(http.client.HTTPConnection, "request", send), \
                patch.object(sys, "argv", [str(LAUNCHER)]), patch.object(sys, "stdin", io.StringIO(commands)):
            runpy.run_path(str(LAUNCHER), run_name="__main__")
    finally:
        os.chdir(original)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", help="Exact model ID on the running compatible server.")
    parser.add_argument("--base", default="http://127.0.0.1:11434/v1")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        temp = Path(folder)
        project = temp / "project"
        project.mkdir()
        state = temp / "state"
        env = {**os.environ, "XDG_STATE_HOME": str(state), "XDG_CONFIG_HOME": str(temp / "config")}
        first, second, checker = (project / name for name in ("encoder.py", "decoder.py", "check.py"))
        first.write_text(ENCODER)
        second.write_text(DECODER)
        checker.write_text(CHECK)
        task = ("Change the packet prefix from v1: to v2:. First edit encoder.py, then edit decoder.py. "
                f"Preserve round trips. Run exactly `{COMMAND}` once both files are ready.")
        interrupted_turn(project, env, f"/backend {args.base}\n/model {args.model}\n{task}\n/trace\n/exit\n")
        journal, = state.rglob("*.jsonl")
        before, = final_traces(journal)
        assert before["outcome"] == "interrupted", before
        assert first.read_text() != ENCODER and second.read_text() == DECODER, before
        assert checker.read_text() == CHECK
        saved = first.stat()

        subprocess.run([str(LAUNCHER), "--resume", journal.stem, "--shell"], cwd=project, env=env, check=True,
                       input="Continue the interrupted request and verify the result.\n/trace\n/exit\n",
                       text=True, timeout=900)
        _, after = final_traces(journal)
        assert after["outcome"] == "answered", after
        assert all(stat.S_ISREG(p.lstat().st_mode) for p in (first, second, checker)), "expected regular project files"
        current = first.stat()
        assert (saved.st_ino, saved.st_mtime_ns) == (current.st_ino, current.st_mtime_ns), "first edit was replayed"
        assert second.read_text() != DECODER and checker.read_text() == CHECK, after
        jobs = set()
        for event in after["events"]:
            if (event.get("action") == "shell" and event.get("command", "").strip() == COMMAND
                    and "job" in event):
                jobs.add(event["job"])
            if event.get("job") in jobs and event.get("exit_code") == 0:
                break
        else:
            raise AssertionError(f"The resumed model did not run the passing project check: {after}")

        # Independently grade the submitted modules with the original check, inside the project sandbox.
        app = runpy.run_path(str(LAUNCHER))
        with tempfile.TemporaryDirectory() as clean:
            for source in (first, second):
                (Path(clean) / source.name).write_bytes(source.read_bytes())
            (Path(clean) / checker.name).write_text(CHECK)
            result = subprocess.run([*app["sandbox_prefix"](), *shlex.split(COMMAND)], cwd=clean,
                                    env={"PATH": os.defpath}, capture_output=True, text=True, timeout=30)
            assert result.returncode == 0 and "protocol tests passed" in result.stdout, result
        print("PASS: resumed the interrupted repair, preserved the first edit, and passed both project checks.")


if __name__ == "__main__":
    main()
