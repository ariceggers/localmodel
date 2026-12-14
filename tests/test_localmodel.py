import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


script = Path(__file__).resolve().parents[1] / "localmodel"
loader = importlib.machinery.SourceFileLoader("localmodel", str(script))
spec = importlib.util.spec_from_loader(loader.name, loader)
app = importlib.util.module_from_spec(spec)
loader.exec_module(app)


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        home = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.target = home / ".local/bin/localmodel"
        self.backup = self.target.with_suffix(".bak")
        self.stack.enter_context(patch.object(Path, "home", return_value=home))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.stack.enter_context(patch.object(app, "prepare", side_effect=AssertionError("unexpected model startup")))

    def release(self, tag, script, *, received=None):
        asset = {"name": "localmodel", "state": "uploaded", "size": len(script),
                 "digest": "sha256:" + app.hashlib.sha256(script).hexdigest()}
        info = {"tag_name": tag, "draft": False, "prerelease": False, "assets": [asset]}
        return [io.BytesIO(json.dumps(info).encode()), io.BytesIO(script if received is None else received)]

    def update(self, args, responses):
        with patch("sys.argv", ["localmodel", "update", *args]), \
                patch.object(app, "urlopen", side_effect=responses) as fetch:
            app.main()
        return [call.args[0] for call in fetch.call_args_list]

    def test_latest_install_upgrade_and_reinstall_from_cli(self):
        first = b"#!/usr/bin/env python3\nVERSION='1.0.0'\n"
        newer = first.replace(b"1.0.0", b"1.1.0")
        requests = self.update([], self.release("v1.0.0", first))
        self.assertTrue(requests[0].endswith("/releases/latest"))
        self.assertTrue(requests[1].endswith("/releases/download/v1.0.0/localmodel"))
        self.assertEqual(self.target.read_bytes(), first)
        self.assertTrue(os.access(self.target, os.X_OK))
        self.assertFalse(self.backup.exists())
        custom = first + b"# My custom prompt\n"
        self.target.write_bytes(custom)
        self.update([], self.release("v1.1.0", newer))
        self.assertEqual(self.target.read_bytes(), newer)
        self.assertEqual(self.backup.read_bytes(), custom)
        inode = self.target.stat().st_ino
        self.update([], self.release("v1.1.0", newer))
        self.assertEqual(self.target.stat().st_ino, inode)
        self.assertEqual(self.backup.read_bytes(), custom)
        requests = self.update(["v1.0.0"], self.release("v1.0.0", first))
        self.assertTrue(requests[0].endswith("/releases/tags/v1.0.0"))
        self.assertEqual(self.target.read_bytes(), first)
        self.assertEqual(self.backup.read_bytes(), newer)

    def test_failed_updates_leave_the_installed_launcher_and_backup_intact(self):
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b"installed")
        self.backup.write_bytes(b"previous")
        cases = [
            (["../main"], [], "release version"),
            (["1.0.0"], self.release("v1.0.1", b"pass"), "requested stable release"),
            ([], self.release("v1.0.0", b"pass", received=b"fail"), "SHA-256"),
            ([], self.release("v1.0.0", b"pass", received=b"pa"), "size"),
            ([], self.release("v1.0.0", b"def invalid("), "Python"),
            ([], [app.HTTPError("url", 404, "Missing", {}, None)], "HTTP 404"),
        ]
        for args, replies, error in cases:
            with self.subTest(error=error), self.assertRaisesRegex(app.LauncherError, error):
                self.update(args, replies)
            self.assertEqual(self.target.read_bytes(), b"installed")
            self.assertEqual(self.backup.read_bytes(), b"previous")

    def test_version_runs_offline(self):
        with patch("sys.argv", ["localmodel", "--version"]), patch.object(app, "urlopen") as fetch, \
                contextlib.redirect_stdout(io.StringIO()) as output, self.assertRaises(SystemExit) as exit_code:
            app.main()
        self.assertEqual(exit_code.exception.code, 0)
        self.assertEqual(output.getvalue().strip(), "localmodel " + app.VERSION)
        fetch.assert_not_called()


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        temp = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.repo = temp / "repo"
        self.repo.mkdir()
        self.work = self.repo / "project"
        self.work.mkdir()
        self.root = os.open(self.work, app.DIRECTORY)
        self.addCleanup(os.close, self.root)
        self.stack.enter_context(patch.dict(os.environ, {"XDG_CONFIG_HOME": str(temp / "config"),
                                                        "XDG_STATE_HOME": str(temp / "state")}))
        self.git("init", "-q")

    def git(self, *args):
        return app.subprocess.run(["git", "-c", "user.email=author@example.com", "-c", "user.name=Author",
                                   *args], cwd=self.repo, capture_output=True, check=True)

    def test_scoped_diff_covers_index_worktree_and_new_files(self):
        source = self.work / "a.py"
        source.write_text("base\n")
        (self.repo / ".gitignore").write_text("ignored\n")
        (self.repo / "other").write_text("base\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.assertEqual(app.workspace_diff(self.root), "")
        self.git("update-index", "--split-index")
        source.write_text("staged\n")
        self.git("add", "project/a.py")
        source.write_text("working\n")
        (self.work / "new file").write_text("new content\n")
        (self.work / "ignored").write_text("ignored content")
        (self.repo / "other").write_text("outside content\n")
        (self.work / "link").symlink_to(self.repo / "other")
        self.git("config", "diff.external", "false")
        result = app.workspace_diff(self.root)
        self.assertIn("Staged\n", result)
        self.assertIn("Unstaged\n", result)
        self.assertIn("-base\n+staged", result)
        self.assertIn("-staged\n+working", result)
        self.assertIn("+new content", result)
        self.assertIn("'link'\n[binary, unavailable, or non-regular file]", result)
        self.assertNotIn("outside content", result)
        self.assertNotIn("ignored content", result)

    def test_unborn_repository_and_bounded_diff(self):
        (self.work / "large").write_text("some text\n" * 8000)
        self.git("add", ".")
        result = app.workspace_diff(self.root)
        self.assertIn("new file mode", result)
        self.assertIn("[patch truncated]", result)
        self.assertLess(len(result), 25000)

    def test_respects_global_ignore_file_and_workspace_line_endings(self):
        settings = self.repo.parent / "gitconfig"
        ignores = self.repo.parent / "global-ignore"
        ignores.write_text("private.env\n")
        settings.write_text(f"[core]\nexcludesFile = {ignores}\nautocrlf = true\n")
        (self.work / "private.env").write_text("private content")
        source = self.work / "main.txt"
        source.write_bytes(b"line\r\n")
        with patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(settings)}):
            self.git("add", "project/main.txt")
            self.git("commit", "-qm", "base")
            self.assertEqual(app.workspace_diff(self.root), "")
            source.write_bytes(b"edit\r\n")
            changes = app.workspace_diff(self.root)
            self.assertIn("+edit", changes)
            self.assertNotIn("private", changes)

    def test_instructions_refresh_and_stay_in_launch_directory(self):
        instructions = self.work / "AGENTS.md"
        (self.repo / "AGENTS.md").write_text("outside guidance")
        instructions.symlink_to(self.repo / "AGENTS.md")
        self.assertNotIn("outside guidance", app.system_message(None, False, self.root)["content"])
        instructions.unlink()
        instructions.write_text("Use unittest.\n" + "é" * 4000)
        first = app.system_message(None, False, self.root)["content"]
        self.assertIn("Use unittest.", first)
        self.assertIn("truncated", first)
        instructions.write_text("Use pytest now.")
        self.assertIn("Use pytest now.", app.system_message(None, True, self.root)["content"])

    def test_edit_diff_review_and_read_only_enforcement(self):
        source = self.work / "maths.py"
        source.write_text("total = 1 + 2\n")
        (self.work / "AGENTS.md").write_text("Cite the affected line.")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        replies = iter([{"action": "edit", "path": "maths.py", "old": "1 + 2", "new": "1 / 0"},
                        {"answer": "Edited maths.py."}, {"action": "delete", "path": "maths.py"},
                        {"action": "mcp", "name": "example"}, {"action": "shell", "command": "pwd"},
                        {"action": "read", "path": "maths.py"}, {"answer": "maths.py:1 divides by zero."}])
        requests = []
        def chat(model, messages, **kwargs):
            requests.append(messages)
            return json.dumps(next(replies))
        old = Path.cwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, old)
        with contextlib.closing(app.InteractiveChat(self.root)) as cli, patch.object(cli, "check", return_value="demo"), \
                patch.object(app, "chat", side_effect=chat), contextlib.redirect_stdout(io.StringIO()) as output:
            cli.command("/review")
            self.assertFalse(requests)
            cli.command("Change the expression to 1 / 0")
            cli.command("/diff")
            cli.command("/review arithmetic")
            cli.command("/trace")
            self.assertIn("Cite the affected line.", requests[2][0]["content"])
            self.assertIn("Review focus: arithmetic", requests[2][-1]["content"])
            self.assertIn("+total = 1 / 0", requests[2][-1]["content"])
            self.assertIn("only allows read", requests[3][-1]["content"])
            self.assertIn("only allows read", requests[4][-1]["content"])
            self.assertIn("only allows read", requests[5][-1]["content"])
            self.assertIn("maths.py:1 divides by zero.", output.getvalue())
            self.assertEqual(len(requests), 7)
            self.assertEqual(source.read_text(), "total = 1 / 0\n")
            self.assertEqual(cli.memory.last_trace["request"], "/review arithmetic")
            self.assertEqual(cli.memory.last_trace["events"][0]["action"], "diff")

    def test_protocol_repair_and_early_exit_leave_a_trace(self):
        memory = app.Conversation()
        with patch.object(app, "chat", return_value="ordinary prose") as chat, self.assertRaisesRegex(app.LauncherError, "three"):
            app.workspace_request("demo", self.root, None, memory, "Inspect this project")
        self.assertEqual(chat.call_count, 3)
        self.assertEqual(memory.last_trace["events"][-1]["reply_excerpt"], "ordinary prose")
        with patch.object(app, "chat", return_value='```json\n{"answer":"recovered"}\n```'), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(app.run_turn("demo", self.root, None, memory, "Try again"), "recovered")

    def test_incomplete_edit_and_write_requests_share_the_protocol_retry_limit(self):
        path = self.work / "notes.txt"
        path.write_text("keep\n")
        memory = app.Conversation()
        bad = [{"action": "edit", "path": path.name, "old": "keep"},
               {"action": "write", "path": path.name, "text": None},
               {"action": "edit", "path": path.name, "old": "keep"}]
        with patch.object(app, "chat", side_effect=map(json.dumps, bad)) as chat, \
                patch.object(app, "perform", wraps=app.perform) as perform, self.assertRaisesRegex(app.LauncherError, "three"):
            app.workspace_request("model", self.root, None, memory, "/repair notes.txt update it")
        self.assertEqual(chat.call_count, 3)
        self.assertIn('"new"', chat.call_args_list[1].args[1][-1]["content"])
        self.assertIn('"text"', chat.call_args_list[2].args[1][-1]["content"])
        perform.assert_not_called()
        self.assertEqual(path.read_text(), "keep\n")
        self.assertEqual(sum(e.get("event") == "invalid reply" for e in memory.last_trace["events"]), 3)

    def test_model_can_correct_a_missing_replacement_and_intentionally_remove_text(self):
        path = self.work / "notes.txt"
        path.write_text("old value\n")
        edit = {"action": "edit", "path": path.name, "old": "old "}
        replies = [edit, {**edit, "new": ""}, {"answer": "saved"}]
        with patch.object(app, "chat", side_effect=map(json.dumps, replies)), patch.object(app, "perform", wraps=app.perform) as perform:
            app.workspace_request("model", self.root, None, app.Conversation(), "/repair notes.txt remove the prefix")
        self.assertEqual(perform.call_count, 1)
        self.assertEqual(path.read_text(), "value\n")

    def test_identical_invalid_exact_edits_switch_once_to_the_current_function(self):
        path = self.work / "app.py"
        path.write_text("class Api:\n    def normalize(self, value):\n        return value\n")
        bad = json.dumps({"action": "edit", "path": path.name, "old": "return value", "new": "if"})
        corrected = {"edits": [{"before": "return value", "code": "if value is None:\n    return 0"}]}
        memory = app.Conversation()
        with patch.object(app, "chat", side_effect=[bad, bad, bad, json.dumps(corrected)]) as chat:
            app.workspace_request("test", self.root, None, memory, "/repair app.py make Api.normalize handle None")
        self.assertEqual(chat.call_count, 4)
        self.assertIn("return 0", path.read_text())
        self.assertEqual(memory.last_trace["outcome"], "answered")
        self.assertIn("syntax recovery", [e.get("event") for e in memory.last_trace["events"]])

    def test_unbound_edit_recovers_an_unnamed_function_and_continues_the_request(self):
        path = self.work / "cart.py"
        path.write_text("def total(n):\n    value = n\n    tax = 3\n    return value + tax\n")
        bad = {"action": "edit", "path": path.name, "old": "value = n", "new": "value = n + tax"}
        fixed = "def total(n):\n    tax = 3\n    return n * 2 + tax"
        replies = [json.dumps(bad), fixed, '{"action":"write","path":"note.txt","text":"doubled"}', '{"answer":"done"}']
        memory = app.Conversation()
        with patch.object(app, "chat", side_effect=replies) as chat:
            app.workspace_request("model", self.root, None, memory, "/repair cart.py double the price and write note.txt")
        self.assertIn('"new": "value = n + tax"', chat.call_args_list[1].args[1][-1]["content"])
        self.assertEqual(path.read_text(), fixed + "\n")
        self.assertEqual((self.work / "note.txt").read_text(), "doubled")
        self.assertIn("unbound local recovery", [e.get("event") for e in memory.last_trace["events"]])

    def test_unchanged_function_retry_stops_and_records_the_failure(self):
        path = self.work / "cart.py"
        source = "def total(n):\n    value = n\n    tax = 3\n    return value + tax\n"
        path.write_text(source)
        bad = {"action": "edit", "path": path.name, "old": "value = n", "new": "value = n + tax"}
        memory = app.Conversation()
        with patch.object(app, "chat", side_effect=[json.dumps(bad), source]) as chat:
            app.workspace_request("model", self.root, None, memory, "/repair cart.py double the price")
        self.assertEqual(chat.call_count, 2)
        self.assertEqual(path.read_text(), source)
        self.assertEqual(memory.last_trace["outcome"], "unverified")
        self.assertIn("The target is unchanged.", memory.messages[-1]["content"])

    def test_numbered_repair_changes_only_the_selected_duplicate_line(self):
        path = self.work / "labels.py"
        original = b"class Labels:\r\n    def label(self, old):\n        if old:\r\n            return 1\n        return 1"
        path.write_bytes(original)
        expected = original[:-1] + b"2"
        replies = ['{"edits":[{"replace":"return 1","code":"return 2"}]}', "Choose the final return.",
                   '{"edits":[{"replace":5,"code":"return 2"}]}']
        trace = []
        with patch.object(app, "chat", side_effect=replies) as chat:
            outcome = app.checked_repair("model", self.root, app.Conversation(), path.name, "Fix Labels.label",
                                         lambda: (path.read_bytes() == expected, "label is wrong"), trace, {})
        self.assertEqual(outcome, "verified")
        self.assertEqual(path.read_bytes(), expected)
        self.assertIn("5|        return 1", chat.call_args_list[-1].args[1][-1]["content"])
        self.assertTrue(any("matches 2 lines" in event.get("error", "") for event in trace))

    def test_revisits_unchanged_region_after_partial_checked_repair(self):
        path = self.work / "sample.py"
        original = "def one():\n    return 1\n\nclass Two:\n    def value(self):\n        return 2\n"
        path.write_text(original)
        same = "def one():\n    return 1"
        replies = [same, '{"edits":[{"replace":6,"code":"return 3"}]}',
                   "Update one.", same.replace("1", "4"), "Update the method.", '{"edits":[]}']
        trace = []
        check = lambda: ("return 4" in path.read_text(), "Two.value() failed")
        with patch.object(app, "chat", side_effect=replies):
            outcome = app.checked_repair("model", self.root, app.Conversation(), path.name,
                                         "fix one and Two.value", check, trace, {}, check_source="Two.value()")
        self.assertEqual(outcome, "verified")
        self.assertEqual(path.read_text(), original.replace("return 1", "return 4").replace("return 2", "return 3"))

    def test_checked_repair_runs_the_quoted_command_on_each_saved_candidate(self):
        path = self.work / "small file.py"
        path.write_text("def value():\n    return 2\n")
        memory = app.Conversation()
        observed = []

        def check(call, wait):
            self.assertEqual(call, {"action": "shell", "command": "python3 check.py"})
            self.assertEqual(wait, 60)
            observed.append(path.read_text().split()[-1])
            return {"state": "done", "exit_code": int(observed[-1] != "4"), "output": "got " + observed[-1]}

        replies = ["def value():\n    return 3", "The saved result is one too small.", "def value():\n    return 4"]
        with patch.object(app, "ShellSession") as shell, patch.object(app, "chat", side_effect=replies) as chat:
            shell.return_value.action.side_effect = check
            app.workspace_request("model", self.root, None, memory,
                                  '/repair --check "python3 check.py" "small file.py" correct value')
        self.assertEqual(observed, ["2", "3", "4"])
        self.assertIn("one too small", chat.call_args_list[2].args[1][-1]["content"])
        self.assertIn("got 3", chat.call_args_list[1].args[1][-1]["content"])
        self.assertEqual(memory.last_trace["outcome"], "verified")
        checks = [e["passed"] for e in memory.last_trace["events"] if e.get("event") == "repair check"]
        self.assertEqual(checks, [False, False, True])
        self.assertIn("got 4", memory.messages[-2]["content"])
        self.assertIn("passed", memory.messages[-2]["content"])
        shell.return_value.close.assert_called_once()

    def test_checked_repair_keeps_valid_scoped_edits_and_retries_rejected_regions(self):
        path = self.work / "sample.py"
        original = "def one():\n    return 1\n\nclass Two:\n    def value(self):\n        return 2\n"
        path.write_text(original)
        bad = '{"edits":[{"before":"other function","code":"pass"}]}'
        replies = ["def one():\n    return 4", bad, "Find the right anchor.", bad, "Find the right anchor.", bad]
        trace = []
        with patch.object(app, "chat", side_effect=replies):
            result = app.checked_repair("model", self.root, app.Conversation(), path.name, "repair one and Two.value",
                                        lambda: (True, "ok"), trace, {})
        self.assertEqual(result, "unverified")
        self.assertEqual(path.read_text(), original.replace("return 1", "return 4"))
        self.assertEqual(sum(e.get("event") == "repair proposal rejected" for e in trace), 3)

    def test_check_that_already_passed_cannot_verify_the_requested_repair(self):
        path = self.work / "feature.py"
        path.write_text("def ready():\n    return True\n")
        memory = app.Conversation()
        command = "python3 -B -c 'from feature import ready; assert isinstance(ready(), bool)'"

        def check(call, wait):
            self.assertEqual(call["command"], command)
            run = app.subprocess.run(["bash", "-c", command], cwd=self.work, capture_output=True, text=True)
            return {"state": "done", "exit_code": run.returncode, "output": run.stderr}

        with patch.object(app, "ShellSession") as shell, \
                patch.object(app, "chat", return_value="def ready():\n    return True  # enabled") as chat:
            shell.return_value.action.side_effect = check
            app.workspace_request("model", self.root, None, memory,
                                  f'/repair --check "{command}" feature.py make ready return False')
        self.assertIn("# enabled", path.read_text())
        self.assertEqual(chat.call_count, 1)
        self.assertEqual(memory.last_trace["outcome"], "check already passed")
        self.assertEqual([e["passed"] for e in memory.last_trace["events"] if e.get("event") == "repair check"],
                         [True, True])
        self.assertIn("before and after", json.loads(memory.messages[-1]["content"])["answer"])

    def test_retry_preserves_an_accepted_function_outside_the_failing_check(self):
        path = self.work / "policy.py"
        base = "def quota():\n    return 0\n\ndef enabled():\n    return False\n"
        failure = 'Traceback (most recent call last):\n  File "/workspace/check.py", line 9, in run\n    assert quota() == 4\nAssertionError'
        foreign_frame = '  File "/workspace/elsewhere.py", line 2, in quota\n    raise ValueError("wrong")\nValueError: wrong'
        cases = [(failure, "", ["quota"]), ("wrong result", "assert quota() == 4", ["quota"]),
                 (foreign_frame, "", ["quota", "enabled"]), ("exit 1", "", ["quota", "enabled"])]
        for output, check_source, expected in cases:
            with self.subTest(output=output, check_source=check_source):
                path.write_text(base)
                trace = []
                calls = []
                def propose(model, target, lines, name, start, end, *args, **kwargs):
                    calls.append(name)
                    if name == "quota":
                        value = 2 if calls.count(name) == 1 else 4
                        code = f"def quota():\n    return {value}"
                    else:
                        code = "def enabled():\n    return True"
                    return [{"start": start, "end": end, "text": code}]
                with patch.object(app, "propose_region", side_effect=propose):
                    result = app.checked_repair("model", self.root, app.Conversation(), path.name,
                                                "Fix quota and enabled.", lambda: ("return 4" in path.read_text(), output),
                                                trace, {}, check_source=check_source)
                self.assertEqual(result, "verified")
                self.assertEqual(calls, ["quota", "enabled"] + expected)
                self.assertEqual(path.read_text(), base.replace("return 0", "return 4").replace("False", "True"))

    def test_public_check_can_identify_the_target_when_the_request_names_no_function(self):
        import subprocess
        import sys

        path = self.work / "cache.py"
        untouched = "def unrelated():\n    return 'keep'\n"
        path.write_text("def quota():\n    return 0\n\n" + untouched)
        checker = self.work / "check size.py"
        checker.write_text("from cache import quota\nassert quota() == 2")
        memory = app.Conversation()
        def check(call, wait):
            run = subprocess.run([sys.executable, "-B", checker.name], cwd=self.work, capture_output=True, text=True)
            return {"state": "done", "exit_code": run.returncode, "output": "ok" if not run.returncode else "wrong size"}
        with patch.object(app, "ShellSession") as shell, patch.object(app, "chat", return_value="def quota():\n    return 2") as chat:
            shell.return_value.action.side_effect = check
            app.workspace_request("model", self.root, None, memory,
                                  '/repair --check \'python3 -B "check size.py"\' cache.py fix the cache size')
        self.assertEqual(memory.last_trace["outcome"], "verified")
        self.assertEqual([e["symbol"] for e in memory.last_trace["events"] if e.get("event") == "repair region"], ["quota"])
        self.assertNotIn(untouched, chat.call_args.args[1][-1]["content"])
        self.assertTrue(path.read_text().endswith(untouched))

    def test_check_source_only_reads_a_small_literal_workspace_script(self):
        checker = self.work / "check.py"
        checker.write_text("assert quota() == 2")
        (self.work / "alias.py").symlink_to(checker)
        for cmd in ("python3 -m unittest", "python3 check.py && python3 other.py", "python3 *.py",
                    "python3 ../check.py", "python3 /somewhere/check.py", "python3 alias.py", "python3 'bad"):
            with self.subTest(cmd=cmd):
                self.assertEqual(app.python_check_source(self.root, cmd), "")
        checker.write_bytes(b"x" * 3073)
        self.assertEqual(app.python_check_source(self.root, "python3 -IB check.py"), "")

    def test_checked_repair_stops_when_the_check_replaces_the_saved_candidate(self):
        path = self.work / "answer.py"
        path.write_text("def answer():\n    return 1\n")
        checks = []
        def check():
            checks.append(path.read_text())
            if len(checks) == 2:
                path.write_text("# change from another process\n")
            return True, "ok"
        trace = []
        with patch.object(app, "chat", return_value="def answer():\n    return 2") as chat:
            outcome = app.checked_repair("model", self.root, app.Conversation(), path.name, "fix answer", check, trace, {})
        self.assertEqual(outcome, "unverified")
        self.assertEqual(chat.call_count, 1)
        self.assertEqual(len(checks), 2)
        self.assertEqual(path.read_text(), "# change from another process\n")
        self.assertFalse(trace[-1]["passed"])

    def test_paged_repair_cannot_claim_an_external_write(self):
        path = self.work / "large.txt"
        baseline = "a" * 70000
        for response in ({"answer": "finished"}, {"action": "write", "path": path.name, "text": "stale replacement"}):
            with self.subTest(response=response):
                path.write_text(baseline)
                def reply(*args, **kwargs):
                    path.write_text("saved in another terminal")
                    return json.dumps(response)
                trace = []
                with patch.object(app, "chat", side_effect=reply) as chat:
                    result = app.checked_repair("model", self.root, app.Conversation(), path.name, "change the file",
                                                lambda: (path.read_text() != baseline, ""), trace, {})
                self.assertEqual(result, "unverified")
                self.assertEqual(sum(e.get("event") == "repair check" for e in trace), 1)
                self.assertEqual(trace[-1]["event"], "repair conflict")
                self.assertEqual(chat.call_count, 1)
                self.assertEqual(path.read_text(), "saved in another terminal")

    def test_checked_repair_scopes_requirements_and_indents_method_edits(self):
        source = self.work / "units.py"
        source.write_bytes(b"def total(n):\r\n    return n\r\n\r\nclass Meter:\r\n    def reset(self, n):\r\n        self.n = n\r\n")
        observed = []
        def reply(model, messages, **kwargs):
            prompt = messages[-1]["content"]
            observed.append(prompt)
            if kwargs["plain_text"]:
                return "def total(n):\n    return max(n, 0)"
            return json.dumps({"edits": [{"before": "self.n = n", "code": "if n < 0:\n    raise ValueError(n)"}]})
        with patch.object(app, "chat", side_effect=reply):
            outcome = app.checked_repair("test", self.root, app.Conversation(), source.name,
                                         "Clamp total to zero. Make Meter.reset reject negative readings.",
                                         lambda: (b"max(n, 0)" in source.read_bytes(), "actual = total(-1)"),
                                         [], {}, check_source="assert total(-1) == 0")
        self.assertEqual(outcome, "verified")
        self.assertNotIn("reject negative", observed[0])
        self.assertNotIn("assert total", observed[1])
        self.assertIn(b"        if n < 0:\r\n            raise ValueError(n)\r\n", source.read_bytes())

    def test_scoped_request_preserves_pasted_examples_and_tracebacks(self):
        regions = [("encode", 1, 4), ("decode", 6, 9)]
        example = ("Fix encode. Also check decode.\n\n"
                   "for value in inputs:\n    assert decode(encode(value)) == value\n"
                   "AssertionError: round-trip failed.  \n")
        for name, _, _ in regions:
            self.assertEqual(app.scoped_request(example, name, regions), example)

    def test_checked_method_repair_preserves_separators_inside_string_literals(self):
        path = self.work / "label.py"
        original = b'class Label:\r\n    def value(self):\r\n        return "old"\r\n'
        for separator in ("\u2028", "\x85", "\f"):
            with self.subTest(separator=repr(separator)):
                path.write_bytes(original)
                literal = '"first' + separator + 'second"'
                expected = original.replace(b'"old"', literal.encode())
                proposal = {"edits": [{"replace": 'return "old"', "code": "return " + literal}]}
                with patch.object(app, "chat", return_value=json.dumps(proposal)):
                    outcome = app.checked_repair("model", self.root, app.Conversation(), path.name,
                                                 "Fix Label.value", lambda: (path.read_bytes() == expected, ""), [], {})
                self.assertEqual(path.read_bytes(), expected)
                self.assertEqual(outcome, "verified")

    def test_checked_paged_repair_can_only_write_the_named_target(self):
        path = self.work / "large"
        path.write_text("old\n" + ("x" * 65536))
        checker = self.work / "test.txt"
        checker.write_text("original")
        replies = [json.dumps({"action": "write", "path": checker.name, "text": "ignore"}),
                   json.dumps({"action": "edit", "path": path.name, "old": "old", "new": "new"}),
                   '{"answer":"saved"}']
        trace = []
        with patch.object(app, "chat", side_effect=replies):
            result = app.checked_repair("model", self.root, app.Conversation(), path.name, "rename the prefix",
                                        lambda: (path.read_text().startswith("new"), ""), trace, {})
        self.assertEqual(result, "verified")
        self.assertEqual(checker.read_text(), "original")
        self.assertTrue(any("can only edit" in event.get("error", "") for event in trace))

    def test_checked_repair_reports_timeout_and_keeps_a_failing_saved_edit(self):
        path = self.work / "data"
        path.write_text("old\n")
        memory = app.Conversation()
        replies = ['{"edits":[{"start":1,"end":1,"text":"changed"}]}', '{"edits":[]}', '{"edits":[]}']
        with patch.object(app, "ShellSession") as shell, patch.object(app, "chat", side_effect=replies):
            shell.return_value.action.side_effect = lambda call, **kw: {"state": "running", "job": 22, "output": ""}
            app.workspace_request("model", self.root, None, memory, '/repair --check "slow command" data update it')
        self.assertEqual(memory.last_trace["outcome"], "unverified")
        self.assertEqual(path.read_text(), "changed\n")
        stops = [call.args[0] for call in shell.return_value.action.call_args_list if call.args[0]["action"] == "stop"]
        self.assertEqual(stops, [{"action": "stop", "job": 22}] * 2)
        first_check = next(e for e in memory.last_trace["events"] if e.get("event") == "repair check")
        self.assertIn("timed out", first_check["output"])

    def test_repair_retries_an_explanation_with_the_current_file_then_saves(self):
        source = self.work / "small file.py"
        source.write_text("actual = 5\n")
        memory = app.Conversation()
        replies = [json.dumps({"answer": "The assertion failed."}),
                   json.dumps({"action": "edit", "path": source.name, "old": "5", "new": "0"}),
                   json.dumps({"answer": "edited"})]
        with patch.object(app, "chat", side_effect=replies) as chat, contextlib.redirect_stdout(io.StringIO()):
            app.workspace_request("model", self.root, None, memory, '/repair "small file.py" fix the value')
        self.assertIn("actual = 5", chat.call_args_list[1].args[1][-1]["content"])
        self.assertEqual(source.read_text(), "actual = 0\n")
        self.assertEqual(memory.last_trace["outcome"], "answered")
        self.assertIn("repair target unchanged", [event.get("reason") for event in memory.last_trace["events"]])

    def test_repair_records_unchanged_after_one_retry_including_noop_write(self):
        source = self.work / "focus.py"
        source.write_text("original")
        memory = app.Conversation()
        responses = [{"action": "write", "path": source.name, "text": "original"},
                     {"answer": "Fixed it."}, {"answer": "No edit to apply."}]
        with patch.object(app, "chat", side_effect=map(json.dumps, responses)) as chat, contextlib.redirect_stdout(io.StringIO()) as out:
            app.workspace_request("demo", self.root, None, memory, "/repair focus.py fix it")
        self.assertEqual(chat.call_count, 3)
        self.assertIn("No change saved", out.getvalue())
        self.assertEqual(memory.last_trace["outcome"], "unchanged")

    def test_failed_edits_show_source_and_recover_after_reading_that_file(self):
        source = self.work / "calc.py"
        prefix = "# é\r\n" * 900
        actual = "def amount():\r\n    return 1\r\n"
        source.write_bytes((prefix + actual).encode())
        wrong = {"action": "edit", "path": "calc.py", "old": "def amount():\n    return 0", "new": "ignored"}
        write = {"action": "write", "path": "./calc.py", "text": "incorrect overwrite"}
        correct = {"action": "edit", "path": "calc.py", "old": actual, "new": actual.replace("1", "2")}
        steps = [wrong, wrong, {"action": "write", "path": "other", "text": "ok"},
                 {"action": "read", "path": "other"}, {"action": "read", "path": "calc.py", "offset": 100000},
                 write]
        replies = iter(steps)
        memory = app.Conversation()
        trace = []

        def chat(model, messages, **kwargs):
            step = next(replies, None)
            if step is not None:
                return json.dumps(step)
            result = json.loads(messages[-1]["content"].removeprefix("Tool result: "))
            if result.get("read_required"):
                self.assertEqual(source.read_bytes(), (prefix + actual).encode())
                return json.dumps(result["suggested_read"])
            if "text" in result:
                self.assertIn(actual, result["text"])
                return json.dumps(correct)
            self.assertTrue(result["ok"])
            return '{"answer":"done"}'

        with patch.object(app, "chat", side_effect=chat), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(app.run_turn("demo", self.root, None, memory, "Fix calc.py", trace=trace), "done")
        first, second = [json.loads(m["content"].removeprefix("Tool result: ")) for m in memory.messages
                         if m["content"].startswith("Tool result: ")][:2]
        self.assertIn(actual, first["source_excerpt"])
        self.assertLessEqual(len(first["source_excerpt"]), 480)
        self.assertGreater(first["source_offset"], app.PAGE)
        self.assertFalse(first["read_required"])
        self.assertTrue(second["read_required"])
        self.assertTrue(trace[5]["read_required"])
        self.assertEqual(source.read_bytes(), (prefix + correct["new"]).encode())
        self.assertEqual((self.work / "other").read_text(), "ok")

    def test_named_repair_uses_a_shown_line_after_a_mismatch_and_keeps_crlf(self):
        source = self.work / "calc.py"
        source.write_bytes(b"def answer():\r\n    return 1\r\n")
        miss = {"action": "edit", "path": "calc.py", "old": "def answer():\n    return 0", "new": ""}
        memory = app.Conversation()
        def chat(model, messages, **kwargs):
            last = messages[-1]["content"]
            if not last.startswith("Tool result: "):
                return json.dumps(miss)
            result = json.loads(last.removeprefix("Tool result: "))
            if result.get("ok"):
                return '{"answer":"saved"}'
            line, = [row["line"] for row in result["lines"] if row["text"] == "    return 1"]
            return json.dumps({"action": "edit", "path": "./calc.py", "line": line,
                               "new": "    value = 2\n    return value\n"})
        with patch.object(app, "chat", side_effect=chat), contextlib.redirect_stdout(io.StringIO()):
            app.workspace_request("demo", self.root, None, memory, "/repair calc.py fix the result")
        self.assertEqual(source.read_bytes(), b"def answer():\r\n    value = 2\r\n    return value\r\n")
        edits = [e for e in memory.last_trace["events"] if e.get("action") == "edit"]
        self.assertIn(2, edits[0]["offered_lines"])
        self.assertEqual(edits[1]["line"], 2)

    def test_repair_submits_verified_ranges_in_one_response(self):
        source = self.work / "small file.py"
        source.write_bytes("name = 'α'\r\n# keep\r\nresult = 0".encode())
        memory = app.Conversation()
        submit = {"action": "submit", "edits": [{"start": 1, "end": 1, "text": "name = 'β'"},
                  {"start": 3, "end": 3, "text": "a = 3\nresult = a"}]}
        with patch.object(app, "chat", return_value=json.dumps(submit)) as chat, contextlib.redirect_stdout(io.StringIO()):
            app.workspace_request("demo", self.root, None, memory, '/repair "small file.py" fix both values')
        self.assertEqual(chat.call_count, 1)
        self.assertIn("3|result = 0", chat.call_args.args[1][-1]["content"])
        self.assertEqual(source.read_bytes(), "name = 'β'\r\n# keep\r\na = 3\r\nresult = a".encode())
        self.assertEqual(memory.last_trace["outcome"], "answered")
        self.assertTrue(memory.last_trace["events"][-1]["changed"])

    def test_full_target_read_keeps_numbered_edits_available_against_the_bytes_read(self):
        source = self.work / "value.py"
        read = {"action": "read", "path": "./value.py", "offset": None}
        submit = {"action": "submit", "edits": [{"start": 2, "end": 2, "text": "    return 7"}]}
        for concurrent in (False, True):
            with self.subTest(concurrent=concurrent):
                source.write_bytes(b"def fetch():\r\n    return 1\r\n")
                memory = app.Conversation()
                replies = iter((read, submit, {"answer": "Stopped."}))
                def chat(model, messages, **kwargs):
                    call = next(replies)
                    if call is read:
                        source.write_bytes(b"def fetch():\r\n    return 3\r\n")
                    if call is submit:
                        self.assertIn('"action":"submit"', messages[0]["content"])
                        self.assertIn("2|    return 3", messages[-1]["content"])
                        self.assertEqual(messages[-1]["content"].count("return 3"), 1)
                        if concurrent:
                            source.write_bytes(b"def fetch():\r\n    return 5\r\n")
                    return json.dumps(call)
                with patch.object(app, "chat", side_effect=chat):
                    app.workspace_request("demo", self.root, None, memory, "/repair value.py update the return value")
                self.assertEqual(memory.last_trace["outcome"], "completion unconfirmed" if concurrent else "answered")
                self.assertEqual(source.read_bytes(), b"def fetch():\r\n    return %d\r\n" % (5 if concurrent else 7))

    def test_a_partial_or_other_file_read_keeps_its_actual_page(self):
        target = self.work / "large.txt"
        target.write_text("a" * app.PAGE + "tail\n")
        (self.work / "other.txt").write_text("other contents\n")
        actions = [{"action": "read", "path": target.name},
                   {"action": "read", "path": target.name, "offset": app.PAGE},
                   {"action": "read", "path": "other.txt"},
                   {"action": "edit", "path": target.name, "old": "tail", "new": "end"},
                   {"answer": "done"}]
        with patch.object(app, "chat", side_effect=map(json.dumps, actions)) as chat:
            app.workspace_request("demo", self.root, None, app.Conversation(), "/repair large.txt update the last line")
        for call, expected in zip(chat.call_args_list[1:4],
                                  [("a" * app.PAGE, app.PAGE), ("tail\n", None), ("other contents\n", None)]):
            reply = call.args[1][-1]["content"].removeprefix("Tool result: ")
            self.assertEqual(json.loads(reply), {"text": expected[0], "next_offset": expected[1]})
        self.assertTrue(target.read_text().endswith("end\n"))

    def test_repair_submission_is_atomic_and_rejects_stale_or_unseen_source(self):
        source = self.work / "focus.py"
        source.write_text("x = 1\ny = 2\n")
        repair = app.RepairTarget(source.name)
        row = {"start": 1, "end": 1, "text": "x = 3"}
        def submit(*edits):
            return app.file_tool(self.root, {"action": "submit", "path": "focus.py", "edits": list(edits)}, {}, repair)
        with self.assertRaisesRegex(ValueError, "numbered source"):
            submit(row)
        def offer(request):
            return repair.offer_submission(self.root, [{"role": "system", "content": "Edit files."},
                                                       {"role": "user", "content": request}])
        self.assertTrue(offer("repair"))
        for invalid in [row, {"start": 2, "end": 3, "text": ""}, {"start": True, "end": 2, "text": ""},
                        {"start": 2, "end": 2, "text": "x = ["}]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                submit(row, invalid)
            self.assertEqual(source.read_text(), "x = 1\ny = 2\n")
        source.write_text("x = 10\ny = 2\n")
        with self.assertRaisesRegex(ValueError, "current file"):
            submit(row)
        self.assertEqual(source.read_text(), "x = 10\ny = 2\n")
        for text, history in [("x" * 8193, "repair"), ("x", "z" * app.PROMPT_BYTES)]:
            source.write_text(text)
            self.assertFalse(offer(history))

    def test_unchanged_repair_edits_keep_the_inode_and_bound_repetition(self):
        source = self.work / "focus.py"
        source.write_text("result = 0\n")
        inode = source.stat().st_ino
        reply = json.dumps({"action": "edit", "path": source.name, "old": "0", "new": "0"})
        memory = app.Conversation()
        with patch.object(app, "chat", return_value=reply) as chat, contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(app.LauncherError, "three identical unchanged"):
            app.workspace_request("demo", self.root, None, memory, "/repair focus.py fix the result")
        self.assertEqual(chat.call_count, 3)
        self.assertEqual(source.stat().st_ino, inode)
        self.assertFalse(memory.last_trace["events"][1]["changed"])

    def test_submission_restoring_starting_contents_still_verifies_net_change(self):
        source = self.work / "focus.py"
        source.write_text("x = 1\n")
        memory = app.Conversation()
        context = memory.context
        def next_context(*args, **kwargs):
            if memory.messages[-1]["content"].startswith("Tool result:") and "nonempty edits" in memory.messages[-1]["content"]:
                source.write_text("x = 2\n")
            return context(*args, **kwargs)
        replies = [{"action": "submit", "edits": []},
                   {"action": "submit", "edits": [{"start": 1, "end": 1, "text": "x = 1"}]},
                   {"answer": "No further edits."}, {"answer": "Unchanged."}]
        with patch.object(memory, "context", side_effect=next_context), patch.object(app, "chat", side_effect=map(json.dumps, replies)), \
                contextlib.redirect_stdout(io.StringIO()):
            app.workspace_request("demo", self.root, None, memory, "/repair focus.py fix it")
        self.assertEqual(memory.last_trace["outcome"], "unchanged")
        self.assertEqual(source.read_text(), "x = 1\n")

    def test_named_repair_cannot_claim_another_writers_contents(self):
        source = self.work / "score.py"
        for first_action in ("answer", "edit", "submit"):
            with self.subTest(first_action=first_action):
                source.write_text("score = 0\n")
                memory = app.Conversation()
                calls = 0
                def chat(model, messages, **kwargs):
                    nonlocal calls
                    calls += 1
                    if first_action == "edit" and calls == 1:
                        return json.dumps({"action": "edit", "path": source.name, "old": "0", "new": "1"})
                    source.write_text("score = 10\n")
                    if first_action == "submit" and calls == 1:
                        return json.dumps({"action": "submit", "edits": [{"start": 1, "end": 1, "text": "score = 1"}]})
                    return '{"answer":"Fixed."}'
                with patch.object(app, "chat", side_effect=chat), contextlib.redirect_stdout(io.StringIO()) as out:
                    app.workspace_request("demo", self.root, None, memory, "/repair score.py set score to one")
                self.assertEqual(source.read_text(), "score = 10\n")
                self.assertEqual(memory.last_trace["outcome"], "completion unconfirmed")
                self.assertIn("score.py", memory.messages[-1]["content"])
                self.assertNotIn("Fixed.", out.getvalue())

    def test_submit_detects_a_concurrent_replacement_before_reporting_success(self):
        source = self.work / "score.py"
        source.write_text("score = 0\n")
        memory = app.Conversation()
        write = app.write_text
        def replace_after_save(*args):
            write(*args)
            self.assertEqual(source.read_text(), "score = 1\n")
            source.write_text("score = 10\n")
        submit = {"action": "submit", "edits": [{"start": 1, "end": 1, "text": "score = 1"}]}
        with patch.object(app, "write_text", side_effect=replace_after_save), \
                patch.object(app, "chat", return_value=json.dumps(submit)) as chat:
            app.workspace_request("demo", self.root, None, memory, "/repair score.py set score to one")
        self.assertEqual(chat.call_count, 1)
        self.assertEqual(source.read_text(), "score = 10\n")
        self.assertEqual(memory.last_trace["outcome"], "completion unconfirmed")
        self.assertTrue(any(e.get("action") == "submit" and e.get("changed") for e in memory.last_trace["events"]))
        self.assertEqual(memory.last_trace["events"][-1]["event"], "repair conflict")

    def test_named_repair_retries_with_a_wider_match_before_saving(self):
        path = self.work / "worker.py"
        source = "from contextlib import contextmanager\n\n@contextmanager\ndef session():\n    setup()\n    yield value\n"
        path.write_text(source)
        header = "def session():"
        block = source[source.index(header):]
        inode = path.stat().st_ino
        bad = {"action": "edit", "path": path.name, "old": header, "new": block}
        good = {**bad, "old": block, "new": block.replace("setup()", "setup(value)")}
        replies = iter([bad, good, {"answer": "Updated setup."}])
        def reply(model, messages, **kwargs):
            call = next(replies)
            if call == good:
                self.assertIn("already present", messages[-1]["content"])
                self.assertEqual(path.read_text(), source)
                self.assertEqual(path.stat().st_ino, inode)
            return json.dumps(call)
        memory = app.Conversation()
        with patch.object(app, "chat", side_effect=reply):
            app.workspace_request("test", self.root, None, memory, "/repair worker.py update setup")
        self.assertEqual(path.read_text(), source.replace("setup()", "setup(value)"))
        edits = [event for event in memory.last_trace["events"] if event.get("action") == "edit"]
        self.assertIn("already present", edits[0]["error"])
        self.assertTrue(edits[1]["changed"])

    def test_overlapping_exact_repairs_respect_line_boundaries_and_explicit_repetition(self):
        path = self.work / "notes.txt"
        for eol in ("\n", "\r\n", "\r"):
            with self.subTest(eol=repr(eol)):
                source = eol.join(["header", "line one", "line two"])
                path.write_bytes(source.encode())
                target = app.RepairTarget(path.name)
                def edit(old, new):
                    return app.file_tool(self.root, {"action": "edit", "path": path.name, "old": old, "new": new}, {}, target)
                with self.assertRaisesRegex(ValueError, "already present"):
                    edit("line two", eol + source)
                with self.assertRaisesRegex(ValueError, "already present"):
                    edit("header", "header\nline one\nline two\n")
                self.assertEqual(path.read_bytes(), source.encode())
                # An explicit duplication replaces the entire original block.
                self.assertTrue(edit(source, source + eol + source)["changed"])
                self.assertEqual(path.read_bytes(), (source + eol + source).encode())
                path.write_bytes(source.encode())
                # A partial line match is not the proposed surrounding block.
                self.assertTrue(edit("header", "header" + eol + "line")["changed"])
                path.write_bytes(source.encode())
                self.assertTrue(edit("line two", "line two" + eol + eol)["changed"])

    def test_repair_rejects_new_unbound_locals_across_edit_write_and_submit(self):
        path = self.work / "price.py"
        source = "def price(n):\n    total = n * 2\n    fee = 3\n    return total + fee\n"
        bad = source.replace("n * 2", "n + fee")
        path.write_text(source)
        info = path.stat()
        for call in ({"action": "edit", "old": "n * 2", "new": "n + fee"},
                     {"action": "write", "text": bad},
                     {"action": "submit", "edits": [{"start": 2, "end": 2, "text": "    total = n + fee"}]}):
            with self.subTest(action=call["action"]):
                repair = app.RepairTarget(path.name)
                repair.submit_source = source
                reads = {}
                app.perform(self.root, {"action": "read", "path": path.name}, reads=reads)
                with self.assertRaisesRegex(ValueError, "price reads local variable 'fee' before"):
                    app.perform(self.root, {**call, "path": path.name}, repair=repair, reads=reads)
                self.assertEqual(path.read_text(), source)
                self.assertEqual(path.stat().st_ino, info.st_ino)
        # A pre-existing defect elsewhere in the file must still allow a separate repair.
        path.write_text(bad + "\ndef scale(*args, **kw):\n    return args[0] * kw['factor']\n")
        result = app.perform(self.root, {"action": "edit", "path": path.name, "old": "args[0]", "new": "sum(args)"},
                             repair=app.RepairTarget(path.name))
        self.assertTrue(result["changed"])

    def test_local_read_guard_leaves_conditional_bindings_and_handled_errors_to_runtime_checks(self):
        source = ("def optional(flag):\n    if flag:\n        variable = 1\n        return variable\n"
                  "def handled():\n    try:\n        return item\n    except UnboundLocalError:\n        item = 1\n"
                  "def variadic(x, /, *args, opt=1, **kw):\n    return x, args, opt, kw\n")
        self.assertEqual(list(app.unbound_entry_reads(compile(source, "sample.py", "exec"))), [])

    def test_named_repair_rejects_invalid_python_and_stale_line_edits(self):
        source = self.work / "focus.py"
        original = b"items = [{'value': n} for n in range(2)]\n"
        source.write_bytes(original)
        repair = app.RepairTarget(source.name)
        failures = {}
        reads = {}
        def act(action, **args):
            return app.file_tool(self.root, {"path": source.name, "action": action, **args}, failures, repair, reads=reads)
        act("read")
        act("edit", old="missing", new="")
        for action, args in [("edit", {"old": "n}", "new": "n"}),
                             ("write", {"text": "items = [1"}),
                             ("edit", {"line": 1, "new": "items = [1"})]:
            with self.subTest(action=action, args=args), self.assertRaisesRegex(ValueError, "syntax error at line 1"):
                act(action, **args)
            self.assertEqual(source.read_bytes(), original)
        with self.assertRaisesRegex(ValueError, "Choose a line"):
            act("edit", line=2, new="items = []")
        source.write_text("items = [42]")
        with self.assertRaisesRegex(ValueError, "file has changed"):
            act("edit", line=1, new="items = []")
        self.assertEqual(source.read_text(), "items = [42]")
        other = self.work / "other.py"
        app.file_tool(self.root, {"action": "write", "path": other.name, "text": "items = ["}, failures, repair)
        self.assertEqual(other.read_text(), "items = [")
        with self.assertRaisesRegex(ValueError, "only for a line shown"):
            app.file_tool(self.root, {"action": "edit", "path": other.name, "line": 1, "new": ""}, failures, repair)
        source.write_text("items = [")
        act("read")
        self.assertTrue(act("write", text="items = []")["ok"])

    def test_named_repair_bounds_repeated_misses_across_fresh_reads(self):
        source = self.work / "focus.py"
        source.write_text("result = 0\n")
        miss = {"action": "edit", "path": source.name, "old": "result = 0\nmissing", "new": "result = 1"}
        read = {"action": "read", "path": source.name}
        memory = app.Conversation()
        replies = [json.dumps(step) for step in (miss, read) * 5]
        with patch.object(app, "chat", side_effect=replies) as chat, contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(app.LauncherError, "five edit mismatches"):
            app.workspace_request("demo", self.root, None, memory, "/repair focus.py fix it")
        self.assertEqual(chat.call_count, 9)
        self.assertEqual(source.read_text(), "result = 0\n")
        self.assertIn("five edit mismatches", memory.last_trace["outcome"])

    def test_ordinary_line_retry_is_scoped_to_the_file_and_preserves_later_edits(self):
        path = self.work / "guide.md"
        path.write_bytes(b"Use two workers.\r\n# user note\r\n")
        other = self.work / "other.md"
        other.write_bytes(path.read_bytes())
        previews = {}
        def edit(name, **args):
            return app.file_tool(self.root, {"action": "edit", "path": name, **args}, previews)
        miss = edit(path.name, old="wrong text", new="Use four workers.")
        self.assertIn({"line": 1, "text": "Use two workers."}, miss["lines"])
        with self.assertRaisesRegex(ValueError, "only for a line shown"):
            edit(other.name, line=1, new="unrelated replacement")
        path.write_bytes(path.read_bytes() + b"another note\r\n")
        with self.assertRaisesRegex(ValueError, "file has changed"):
            edit(path.name, line=1, new="Use four workers.")
        edit(path.name, old="wrong text", new="Use four workers.")
        app.file_tool(self.root, {"action": "read", "path": path.name}, previews)
        self.assertTrue(edit(path.name, line=1, new="Use four workers.")["ok"])
        self.assertEqual(path.read_bytes(), b"Use four workers.\r\n# user note\r\nanother note\r\n")
        self.assertEqual(other.read_bytes(), b"Use two workers.\r\n# user note\r\n")

    def test_ordinary_edit_misses_remain_bounded_across_rereads(self):
        path = self.work / "guide.md"
        path.write_text("existing line\n")
        previews = {}
        miss = {"action": "edit", "path": path.name, "old": "missing line", "new": "new line"}
        for _ in range(4):
            app.file_tool(self.root, miss, previews)
            app.file_tool(self.root, {"action": "read", "path": path.name}, previews)
        with self.assertRaisesRegex(app.LauncherError, "five edit mismatches"):
            app.file_tool(self.root, miss, previews)
        self.assertEqual(path.read_text(), "existing line\n")

    def test_scoped_line_retry_checks_the_snapshot_and_cannot_dispatch_another_tool(self):
        path = self.work / "guide.md"
        other = self.work / "other"
        other.write_text("keep")
        original = "Use 2 workers.\n# user note\n"
        miss = {"action": "edit", "path": path.name, "old": "workers = 2", "new": "workers = 4"}
        read = {"action": "read", "path": path.name, "offset": 0}
        valid = {"line": 1, "new": "Use 4 workers."}
        for proposal, competing_save in ((valid, False), (valid, True), ({"action": "delete", "path": other.name}, False)):
            with self.subTest(proposal=proposal, competing_save=competing_save):
                path.write_text(original)
                responses = iter([miss, read, miss, read, miss, {"answer": "finished"}])
                def reply(model, messages, **kwargs):
                    if "Translate the attempted edit" in messages[0]["content"]:
                        self.assertEqual(json.loads(messages[-1]["content"])["path"], path.name)
                        if competing_save:
                            path.write_text(original + "later edit\n")
                        return json.dumps(proposal)
                    return json.dumps(next(responses))
                memory = app.Conversation()
                with patch.object(app, "chat", side_effect=reply):
                    app.workspace_request("test", self.root, None, memory, "raise the worker count to four")
                expected = original.replace("2", "4") if proposal == valid else original
                if competing_save:
                    expected = original + "later edit\n"
                self.assertEqual(path.read_text(), expected)
                self.assertEqual(other.read_text(), "keep")
                retries = [e for e in memory.last_trace["events"] if e.get("event") == "line retry"]
                self.assertEqual(retries, [{"event": "line retry", "path": path.name, "proposed": proposal == valid}])

    def test_stale_edit_loop_stops_before_turn_limit_and_saves_the_reason(self):
        source = self.work / "focus.py"
        source.write_text("aaa")
        reply = json.dumps({"action": "edit", "path": "focus.py", "old": "aa", "new": "replacement"})
        memory = app.Conversation()
        with patch.object(app, "chat", return_value=reply) as chat, contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(app.LauncherError, "without reading"):
            app.workspace_request("demo", self.root, None, memory, "Fix focus.py")
        self.assertEqual(chat.call_count, 4)
        self.assertEqual(source.read_text(), "aaa")
        events = memory.last_trace["events"]
        self.assertIn("more than once", events[0]["error"])
        self.assertEqual(events[1]["suggested_read"], {"action": "read", "path": "focus.py", "offset": 0})
        self.assertIn("without reading", memory.last_trace["outcome"])

    def test_duplicate_read_finishes_review_with_the_collected_evidence(self):
        (self.work / "metrics.py").write_text("return 1 / 0\n")
        read = '{"action":"read","path":"metrics.py"}'
        memory = app.Conversation()
        trace = []
        with patch.object(app, "chat", side_effect=[read, read, "metrics.py divides by zero."]) as chat, \
                patch.object(app, "perform", wraps=app.perform) as perform, contextlib.redirect_stdout(io.StringIO()):
            answer = app.run_turn("demo", self.root, None, memory, "Review the changes", read_only=True, trace=trace)
        perform.assert_called_once()
        self.assertTrue(chat.call_args.kwargs["plain_text"])
        self.assertIn("return 1 / 0", chat.call_args.args[1][-1]["content"])
        self.assertIn("Review the changes", chat.call_args.args[1][-1]["content"])
        self.assertEqual(trace[-1]["reason"], "repeated inspection")
        self.assertEqual(json.loads(memory.messages[-1]["content"])["answer"], answer)

    def test_empty_answer_after_edit_does_not_reopen_tools_or_bypass_repair_verification(self):
        path = self.work / "limit.txt"
        path.write_text("limit=1")
        replies = iter(['{"action":"edit","path":"limit.txt","old":"1","new":"2"}', '{"answer":" "}'])
        def reply(model, messages, **kwargs):
            if kwargs.get("plain_text"):
                self.assertEqual(path.read_text(), "limit=2")
                path.write_text("limit=1")
                return "Saved the edit to limit.txt."
            return next(replies)
        memory = app.Conversation()
        with patch.object(app, "chat", side_effect=reply), patch.object(app, "perform", wraps=app.perform) as perform:
            app.workspace_request("demo", self.root, None, memory, "/repair limit.txt raise the limit")
        self.assertEqual(perform.call_count, 1)
        self.assertEqual(path.read_text(), "limit=1")
        self.assertEqual(memory.last_trace["outcome"], "unchanged")
        answer = json.loads(memory.messages[-1]["content"])["answer"]
        self.assertIn("matches its starting contents", answer)
        self.assertNotIn("Saved the edit", answer)


class McpTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.root = os.open(self.work, app.DIRECTORY)
        self.addCleanup(os.close, self.root)
        (self.work / "server.py").write_bytes((script.parent / "examples/python_symbols.py").read_bytes())
        (self.work / "calc.py").write_text("async def total():\n    return 4\n")
        self.command = ["/usr/bin/python3", "server.py"]

    def test_stdio_tool_loop_and_cleanup_on_shell_off(self):
        with patch.object(app, "sandbox_prefix", return_value=[]), patch.object(app.ShellSession, "check"), \
                contextlib.closing(app.InteractiveChat(self.root)) as cli, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(app.LauncherError, "/shell on"):
                cli.command("/mcp connect " + " ".join(self.command))
            cli.command("/shell on")
            cli.command("/mcp connect " + " ".join(self.command))
            server = cli.mcp
            self.assertEqual(server.action({"action": "mcp_list", "offset": None}), server.action({"action": "mcp_list"}))
            replies = ['{"action":"mcp_list"}', '{"action":"mcp_schema","name":"python_symbols"}',
                       '{"action":"mcp","name":"python_symbols","arguments":{"path":"calc.py"}}',
                       '{"answer":"total is on line 1."}']
            with patch.object(app, "chat", side_effect=replies) as chat:
                answer = app.run_turn("model", self.root, cli.shell, cli.memory, "Find the functions", mcp=server)
            self.assertEqual(answer, "total is on line 1.")
            self.assertIn("1 total", chat.call_args.args[1][-1]["content"])
            self.assertTrue(server.action({"action": "mcp", "name": "python_symbols",
                                          "arguments": {"path": "absent.py"}})["isError"])
            self.assertIn("python_symbols", app.system_message(cli.shell, False, self.root, server)["content"])
            cli.command("/shell off")
            self.assertIsNone(cli.mcp)
            self.assertIsNotNone(server.process.poll())

    def test_stalled_or_invalid_server_is_closed(self):
        with patch.object(app, "sandbox_prefix", return_value=[]), patch.object(app.ShellSession, "check"), \
                contextlib.closing(app.ShellSession(self.root)) as shell, patch.object(app.McpServer, "timeout", 0.2):
            with self.assertRaisesRegex(app.LauncherError, "timed out"):
                app.McpServer(shell, ["/usr/bin/python3", "-c", "import time; time.sleep(5)"])
            with self.assertRaisesRegex(app.LauncherError, "response ID"):
                app.McpServer(shell, ["/usr/bin/python3", "-c", """print('{"jsonrpc":"2.0","id":8,"result":{}}')"""])

    def test_paginated_catalog_ping_and_structured_result(self):
        source = '''
import json, sys
def send(**msg):
    print(json.dumps({"jsonrpc": "2.0", **msg}), flush=True)
def recv():
    return json.loads(sys.stdin.readline())
msg = recv()
send(id=msg["id"], result={"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}})
assert recv()["method"] == "notifications/initialized"
for i, name in enumerate(["first", "second"]):
    msg = recv()
    assert msg["method"] == "tools/list"
    assert msg["params"] == ({} if i == 0 else {"cursor": "next"})
    page = {"tools": [{"name": name, "inputSchema": {"type": "object"}}]}
    if i == 0:
        page["nextCursor"] = "next"
        send(id="ping", method="ping")
        assert recv()["result"] == {}
    send(id=msg["id"], result=page)
msg = recv()
assert msg["params"] == {"name": "second", "arguments": {}}
send(id=msg["id"], result={"content": [], "structuredContent": {"answer": 42}})
'''
        with patch.object(app, "sandbox_prefix", return_value=[]), patch.object(app.ShellSession, "check"), \
                contextlib.closing(app.ShellSession(self.root)) as shell, \
                contextlib.closing(app.McpServer(shell, ["/usr/bin/python3", "-c", source])) as server:
            self.assertEqual(list(server.tools), ["first", "second"])
            self.assertEqual(json.loads(server.action({"action": "mcp", "name": "second"})["text"]), {"answer": 42})

    def test_real_sandbox_server(self):
        try:
            shell = app.ShellSession(self.root)
        except app.LauncherError as exc:
            if os.environ.get("LOCALMODEL_REQUIRE_SANDBOX_TEST") == "1":
                raise
            self.skipTest(str(exc))
        with contextlib.closing(shell), contextlib.closing(app.McpServer(shell, self.command)) as server:
            self.assertEqual(server.action({"action": "mcp", "name": "python_symbols",
                                           "arguments": {"path": "calc.py"}})["text"], "1 total")


