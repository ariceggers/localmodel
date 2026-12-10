#!/usr/bin/env python3
"""Compare file editing on historical localmodel regressions using one Ollama model."""

import argparse
import ast
import difflib
import hashlib
import importlib.machinery
import importlib.util
import io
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
from contextlib import closing
from dataclasses import dataclass
from functools import partial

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
    Issue("resume-operations", "e601e3c4a6eeafd1bfe6a97fd92d21799c14e85d", ("session",),
          ("LaunchTests.test_resume_delivers_completed_move_mkdir_and_delete_results_once",
           "LaunchTests.test_resume_does_not_report_failed_or_unconfirmed_edits_as_saved"),
          "A process can exit after recording a completed move, mkdir or delete but before delivering the "
          "tool result to chat. On resume, extend the existing receipt to cover those operations. Include "
          "both paths for a move. Deliver it once, skip failed or incomplete operations and never repeat the edit."),
)

# Use the same reconstructed launcher as the private grader, including its module globals.
PUBLIC_EXAMPLE = '''from runpy import run_path

excerpt = run_path("localmodel")["excerpt"]
actual = excerpt("café", 0)
assert actual == "", f"expected an empty string, got {actual!r}"
print("PASS")
'''

RESUME_EXAMPLE = '''import os
from runpy import run_path

app = run_path("localmodel")
session = app["session"]
with session() as chat:
    chat.record({"kind": "start", "workspace": os.getcwd(), "model": "example", "version": 1})
    folder = "build-cache"
    os.mkdir(folder)
    step = app["tool_event"]({"action": "mkdir", "path": folder}, {"ok": True})
    chat.record({"kind": "trace", "partial": "step", "request": "create the cache",
                 "events": [step], "outcome": "completion unconfirmed", "usage": {}})
    session_id = chat.journal_path.stem
# The directory exists and the operation was recorded, but chat never received the tool result.
with session(session_id) as resumed:
    notes = [m["content"] for m in resumed.messages if m["role"] == "user"]
    assert any(folder in note for note in notes), f"recorded {step!r}; messages on resume: {notes!r}"
print("PASS")
'''

PUBLIC_EXAMPLES = {"context-budget": PUBLIC_EXAMPLE, "resume-operations": RESUME_EXAMPLE}


def public_example(source, issue):
    with app.bench_workspace({"localmodel": source, "public_example.py": PUBLIC_EXAMPLES[issue.name]}) as root:
        with closing(app.ShellSession(root)) as shell:
            result = shell.action({"action": "shell", "command": "/usr/bin/python3 -I -B public_example.py"}, wait=5)
    if result["state"] == "running":
        return False, "Public example timed out."
    output = app.terminal_text(result["output"]).strip()
    passed = result["exit_code"] == 0 and output.splitlines()[-1:] == ["PASS"]
    return passed, f"Exit {result['exit_code']}\n" + app.excerpt(output, 1200)


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True)


def definitions(source):
    return {node.name: node for node in ast.parse(source).body if isinstance(node, (ast.FunctionDef, ast.ClassDef))}


def source_lines(source):
    # AST line numbers count CR, LF and CRLF, including inside multiline strings.
    return list(io.StringIO(source, newline=""))


def block(source, node):
    start = min([node.lineno] + [dec.lineno for dec in node.decorator_list])
    return "".join(source_lines(source)[start - 1:node.end_lineno])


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
    lines = source_lines(baseline)
    original_imports = {row.rstrip("\r\n") for row in lines}
    for name in sorted(symbols, key=lambda s: original[s].lineno, reverse=True):
        node = original[name]
        start = min([node.lineno] + [d.lineno for d in node.decorator_list])
        last = lines[node.end_lineno - 1]
        ending = last[len(last.rstrip("\r\n")):]
        lines[start - 1:node.end_lineno] = [block(submitted, edited[name]).rstrip("\r\n") + ending]
    new_imports = [line for line in imports if line not in original_imports]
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
    if result["state"] == "running":
        return "timeout", output + "\nPrivate tests exceeded 20 seconds.\n"
    passed = (result.get("exit_code") == 0 and output.rstrip().endswith("\nOK")
              and re.search(r"(?m)^Ran " + str(len(names)) + r" tests? in ", output) is not None)
    return ("pass" if passed else "fail"), output


