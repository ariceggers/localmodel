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

    def test_paged_read_and_ambiguous_edit(self):
        text = "é" * app.PAGE + "\r\nhello"
        self.tool("write", "words", text=text)
        first = self.tool("read", "words")
        second = self.tool("read", "words", offset=first["next_offset"])
        self.assertEqual(first["text"] + second["text"], text)
        with self.assertRaises(ValueError):
            self.tool("edit", "words", old="é", new="z")
        self.assertEqual((self.work / "words").read_bytes(), text.encode())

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
        self.stack.enter_context(patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.config.parents[1])}))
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
        with patch.object(app, "api", side_effect=[ConnectionRefusedError(), {"version": "0.4.4"}]), \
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


if __name__ == "__main__":
    unittest.main()
