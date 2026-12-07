#!/usr/bin/env python3
"""Compare file editing on five historical localmodel regressions using one Ollama model."""

import argparse
import ast
import difflib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path(__file__).resolve()
loader = importlib.machinery.SourceFileLoader("localmodel", str(ROOT / "localmodel"))
app = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(app)


@dataclass(frozen=True)
class Issue:
    name: str
    fix: str
    symbols: tuple
    tests: tuple
    request: str


BOUNDARIES = "0e47bfb0d37cdfc3fba193fc1b3dab41871fc7b5"
ISSUES = (
    Issue("search-lines", BOUNDARIES, ("search_directory",),
          ("WorkspaceTests.test_search_line_numbers_follow_text_file_newlines",
           "WorkspaceTests.test_search_returns_literal_locations_inside_the_requested_directory"),
          "Literal search reports wrong file line numbers after Unicode line separators and form feeds. "
          "Count LF, CRLF and CR file endings and keep the matched snippet free of its line terminator."),
    Issue("context-budget", BOUNDARIES, ("excerpt", "Conversation"),
          ("LaunchTests.test_long_custom_system_prompt_preserves_the_context_budget",
           "LaunchTests.test_long_tool_loop_keeps_active_request_and_bounds_prompt_size"),
          "Very small UTF-8 byte budgets can produce excerpts larger than the limit. Fix that and make "
          "Conversation.context raise LauncherError when the system prompt leaves no space for a message. "
          "Preserve recent user input in the transcript."),
    Issue("repair-grader", BOUNDARIES, ("grade_packing", "bench_trial"),
          ("BenchmarkTests.test_passing_held_out_cases_still_requires_the_visible_test_to_pass",
           "BenchmarkTests.test_changing_visible_test_or_hardcoding_its_answer_fails"),
          "The packing benchmark accepts submissions that pass held-out cases but fail the original visible "
          "unit test. Run that original test in a fresh grader sandbox too. Report a failing visible test "
          "as a visible unit test failure. Keep the held-out checks."),
    Issue("git-ignores", "d5261acfd917c6c7287bb44b3c5df2a71ea7f0cd", ("workspace_diff",),
          ("ReviewTests.test_respects_global_ignore_file_and_workspace_line_endings",
           "ReviewTests.test_scoped_diff_covers_index_worktree_and_new_files"),
          "The change review can expose files excluded by the user's global Git ignore file and report "
          "spurious line-ending changes. Respect global ignore and working-tree conversion settings while "
          "keeping external diff and filter commands disabled when computing patches."),
    Issue("reply-recovery", "8eed9f0e412f2c5998eaa801ff1bb746763aedcd", ("run_turn",),
          ("ReviewTests.test_protocol_repair_and_early_exit_leave_a_trace",
           "ReviewTests.test_edit_diff_review_and_read_only_enforcement"),
          "A model can spend all 24 turns returning prose. Accept a JSON object inside a Markdown JSON fence. "
          "After three consecutive malformed replies raise a descriptive LauncherError mentioning three, "
          "leave a short reply_excerpt in the trace, and reset the counter on a valid action."),
)


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True)


def definitions(source):
    return {node.name: node for node in ast.parse(source).body if isinstance(node, (ast.FunctionDef, ast.ClassDef))}


def block(source, node):
    start = min([node.lineno] + [dec.lineno for dec in node.decorator_list])
    return "".join(source.splitlines(keepends=True)[start - 1:node.end_lineno])


def focus(source, symbols):
    nodes = definitions(source)
    imports = [ast.get_source_segment(source, n) for n in ast.parse(source).body
               if isinstance(n, (ast.Import, ast.ImportFrom))]
    return "\n".join(imports) + "\n\n\n" + "\n\n".join(block(source, nodes[name]) for name in symbols)


