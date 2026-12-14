import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmarks import compare_aider as bench
from live_resume_repair import COMMAND, file_versions, verify_final_check


class ComparisonTests(unittest.TestCase):
    def test_resume_check_rejects_stale_passes_and_unrelated_jobs(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "edited.txt"
            receipt = Path(temp) / "receipt.json"
            path.write_text("final")
            first = {"action": "shell", "command": COMMAND, "job": 1, "state": "running"}
            passed = {"action": "poll", "job": 1, "state": "exited", "exit_code": 0}
            receipt.write_text(json.dumps({"job": 2, "versions": file_versions([path])}))
            with self.assertRaisesRegex(AssertionError, "final files"):
                verify_final_check(receipt, {"events": [first, passed]}, [path])
            receipt.write_text(json.dumps({"job": 1, "versions": file_versions([path])}))
            verify_final_check(receipt, {"events": [first, passed]}, [path])
            again = dict(first, job=3)
            unrelated = dict(passed, job=2)
            with self.assertRaisesRegex(AssertionError, "exit successfully"):
                verify_final_check(receipt, {"events": [first, passed, again, unrelated]}, [path])
            replacement = path.with_suffix(".new")
            replacement.write_bytes(path.read_bytes())
            replacement.replace(path)
            with self.assertRaisesRegex(AssertionError, "final files"):
                verify_final_check(receipt, {"events": [first, passed]}, [path])

    def test_reconstruction_uses_python_source_line_numbers(self):
        for newline in ("\n", "\r\n", "\r"):
            with self.subTest(newline=repr(newline)):
                module = newline.join(['import os', 'note = "a\u2028b"', '# a\fb', '@staticmethod',
                                       'def value():', '    return "a\x85b"', '', 'sentinel = 1', ''])
                initial = bench.focus(module, ("value",))
                self.assertIn('@staticmethod' + newline + 'def value():', initial)
                self.assertIn('return "a\x85b"', initial)
                draft = initial.replace('"a\x85b"', '"a\x85c"')
                self.assertEqual(bench.apply_edit(module, draft, ("value",)), module.replace('"a\x85b"', '"a\x85c"'))

    def test_trial_retains_the_exact_ungradable_submission_after_a_timeout(self):
        issue = bench.ISSUES[0]
        invalid = b'def search_directory(:\r\n'

        def interrupt(command, project, env, prompt, log, timeout):
            (project / "focus.py").write_bytes(invalid)
            return {"agent_status": "timeout", "exit_code": -9, "seconds": 1}

        with tempfile.TemporaryDirectory() as temp, patch.object(bench, "invoke", interrupt):
            folder = Path(temp) / "attempt"
            entry, _, submitted = bench.trial(issue, "import os\n", "", "localmodel", "test", None,
                                              folder, 1, "def search_directory(): pass\n")
            self.assertEqual((folder / "focus.py").read_bytes(), invalid)
            self.assertTrue(entry["changed"])
            self.assertEqual(entry["agent_status"], "timeout")
            self.assertEqual(entry["private_status"], "ungraded")
            self.assertIn("grading_error", entry)
            self.assertIsNone(submitted)

    def test_private_test_timeout_is_distinct_from_a_failed_assertion(self):
        with patch.object(bench.app, "ShellSession") as session:
            session.return_value.action.return_value = {"state": "running", "exit_code": None, "output": "started\n"}
            status, log = bench.grade("import os\n", "", ("Sample.test_example",))
            self.assertEqual(status, "timeout")
            self.assertIn("started", log)
            self.assertIn("20 seconds", log)
            session.return_value.close.assert_called_once()