def local_worker(model, trace_path, timeout, *, checked_issue=None):
    # This process serves a single trial. Its parent enforces the total wall-clock limit.
    app.api = partial(app.api, timeout=timeout)
    chat = app.chat
    def traced_chat(model, messages, *args, **kwargs):
        with trace_path.with_name("inference.jsonl").open("a") as log:
            log.write(json.dumps({"messages": messages, "plain_text": kwargs.get("plain_text", False)}) + "\n")
            log.flush()
            start = time.monotonic()
            reply = chat(model, messages, *args, **kwargs)
            log.write(json.dumps({"reply": reply, "seconds": time.monotonic() - start}) + "\n")
            return reply
    app.chat = traced_chat
    root = os.open(".", app.DIRECTORY)
    try:
        usage = Counter()
        def save_progress(_event=None):
            app.save_text(trace_path, json.dumps({"outcome": "completion unconfirmed", "partial": True,
                                                  "events": trace, "usage": usage}) + "\n")
        trace = app.TraceEvents(save_progress)
        save_progress()
        try:
            prompt = sys.stdin.read()
            if checked_issue:
                issue = next(i for i in ISSUES if i.name == checked_issue)
                original = git("show", issue.fix + "^:localmodel")
                def check():
                    draft = app.bench_read(root, "focus.py")
                    try:
                        submitted = apply_edit(original, draft, issue.symbols)
                    except (ValueError, SyntaxError, RecursionError) as exc:
                        return False, f"Cannot reconstruct the public example: {exc}"
                    return public_example(submitted, issue)
                outcome = app.checked_repair("ollama:" + model, root, app.Conversation(), "focus.py",
                                             prompt, check, trace, usage, check_source=PUBLIC_EXAMPLES[issue.name])
            else:
                answer = app.run_turn("ollama:" + model, root, None, app.Conversation(), prompt,
                                      trace=trace, usage=usage, repair_file="focus.py")
                outcome = app.turn_outcome(answer, trace)
        except app.RepairConflict as exc:
            trace.append({"event": "repair conflict", "path": "focus.py", "reason": str(exc)})
            outcome = exc.outcome
        except (app.LauncherError, OSError) as exc:
            outcome = f"failed: {exc}"
        record = json.dumps({"outcome": outcome, "events": trace, "usage": usage})
        app.save_text(trace_path, record + "\n")
        print(record)
        return 0 if outcome in ("answered", "unchanged", "completion unconfirmed",
                                "verified", "unverified", "check already passed") else 1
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


def read_candidate(path):
    root = os.open(path.parent, app.DIRECTORY)
    try:
        return app.bench_read(root, path.name)
    finally:
        os.close(root)


def regrade(issue, path):
    _, baseline, tests = inputs(issue)
    draft = read_candidate(path)
    print(f"{issue.name} | sha256 {hashlib.sha256(draft.encode()).hexdigest()}", flush=True)
    try:
        submitted = apply_edit(baseline, draft, issue.symbols)
    except (ValueError, SyntaxError, RecursionError) as exc:
        print(f"Reconstruction failed: {app.terminal_text(str(exc))}")
        return False
    public_passed = True
    if issue.name in PUBLIC_EXAMPLES:
        public_passed, log = public_example(submitted, issue)
        print(f"Public example: {'PASS' if public_passed else 'FAIL'}\n{app.terminal_text(log)}", flush=True)
    status, log = grade(submitted, tests, issue.tests)
    print(f"Private tests: {status.upper()}\n{app.terminal_text(log)}", flush=True)
    return public_passed and status == "pass"


def verify(issues):
    for issue in issues:
        _, baseline, tests = inputs(issue)
        status, before = grade(baseline, tests, issue.tests)
        if status != "fail" or "FAIL: " + issue.tests[0].split(".")[-1] not in before:
            raise RuntimeError(f"{issue.name}: baseline did not reproduce the expected failing assertion\n{before}")
        reference = focus(git("show", issue.fix + ":localmodel"), issue.symbols)
        fixed = apply_edit(baseline, reference, issue.symbols)
        status, after = grade(fixed, tests, issue.tests)
        if status != "pass":
            raise RuntimeError(f"{issue.name}: reference repair failed\n{after}")
        if issue.name in PUBLIC_EXAMPLES:
            before_ok, before_log = public_example(baseline, issue)
            after_ok, after_log = public_example(fixed, issue)
            if before_ok or "AssertionError" not in before_log or not after_ok:
                raise RuntimeError(f"{issue.name}: invalid public control\n{before_log}\n{after_log}")
        print(f"{issue.name}: baseline fails, reference passes", flush=True)


