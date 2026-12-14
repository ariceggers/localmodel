"""Interrupt a two-file repair and finish it from a fresh CLI process with a real model."""

import argparse
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import runpy
import secrets
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import traceback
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


def file_versions(paths):
    versions = []
    for path in paths:
        try:
            st = Path(path).lstat()
            versions.append([st.st_dev, st.st_ino, st.st_ctime_ns])
        except FileNotFoundError:
            versions.append(None)
    return versions


def resume_worker(session, receipt, *paths):
    # Observe the real shell dispatch in a fresh CLI process. The receipt is outside
    # the workspace, and neither the model's prompt nor the check's output changes.
    app = runpy.run_path(str(LAUNCHER))
    action = app["ShellSession"].action

    def observe(shell, call, *args, **kwargs):
        if call.get("action") == "shell" and str(call.get("command", "")).strip() == COMMAND:
            versions = file_versions(paths)
            result = action(shell, call, *args, **kwargs)
            Path(receipt).write_text(json.dumps({"job": result["job"], "versions": versions}))
            return result
        return action(shell, call, *args, **kwargs)

    with patch.object(app["ShellSession"], "action", observe), \
            patch.object(sys, "argv", [str(LAUNCHER), "--resume", session, "--shell"]):
        app["main"]()


def verify_final_check(receipt, trace, paths):
    launches = [e for e in trace["events"] if e.get("action") == "shell" and isinstance(e.get("command"), str)
                and e["command"].strip() == COMMAND]
    if not launches or type(launches[-1].get("job")) is not int:
        raise AssertionError("The resumed model did not launch the requested check.")
    job = launches[-1]["job"]
    exits = [e for e in trace["events"] if e.get("job") == job and e.get("state") == "exited"]
    if not exits or exits[-1].get("exit_code") != 0 or exits[-1].get("action") not in ("shell", "poll"):
        raise AssertionError("The last requested check did not exit successfully.")
    expected = {"job": job, "versions": file_versions(paths)}
    if not receipt.is_file() or json.loads(receipt.read_text()) != expected:
        raise AssertionError("The last passing check did not run against the final files.")


def interrupted_turn(project, env, commands, first, initial, *, kill_on_move):
    pid = os.fork()
    if pid == 0:
        try:
            os.chdir(project)
            os.environ.update(env)
            app = runpy.run_path(str(LAUNCHER))
            record = app["Conversation"].record
            request = http.client.HTTPConnection.request

            def checkpoint(memory, event):
                record(memory, event)
                if kill_on_move and event.get("partial") == "step":
                    step = event["events"][-1]
                    if step.get("action") == "move" and "error" not in step:
                        os._exit(77)  # Durable step; the model hasn't received its tool result.

            def send(conn, method, url, *args, **kwargs):
                if not kill_on_move and url.endswith("/chat/completions") and first.read_bytes() != initial:
                    signal.raise_signal(signal.SIGINT)
                return request(conn, method, url, *args, **kwargs)

            with patch.object(app["Conversation"], "record", checkpoint), \
                    patch.object(http.client.HTTPConnection, "request", send), \
                    patch.object(sys, "argv", [str(LAUNCHER)]), patch.object(sys, "stdin", io.StringIO(commands)):
                app["main"]()
        except BaseException:
            traceback.print_exc()
            os._exit(1)
        os._exit(0)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == (77 if kill_on_move else 0), status