def apply_edit(baseline, submitted, symbols):
    """Reinsert only the editable definitions and new imports into the original module."""
    original = definitions(baseline)
    edited = definitions(submitted)
    if set(edited) != set(symbols):
        raise ValueError("Keep the named definitions in focus.py. Put helper functions inside them.")
    tree = ast.parse(submitted)
    permitted = (ast.FunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom)
    if not all(isinstance(n, permitted) for n in tree.body):
        raise ValueError("Only imports and the supplied top-level definitions are supported.")
    imports = [ast.get_source_segment(submitted, n) for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    lines = baseline.splitlines(keepends=True)
    for name in sorted(symbols, key=lambda s: original[s].lineno, reverse=True):
        node = original[name]
        start = min([node.lineno] + [d.lineno for d in node.decorator_list])
        lines[start - 1:node.end_lineno] = [block(submitted, edited[name]).rstrip() + "\n"]
    new_imports = [line for line in imports if line not in baseline.splitlines()]
    import_line = next(n.lineno for n in ast.parse(baseline).body if isinstance(n, (ast.Import, ast.ImportFrom)))
    lines[import_line - 1:import_line - 1] = [line + "\n" for line in new_imports]
    return "".join(lines)


def grade(source, tests, names):
    files = {"localmodel": source, "tests/test_localmodel.py": tests}
    with app.bench_workspace(files) as root:
        shell = app.ShellSession(root)
        try:
            # Only this fresh sandbox imports the proposed implementation.
            cmd = "cd tests && /usr/bin/python3 -B -m unittest -v " + " ".join(
                shlex.quote("test_localmodel." + name) for name in names)
            result = shell.action({"action": "shell", "command": cmd}, wait=20)
        finally:
            shell.close()
    output = result.get("output", "")
    passed = (result.get("exit_code") == 0 and output.rstrip().endswith("\nOK")
              and re.search(r"(?m)^Ran " + str(len(names)) + r" tests? in ", output) is not None)
    return bool(passed), output


def local_worker(model):
    root = os.open(".", app.DIRECTORY)
    try:
        trace, usage = [], Counter()
        try:
            answer = app.run_turn("ollama:" + model, root, None, app.Conversation(), sys.stdin.read(),
                                  trace=trace, usage=usage)
            outcome = "answered" if answer is not None else "turn limit"
        except app.LauncherError as exc:
            outcome = f"failed: {exc}"
        print(json.dumps({"outcome": outcome, "events": trace, "usage": usage}))
        return 0 if outcome == "answered" else 1
    finally:
        os.close(root)


def invoke(command, cwd, env, prompt, log, timeout):
    start = time.monotonic()
    with log.open("w") as stream, subprocess.Popen(command, cwd=cwd, env=env, text=True,
            stdin=subprocess.PIPE, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True) as process:
        try:
            process.communicate(input=prompt, timeout=timeout)
            status = "completed" if process.returncode == 0 else "error"
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            if isinstance(exc, KeyboardInterrupt):
                raise
            status = "timeout"
    return {"agent_status": status, "exit_code": process.returncode, "seconds": round(time.monotonic() - start, 2)}


def inputs(issue):
    parent = git("rev-parse", issue.fix + "^").strip()
    baseline = git("show", parent + ":localmodel")
    tests = git("show", issue.fix + ":tests/test_localmodel.py")
    return parent, baseline, tests


def verify(issues):
    for issue in issues:
        _, baseline, tests = inputs(issue)
        passed, before = grade(baseline, tests, issue.tests)
        if passed or "FAIL: " + issue.tests[0].split(".")[-1] not in before:
            raise RuntimeError(f"{issue.name}: baseline did not reproduce the expected failing assertion\n{before}")
        reference = focus(git("show", issue.fix + ":localmodel"), issue.symbols)
        passed, after = grade(apply_edit(baseline, reference, issue.symbols), tests, issue.tests)
        if not passed:
            raise RuntimeError(f"{issue.name}: reference repair failed\n{after}")
        print(f"{issue.name}: baseline fails, reference passes", flush=True)


def trial(issue, baseline, tests, tool, model, aider, result_dir, timeout):
    result_dir.mkdir()
    prompt = (issue.request + " Read and edit focus.py. It contains the editable definitions from a larger Python "
              "module. Preserve their names. You may add imports and nested helpers. Existing module globals and "
              "functions are available when graded. Submit changes on disk. The grader runs the tests separately.")
    log = result_dir / "agent.log"
    with tempfile.TemporaryDirectory() as temp:
        area = Path(temp)
        project, home = area / "project", area / "home"
        project.mkdir()
        home.mkdir()
        (project / "focus.py").write_text(focus(baseline, issue.symbols))
        env = {"HOME": str(home), "PATH": os.environ.get("PATH", os.defpath), "LANG": "C.UTF-8",
               "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
               "OLLAMA_API_BASE": "http://" + app.HOST, "LITELLM_LOCAL_MODEL_COST_MAP": "True"}
        if tool == "localmodel":
            command = [sys.executable, str(SCRIPT), "--local-worker", model]
        else:
            aid_model = "ollama_chat/" + model
            settings = area / "settings.json"
            settings.write_text(json.dumps([{"name": aid_model, "edit_format": "diff", "use_repo_map": False,
                "extra_params": {"num_ctx": app.CONTEXT, "temperature": 0, "max_tokens": 2048}}]))
            command = [aider, "--model", aid_model, "--weak-model", aid_model, "--editor-model", aid_model,
                       "--model-settings-file", str(settings), "--edit-format", "diff", "--no-git", "--no-stream",
                       "--no-auto-lint", "--no-auto-test", "--no-suggest-shell-commands", "--no-detect-urls",
                       "--no-check-update", "--no-analytics", "--no-show-model-warnings", "--yes-always",
                       "--message", prompt, "focus.py"]
        result = invoke(command, project, env, prompt if tool == "localmodel" else "", log, timeout)
        result.update(tool=tool, issue=issue.name, interventions=0)
        root = os.open(project, app.DIRECTORY)
        try:
            submitted = apply_edit(baseline, app.bench_read(root, "focus.py"), issue.symbols)
        except (ValueError, SyntaxError, OSError, RecursionError) as exc:
            result.update(passed=False, grading_error=str(exc))
            return result
        finally:
            os.close(root)
    patch = difflib.unified_diff(baseline.splitlines(True), submitted.splitlines(True), "a/localmodel", "b/localmodel")
    (result_dir / "candidate.patch").write_text("".join(patch))
    passed, output = grade(submitted, tests, issue.tests)
    (result_dir / "tests.log").write_text(output)
    result["passed"] = passed
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Verify the broken and fixed controls, without inference.")
    parser.add_argument("--model", default="qwen2.5-coder:7b", help="Native Ollama tag shared by both tools.")
    parser.add_argument("--aider", default="aider", help="Path to the Aider executable.")
    parser.add_argument("--tool", choices=("localmodel", "aider"), help="Run only this client (default: both).")
    parser.add_argument("--case", choices=[issue.name for issue in ISSUES], help="Run one issue.")
    parser.add_argument("--timeout", type=int, default=300, help="Wall-clock seconds allowed per agent trial.")
    parser.add_argument("--output", type=Path, help="Create a new directory for logs, patches, and report.json.")
    args = parser.parse_args()
    issues = [i for i in ISSUES if not args.case or i.name == args.case]
    if args.timeout < 1:
        parser.error("--timeout must be positive")
    if args.verify:
        verify(issues)
        return
    name = args.model.strip()
    if name.startswith(("hf.co/", "huggingface.co/", "https://huggingface.co/")):
        model = app.model_name(name)
    else:
        model = app.model_name("ollama:" + name.removeprefix("ollama:")).removeprefix("ollama:")
    clients = [args.tool] if args.tool else ["localmodel", "aider"]
    aider = None
    if "aider" in clients:
        aider = shutil.which(args.aider)
        if not aider:
            parser.error("Install aider-chat and pass --aider /path/to/venv/bin/aider, or use --tool localmodel.")
        aider = str(Path(aider).resolve())
    output = args.output or app.data_path("XDG_STATE_HOME", ".local/state", "comparisons") / time.strftime("%Y%m%d-%H%M%S")
    if output.exists():
        parser.error(f"Choose a new output directory: {output}")
    # Preflight before downloading weights or timing either client.
    for issue in issues:
        inputs(issue)
    with app.bench_workspace({}) as root:
        app.ShellSession(root).close()
    aid_version = subprocess.check_output([aider, "--version"], text=True).strip() if aider else None
    gpu = app.prepare("ollama:" + model)
    server_model = next(m for m in app.api("tags")["models"] if app.same_model(m, model))
    if not server_model.get("digest"):
        raise RuntimeError("Ollama returned no digest for the selected model.")
    report = {"model": model, "digest": server_model["digest"], "model_details": server_model.get("details"),
              "gpu_allocation": gpu, "nvidia": app.nvidia_inventory(), "ollama": app.api("version")["version"],
              "localmodel": app.VERSION, "aider": aid_version, "suite_commit": git("rev-parse", "HEAD").strip(),
              "tools": clients, "context_tokens": app.CONTEXT, "timeout_seconds": args.timeout, "trials": []}
    output.mkdir(parents=True)
    report_file = output / "report.json"
    app.save_text(report_file, json.dumps(report, indent=2) + "\n")
    print(f"Results: {output.resolve()}", flush=True)
    for index, issue in enumerate(issues):
        base, source, tests = inputs(issue)
        for tool in (reversed(clients) if index % 2 else clients):
            print(f"{issue.name}: running {tool}", flush=True)
            record = next((m for m in app.api("tags")["models"] if app.same_model(m, model)), {})
            if record.get("digest") != report["digest"]:
                raise RuntimeError("Model digest changed during comparison.")
            entry = trial(issue, source, tests, tool, model, aider, output / (issue.name + "-" + tool), args.timeout)
            entry.update(base_commit=base, reference_commit=issue.fix)
            print(f"  tests {'PASS' if entry['passed'] else 'FAIL'} | {entry['seconds']}s | {entry['agent_status']}", flush=True)
            report["trials"].append(entry)
            app.save_text(report_file, json.dumps(report, indent=2) + "\n")
    for tool in clients:
        entries = [e for e in report["trials"] if e["tool"] == tool]
        print(f"{tool}: {sum(e['passed'] for e in entries)}/{len(entries)} patches passed")
    if any(e["agent_status"] != "completed" for e in report["trials"]):
        raise RuntimeError(f"One or more agent processes errored or timed out. See {report_file}.")


if __name__ == "__main__":
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--local-worker":
            sys.exit(local_worker(sys.argv[2]))
        main()
    except (app.LauncherError, RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"compare_aider: {exc}")