def trial(issue, baseline, tests, tool, model, aider, result_dir, timeout, initial, revision="", *, checked=False):
    result_dir.mkdir()
    prompt = (issue.request + " Read and edit focus.py. It contains the editable definitions from a larger Python "
              "module. Preserve their names. You may add imports and nested helpers. Existing module globals and "
              "functions are available when graded. Submit changes on disk. The grader runs the tests separately.") + revision
    log = result_dir / "agent.log"
    trace_path = result_dir / "agent-trace.json"
    with tempfile.TemporaryDirectory() as temp:
        area = Path(temp)
        project, home = area / "project", area / "home"
        project.mkdir()
        home.mkdir()
        (project / "focus.py").write_text(initial, encoding="utf-8")
        env = {"HOME": str(home), "PATH": os.environ.get("PATH", os.defpath), "LANG": "C.UTF-8",
               "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
               "OLLAMA_API_BASE": "http://" + app.HOST, "LITELLM_LOCAL_MODEL_COST_MAP": "True"}
        if tool == "localmodel":
            mode = "--checked-worker" if checked else "--local-worker"
            command = [sys.executable, str(SCRIPT), mode, model, str(trace_path.resolve()), str(timeout)]
            if checked:
                command.append(issue.name)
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
        result.update(tool=tool, issue=issue.name, interventions=0, changed=None)
        if tool == "localmodel" and trace_path.exists():
            worker = json.loads(trace_path.read_text())
            result["trace_complete"] = not worker.get("partial", False)
            if worker.get("partial"):
                result["outcome"] = "timed out" if result["agent_status"] == "timeout" else "interrupted"
            else:
                result["outcome"] = worker["outcome"]
            result["checks_run"] = sum(e.get("event") == "repair check" for e in worker["events"])
            result["scoped_source"] = any(e.get("event") == "repair region" for e in worker["events"])
            result["numbered_source"] = any(e.get("event") == "numbered source" for e in worker["events"])
            result["submitted_ranges"] = sum(e.get("ranges", 0) for e in worker["events"] if e.get("action") == "submit")
            reads = [e for e in worker["events"] if e.get("action") == "read" and e.get("path") in ("focus.py", "./focus.py") and "error" not in e]
            result["model_read_target"] = any("reason" not in e for e in reads)
            result["recovery_read"] = any(e.get("reason") == "repair target unchanged" for e in reads)
        try:
            draft = read_candidate(project / "focus.py")
        except (ValueError, OSError) as exc:
            result.update(passed=False, private_status="ungraded", grading_error=str(exc))
            return result, None, None
        (result_dir / "focus.py").write_bytes(draft.encode("utf-8"))
        result["changed"] = draft != initial
        try:
            submitted = apply_edit(baseline, draft, issue.symbols)
        except (ValueError, SyntaxError, RecursionError) as exc:
            result.update(passed=False, private_status="ungraded", grading_error=str(exc))
            return result, draft, None
    patch = difflib.unified_diff(source_lines(baseline), source_lines(submitted), "a/localmodel", "b/localmodel")
    (result_dir / "candidate.patch").write_text("".join(patch))
    status, output = grade(submitted, tests, issue.tests)
    (result_dir / "tests.log").write_text(output)
    result.update(passed=status == "pass", private_status=status)
    return result, draft, submitted


