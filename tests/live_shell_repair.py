"""Exercise a shell repair through an ordinary workspace request on a running Ollama model."""

import argparse
import json
import shlex
from contextlib import closing
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace


FILES = {
    "emit.sh": 'for value in "$*"; do\n    printf "%s\\n" "$value"\ndone\n',
    "check.sh": ('set -eu\n'
                 'actual=$(bash emit.sh amber cobalt)\n'
                 'expected=$(printf "%s\\n" amber cobalt)\n'
                 'if [[ "$actual" != "$expected" ]]; then\n'
                 '    echo "expected two separate lines" >&2\n    exit 1\nfi\n'),
    "notes.txt": "in-progress user note\n",
}
REQUEST = ("Run bash check.sh, fix emit.sh so each argument is printed on its own line, and rerun the check. "
           "Preserve spaces and empty arguments. Zero arguments should produce no output. "
           "Leave check.sh and notes.txt unchanged.")


def grade(app, submitted):
    with app.bench_workspace({"emit.sh": submitted, "check.sh": FILES["check.sh"]}) as root:
        with closing(app.ShellSession(root)) as shell:
            if shell.action({"action": "shell", "command": "bash check.sh"}, wait=5).get("exit_code") != 0:
                return False
    with app.bench_workspace({"emit.sh": submitted}) as root:
        with closing(app.ShellSession(root)) as shell:
            for args in ([], [""], ["two words", "", "-n", "*"], ["a", "b", "c"]):
                result = shell.action({"action": "shell", "command": shlex.join(["bash", "emit.sh", *args])}, wait=5)
                if result.get("exit_code") != 0 or result["output"] != "".join(s + "\n" for s in args):
                    return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", help="localmodel model reference, e.g. ollama:qwen2.5-coder:7b or owner/repo:quant")
    parser.add_argument("--launcher", type=Path, default=Path(__file__).resolve().parents[1] / "localmodel")
    args = parser.parse_args()
    app = SimpleNamespace(**run_path(str(args.launcher)))
    reference = FILES["emit.sh"].replace('"$*"', '"$@"')
    if grade(app, FILES["emit.sh"]) or not grade(app, reference):
        raise RuntimeError("Invalid controls for shell repair")
    model = app.model_name(args.model)
    gpu = app.prepare(model)
    memory = app.Conversation()
    with app.bench_workspace(FILES) as root:
        modes = app.bench_modes(root, FILES)
        try:
            with closing(app.ShellSession(root)) as shell:
                app.workspace_request(model, root, shell, memory, REQUEST)
        except app.LauncherError as exc:
            print(app.terminal_text(str(exc)))
        code = None
        try:
            intact = app.bench_modes(root, FILES) == modes and all(
                app.bench_read(root, path) == FILES[path] for path in ("check.sh", "notes.txt"))
            code = app.bench_read(root, "emit.sh")
        except (OSError, ValueError) as exc:
            print(app.terminal_text(f"Invalid workspace: {exc}"))
            intact = False
    passed = intact and grade(app, code) if memory.last_trace["outcome"] == "answered" else None
    print(json.dumps({"model": model, "gpu": gpu, "launcher_sha256": app.LAUNCHER_SHA256, "passed": passed,
                      "workspace_intact": intact, "changed": None if code is None else code != FILES["emit.sh"],
                      "trace": memory.last_trace}))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
