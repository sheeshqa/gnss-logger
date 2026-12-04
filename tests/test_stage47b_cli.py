"""Auto-resume CLI boundary: structured results, no receiver or native child."""
import contextlib
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gnss_logger.cli import main


class AutoResumeCliTests(unittest.TestCase):
    def invoke(self, result=None, error=None, extra=()):
        output = io.StringIO()
        with patch('gnss_logger.application.auto_resume.resume_auto',
                   return_value=deepcopy(result), side_effect=error) as resume, \
                patch('serial.Serial', side_effect=AssertionError('COM forbidden')), \
                patch('subprocess.Popen', side_effect=AssertionError('native child forbidden')), \
                contextlib.redirect_stdout(output):
            code = main(['auto-resume', '--attempt', 'completed-attempt', '--limit', '2', *extra])
        return code, json.loads(output.getvalue()), resume

    def test_completed_remaining_and_failed_are_distinct(self):
        for statuses, states, expected in (
                ({'SUCCESS': 2}, {'completed': 2, 'deferred': 0}, 0),
                ({'SUCCESS': 2}, {'completed': 2, 'disabled': 3}, 3),
                ({'FAILED': 1}, {'completed': 1}, 1),
                ({'INCOMPLETE_NAVIGATION': 1}, {'completed': 1}, 1)):
            with self.subTest(expected=expected, statuses=statuses):
                result = {'conversion': {'statuses': statuses, 'ledger_counts': states}}
                code, report, resume = self.invoke(result)
                self.assertEqual(code, expected)
                self.assertEqual(report['exit_code'], expected)
                resume.assert_called_once_with(Path('completed-attempt'), config=None, limit=2)

    def test_invalid_or_unavailable_ledger_is_explicit_failure(self):
        code, report, _ = self.invoke(error=ValueError('No durable ledger'))
        self.assertEqual(code, 1)
        self.assertEqual(report['status'], 'FAILED')
        self.assertEqual(report['errors'], ['No durable ledger'])

    def test_optional_report_never_overwrites_existing_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'resume.json'
            result = {'conversion': {'statuses': {}, 'ledger_counts': {}}}
            code, report, _ = self.invoke(result, extra=('--json', str(path)))
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')), report)
            original = path.read_bytes()
            code, report, _ = self.invoke(result, extra=('--json', str(path)))
            self.assertEqual(code, 1)
            self.assertEqual(report['status'], 'FAILED')
            self.assertEqual(path.read_bytes(), original)