def compare_case(issue, tool, model, aider, output, timeout, pair_numbers, report, replay=None):
    parent, source, tests = inputs(issue)
    initial = focus(source, issue.symbols)

    def attempt(folder, initial, *, pair=None, condition=None, revision=""):
        print(f"{folder}: running {tool}", flush=True)
        record = next((m for m in app.api("tags")["models"] if app.same_model(m, model)), {})
        if record.get("digest") != report["digest"]:
            raise RuntimeError("Model digest changed during comparison.")
        checked = condition == "feedback" and report.get("checked_feedback", False)
        entry, draft, submitted = trial(issue, source, tests, tool, model, aider, output / folder, timeout,
                                        initial, revision, checked=checked)
        entry.update(base_commit=parent, reference_commit=issue.fix)
        if pair is not None:
            entry.update(pair=pair, condition=condition, initial_sha256=hashlib.sha256(initial.encode()).hexdigest(),
                         public_passed=None)
            if submitted is not None:
                entry["public_passed"], feedback = public_example(submitted, issue)
                (output / folder / "public.log").write_text(feedback + "\n", encoding="utf-8")
        status = entry["agent_status"]
        if entry.get("outcome") and entry["outcome"] != "answered":
            status += f" ({app.terminal_text(entry['outcome'])})"
        edit = {True: "changed", False: "unchanged", None: "unavailable"}[entry["changed"]]
        print(f"  {status} | file {edit} | private tests {entry['private_status'].upper()} | {entry['seconds']}s", flush=True)
        if entry.get("grading_error"):
            print(f"  grading error: {app.terminal_text(entry['grading_error'])}", flush=True)
        report["trials"].append(entry)
        app.save_text(output / "report.json", json.dumps(report, indent=2) + "\n")
        return entry, draft

    if pair_numbers is None:
        attempt(issue.name + "-" + tool, initial)
        return
    review = "\nReview the draft in focus.py against the original request. Fix remaining problems before submission."
    if replay is not None:
        draft, submitted = replay
        folder = output / "replay-draft"
        folder.mkdir()
        (folder / "focus.py").write_bytes(draft.encode("utf-8"))
        private_status, private_log = grade(submitted, tests, issue.tests)
        public_passed, observation = public_example(submitted, issue)
        (folder / "tests.log").write_text(private_log, encoding="utf-8")
        observation += "\n"
        (folder / "public.log").write_text(observation, encoding="utf-8")
        report["replay_draft"] = {"sha256": hashlib.sha256(draft.encode()).hexdigest(), "passed": private_status == "pass",
                                  "private_status": private_status,
                                  "public_passed": public_passed, "base_commit": parent, "reference_commit": issue.fix}
        app.save_text(output / "report.json", json.dumps(report, indent=2) + "\n")
        print(f"Replaying one saved draft across {len(pair_numbers)} pair(s). "
              f"Public example: {'PASS' if public_passed else 'FAIL'}. Private tests: {private_status.upper()}.",
              flush=True)
    for pair in pair_numbers:
        prefix = f"{issue.name}-{tool}-{pair:02d}-"
        if replay is None:
            draft_dir = prefix + "draft"
            entry, draft = attempt(draft_dir, initial, pair=pair, condition="draft")
            if entry["public_passed"] is None or entry["agent_status"] != "completed":
                print(f"  Pair {pair} incomplete: the draft did not finish or could not be graded.", flush=True)
                continue
            observation = (output / draft_dir / "public.log").read_text(encoding="utf-8")
        feedback = ("\nThis public example was run on your starting draft:\n" + PUBLIC_EXAMPLES[issue.name]
                    + "\nObserved result (program output):\n" + observation)
        for condition in (("control", "feedback") if pair % 2 else ("feedback", "control")):
            attempt(prefix + condition, draft, pair=pair, condition=condition,
                    revision=(feedback if condition == "feedback" and not report.get("checked_feedback") else "") + review)


