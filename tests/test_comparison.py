import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmarks import compare_aider as bench


class ComparisonTests(unittest.TestCase):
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