def fixture(case):
    if case == "protocol":
        return ("encoder.py", ENCODER, "encoder.py", "decoder.py", DECODER,
                "Change the packet prefix from v1: to v2:. First edit encoder.py, then edit decoder.py. Preserve round trips.",
                CHECK)
    if case == "settings":
        return ("service.ini", "[service]\nworkers = 2\nport = 8090\n", "service.ini",
                "guide.md", "Start the service with 2 workers on port 8090.\n",
                "Raise the default to 4 workers. First edit service.ini, then update the worker count in guide.md.",
                'from configparser import ConfigParser\nfrom pathlib import Path\n'
                'c = ConfigParser()\nc.read("service.ini")\n'
                'assert c.getint("service", "workers") == 4 and c.getint("service", "port") == 8090\n'
                'assert "4 workers" in Path("guide.md").read_text() and "8090" in Path("guide.md").read_text()\n'
                'print("settings tests passed")\n')
    return ("units.py", "def double(value):\n    return value * 2\n", "counts.py",
            "consumer.py", "from units import double\n\ndef measure(n):\n    return double(n) + 1\n",
            "Rename units.py to counts.py with the move tool first, then update the import in consumer.py. Preserve behavior.",
            'from counts import double\nfrom consumer import measure\n'
            'for n in (-2, 0, 8):\n    assert double(n) == 2*n and measure(n) == 2*n+1\n'
            'print("rename tests passed")\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", help="Exact model ID on the running compatible server.")
    parser.add_argument("--base", default="http://127.0.0.1:11434/v1")
    parser.add_argument("--case", choices=["protocol", "settings", "rename"], default="protocol")
    args = parser.parse_args()
    old, first_text, new, other, second_text, request, check = fixture(args.case)
    with tempfile.TemporaryDirectory() as folder:
        temp = Path(folder)
        project = temp / "project"
        project.mkdir()
        state = temp / "state"
        env = {**os.environ, "XDG_STATE_HOME": str(state), "XDG_CONFIG_HOME": str(temp / "config")}
        first, saved_path, second, checker = (project / name for name in (old, new, other, "check.py"))
        first.write_text(first_text)
        second.write_text(second_text)
        checker.write_text(check)
        notes = project / "notes.txt"
        notes.write_text("original notes\n")

        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                                            *args], cwd=project)

        git("init", "-q")
        git("add", ".")
        git("commit", "-qm", "original project")
        notes.write_text("user's staged change\n")
        git("add", notes.name)
        index = git("ls-files", "--stage")
        dirty = "# user note " + secrets.token_hex(6)
        first.write_text(first_text + "\n" + dirty + "\n")
        initial = first.read_bytes()
        task = request + f" Keep existing notes. Run exactly `{COMMAND}` once both files are ready."
        interrupted_turn(project, env, f"/backend {args.base}\n/model {args.model}\n{task}\n/trace\n/exit\n",
                         first, initial, kill_on_move=old != new)
        journal, = state.rglob("*.jsonl")
        if old == new:
            before, = final_traces(journal)
            assert before["outcome"] == "interrupted" and saved_path.read_bytes() != initial, before
        else:
            assert not final_traces(journal) and not first.exists() and saved_path.read_bytes() == initial
        assert dirty in saved_path.read_text() and second.read_text() == second_text and checker.read_text() == check
        saved = saved_path.stat()
        offline = "# user note while closed " + secrets.token_hex(6)
        preimage = (second_text + "\n" + offline + "\n").encode()
        second.write_bytes(preimage)

        receipt = temp / "checked-inputs.json"
        subprocess.run([sys.executable, str(Path(__file__).resolve()), "--resume-worker", journal.stem,
                        str(receipt), new, other, checker.name], cwd=project, env=env, check=True,
                       input="Continue the interrupted request and verify the result.\n/trace\n/exit\n",
                       text=True, timeout=900)
        after = final_traces(journal)[-1]
        assert all(stat.S_ISREG(p.lstat().st_mode) for p in (saved_path, second, checker, notes))
        current = saved_path.stat()
        assert (saved.st_ino, saved.st_mtime_ns) == (current.st_ino, current.st_mtime_ns), "first edit was replayed"
        replacements = [e for e in after["events"] if e.get("action") in ("edit", "write", "submit")
                        and e.get("path") == other and "error" not in e and e.get("changed") is not False]
        if replacements:
            prefix = hashlib.sha256(os.fsencode(other)).hexdigest()
            copies = journal.with_suffix(".edits").glob(prefix + ".*")
            assert any(p.read_bytes() == preimage for p in copies), "Missing the pre-resume working copy"
            print("Recovery copy matches the user's offline file byte for byte.", flush=True)
        for target, marker in ((saved_path, dirty), (second, offline)):
            assert marker in target.read_text(), f"User edit lost from {target.name}: {target.read_bytes()[:500]!r}"
        sandbox = runpy.run_path(str(LAUNCHER))["sandbox_prefix"]()
        staged = subprocess.check_output([*sandbox, "git", "ls-files", "--stage"], cwd=project, timeout=30)
        assert notes.read_text() == "user's staged change\n" and staged == index
        assert checker.read_text() == check and (old == new or not first.exists())
        # Grade the saved files with a fresh copy of the original check in an isolated workspace.
        with tempfile.TemporaryDirectory() as clean:
            for source in (saved_path, second):
                (Path(clean) / source.name).write_bytes(source.read_bytes())
            (Path(clean) / checker.name).write_text(check)
            result = subprocess.run([*sandbox, *shlex.split(COMMAND)], cwd=clean,
                                    env={"PATH": os.defpath}, capture_output=True, text=True, timeout=30)
            assert result.returncode == 0 and "tests passed" in result.stdout, result
        verify_final_check(receipt, after, (saved_path, second, checker))
        assert after["outcome"] == "answered", after
        if old != new:
            messages = [json.loads(line) for line in journal.read_text().splitlines()]
            receipts = [r["content"] for r in messages if r["kind"] == "message" and r["role"] == "user"
                        and r["content"].startswith("Last recorded file operation:")]
            assert len(receipts) == 1 and old in receipts[0] and new in receipts[0], \
                "Missing durable move result in the resumed model's conversation."
        print(f"PASS: {args.case} preserved user changes, resumed once and passed independent grading.", flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--resume-worker"]:
        resume_worker(*sys.argv[2:])
    else:
        main()