class BackendTests(unittest.TestCase):
    def test_only_a_completed_generation_without_text_is_recoverable(self):
        message = {"content": ""}
        native = {"message": message, "done": True, "done_reason": "length", "eval_count": 17}
        usage = app.Counter()
        with patch.object(app, "api", return_value=native), self.assertRaises(app.EmptyReply):
            app.chat("test", [], usage=usage)
        self.assertEqual(usage["eval_count"], 17)
        server = app.ServerModel("http://localhost:1234/v1", "test")
        for model, result in [
                ("test", {**native, "done": False}),
                (server, {"choices": [{"message": message, "finish_reason": "content_filter"}]}),
                (server, {"choices": [{"message": {**message, "refusal": "declined"}}]}),
                (server, {"choices": [{"message": {**message, "tool_calls": [{"id": "1"}]}}]}),
                (server, {"choices": []})]:
            with self.subTest(result=result), patch.object(app, "api", return_value=result), \
                    self.assertRaises(app.LauncherError) as stopped:
                app.chat(model, [])
            self.assertNotIsInstance(stopped.exception, app.EmptyReply)

    def test_chat_timeout_is_configurable_for_both_backends(self):
        with patch.dict(os.environ, {"LOCALMODEL_CHAT_TIMEOUT": "900"}), \
                patch.object(app.http.client, "HTTPConnection") as transport:
            transport.return_value.getresponse.side_effect = TimeoutError()
            for endpoint in ("chat", "chat/completions"):
                with self.subTest(endpoint=endpoint), self.assertRaisesRegex(app.LauncherError, "900 seconds"):
                    app.api(endpoint, {})
                self.assertEqual(transport.call_args.kwargs["timeout"], 900)
                transport.return_value.close.assert_called()
            with self.assertRaises(TimeoutError):
                app.api("version", timeout=2)
            self.assertEqual(transport.call_args.kwargs["timeout"], 2)
        for setting in ("0", "bad"):
            with patch.dict(os.environ, {"LOCALMODEL_CHAT_TIMEOUT": setting}), \
                    self.assertRaisesRegex(app.LauncherError, "LOCALMODEL_CHAT_TIMEOUT"):
                app.api("chat", {})

    def test_interrupting_an_inference_request_closes_the_connection(self):
        with patch.object(app.http.client, "HTTPConnection") as transport:
            transport.return_value.getresponse.side_effect = KeyboardInterrupt()
            for endpoint in ("chat", "chat/completions", "pull"):
                with self.subTest(endpoint=endpoint), self.assertRaises(KeyboardInterrupt) as stopped:
                    app.api(endpoint, {})
                expected = KeyboardInterrupt if endpoint == "pull" else app.InferenceInterrupted
                self.assertIs(type(stopped.exception), expected)
            self.assertEqual(transport.return_value.close.call_count, 3)

    def test_json_mode_falls_back_only_on_explicit_format_rejection(self):
        model = app.ServerModel("http://127.0.0.1:1234/v1", "format-test")
        reply = {"choices": [{"message": {"content": '{"answer":"ok"}'}}]}
        unsupported = app.ApiError(model.base, "chat/completions", 400, "Unsupported response_format type")
        self.addCleanup(app.MODELS_WITHOUT_JSON_MODE.discard, model)
        with patch.object(app, "api", side_effect=[unsupported, reply, reply]) as api:
            app.chat(model, [])
            app.chat(model, [])
        payloads = [request.args[1] for request in api.call_args_list]
        self.assertEqual(payloads[0]["response_format"], {"type": "json_object"})
        self.assertNotIn("response_format", payloads[1])
        self.assertNotIn("response_format", payloads[2])
        with patch.object(app, "api", side_effect=app.ApiError(model.base, "chat/completions", 401, "unauthorized")) as api:
            with self.assertRaises(app.ApiError):
                app.chat(model, [])
            api.assert_called_once()

    def test_cli_chat_with_http_server(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from threading import Thread

        requests = []
        answers = iter([{"answer": "ready"}, {"action": "read", "path": "spec.txt"},
                        {"answer": "The value is cobalt."}])

        class Handler(BaseHTTPRequestHandler):
            def reply(self, body):
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                requests.append((self.path, None))
                self.reply({"data": [{"id": "test-model"}]})

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, data))
                self.reply({"choices": [{"message": {"role": "assistant", "content": json.dumps(next(answers))}}]})

            def log_message(self, *args):
                pass

        try:
            httpd = HTTPServer(("127.0.0.1", 0), Handler)
        except PermissionError as exc:
            self.skipTest(str(exc))
        with httpd, tempfile.TemporaryDirectory() as workspace:
            thread = Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                (Path(workspace) / "spec.txt").write_text("cobalt")
                base = f"http://127.0.0.1:{httpd.server_port}/v1"
                prompts = f"/backend {base}\n/models\n/model test-model\nRead spec.txt\n/trace\n/exit\n"
                result = app.subprocess.run([str(script)], cwd=workspace, input=prompts, text=True,
                                            timeout=15, capture_output=True, check=True,
                                            env={**os.environ, "XDG_CONFIG_HOME": workspace, "XDG_STATE_HOME": workspace})
            finally:
                httpd.shutdown()
                thread.join()
        self.assertEqual([path for path, _ in requests], ["/v1/models"] + ["/v1/chat/completions"] * 3)
        self.assertIn("cobalt", requests[-1][1]["messages"][-1]["content"])
        self.assertIn("The value is cobalt.", result.stdout)
        self.assertIn("read path='spec.txt'", result.stdout)

    def test_private_runtime_install_and_retry_after_corrupt_download(self):
        import tarfile
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w") as tar:
            entry = tarfile.TarInfo("bin/ollama")
            data = b"#!/bin/sh\nexit 0\n"
            entry.size, entry.mode = len(data), 0o755
            tar.addfile(entry, io.BytesIO(data))
        payload = archive.getvalue()
        real_which = app.shutil.which
        def which(name, **kwargs):
            if name == "ollama":
                return None
            if name == "zstd":
                return "/fixture/zstd"
            return real_which(name, **kwargs)
        unpack = app.unpack_runtime
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"XDG_DATA_HOME": folder}), \
                patch.object(app.platform, "machine", return_value="aarch64"), patch.object(app.shutil, "which", which), \
                patch.dict(app.OLLAMA_ARCHIVES, {"arm64": app.hashlib.sha256(payload).hexdigest()}), \
                patch.object(app, "unpack_runtime", side_effect=lambda a, p, _: unpack(a, p, ["cat"])), \
                patch.object(app, "urlopen", side_effect=[io.BytesIO(b"incomplete"), io.BytesIO(payload)]) as fetch, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(app.ollama_binary(install=False))
            with self.assertRaisesRegex(app.LauncherError, "checksum"):
                app.ollama_binary()
            self.assertIsNone(app.ollama_binary(install=False))
            path = Path(app.ollama_binary())
            self.assertEqual(path.read_bytes(), data)
            self.assertTrue(os.access(path, os.X_OK))
            self.assertEqual(app.ollama_binary(), str(path))
            self.assertEqual(fetch.call_count, 2)

    def test_http_wire_format_and_key_scope(self):
        with patch.object(app.http.client, "HTTPConnection") as connection, \
                patch.dict(os.environ, {"LOCALMODEL_API_KEY": "test-key"}):
            client = connection.return_value
            response = client.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"choices":[{"message":{"content":"hello"}}]}'
            model = app.ServerModel(app.server_url("http://localhost:4444"), "local model")
            self.assertEqual(app.chat(model, [{"role": "user", "content": "hey"}]), "hello")
            method, path, data, headers = client.request.call_args.args
            self.assertEqual((method, path), ("POST", "/v1/chat/completions"))
            self.assertEqual(json.loads(data)["model"], "local model")
            self.assertEqual(headers["Authorization"], "Bearer test-key")
            response.read.return_value = b'{"version":"ok"}'
            app.api("version")
            self.assertNotIn("Authorization", client.request.call_args.args[3])
        for alias, url in app.BACKENDS.items():
            self.assertEqual(app.server_url(alias), url)
        for bad in ("unrecognized", "https://user:pass@localhost/v1", "ftp://test", "http://server:bad"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                app.server_url(bad)


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name) / "project"
        self.work.mkdir()
        self.root = os.open(self.work, app.DIRECTORY)
        self.addCleanup(os.close, self.root)

    def tool(self, action, path, **kwargs):
        return app.perform(self.root, dict(action=action, path=path, **kwargs))

    def test_file_lifecycle(self):
        self.tool("mkdir", "src")
        self.tool("write", "src/run", text="#!/bin/sh\necho hello\n")
        (self.work / "src/run").chmod(0o751)
        self.tool("edit", "src/run", old="hello", new="hi")
        self.assertEqual(self.tool("read", "src/run")["text"], "#!/bin/sh\necho hi\n")
        self.assertEqual((self.work / "src/run").stat().st_mode & 0o777, 0o751)
        self.tool("move", "src/run", to="run")
        self.assertEqual(self.tool("list", ".")["entries"], ["run", "src"])
        self.tool("delete", "src")
        self.tool("delete", "run")
        self.assertEqual(self.tool("list", ".")["entries"], [])

    def test_move_preserves_occupied_file_directory_and_dangling_link(self):
        source = self.work / "source"
        source.write_text("draft")
        target = self.work / "target"
        target.write_text("published")
        with self.assertRaises(FileExistsError):
            self.tool("move", source.name, to=target.name)
        self.assertEqual(source.read_text(), "draft")
        self.assertEqual(target.read_text(), "published")
        link = self.work / "link"
        link.symlink_to("missing")
        with self.assertRaises(FileExistsError):
            self.tool("move", source.name, to=link.name)
        self.assertEqual(link.readlink(), Path("missing"))
        folder = self.work / "folder"
        folder.mkdir()
        self.tool("move", source.name, to="folder/source")
        empty = self.work / "empty"
        empty.mkdir()
        with self.assertRaises(FileExistsError):
            self.tool("move", folder.name, to=empty.name)
        self.assertEqual(list(empty.iterdir()), [])
        self.tool("move", folder.name, to="empty/renamed")
        self.assertEqual((empty / "renamed/source").read_text(), "draft")

    def test_two_moves_to_one_name_preserve_both_files(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        start = Barrier(2)
        def move(name):
            (self.work / name).write_text(name)
            start.wait(timeout=5)
            try:
                self.tool("move", name, to="result")
            except FileExistsError:
                return False
            return True

        names = ["first", "second"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = dict(zip(names, pool.map(move, names)))
        winner = (self.work / "result").read_text()
        loser, = [name for name in names if name != winner]
        self.assertEqual(outcomes, {winner: True, loser: False})
        self.assertFalse((self.work / winner).exists())
        self.assertEqual((self.work / loser).read_text(), loser)

    def test_move_rejects_invalid_names_and_unavailable_atomic_rename(self):
        source = self.work / "source"
        source.write_text("draft")
        for path, dest in (("source\0suffix", "new"), ("source", "new\0suffix")):
            with self.subTest(path=path, dest=dest), self.assertRaises(ValueError):
                self.tool("move", path, to=dest)
        with patch("ctypes.CDLL", return_value=object()), self.assertRaises(OSError) as caught:
            self.tool("move", "source", to="new")
        self.assertEqual(caught.exception.errno, app.errno.ENOSYS)
        self.assertEqual(list(self.work.iterdir()), [source])
        self.assertEqual(source.read_text(), "draft")
        with self.assertRaises(FileNotFoundError) as missing:
            self.tool("move", "missing", to="free")
        self.assertEqual((missing.exception.filename, missing.exception.filename2), ("missing", "free"))

    def test_paged_read_and_ambiguous_edit(self):
        text = "é" * app.PAGE + "\r\nhello"
        self.tool("write", "words", text=text)
        first = self.tool("read", "words")
        second = self.tool("read", "words", offset=first["next_offset"])
        self.assertEqual(first["text"] + second["text"], text)
        with self.assertRaises(ValueError):
            self.tool("edit", "words", old="é", new="z")
        self.assertEqual((self.work / "words").read_bytes(), text.encode())

    def test_null_offset_from_model_reads_the_first_page_and_keeps_the_write_guard(self):
        path = self.work / "focus.py"
        path.write_text("a" * (app.PAGE + 1))
        reads = {}
        def call(action, **fields):
            return app.file_tool(self.root, {"action": action, "path": path.name, **fields}, {}, reads=reads)

        self.assertEqual(call("read", offset=None), {"text": "a" * app.PAGE, "next_offset": app.PAGE})
        self.assertTrue(call("write", text="short")["read_required"])
        self.assertEqual(call("read", offset=app.PAGE)["text"], "a")
        self.assertTrue(call("write", text="short")["ok"])
        self.assertEqual(self.tool("list", ".", offset=None), self.tool("list", "."))
        for invalid in (False, True, -1, "0", 0.0):
            with self.subTest(offset=invalid), self.assertRaises(ValueError):
                call("read", offset=invalid)

    def test_whole_file_write_requires_contiguous_current_pages(self):
        path = self.work / "words"
        path.write_bytes(("é" * app.PAGE + "\r\ntail").encode())
        reads = {}
        def call(action, **args):
            return app.perform(self.root, dict(action=action, path=path.name, **args), reads=reads)
        self.assertTrue(call("write", text="short")["read_required"])
        call("read", offset=app.PAGE)
        self.assertEqual(call("write", text="short")["suggested_read"]["offset"], 0)
        call("read")
        self.assertEqual(call("write", text="short")["suggested_read"]["offset"], app.PAGE)
        path.write_bytes(("à" * app.PAGE + "\r\ntail").encode())
        call("read", offset=app.PAGE)
        self.assertEqual(call("write", text="short")["suggested_read"]["offset"], 0)
        call("read")
        call("read", offset=app.PAGE)
        self.assertTrue(call("write", text="short")["ok"])
        self.assertEqual(path.read_text(), "short")

    def test_write_does_not_recreate_a_file_removed_after_a_read(self):
        path = self.work / "notes"
        path.write_text("old")
        reads = {}
        def call(action, **kwargs):
            return app.file_tool(self.root, dict(action=action, path=path.name, **kwargs), {}, reads=reads)
        call("read")
        path.unlink()
        self.assertTrue(call("write", text="old")["read_required"])
        self.assertFalse(path.exists())
        with self.assertRaises(FileNotFoundError):
            call("read")
        self.assertTrue(call("write", text="fresh")["ok"])

    def test_edit_and_creation_preserve_a_competing_save_during_publication(self):
        path = self.work / "config"
        path.write_text("port=80")
        publish = app.write_text
        def update_first(*args):
            path.write_text("port=80\nname=external")
            return publish(*args)
        with patch.object(app, "write_text", side_effect=update_first), self.assertRaisesRegex(ValueError, "changed"):
            self.tool("edit", path.name, old="80", new="443")
        self.assertEqual(path.read_text(), "port=80\nname=external")

        fresh = self.work / "new"
        link = os.link
        def create_first(*args, **kwargs):
            fresh.write_text("external")
            return link(*args, **kwargs)
        with patch.object(app.os, "link", side_effect=create_first), self.assertRaisesRegex(ValueError, "appeared"):
            self.tool("write", fresh.name, text="localmodel")
        self.assertEqual(fresh.read_text(), "external")
        self.assertEqual(list(self.work.glob(".localmodel-*")), [])

    def test_create_without_hard_links_still_respects_a_competing_file(self):
        with patch.object(app.os, "link", side_effect=OSError(app.errno.EOPNOTSUPP, "unsupported")):
            self.tool("write", "notes", text="winner")
            with self.assertRaises(app.FileChanged):
                app.write_text(self.root, "notes", "second writer", None)
        self.assertEqual((self.work / "notes").read_text(), "winner")
        self.assertEqual(list(self.work.glob(".localmodel-*")), [])

    def test_boundary_on_every_path(self):
        outside = Path(self.temp.name) / "outside"
        outside.write_text("keep")
        (self.work / "link").symlink_to(outside)
        (self.work / "up").symlink_to(outside.parent, target_is_directory=True)
        for path in ("../outside", str(outside), "link", "up/outside"):
            for action in ("read", "write"):
                with self.subTest(path=path, action=action), self.assertRaises((ValueError, OSError)):
                    self.tool(action, path, text="changed")
        self.tool("write", "in", text="in")
        for dest in ("../over", "up/over", str(outside)):
            with self.assertRaises((ValueError, OSError)):
                self.tool("move", "in", to=dest)
        self.tool("delete", "link")
        self.assertEqual(outside.read_text(), "keep")
        self.assertFalse((outside.parent / "over").exists())
        with self.assertRaises(ValueError):
            self.tool("delete", ".")

    def test_overview_samples_source_and_skips_links_and_dependencies(self):
        (self.work / "src").mkdir()
        (self.work / "src/main.py").write_text("print('a weather report')\n" * 100)
        (self.work / "README.md").write_text("Forecast utility\n")
        (self.work / "image.bin").write_bytes(b"\0binary")
        (self.work / "node_modules").mkdir()
        (self.work / "node_modules/dependency.js").write_text("dependency")
        (self.work / ".env").write_text("private")
        outside = self.work.parent / "outside"
        outside.mkdir()
        (outside / "data").write_text("elsewhere")
        (self.work / "link").symlink_to(outside, target_is_directory=True)
        (self.work / "linked.txt").symlink_to(outside / "data")
        with contextlib.redirect_stdout(io.StringIO()):
            report = app.perform(self.root, {"action": "overview"})
        self.assertEqual(set(report["paths"]), {"src/main.py", "README.md", "image.bin"})
        docs, code = report["excerpts"]
        self.assertEqual(docs, {"path": "README.md", "text": "Forecast utility\n", "truncated": False})
        self.assertEqual(code["path"], "src/main.py")
        self.assertTrue(code["truncated"])
        self.assertIn("a weather report", code["text"])

    def test_search_returns_literal_locations_inside_the_requested_directory(self):
        query = "café.*"
        src = self.work / "src"
        src.mkdir()
        (src / "a.py").write_text("caféabc\n" + "x" * 500 + query + "\r\nCAFÉ.*\n")
        (self.work / "other.py").write_text(query)
        (src / ".env").write_text(query)
        (src / "vendor").mkdir()
        (src / "vendor/dep").write_text(query)
        (src / "binary").write_bytes(query.encode() + b"\0")
        (src / "invalid").write_bytes(query.encode() + b"\xff")
        os.mkfifo(src / "pipe")
        (src / "link").symlink_to(self.work / "other.py")
        (src / "linked-dir").symlink_to(self.work)
        report = self.tool("search", "src", query=query)
        self.assertEqual(report["matches"], [{"path": "src/a.py", "line": 2, "text": "x" * 40 + query}])
        self.assertEqual(report["files_searched"], 1)
        self.assertIsNone(report["limit"])
        for path in ("..", str(self.work), "src/linked-dir", "src/linked-dir/src"):
            with self.subTest(path=path), self.assertRaises((OSError, ValueError)):
                self.tool("search", path, query=query)
        for invalid in (None, "", "\n", "x" * 161):
            with self.subTest(query=invalid), self.assertRaises(ValueError):
                self.tool("search", ".", query=invalid)

    def test_search_a_single_file_uses_the_same_line_numbers_and_limits(self):
        folder = self.work / "src"
        folder.mkdir()
        target = folder / "consumer.py"
        target.write_bytes(b"ignore\r\nfrom units import double\r\n")
        (folder / "other.py").write_text("from units import double")
        report = self.tool("search", "src/consumer.py", query="from units import")
        self.assertEqual(report["matches"], [{"path": "src/consumer.py", "line": 2, "text": "from units import double"}])
        self.assertEqual(report["files_searched"], 1)
        with patch.object(app, "SEARCH_FILE_BYTES", 8):
            self.assertEqual(self.tool("search", "src/consumer.py", query="from")["skipped_large_files"], 1)
        (folder / "link").symlink_to(target)
        os.mkfifo(folder / "pipe")
        for path in ("src/link", "src/pipe"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.tool("search", path, query="from")

    def test_search_reports_limits_and_empty_results(self):
        (self.work / "a").write_text("X\n" * 26)
        search = {"action": "search", "query": "X"}
        hits = app.perform(self.root, search)
        self.assertEqual([m["line"] for m in hits["matches"]], list(range(1, 26)))
        self.assertEqual(hits["limit"], "match limit")
        with patch.object(app, "SEARCH_TOTAL_BYTES", 8):
            self.assertEqual(app.perform(self.root, search)["limit"], "byte limit")
        with patch.object(app, "SEARCH_FILE_BYTES", 8):
            self.assertEqual(app.perform(self.root, search)["skipped_large_files"], 1)
        (self.work / "a").write_text("Y\n" * 25)
        self.assertEqual(app.perform(self.root, search)["matches"], [])
        self.assertIsNone(app.perform(self.root, {**search, "query": "Y"})["limit"])

    def test_search_line_numbers_follow_text_file_newlines(self):
        (self.work / "example").write_bytes("header\fsection\r\none\u2028two\rnext\nlast".encode())
        for query, number in [("header\fsection", 1), ("one\u2028two", 2), ("next", 3), ("last", 4)]:
            with self.subTest(query=query):
                match, = self.tool("search", ".", query=query)["matches"]
                self.assertEqual(match, {"path": "example", "line": number, "text": query})


class LaunchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.config = self.work / "settings" / "localmodel" / "model"
        self.model = "hf.co/Example/Weights-GGUF:Q4_K_M"
        self.cached = False
        self.vram = 5 * 2**30
        self.probe = '{"answer":"ready"}'
        self.messages = []
        self.replies = iter(())
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.config.parents[1]),
                                                      "XDG_STATE_HOME": str(self.work / "state")}))
        self.stack.enter_context(patch.object(app, "api", side_effect=self.api))
        self.pull = self.stack.enter_context(patch.object(app.subprocess, "run", side_effect=self.download))
        self.stack.enter_context(patch.object(app.shutil, "which", return_value="/bin/ollama"))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        old = Path.cwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, old)

    def api(self, endpoint, payload=None, timeout=None):
        record = {"name": self.model.lower(), "size_vram": self.vram}
        if endpoint == "version":
            return {"version": "0.4.4"}
        if endpoint == "tags":
            return {"models": [record] if self.cached else []}
        if endpoint == "ps":
            return {"models": [record]}
        self.assertEqual(endpoint, "chat")
        self.assertEqual(payload["model"], self.model)
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["format"], "json")
        messages = payload["messages"]
        self.messages.append(messages)
        content = self.probe if len(messages) == 1 else json.dumps(next(self.replies))
        return {"done": True, "message": {"content": content}}

    def download(self, args, env):
        self.assertEqual(args, ["ollama", "pull", self.model])
        self.assertEqual(env["OLLAMA_HOST"], "127.0.0.1:11434")
        self.cached = True
        return app.subprocess.CompletedProcess(args, 0)

    def launch(self, *args, prompts=()):
        with patch("sys.argv", ["localmodel", *args]), patch("builtins.input", side_effect=prompts):
            app.main()

    def test_resume_flag_can_show_the_last_trace_with_the_backend_offline(self):
        with app.session() as memory:
            memory.record({"kind": "start", "version": 1, "model": self.model, "workspace": os.getcwd()})
            memory.record({"kind": "trace", "request": "previous task", "outcome": "answered", "events": [], "usage": {}})
        with patch.object(app, "api", side_effect=AssertionError("unexpected backend request")), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.launch("--resume", prompts=["/trace", "/exit"])
        self.assertIn("Request: 'previous task'", out.getvalue())
        self.pull.assert_not_called()

    def test_interrupted_inference_keeps_the_prompt_and_does_not_replay_a_write(self):
        calls = []
        def server(endpoint, payload, *, base):
            if len(payload["messages"]) == 1:
                text = '{"answer":"ready"}'
            else:
                calls.append(payload)
                if len(calls) == 2:
                    raise app.InferenceInterrupted()
                text = ('{"action":"write","path":"marker","text":"saved"}' if len(calls) == 1
                        else '{"answer":"following the new request"}')
            return {"choices": [{"message": {"content": text}}]}

        with patch.object(app, "api", side_effect=server), patch.object(app, "perform", wraps=app.perform) as perform, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.launch(prompts=["/backend lmstudio", "/model test", "create marker", "/trace", "/exit"])
            with app.session("latest") as memory:
                self.assertEqual(memory.last_trace["outcome"], "interrupted")
                self.assertEqual([e["action"] for e in memory.last_trace["events"]], ["write"])
            self.launch("--resume", prompts=["leave the marker alone", "/exit"])
        self.assertIn("Outcome: interrupted", output.getvalue())
        self.assertEqual([c.args[1]["action"] for c in perform.call_args_list], ["write"])
        self.assertEqual((self.work / "marker").read_text(), "saved")
        self.assertIn("interrupted", str(calls[-1]["messages"]))
        self.assertEqual(calls[-1]["messages"][-1]["content"], "leave the marker alone")

    def test_ctrl_c_at_prompt_and_during_tool_keeps_session_without_replaying(self):
        self.replies = iter([{"action": "mkdir", "path": "out"}, {"answer": "ready"}])
        perform = app.perform
        def stop_after_mkdir(root, call, **kwargs):
            result = perform(root, call, **kwargs)
            if call["action"] == "mkdir":
                app.signal.raise_signal(app.signal.SIGINT)
            return result

        with patch.object(app.sys.stdin, "isatty", return_value=True), \
                patch.object(app, "perform", side_effect=stop_after_mkdir) as dispatch:
            self.launch("-m", self.model, prompts=[KeyboardInterrupt(), "create out", "/trace", "/exit"])
            with app.session("latest") as memory:
                self.assertEqual(memory.last_trace["outcome"], "interrupted")
                step, = memory.last_trace["events"]
                self.assertEqual((step["action"], step["path"]), ("mkdir", "out"))
                self.assertIn("unconfirmed", step["error"])
                self.assertIn("interrupted", memory.messages[-1]["content"])
            self.launch("--resume", prompts=["wait for my next instruction", "/exit"])
        self.assertEqual(dispatch.call_count, 1)
        self.assertTrue((self.work / "out").is_dir())

    def test_sigint_at_compaction_commit_keeps_live_and_resumed_history_in_sync(self):
        with app.session() as memory:
            memory.record({"kind": "start", "version": 1, "model": self.model, "workspace": os.getcwd()})
            for message in ("first" * 500, "second", "keep"):
                memory.add("user", message)
            fsync = os.fsync
            def interrupt_after_flush(fd):
                fsync(fd)
                app.signal.raise_signal(app.signal.SIGINT)
            with patch.object(os, "fsync", side_effect=interrupt_after_flush), \
                    patch.object(app, "chat", return_value='{"answer":"summary"}') as inference, \
                    self.assertRaises(KeyboardInterrupt):
                memory.context(self.model, {"content": ""}, force=True)
            inference.assert_called_once()
            live = memory.summary, memory.messages.copy()
        with app.session("latest") as restored:
            self.assertEqual(live, (restored.summary, restored.messages))
        self.assertEqual(live, ("summary", [{"role": "user", "content": "keep"}]))

    def crash_after_journaled_tool(self, call, prompt, *flags):
        before = set(app.session_paths(app.sessions_dir()))
        pid = os.fork()
        if pid == 0:
            try:
                add = app.Conversation.add
                def interrupt(memory, role, content):
                    if role == "user" and content.startswith("Tool result:"):
                        os._exit(42)
                    return add(memory, role, content)
                self.replies = iter([call])
                with patch.object(app.Conversation, "add", interrupt):
                    self.launch("-m", self.model, *flags, prompts=[prompt])
            finally:
                os._exit(1)
        _, status = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 42)
        session_path, = set(app.session_paths(app.sessions_dir())) - before
        return session_path.stem

    def test_resume_recovers_a_journaled_write_after_the_process_died_before_its_tool_message(self):
        first = self.work / "encoder.py"
        second = self.work / "decoder.py"
        self.crash_after_journaled_tool({"action": "write", "path": first.name, "text": "v2"},
                                        "update encoder.py, then decoder.py")
        self.assertEqual(first.read_text(), "v2")
        first.write_text("v2 with a later change")
        self.assertFalse(second.exists())
        self.launch("--resume", prompts=["/trace", "/exit"])
        self.replies = iter([{"action": "write", "path": second.name, "text": "v2"}, {"answer": "done"}])
        self.launch("--resume", prompts=["continue", "/exit"])
        previous = self.messages[1][:-1]
        notes = [m for m in previous if m["content"].startswith("Last recorded file operation:")]
        self.assertEqual(len(notes), 1)
        self.assertIn(first.name, notes[0]["content"])
        self.assertEqual(first.read_text(), "v2 with a later change")
        self.assertEqual(second.read_text(), "v2")

    def test_offline_edit_remains_recoverable_after_crash_and_later_changes(self):
        path = Path("consumer file")
        original = b"from units import double\r\n# user note \xc3\xa9\r\n"
        path.write_bytes(original)
        request = {"action": "edit", "path": str(path), "old": original.decode(),
                   "new": "from counts import double\r\n"}
        session = self.crash_after_journaled_tool(request, "update the import")
        self.assertEqual(path.read_bytes(), request["new"].encode())
        offline = path.read_bytes() + b"# a new change while closed\r\n"
        path.write_bytes(offline)
        self.replies = iter([{"action": "read", "path": str(path)},
                             {"action": "write", "path": str(path), "text": "replaced"},
                             {"answer": "done"}])
        self.launch("--resume", session, prompts=["continue", "/exit"])
        self.assertEqual(path.read_bytes(), b"replaced")
        path.write_text("newer unsaved work")
        with patch.object(app, "api", side_effect=AssertionError("unexpected inference")), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.launch("--resume", session, prompts=['/recover "consumer file"', "/exit"])
        files = [Path(app.shlex.split(line)[0]) for line in out.getvalue().splitlines() if ".edits/" in line]
        self.assertCountEqual([f.read_bytes() for f in files], [original, offline])
        self.assertTrue(all(f.stat().st_mode & 0o777 == 0o600 for f in files))
        self.assertEqual(files[0].parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(path.read_text(), "newer unsaved work")

    def test_unavailable_edit_history_leaves_existing_file_untouched(self):
        path = Path("data.txt")
        path.write_text("unique original")
        with app.session() as memory, contextlib.ExitStack() as opened:
            memory.edit_history.folder.write_text("cannot create snapshot directory")
            root = os.open(".", app.DIRECTORY)
            opened.callback(os.close, root)
            call = {"action": "edit", "path": path.name, "old": "original", "new": "replacement"}
            with self.assertRaisesRegex(app.LauncherError, "Cannot save its recovery copy"):
                app.perform(root, call, history=memory.edit_history)
        self.assertEqual(path.read_text(), "unique original")

    def test_resume_delivers_recorded_shell_exit_once_without_replaying_command(self):
        command = "printf x >> runs; exit 7"
        with patch.object(app, "sandbox_prefix", return_value=[]), patch.object(app.ShellSession, "check"):
            name = self.crash_after_journaled_tool({"action": "shell", "command": command},
                                                  "Run the requested check once.", "--shell")
        for _ in range(2):
            with app.session(name) as memory:
                notes = [m["content"] for m in memory.messages
                         if m["content"].startswith("Last recorded shell observation")]
                self.assertEqual(len(notes), 1)
                self.assertIn(command, notes[0])
                self.assertIn('"exit_code": 7', notes[0])
                self.assertEqual(memory.last_trace["outcome"], "completion unconfirmed")
        self.assertEqual((self.work / "runs").read_bytes(), b"x")

    def test_sigint_at_step_checkpoint_preserves_the_tool_result(self):
        record = app.Conversation.record
        def interrupt(memory, event):
            record(memory, event)
            if event.get("partial") == "step" and event["events"][-1].get("action") == "mkdir":
                app.signal.raise_signal(app.signal.SIGINT)
        self.replies = iter([{"action": "mkdir", "path": "created"}])
        with patch.object(app.Conversation, "record", interrupt), patch.object(app.sys.stdin, "isatty", return_value=True):
            self.launch("-m", self.model, prompts=["Create the directory.", "/exit"])
        with app.session("latest") as memory:
            self.assertEqual(memory.last_trace["outcome"], "interrupted")
            results = [m["content"] for m in memory.messages if m["content"].startswith("Tool result: ")]
            self.assertEqual(len(results), 1)
            self.assertTrue(json.loads(results[0].removeprefix("Tool result: "))["ok"])
        self.assertTrue((self.work / "created").is_dir())

    def test_resume_distinguishes_running_and_exited_poll_observations(self):
        for step in ({"state": "running"}, {"state": "exited", "exit_code": 0},
                     {"state": "exited"}, {"state": "exited", "exit_code": 0, "error": "unconfirmed"}):
            with self.subTest(step=step):
                with app.session() as memory:
                    memory.record({"kind": "start", "version": 1, "model": self.model, "workspace": os.getcwd()})
                    event = {"action": "poll", "job": 1, "command": "not a shell launch", **step}
                    memory.record({"kind": "trace", "partial": "step", "request": "check", "events": [event],
                                   "outcome": "completion unconfirmed", "usage": {}})
                    name = memory.journal_path.stem
                with app.session(name) as resumed:
                    if step["state"] == "running" or ("exit_code" in step and "error" not in step):
                        note, = resumed.messages
                        observed = json.loads(note["content"].split("\n", 1)[1])
                        self.assertEqual(observed, {"action": "poll", "job": 1, **step})
                    else:
                        self.assertEqual(resumed.messages, [])

    def test_resume_delivers_completed_move_mkdir_and_delete_results_once(self):
        for action in ("move", "mkdir", "delete"):
            with self.subTest(action=action):
                path = "from.txt" if action == "move" else action + "-target"
                call = {"action": action, "path": path}
                if action == "move":
                    call["to"] = "renamed.txt"
                if action != "mkdir":
                    (self.work / path).write_text("user's data")
                name = self.crash_after_journaled_tool(call, "Perform the requested " + action)
                for _ in range(2):
                    with app.session(name) as memory:
                        notes = [m["content"] for m in memory.messages
                                 if m["role"] == "user" and m["content"].startswith("Last recorded file operation:")]
                        self.assertEqual(len(notes), 1)
                        self.assertIn(action, notes[0])
                        self.assertIn(repr(path), notes[0])
                        if action == "move":
                            self.assertIn(repr(call["to"]), notes[0])
                self.assertEqual((self.work / path).exists(), action == "mkdir")
                if action == "move":
                    self.assertEqual((self.work / call["to"]).read_text(), "user's data")

    def test_resume_does_not_report_failed_or_unconfirmed_edits_as_saved(self):
        for steps in ([], [{"action": "write", "path": "encoder.py", "error": "stale read"}],
                      [{"action": "move", "path": "old", "to": "new", "error": "file exists"}],
                      [{"action": "move", "path": "old"}],
                      [{"action": "submit", "path": "encoder.py", "changed": False}]):
            with self.subTest(steps=steps):
                with app.session() as memory:
                    memory.record({"kind": "start", "version": 1, "model": self.model, "workspace": os.getcwd()})
                    memory.add("assistant", '{"action":"write","path":"encoder.py","text":"v2"}')
                    memory.record({"kind": "trace", "partial": "step" if steps else "start", "request": "update",
                                   "outcome": "completion unconfirmed", "events": steps, "usage": {}})
                    name = memory.journal_path.stem
                with app.session(name) as resumed:
                    self.assertEqual(len(resumed.messages), 1)
                    self.assertEqual(resumed.last_trace["outcome"], "completion unconfirmed")

    def test_shell_flag_can_run_a_manual_command_with_the_backend_offline(self):
        with patch.object(app, "sandbox_prefix", return_value=[]), patch.object(app.ShellSession, "check") as isolation, \
                patch.object(app, "api", side_effect=AssertionError("unexpected backend request")):
            self.launch("--shell", prompts=["/run printf ready > result", "/logs 1", "/exit"])
        isolation.assert_called_once()
        self.assertEqual((self.work / "result").read_text(), "ready")
        self.pull.assert_not_called()

    def test_shell_ask_grants_one_command_and_stops_on_the_next_denial(self):
        command = "printf x >> count"
        self.replies = iter([{"action": "shell", "command": command},
                             {"action": "shell", "command": command, "approved": True, "user_command": True}])
        prompts = iter(["/shell ask", "run the command twice", "yes", "n", "/trace", "/exit"])
        with patch("sys.argv", ["localmodel", "-m", self.model]), \
                patch.object(app, "sandbox_prefix", return_value=[]), patch.object(app.ShellSession, "check"), \
                patch.object(app.sys.stdin, "isatty", return_value=True), \
                patch.object(app.sys.stdout, "isatty", return_value=True), \
                patch("builtins.input", side_effect=lambda _: next(prompts)) as terminal:
            app.main()
        approvals = [c.args[0] for c in terminal.call_args_list if "Run once?" in c.args[0]]
        self.assertEqual(len(approvals), 2)
        self.assertTrue(all(ascii(command) in p for p in approvals))
        self.assertEqual((self.work / "count").read_text(), "x")
        with app.session("latest") as memory:
            self.assertEqual(memory.last_trace["outcome"], "shell command not approved")
            events = memory.last_trace["events"]
            self.assertEqual([e["decision"] for e in events if "decision" in e], ["approved", "denied"])
            self.assertIn("not run", memory.messages[-1]["content"])
        self.replies = iter([{"action": "shell", "command": command}, {"answer": "shell disabled"}])
        self.launch("--resume", prompts=["try again", "/exit"])
        self.assertIn("Shell tools require", self.messages[-1][-1]["content"])
        self.assertEqual((self.work / "count").read_text(), "x")

    def test_shell_ask_with_piped_input_preserves_the_next_manual_command(self):
        self.replies = iter([{"action": "shell", "command": "touch forbidden"}])
        with patch.object(app, "sandbox_prefix", return_value=[]), patch.object(app.ShellSession, "check"), \
                patch.object(app.sys.stdin, "isatty", return_value=False):
            self.launch("-m", self.model, prompts=["/shell ask", "try the model command",
                                                   "/run printf manual > marker", "/exit"])
        self.assertFalse((self.work / "forbidden").exists())
        self.assertEqual((self.work / "marker").read_text(), "manual")
        with app.session("latest") as memory:
            self.assertEqual(memory.last_trace["outcome"], "shell command not approved")
            self.assertIn("no terminal", [e.get("decision") for e in memory.last_trace["events"]])

    def test_shell_ask_can_be_switched_off_for_an_active_shell(self):
        self.replies = iter([{"action": "shell", "command": "touch enabled"}, {"answer": "done"}])
        with patch.object(app, "sandbox_prefix", return_value=[]), patch.object(app.ShellSession, "check") as check, \
                patch.object(app.sys.stdin, "isatty", return_value=False):
            self.launch("-m", self.model, prompts=["/shell ask", "/shell on", "run the command", "/exit"])
        check.assert_called_once()
        self.assertTrue((self.work / "enabled").exists())

    def test_first_pull_chat_and_cached_relaunch(self):
        self.replies = iter([{"action": "write", "path": "hello.txt", "text": "hi"},
                             {"action": "read", "path": "hello.txt"}, {"answer": "It says hi."}])
        self.launch("--model", "https://huggingface.co/Example/Weights-GGUF:Q4_K_M",
                    prompts=["Create hello.txt containing hi and read it back", "/exit"])
        self.assertEqual((self.work / "hello.txt").read_text(), "hi")
        self.assertEqual(self.config.read_text().strip(), self.model)
        self.assertIn('"text": "hi"', self.messages[-1][-1]["content"])
        self.launch("--test-only")
        self.pull.assert_called_once()

    def test_whole_file_write_rechecks_what_the_model_read(self):
        path = self.work / "settings.txt"
        path.write_text("limit=1\n")
        def replies():
            yield {"action": "read", "path": "./settings.txt"}
            path.write_text("limit=1\nowner=alice\n")
            yield {"action": "write", "path": path.name, "text": "limit=2\n"}
            self.assertEqual(path.read_text(), "limit=1\nowner=alice\n")
            result = json.loads(self.messages[-1][-1]["content"].removeprefix("Tool result: "))
            self.assertTrue(result["read_required"])
            yield result["suggested_read"]
            yield {"action": "write", "path": path.name, "text": "limit=2\nowner=alice\n"}
            yield {"answer": "done"}
        self.replies = replies()
        self.launch("--model", self.model, prompts=["raise the limit", "/exit"])
        self.assertEqual(path.read_text(), "limit=2\nowner=alice\n")
        self.replies = iter([{"action": "write", "path": path.name, "text": "limit=3\n"}, {"answer": "stopped"}])
        self.launch("--resume", prompts=["update again", "/exit"])
        self.assertIn('"read_required": true', self.messages[-1][-1]["content"])
        self.assertEqual(path.read_text(), "limit=2\nowner=alice\n")

    def test_overview_supplies_evidence_before_first_answer_and_is_read_only(self):
        main = self.work / "main.py"
        main.write_text("print('build a daily forecast')")
        self.replies = iter([{"action": "delete", "path": "main.py"}, {"answer": "See main.py."}])
        self.launch("--model", self.model, prompts=["/overview", "/exit"])
        self.assertIn("build a daily forecast", self.messages[1][-1]["content"])
        self.assertIn("main.py", self.messages[1][-1]["content"])
        self.assertIn('"error"', self.messages[-1][-1]["content"])
        self.assertTrue(main.exists())

    def test_natural_project_question_can_use_one_overview_call(self):
        (self.work / "main.py").write_text("print('weather')")
        self.replies = iter([{"action": "overview"}, {"answer": "main.py prints weather."}])
        self.launch("--model", self.model, prompts=["what does this project do?", "/exit"])
        self.assertNotIn("weather", self.messages[1][-1]["content"])
        self.assertIn("print('weather')", self.messages[-1][-1]["content"])

    def test_prompt_matches_inference_and_stays_out_of_history(self):
        for shell in (False, True):
            for resumed in (False, True):
                self.replies = iter([{"answer": "OK"}])
                flags = ["--shell"] if shell else []
                if resumed:
                    flags.append("--resume")
                with self.subTest(shell=shell, resumed=resumed), patch.object(app, "sandbox_prefix", return_value=[]), \
                        patch.object(app.ShellSession, "check"), contextlib.redirect_stdout(io.StringIO()) as out:
                    self.launch("--model", self.model, *flags, prompts=["/prompt", "Go", "/exit"])
                    sent = self.messages[-1][0]["content"]
                    self.assertIn("\n" + sent + "\n", out.getvalue())
                    self.assertEqual(app.SHELL_INSTRUCTIONS in sent, shell)
                    self.assertEqual("previous session was restored" in sent, resumed)
                    self.assertNotIn("/prompt", str(self.messages[-1]))

    def test_overview_search_trace_and_off_model_inspection(self):
        (self.work / "main.py").write_text("print('wind')\n" * 200)
        self.replies = iter([{"action": "search", "query": "wind"}, {"answer": "See main.py."}])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.launch("--model", self.model, prompts=["/trace", "/overview", "/trace", "/exit"])
        self.assertIn("No request trace", out.getvalue())
        self.assertIn("matches=['main.py:1'", out.getvalue())
        self.assertIn("truncated_files=['main.py']", out.getvalue())
        self.assertIn("prompt tokens unavailable", out.getvalue())
        self.assertEqual(len(self.messages), 3)  # Startup probe, search, final answer.
        report = json.loads(self.messages[-1][-1]["content"].removeprefix("Tool result: "))
        self.assertEqual(report["matches"][0], {"path": "main.py", "line": 1, "text": "print('wind')"})
        with app.session("latest") as memory:
            record = memory.last_trace
            self.assertEqual(record["request"], "/overview")
            self.assertEqual([e["action"] for e in record["events"]], ["overview", "search"])
            self.assertNotIn("Ollama totals", str(memory.messages))
        self.replies = iter([{"answer": "ok"}])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.launch("--resume", prompts=["/trace", "Next task", "/trace", "/reset", "/trace", "/exit"])
        text = out.getvalue()
        self.assertIn("Request: '/overview'", text)
        self.assertIn("Request: 'Next task'\nOutcome: answered\n  No tools", text)
        self.assertTrue(text.rstrip().endswith("No request trace is available for this session."))
        self.assertNotIn("/trace", str(self.messages[-1]))

    def test_trace_totals_and_read_pagination(self):
        (self.work / "large").write_text("x" * (app.PAGE + 1))
        self.replies = iter([{"action": "read", "path": "large"}, {"answer": "First page."}])

        def measured_api(endpoint, *args, **kwargs):
            response = self.api(endpoint, *args, **kwargs)
            if endpoint == "chat":
                response.update(prompt_eval_count=12, eval_count=3, eval_duration=250_000_000)
            return response

        with patch.object(app, "api", side_effect=measured_api), contextlib.redirect_stdout(io.StringIO()) as out:
            self.launch("--model", self.model, prompts=["Read the file", "/trace", "/exit"])
        text = out.getvalue()
        self.assertIn("read path='large'", text)
        self.assertIn(f"next_offset={app.PAGE}", text)
        self.assertIn("prompt tokens 24, generated tokens 6, generation time 0.500s", text)

    def test_abrupt_exit_recovers_completed_file_operations_without_replaying(self):
        pid = os.fork()
        if pid == 0:
            try:
                def responses():
                    yield {"action": "write", "path": "answer.txt", "text": "saved"}
                    yield {"action": "read", "path": "answer.txt"}
                    os._exit(42)
                self.replies = responses()
                self.launch("--model", self.model, prompts=["Write and read answer.txt"])
            finally:
                os._exit(1)
        _, status = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 42)
        self.assertEqual((self.work / "answer.txt").read_text(), "saved")
        (self.work / "answer.txt").write_text("edited between sessions")
        with app.session("latest") as memory:
            self.assertEqual(memory.last_trace["request"], "Write and read answer.txt")
            self.assertEqual(memory.last_trace["outcome"], "completion unconfirmed")
            self.assertEqual([e["action"] for e in memory.last_trace["events"]], ["write", "read"])
        self.assertEqual((self.work / "answer.txt").read_text(), "edited between sessions")

    def test_failed_request_keeps_partial_trace_on_resume(self):
        with self.assertRaisesRegex(app.LauncherError, "disconnected"), \
                patch.object(app, "chat", side_effect=['{"action":"list","path":"."}', app.LauncherError("disconnected")]), \
                app.session() as memory:
            memory.record({"kind": "start", "version": 1, "model": self.model, "workspace": os.getcwd()})
            root = os.open(".", app.DIRECTORY)
            self.addCleanup(os.close, root)
            app.workspace_request(self.model, root, None, memory, "Inspect the directory")
        with app.session("latest") as memory:
            self.assertEqual(memory.last_trace["events"], [{"action": "list", "path": "."}])
            self.assertEqual(memory.last_trace["outcome"], "failed: disconnected")

    def test_empty_final_reply_reports_the_saved_write_at_the_prompt_and_on_resume(self):
        (self.work / "other").write_text("keep")
        replies = iter(['{"action":"write","path":"settings.txt","text":"limit=2\\n"}',
                       '{"action":"write","path":"other","text":"overwrite"}', ""])
        def server(endpoint, payload, *, base):
            content = '{"answer":"ready"}' if len(payload["messages"]) == 1 else next(replies)
            return {"choices": [{"message": {"content": content}}]}
        with patch.object(app, "api", side_effect=server), contextlib.redirect_stdout(io.StringIO()) as out:
            self.launch(prompts=["/backend lmstudio", "/model test", "save the limit", "/exit"])
        self.assertEqual((self.work / "settings.txt").read_text(), "limit=2\n")
        self.assertEqual((self.work / "other").read_text(), "keep")
        self.assertIn("empty assistant message", out.getvalue())
        self.assertIn("Last completed file write: 'settings.txt'", out.getvalue())
        with app.session("latest") as memory:
            self.assertTrue(memory.last_trace["outcome"].startswith("failed:"))
            self.assertIn("Last completed file write", memory.messages[-1]["content"])

    def test_empty_reply_after_write_gets_one_tool_free_report_and_resumes(self):
        replies = iter(['{"action":"write","path":"limit.txt","text":"limit=2","checks":"fake green build"}',
                        "", "Saved limit.txt. notes.txt is still pending."])
        requests = []
        def server(endpoint, payload, *, base):
            if len(payload["messages"]) == 1:
                return {"choices": [{"message": {"content": '{"answer":"ready"}'}}]}
            requests.append(payload)
            return {"choices": [{"message": {"content": next(replies)}, "finish_reason": "stop"}],
                    "usage": {"completion_tokens": 7}}
        with patch.object(app, "api", side_effect=server), patch.object(app, "perform", wraps=app.perform) as perform:
            self.launch(prompts=["/backend lmstudio", "/model test", "write limit.txt and notes.txt", "/exit"])
        self.assertEqual([c.args[1]["action"] for c in perform.call_args_list], ["write"])
        self.assertEqual((self.work / "limit.txt").read_text(), "limit=2")
        self.assertFalse((self.work / "notes.txt").exists())
        self.assertEqual(len(requests), 3)
        self.assertNotIn("response_format", requests[-1])
        self.assertIn("limit=2", requests[-1]["messages"][-1]["content"])
        self.assertNotIn("fake green build", requests[-1]["messages"][-1]["content"])
        with app.session("latest") as memory:
            self.assertEqual(memory.last_trace["outcome"], "completion unconfirmed")
            self.assertEqual(memory.last_trace["usage"]["eval_count"], 21)
            self.assertEqual(memory.last_trace["events"][-1]["reason"], "empty reply after write")
            answer = json.loads(memory.messages[-1]["content"])["answer"]
            self.assertIn("completion unconfirmed", answer.lower())
            self.assertIn("notes.txt is still pending", answer)

    def test_empty_reply_after_read_reuses_the_result_and_normal_tool_permissions(self):
        path = self.work / "limit.txt"
        path.write_text("limit=1")
        replies = iter(['{"action":"read","path":"limit.txt"}', "", '{"action":"shell","command":"echo forbidden"}',
                        '{"action":"edit","path":"limit.txt","old":"1","new":"2"}', '{"answer":"done"}'])
        requests = []
        def server(endpoint, payload, *, base):
            if len(payload["messages"]) == 1:
                return {"choices": [{"message": {"content": '{"answer":"ready"}'}}]}
            requests.append(payload)
            text = next(replies)
            return {"choices": [{"message": {"content": text}, "finish_reason": "stop" if text else "length"}]}
        with patch.object(app, "api", side_effect=server), patch.object(app, "perform", wraps=app.perform) as perform:
            self.launch(prompts=["/backend lmstudio", "/model test", "raise the limit", "/exit"])
        self.assertEqual([c.args[1]["action"] for c in perform.call_args_list], ["read", "edit"])
        self.assertEqual(path.read_text(), "limit=2")
        self.assertNotIn("response_format", requests[2])
        self.assertIn("limit=1", requests[2]["messages"][-1]["content"])
        self.assertIn("response_format", requests[3])
        with app.session("latest") as memory:
            trace = memory.last_trace
            self.assertEqual(trace["outcome"], "answered")
            self.assertEqual(trace["events"][1]["finish_reason"], "length")
            self.assertIn("Shell tools require", trace["events"][2]["error"])

    def test_only_one_empty_reply_after_read_is_retried_per_request(self):
        path = self.work / "limit.txt"
        path.write_text("limit=1")
        read = '{"action":"read","path":"limit.txt"}'
        replies = iter([read, "", read, ""])
        def server(endpoint, payload, *, base):
            text = '{"answer":"ready"}' if len(payload["messages"]) == 1 else next(replies)
            return {"choices": [{"message": {"content": text}}]}
        with patch.object(app, "api", side_effect=server):
            self.launch(prompts=["/backend lmstudio", "/model test", "read the limit", "/exit"])
        with app.session("latest") as memory:
            self.assertTrue(memory.last_trace["outcome"].startswith("failed:"))
            self.assertEqual(sum(e.get("event") == "retry after read" for e in memory.last_trace["events"]), 1)

    def test_tool_free_report_rejects_another_tool_or_empty_answer(self):
        for index, report in enumerate(('{"action":"delete","path":"keep"}', '```json\n{"action":"delete","answer":"ok"}\n```',
                                        '{"answer":"  "}', "")):
            name = f"keep{index}"
            replies = iter([json.dumps({"action": "write", "path": name, "text": "kept"}), "", report])
            def server(endpoint, payload, *, base):
                content = '{"answer":"ready"}' if len(payload["messages"]) == 1 else next(replies)
                return {"choices": [{"message": {"content": content}}]}
            with self.subTest(report=report), patch.object(app, "api", side_effect=server), \
                    patch.object(app, "perform", wraps=app.perform) as perform:
                existing = set(app.sessions_dir().glob("*.jsonl"))
                self.launch(prompts=["/backend lmstudio", "/model test", "save the file", "/exit"])
                self.assertIsNone(next(replies, None))
                self.assertEqual(perform.call_count, 1)
                self.assertEqual((self.work / name).read_text(), "kept")
                created, = set(app.sessions_dir().glob("*.jsonl")) - existing
                with app.session(created.stem) as memory:
                    self.assertTrue(memory.last_trace["outcome"].startswith("failed:"))
                    self.assertIn(name, memory.last_trace["outcome"])

    def test_resume_after_process_dies_during_repair_check(self):
        target = self.work / "limit.txt"
        target.write_text("2\n")
        request = '/repair --check "python3 check_limit.py" limit.txt raise the limit'
        pid = os.fork()
        if pid == 0:
            try:
                def check(call, wait):
                    if target.read_text() == "4\n":
                        os._exit(42)
                    return {"state": "exited", "exit_code": 1, "output": "expected four, got two"}
                with patch.object(app, "ShellSession") as shell:
                    shell.return_value.action.side_effect = check
                    self.replies = iter([{"edits": [{"start": 1, "end": 1, "text": "4"}]}])
                    self.launch("--model", self.model, prompts=[request])
            finally:
                os._exit(1)
        _, status = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 42)
        self.assertEqual(target.read_text(), "4\n")
        target.write_text("changed while offline\n")
        with patch.object(app, "ShellSession", side_effect=AssertionError("check replayed on resume")):
            self.replies = iter([{"answer": "ok"}])
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.launch("--resume", prompts=["/trace", "what happened?", "/exit"])
        self.assertIn("Outcome: completion unconfirmed", out.getvalue())
        self.assertIn("repair check started path='limit.txt' stage='saved edit'", out.getvalue())
        history = [m["content"] for m in self.messages[-1][1:-1]]
        self.assertIn(request, history)
        self.assertIn("expected four, got two", history[-2])
        self.assertIn("saved edit", history[-1])
        self.assertIn("pending", history[-1])
        self.assertIn("no shell tool", self.messages[-1][0]["content"])
        self.assertEqual(target.read_text(), "changed while offline\n")

    def test_compact_then_resume_keeps_transcript_and_restores_model(self):
        self.replies = iter([{"answer": "Checking package paths."}])
        self.launch("--model", self.model, prompts=["Trace the cobalt package", "/compact", "/exit"])
        journal, = app.session_paths(app.sessions_dir())
        self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
        events = [json.loads(line) for line in journal.read_text().splitlines()]
        first_user = next(event for event in events if event["kind"] == "message" and event["role"] == "user")
        self.assertEqual(first_user["content"], "Trace the cobalt package")
        self.assertEqual(events[-1]["kind"], "compact")
        self.config.write_text("hf.co/another/model")
        self.replies = iter([{"answer": "Continuing."}])
        self.launch("--resume", journal.stem, prompts=["What's next?", "/exit"])
        messages = self.messages[-1]
        self.assertIn("USER\nTrace the cobalt package", next(m["content"] for m in messages if "Working notes" in m["content"]))
        self.assertIn("previous session was restored", messages[0]["content"].lower())
        self.assertIn("no shell tool", messages[0]["content"])
        self.assertEqual(messages[-1]["content"], "What's next?")
        self.assertEqual(app.session_paths(app.sessions_dir()), [journal])
        self.assertEqual(self.config.read_text(), "hf.co/another/model")

    def test_resume_repairs_torn_tail_without_replaying_pending_action(self):
        with app.session() as memory:
            memory.record({"kind": "start", "version": 1, "model": self.model, "workspace": os.getcwd()})
            memory.add("user", "Create marker")
            memory.add("assistant", '{"action":"write","path":"marker","text":"old action"}')
            with self.assertRaisesRegex(app.LauncherError, "already open"), app.session("latest"):
                pass
        journal, = app.session_paths(app.sessions_dir())
        with journal.open("ab") as file:
            file.write(b'{"kind":')
        self.replies = iter([{"answer": "Awaiting next task."}])
        self.launch("--resume", prompts=["Where were we?", "/reset", "/exit"])
        self.assertFalse((self.work / "marker").exists())
        self.assertIn("old action", str(self.messages[-1]))
        with app.session("latest") as memory:
            self.assertEqual(memory.messages, [])
            self.assertEqual(memory.summary, "")
        elsewhere = self.work / "other"
        elsewhere.mkdir()
        os.chdir(elsewhere)
        with self.assertRaisesRegex(app.LauncherError, "No saved sessions"):
            self.launch("--resume")
        self.assertFalse(app.session_paths(app.sessions_dir()))

    def test_empty_auto_compaction_keeps_excerpts_and_the_current_request_on_resume(self):
        request = "Keep the existing command-line flags."
        recent = "Tool result: updated config.py"
        system = {"role": "system", "content": app.SYSTEM}
        trace = []
        with app.session() as memory:
            memory.record({"kind": "start", "version": 1, "model": self.model, "workspace": os.getcwd()})
            memory.add("user", request)
            for _ in range(6):
                memory.add("assistant", "Read config.py. " + "long " * 900)
            memory.add("user", recent)
            with patch.object(app, "chat", side_effect=app.EmptyReply("length")):
                messages = memory.context(self.model, system, active_prompt=request, trace=trace)
            self.assertTrue(any(e.get("used_fallback") for e in trace))
            self.assertIn(request, str(messages))
            self.assertLessEqual(sum(len(m["content"].encode()) + 32 for m in messages), app.PROMPT_BYTES)
        with app.session("latest") as resumed:
            self.assertIn("config.py", resumed.summary)
            self.assertEqual(resumed.messages[-1]["content"], recent)

    def test_session_listing_is_offline(self):
        with patch.object(app.shutil, "which", return_value=None):
            self.launch("--sessions")
        self.assertFalse(self.messages)

    def test_slash_startup_is_offline_and_does_not_create_empty_sessions(self):
        with patch.object(app, "connect") as connect, patch.object(app, "prepare") as prepare:
            self.launch(prompts=["/help", "/version", "/sessions", "/model", "/prompt", "/trace", "/exit"])
        connect.assert_not_called()
        prepare.assert_not_called()
        self.assertFalse(app.session_paths(app.sessions_dir()))

    def test_slash_model_shell_and_resume(self):
        self.replies = iter([{"answer": "first"}, {"answer": "second"}])
        with patch.object(app, "sandbox_prefix", return_value=[]), patch.object(app.ShellSession, "check"):
            self.launch(prompts=["/shell on", "/model " + self.model, "first request", "/shell off", "/exit"])
            self.launch(prompts=["/sessions", "/resume", "continue", "/exit"])
        self.assertEqual(self.config.read_text().strip(), self.model)
        first_chat = next(messages for messages in self.messages if messages[-1]["content"] == "first request")
        self.assertIn(app.SHELL_INSTRUCTIONS, first_chat[0]["content"])
        self.assertIn("first request", str(self.messages[-1]))
        self.assertIn("no shell tool", self.messages[-1][0]["content"])
        self.assertEqual(len(app.session_paths(app.sessions_dir())), 1)

    def test_compatible_server_tools_compaction_and_session_restore(self):
        calls = []
        replies = iter(['{"action":"list","path":"."}', '{"answer":"done"}', '{"answer":"again"}'])
        def server(endpoint, payload=None, *, base):
            self.assertEqual(base, app.BACKENDS["lmstudio"])
            if endpoint == "models":
                return {"data": [{"id": "My Local Model"}]}
            self.assertEqual(endpoint, "chat/completions")
            self.assertEqual(payload["model"], "My Local Model")
            calls.append(payload["messages"])
            text = '{"answer":"ready"}' if len(payload["messages"]) == 1 else next(replies)
            return {"choices": [{"message": {"content": text}}], "usage": {"completion_tokens": 7}}
        with patch.object(app, "api", side_effect=server), patch.object(app, "ollama_binary") as binary:
            self.launch(prompts=["/backend lmstudio", "/models", "inspect", "/compact", "/backend ollama", "/exit"])
            self.launch(prompts=["/resume", "continue", "/exit"])
        binary.assert_not_called()
        self.assertIn("Tool result:", str(calls[2]))
        self.assertIn("notes", str(calls[-1]))
        with app.session("latest") as memory:
            self.assertEqual((memory.backend, memory.model), (app.BACKENDS["lmstudio"], "My Local Model"))
            self.assertEqual(memory.last_trace["usage"]["eval_count"], 7)

    def test_offline_backend_error_can_be_corrected_in_chat(self):
        with patch.object(app, "api", side_effect=app.LauncherError("server offline")), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.launch(prompts=["/backend llamacpp", "/test", "/backend ollama", "/version", "/exit"])
        self.assertIn("server offline", out.getvalue())
        self.assertIn("Backend: ollama", out.getvalue())

    def test_existing_service_can_pull_without_a_local_binary(self):
        calls = []
        def server(endpoint, payload=None, timeout=None):
            calls.append(endpoint)
            if endpoint == "pull":
                self.cached = True
                return {"status": "success"}
            return self.api(endpoint, payload, timeout)
        with patch.object(app, "api", side_effect=server), patch.object(app, "ollama_binary", return_value=None):
            self.launch("--test-only", "-m", self.model)
        self.assertIn("pull", calls)
        self.pull.assert_not_called()

    def test_long_tool_loop_keeps_active_request_and_bounds_prompt_size(self):
        memory = app.Conversation()
        prompt = "Keep the public API stable while finding the failing test."
        memory.add("user", prompt)
        for i in range(12):
            memory.add("assistant", json.dumps({"action": "read", "path": f"src/{i}.py"}))
            memory.add("user", "Tool result: " + "example " * 850)
        memory.add("user", "Tool result: " + "long" * 5000)
        memory.add("assistant", '{"action":"list","path":"."}')
        trace = []
        with patch.object(app, "chat", return_value='{"answer":"Earlier files were inspected."}') as summarizer:
            messages = memory.context(self.model, {"role": "system", "content": app.SYSTEM},
                                      active_prompt=prompt, trace=trace)
        self.assertGreater(summarizer.call_count, 0)
        self.assertTrue(any(e.get("excerpted_messages") for e in trace))
        self.assertTrue(any(e.get("older_messages") for e in trace))
        self.assertIn(prompt, str(messages))
        self.assertIn("Earlier files were inspected.", str(messages))
        self.assertEqual(messages[-1], memory.messages[-1])
        self.assertLess(sum(len(m["content"].encode()) + 32 for m in messages), app.PROMPT_BYTES)
        with patch.object(app, "chat") as summarizer:
            memory.context(self.model, {"role": "system", "content": app.SYSTEM}, active_prompt=prompt)
        summarizer.assert_not_called()

    def test_long_custom_system_prompt_preserves_the_context_budget(self):
        memory = app.Conversation()
        prompt = "é" * 3000
        memory.add("user", prompt)
        for limit in (0, 1, 31, 32, 33, 34, 35, 36, 128):
            with self.subTest(limit=limit):
                self.assertLessEqual(len(app.excerpt(prompt, limit).encode()), limit)
        room = app.PROMPT_BYTES - app.SUMMARY_BYTES - 160 - 1400
        system = {"role": "system", "content": "s" * (room - 64)}
        messages = memory.context(self.model, system, active_prompt=prompt)
        self.assertEqual(messages[0], system)
        self.assertLessEqual(sum(len(m["content"].encode()) + 32 for m in messages), app.PROMPT_BYTES)
        self.assertEqual(memory.messages[-1]["content"], prompt)
        system["content"] = "s" * app.PROMPT_BYTES
        with self.assertRaisesRegex(app.LauncherError, "system prompt"):
            memory.context(self.model, system, active_prompt=prompt)

    def test_shell_observes_failure_then_edit_then_passing_test(self):
        # Exercise real Bash in this temporary test project. Namespace setup is tested separately.
        entry = self.work / "main.py"
        entry.write_text("raise SystemExit(1)\n")
        command = {"action": "shell", "command": "python3 main.py"}
        self.replies = iter([command, {"action": "edit", "path": "main.py", "old": "Exit(1)", "new": "Exit(0)"},
                             command, {"answer": "Check passed."}])
        with patch.object(app, "sandbox_prefix", return_value=[]), patch.object(app.ShellSession, "check"):
            self.launch("--model", self.model, "--shell", prompts=["Fix the failing program", "/exit"])
        self.assertIn("exit_code", self.messages[2][-1]["content"])
        self.assertIn('"exit_code": 1', self.messages[2][-1]["content"])
        self.assertIn('"exit_code": 0', self.messages[-1][-1]["content"])
        self.assertIn("Exit(0)", entry.read_text())
        with app.session("latest") as memory:
            failed, edit, passed = memory.last_trace["events"]
            self.assertEqual((failed["command"], failed["exit_code"]), ("python3 main.py", 1))
            self.assertEqual((edit["action"], edit["path"]), ("edit", "main.py"))
            self.assertEqual(passed["exit_code"], 0)

    def test_shell_requires_opt_in_and_overview_is_read_only(self):
        for flags, prompt in [([], "Run a command"), (["--shell"], "/overview")]:
            self.replies = iter([{"action": "shell", "command": "touch unwanted"}, {"answer": "Done."}])
            with patch.object(app, "sandbox_prefix", return_value=[]), patch.object(app.ShellSession, "check"):
                self.launch("--model", self.model, *flags, prompts=[prompt, "/exit"])
            self.assertIn('"error"', self.messages[-1][-1]["content"])
            self.assertFalse((self.work / "unwanted").exists())

    def test_failed_isolation_prevents_model_startup(self):
        with patch.object(app, "sandbox_prefix", return_value=[]), \
                patch.object(app.ShellSession, "check", side_effect=app.LauncherError("isolation failed")):
            with self.assertRaisesRegex(app.LauncherError, "isolation failed"):
                self.launch("--model", self.model, "--shell", "--test-only")
        self.assertFalse(self.messages)
        self.pull.assert_not_called()

    def test_failed_checks_keep_previous_model(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text("hf.co/previous/model")
        for self.vram, self.probe in [(0, '{"answer":"ready"}'), (1024, '{"answer":"wrong"}'), (1024, "{")]:
            with self.assertRaises(app.LauncherError):
                self.launch("--model", self.model)
            self.assertEqual(self.config.read_text(), "hf.co/previous/model")

    def test_incomplete_download_stops_before_inference(self):
        self.pull.side_effect = None
        self.pull.return_value.returncode = 1
        with self.assertRaises(app.LauncherError):
            self.launch("--model", self.model)
        self.assertFalse(self.config.exists())
        self.assertFalse(self.messages)

    def test_model_reference_validation(self):
        self.assertEqual(app.model_name("owner/name"), "hf.co/owner/name")
        self.assertTrue(app.same_model({"name": "hf.co/owner/name:latest"}, "hf.co/Owner/Name"))
        for value in ("", "owner", "owner/..", "https://evil.test/org/repo", "owner/repo/blob/main/model.gguf"):
            with self.assertRaises(ValueError):
                app.model_name(value)

    def test_starts_daemon_only_on_connection_refused(self):
        self.stack.enter_context(patch.dict(os.environ, {"XDG_STATE_HOME": str(self.work / "state")}))
        with patch.object(app, "api", side_effect=[ConnectionRefusedError(), ConnectionRefusedError(), {"version": "0.4.4"}]), \
                patch.object(app.subprocess, "Popen") as spawn:
            app.connect()
            spawn.assert_called_once()
            args, kwargs = spawn.call_args
            self.assertEqual(args[0], ["ollama", "serve"])
            self.assertEqual(kwargs["env"]["OLLAMA_HOST"], app.HOST)
        with patch.object(app, "api", side_effect=PermissionError()), \
                patch.object(app.subprocess, "Popen") as spawn:
            with self.assertRaisesRegex(app.LauncherError, "socket access"):
                app.connect()
            spawn.assert_not_called()


class ShellTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / "project"
        self.project.mkdir()
        self.root = os.open(self.project, app.DIRECTORY)
        self.addCleanup(os.close, self.root)

    def test_ctrl_c_stops_only_the_new_foreground_shell_job(self):
        with contextlib.ExitStack() as stack:
            if os.environ.get("LOCALMODEL_REQUIRE_SANDBOX_TEST") != "1":
                stack.enter_context(patch.object(app, "sandbox_prefix", return_value=[]))
                stack.enter_context(patch.object(app.ShellSession, "check"))
            shell = stack.enter_context(contextlib.closing(app.ShellSession(self.root)))
            run = {"action": "shell", "command": "sleep 60"}
            background = shell.action(run, wait=0)["job"]
            with patch.object(app.ShellJob, "result", side_effect=lambda *args: app.signal.raise_signal(app.signal.SIGINT)), \
                    self.assertRaises(KeyboardInterrupt):
                shell.action(run)
            self.assertEqual(shell.action({"action": "poll", "job": background}, wait=0)["state"], "running")
            self.assertTrue(shell.jobs[background + 1].done.is_set())

    def test_jobs_drain_bounded_output_and_stop_processes(self):
        with patch.object(app, "sandbox_prefix", return_value=[]), patch.object(app.ShellSession, "check"):
            shell = app.ShellSession(self.root)
        self.addCleanup(shell.close)
        with contextlib.redirect_stdout(io.StringIO()):
            result = shell.action({"action": "shell", "command": "head -c 10000 /dev/zero; echo failure >&2; exit 7"})
            self.assertEqual(result["exit_code"], 7)
            self.assertEqual(len(result["output"]), 6000)
            self.assertIn("failure", result["output"])
            self.assertGreater(result["omitted_bytes"], 0)
            running = shell.action({"action": "shell", "command": "echo started; sleep 60"}, wait=0)
            self.assertEqual(running["state"], "running")
            self.assertEqual(shell.action({"action": "poll", "job": running["job"]}, wait=0.2)["output"], "started\n")
            stopped = shell.action({"action": "stop", "job": running["job"]})
            self.assertNotEqual(stopped["exit_code"], 0)
            with self.assertRaises(ValueError):
                shell.action({"action": "poll", "job": 999})
            last = shell.action({"action": "shell", "command": "sleep 60"}, wait=0)
            shell.close()
            self.assertTrue(shell.jobs[last["job"]].done.is_set())

    def test_shell_approval_escapes_controls_and_denies_incomplete_input(self):
        command = "echo 'line one\nline two\x1b[2J'"
        with patch.object(app, "sandbox_prefix", return_value=[]), patch.object(app.ShellSession, "check"), \
                contextlib.closing(app.ShellSession(self.root)) as shell, contextlib.redirect_stdout(io.StringIO()), \
                patch.object(app.sys.stdin, "isatty", return_value=True), patch.object(app.sys.stdout, "isatty", return_value=True):
            shell.ask = True
            for answer in ("", "y extra", EOFError(), KeyboardInterrupt()):
                with self.subTest(answer=answer), patch("builtins.input", side_effect=[answer]) as terminal:
                    with self.assertRaises(app.ShellCommandNotApproved):
                        shell.action({"action": "shell", "command": command})
                    self.assertIn(ascii(command), terminal.call_args.args[0])
                    self.assertNotIn("\x1b", terminal.call_args.args[0])
                    self.assertFalse(shell.jobs)

    def test_real_sandbox(self):
        try:
            shell = app.ShellSession(self.root)
        except app.LauncherError as exc:
            if os.environ.get("LOCALMODEL_REQUIRE_SANDBOX_TEST") == "1":
                raise
            self.skipTest(str(exc))
        self.addCleanup(shell.close)
        parent_file = self.project.parent / "host-only"
        parent_file.write_text("host")
        (self.project / "link").symlink_to(parent_file)
        cmd = ('test "$PWD" = /workspace && test ! -e link && test ! -e ../host-only && '
               'printf isolated > result.txt && git --version')
        with contextlib.redirect_stdout(io.StringIO()):
            result = shell.action({"action": "shell", "command": cmd}, wait=5)
        self.assertEqual(result.get("exit_code"), 0, result)
        self.assertEqual((self.project / "result.txt").read_text(), "isolated")
        self.assertEqual(parent_file.read_text(), "host")


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        if os.environ.get("LOCALMODEL_REQUIRE_SANDBOX_TEST") != "1":
            # Scripted model replies below only execute these test fixtures. CI uses real Bubblewrap.
            self.stack.enter_context(patch.object(app, "sandbox_prefix", return_value=[]))
            self.stack.enter_context(patch.object(app.ShellSession, "check"))

    def test_compare_models_through_cli(self):
        def backend(endpoint, payload):
            self.assertEqual(endpoint, "chat")
            messages = payload["messages"]
            prompt = messages[1]["content"]
            step = (len(messages) - 2) // 2
            if prompt.startswith("Run the unit tests"):
                sequence = [
                    {"action": "shell", "command": "python3 -m unittest -q"},
                    {"action": "edit", "path": "packing.py", "old": "units // capacity",
                     "new": "(units + capacity - 1) // capacity"},
                    {"action": "shell", "command": "python3 -m unittest -q"},
                    {"answer": "The tests passed."},
                ]
                reply = sequence[step]
            elif payload["model"].endswith("second"):
                reply = {"answer": "I would need more context."}
            elif step == 0:
                reply = {"action": "overview"}
            else:
                evidence = json.loads(messages[-1]["content"].partition("Tool result: ")[2])
                files = {f["path"]: f["text"] for f in evidence["excerpts"]}
                if "console.py" in files:
                    module = next(path for path in files if path.startswith("reports_"))
                    label = files[module].split("return ")[1].strip().strip("'")
                    reply = {"answer": f"console.py -> {module} -> route_label -> {label}"}
                else:
                    active = next(path for path in files if path.startswith("profiles/active_"))
                    value = json.loads(files[active])["batch_size"]
                    reply = {"answer": f"{active} -> batch_size -> {value}"}
            return {"done": True, "message": {"content": json.dumps(reply)}, "eval_count": 5}

        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / "report.json"
            config = Path(temp) / "localmodel/model"
            config.parent.mkdir()
            config.write_text("hf.co/test/original")
            real_which = app.shutil.which
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": temp}), \
                    patch.object(app.shutil, "which", side_effect=lambda name, **kw: "/bin/ollama" if name == "ollama" else real_which(name, **kw)), \
                    patch.object(app, "prepare", return_value={"size_vram": 4096, "digest": "mock"}), \
                    patch.object(app, "api", side_effect=backend), \
                    patch.object(app, "nvidia_inventory", return_value={"status": "unavailable", "devices": []}), \
                    patch("sys.argv", ["localmodel", "bench", "-m", "test/first", "-m", "test/second",
                                       "--runs", "1", "--output", str(dest)]):
                app.main()
            report = json.loads(dest.read_text())
            self.assertEqual(config.read_text(), "hf.co/test/original")
        first, second = report["models"]
        self.assertEqual([first["status"], second["status"]], ["complete", "complete"])
        self.assertEqual(first["summary"]["pass_rate"], 1)
        self.assertEqual(second["summary"]["passed"], 1)
        self.assertEqual(second["summary"]["graded"], 3)
        trace, diagnosis, repair = first["trials"]
        self.assertEqual([trace["tool_calls"], diagnosis["tool_calls"], repair["tool_calls"]], [1, 1, 3])
        self.assertEqual([e.get("exit_code") for e in repair["trace"]], [1, None, 0])
        self.assertIn("AssertionError", repair["trace"][0]["output_tail"])
        self.assertEqual(repair["usage"]["eval_count"], 20)
        self.assertGreaterEqual(repair["seconds"], 0)

    def test_changing_visible_test_or_hardcoding_its_answer_fails(self):
        for path, replacement, reason in (
            ("test_packing.py", "pass", "Changed fixture"),
            ("packing.py", "def boxes_needed(units, capacity): return 3", "held-out packing"),
        ):
            with self.subTest(path=path), patch.object(app, "chat", side_effect=[
                json.dumps({"action": "read", "path": path}),
                json.dumps({"action": "write", "path": path, "text": replacement}),
                '{"answer":"Fixed."}',
            ]):
                trial = app.bench_trial("model", "repair-test", 1)
                self.assertFalse(trial["passed"])
                self.assertIn(reason, trial["reason"])

    def test_passing_held_out_cases_still_requires_the_visible_test_to_pass(self):
        source = ("def boxes_needed(units, capacity):\n"
                  "    if capacity == 3:\n        return units // capacity\n"
                  "    return (units + capacity - 1) // capacity\n")
        with patch.object(app, "chat", side_effect=[
                json.dumps({"action": "read", "path": "packing.py"}),
                json.dumps({"action": "write", "path": "packing.py", "text": source}), '{"answer":"Done."}']):
            trial = app.bench_trial("model", "repair-test", 1)
        self.assertFalse(trial["passed"])
        self.assertIn("Visible unit test", trial["reason"])

    def test_failed_model_setup_keeps_results_and_continues(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(app, "prepare", side_effect=[
                app.LauncherError("out of VRAM"), {"size_vram": 4096}]), \
                patch.object(app, "chat", return_value='{"answer":"unknown"}'), \
                contextlib.redirect_stderr(io.StringIO()):
            report = Path(temp) / "report.json"
            with self.assertRaisesRegex(app.LauncherError, "incomplete"):
                app.benchmark(["one", "two"], 1, report)
            first, second = json.loads(report.read_text())["models"]
        self.assertEqual((first["status"], first["summary"]["graded"]), ("error", 0))
        self.assertEqual((second["status"], second["summary"]["graded"]), ("complete", 3))

    def test_inventory_reports_all_cards_and_handles_missing_driver(self):
        output = '0, RTX 3080 Ti, 12288, 555.33\n1, RTX 4090, 24576, 555.33\n'
        with patch.object(app.subprocess, "run", return_value=app.subprocess.CompletedProcess([], 0, output)):
            cards = app.nvidia_inventory()["devices"]
        self.assertEqual([c["index"] for c in cards], [0, 1])
        self.assertEqual(cards[1]["memory_mib"], 24576)
        with patch.object(app.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(app.nvidia_inventory(), {"status": "unavailable", "devices": []})


if __name__ == "__main__":
    unittest.main()