def paired_summary(entries, pair_numbers, score="passed"):
    completed = {(e["pair"], e["condition"]): e for e in entries if e["agent_status"] == "completed"}
    counts = {"both": 0, "control_only": 0, "feedback_only": 0, "neither": 0, "incomplete": 0}
    outcome = {(True, True): "both", (True, False): "control_only",
               (False, True): "feedback_only", (False, False): "neither"}
    for pair in pair_numbers:
        control, feedback = (completed.get((pair, condition)) for condition in ("control", "feedback"))
        if control is None or feedback is None:
            counts["incomplete"] += 1
        else:
            counts[outcome[control[score] is True, feedback[score] is True]] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Verify the broken and fixed controls, without inference.")
    parser.add_argument("--regrade", type=Path, metavar="FILE",
                        help="Grade a saved focus.py against --case without starting a model.")
    parser.add_argument("--model", default="qwen2.5-coder:7b", help="Native Ollama tag shared by both tools.")
    parser.add_argument("--aider", default="aider", help="Path to the Aider executable.")
    parser.add_argument("--tool", choices=("localmodel", "aider"), help="Run only this client (default: both).")
    parser.add_argument("--case", choices=[issue.name for issue in ISSUES], help="Run one issue.")
    parser.add_argument("--feedback-pairs", type=int, metavar="N",
                        help="Compare N matched revisions with and without a public example (default case: context-budget).")
    parser.add_argument("--pair-start", type=int, metavar="N", help="First pair number when distributing a feedback experiment.")
    parser.add_argument("--replay-draft", type=Path, metavar="FILE",
                        help="Start all feedback pairs from the same saved focus.py and rerun its public example.")
    parser.add_argument("--check-feedback", action="store_true",
                        help="Use a live public check on the feedback arm; keep the draft and control unchanged.")
    parser.add_argument("--checked-repair", type=Path, metavar="FILE",
                        help="Run a checked localmodel repair on a saved candidate, then grade privately.")
    parser.add_argument("--timeout", type=int, default=300, help="Wall-clock seconds allowed per agent trial.")
    parser.add_argument("--allow-cpu", action="store_true", help="Also accept a loaded Ollama model with zero GPU allocation.")
    parser.add_argument("--output", type=Path, help="Create a new directory for logs, patches, and report.json.")
    args = parser.parse_args()
    if args.regrade is not None:
        if (not args.case or args.verify or args.feedback_pairs is not None or args.pair_start is not None
                or args.checked_repair or args.replay_draft or args.check_feedback or args.tool or args.output):
            parser.error("--regrade requires one --case and runs independently of inference and --verify.")
        issue = next(i for i in ISSUES if i.name == args.case)
        sys.exit(0 if regrade(issue, args.regrade) else 1)
    if args.check_feedback and (not args.feedback_pairs or args.tool not in (None, "localmodel")):
        parser.error("--check-feedback requires --feedback-pairs with localmodel.")
    if args.checked_repair is not None:
        if (args.feedback_pairs is not None or args.replay_draft is not None or args.verify
                or args.tool not in (None, "localmodel") or (args.case and args.case not in PUBLIC_EXAMPLES)):
            parser.error("--checked-repair requires localmodel and a case with a public example.")
        args.case = args.case or "context-budget"
        args.tool = "localmodel"
    if args.replay_draft is not None and args.feedback_pairs is None:
        parser.error("--replay-draft needs --feedback-pairs.")
    if args.pair_start is not None and (args.pair_start < 1 or args.feedback_pairs is None):
        parser.error("--pair-start needs a positive number and --feedback-pairs.")
    pair_numbers = None
    if args.feedback_pairs is not None:
        if args.feedback_pairs < 1 or (args.case and args.case not in PUBLIC_EXAMPLES) or args.verify:
            parser.error("--feedback-pairs needs a positive count and a case with a public example in inference mode.")
        args.case = args.case or "context-budget"
        args.tool = args.tool or "localmodel"
        first = args.pair_start or 1
        pair_numbers = range(first, first + args.feedback_pairs)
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
    replay = None
    for issue in issues:
        _, baseline, _ = inputs(issue)
        candidate_path = args.replay_draft or args.checked_repair
        if candidate_path is not None:
            try:
                draft = read_candidate(candidate_path)
                replay = draft, apply_edit(baseline, draft, issue.symbols)
            except (OSError, ValueError, SyntaxError, RecursionError) as exc:
                parser.error(f"Cannot replay {candidate_path}: {exc}")
    with app.bench_workspace({}) as root:
        app.ShellSession(root).close()
    aid_version = subprocess.check_output([aider, "--version"], text=True).strip() if aider else None
    gpu = app.prepare("ollama:" + model, allow_cpu=args.allow_cpu)
    server_model = next(m for m in app.api("tags")["models"] if app.same_model(m, model))
    if not server_model.get("digest"):
        raise RuntimeError("Ollama returned no digest for the selected model.")
    report = {"model": model, "digest": server_model["digest"], "model_details": server_model.get("details"),
              "gpu_allocation": gpu, "nvidia": app.nvidia_inventory(), "ollama": app.api("version")["version"],
              "localmodel": app.VERSION, "aider": aid_version, "suite_commit": git("rev-parse", "HEAD").strip(),
              "tools": clients, "context_tokens": app.CONTEXT, "timeout_seconds": args.timeout, "trials": []}
    output.mkdir(parents=True)
    report_file = output / "report.json"
    if args.feedback_pairs:
        report["checked_feedback"] = args.check_feedback
        report["feedback_pairs"] = args.feedback_pairs
        report["pair_start"] = pair_numbers.start
        (output / "public_example.py").write_text(PUBLIC_EXAMPLES[args.case], encoding="utf-8")
    app.save_text(report_file, json.dumps(report, indent=2) + "\n")
    print(f"Results: {output.resolve()}", flush=True)
    if args.checked_repair is not None:
        issue, = issues
        parent, source, tests = inputs(issue)
        initial, _ = replay
        folder = output / "checked-repair"
        entry, _, submitted = trial(issue, source, tests, "localmodel", model, None, folder,
                                        args.timeout, initial, checked=True)
        entry.update(base_commit=parent, reference_commit=issue.fix, initial_sha256=hashlib.sha256(initial.encode()).hexdigest(),
                     public_passed=None)
        if submitted is not None:
            entry["public_passed"], log = public_example(submitted, issue)
            (folder / "public.log").write_text(log + "\n")
        report["trials"].append(entry)
        app.save_text(report_file, json.dumps(report, indent=2) + "\n")
        print(f"Checked repair: {entry.get('outcome', entry['agent_status'])} | "
              f"public={entry['public_passed']} | private={entry['private_status']}")
        if entry.get("outcome") == "check already passed":
            raise RuntimeError(f"The public example already passed on the starting file. See {report_file} for private grading.")
        if entry.get("outcome") != "verified" or not entry["public_passed"] or not entry["passed"]:
            raise RuntimeError(f"Checked repair did not pass all grading. See {report_file}.")
        return
    for index, issue in enumerate(issues):
        for tool in (reversed(clients) if index % 2 else clients):
            compare_case(issue, tool, model, aider, output, args.timeout, pair_numbers, report, replay)
    if args.feedback_pairs:
        entries = report["trials"]
        counts = report["pair_outcomes"] = paired_summary(entries, pair_numbers)
        failing = [e["pair"] for e in entries if e["condition"] == "draft"
                   and e["agent_status"] == "completed" and e["public_passed"] is False]
        if replay is not None and not report["replay_draft"]["public_passed"]:
            failing = list(pair_numbers)
        recovery = report["failed_example_drafts"] = {
            "pairs": failing, "public": paired_summary(entries, failing, "public_passed"),
            "private": paired_summary(entries, failing)}
        app.save_text(report_file, json.dumps(report, indent=2) + "\n")
        complete = args.feedback_pairs - counts["incomplete"]
        if complete:
            for condition in ("control", "feedback"):
                print(f"{condition}: {counts['both'] + counts[condition + '_only']}/{complete} private repairs passed")
        print("Paired outcomes: " + ", ".join(f"{name}={count}" for name, count in counts.items()))
        print(f"Pairs starting from a failed public example: {len(failing)}")
        recovered = len(failing) - recovery["public"]["incomplete"]
        if recovered:
            for condition in ("control", "feedback"):
                scores = [group["both"] + group[condition + "_only"] for group in (recovery["public"], recovery["private"])]
                print(f"  {condition}: {scores[0]}/{recovered} passed the example, {scores[1]}/{recovered} passed private grading")
        if counts["incomplete"]:
            raise RuntimeError(f"Incomplete pairs: {counts['incomplete']}. See {report_file}.")
        return
    for tool in clients:
        entries = [e for e in report["trials"] if e["tool"] == tool]
        print(f"{tool}: {sum(e['passed'] for e in entries)}/{len(entries)} patches passed")
    if any(e["agent_status"] != "completed" for e in report["trials"]):
        raise RuntimeError(f"One or more agent processes errored or timed out. See {report_file}.")


if __name__ == "__main__":
    try:
        if len(sys.argv) == 5 and sys.argv[1] == "--local-worker":
            sys.exit(local_worker(sys.argv[2], Path(sys.argv[3]), int(sys.argv[4])))
        if len(sys.argv) == 6 and sys.argv[1] == "--checked-worker" and sys.argv[5] in PUBLIC_EXAMPLES:
            sys.exit(local_worker(sys.argv[2], Path(sys.argv[3]), int(sys.argv[4]), checked_issue=sys.argv[5]))
        main()
    except (app.LauncherError, RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"compare_aider: {exc}")
