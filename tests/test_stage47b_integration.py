"""Recording/Auto recovery integration, synthetic inputs only; no native converter."""
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_stage2_record import Clock, ScriptReader, USB, identity
from gnss_logger.application.recording import run_recording
from gnss_logger.application.auto_resume import resume_auto
from gnss_logger.gui.conversions import MockConversionBackend
from gnss_logger.mock import synthetic_epoch, synthetic_nav
from gnss_logger.recording.contracts import DeviceBinding, RecordSettings
from gnss_logger.recording.controller import RecordController
from gnss_logger.session import file_fingerprint


def record(root, *, enabled=True, hz=.001, admission_error=False,
           scenario='success', finish_error=False):
    clock = Clock()
    # Keep one UTC day; midnight is covered by the dedicated projection tests.
    from datetime import datetime, timezone
    start = datetime(2026, 10, 28, 12, tzinfo=timezone.utc)
    steps = [(0, identity())] + [(i + 1, synthetic_epoch(start + timedelta(seconds=i))
                                   + synthetic_nav()) for i in range(8)]
    readers = []
    def factory(settings, connection):
        value = ScriptReader(connection, steps, clock)
        readers.append(value)
        return value
    controller = RecordController(reader_factory=factory, clock=clock,
                                  identity_timeout=1000, sync_interval=.01)
    settings = RecordSettings(root / 'runs', 'COM_TEST',
        DeviceBinding('ZED-F9P', USB['vid'], USB['pid'], usb_location=USB['usb_location']),
        1000, daily_root=root / 'data', user_root=root / 'data/recordings', expected_hz=hz)
    backend = MockConversionBackend(root)
    backend.scenario = scenario
    profile = backend.load_settings()
    worker = backend.worker_factory(settings=profile)
    worker.set_enabled(enabled)
    if finish_error:
        original_finish = worker.finish

        def finish():
            original_finish()
            raise RuntimeError('injected ledger background failure')

        with patch.object(worker, 'finish', side_effect=finish):
            report = run_recording(settings, controller=controller, worker=worker)
    elif admission_error:
        error = (admission_error if isinstance(admission_error, Exception)
                 else OSError('injected ledger unavailable'))
        with patch.object(worker, 'configure_ledger', side_effect=error):
            report = run_recording(settings, controller=controller, worker=worker)
    else:
        report = run_recording(settings, controller=controller, worker=worker)
    manifest = json.loads((controller.directory / 'manifest.json').read_text(encoding='utf-8'))
    primary = Path(manifest['artifacts'][0]['path'])
    if primary.read_bytes() != readers[0].returned:
        raise AssertionError('Primary changed')
    return controller, report, backend, profile, manifest


class AutoRecoveryIntegrationTests(unittest.TestCase):
    def test_owned_closed_auto_converter_failure_preserves_complete_recording(self):
        with tempfile.TemporaryDirectory() as temporary:
            controller, report, _, _, manifest = record(Path(temporary), scenario='failed')
            self.assertEqual(manifest['exit_code'], 0, report)
            self.assertEqual(report['registration'], 'STOPPED_COMPLETE')
            self.assertEqual(report['accounting']['unarchived'], 0)
            automatic = report['extensions']['gnss_logger.conversion']
            self.assertGreater(automatic['statuses'].get('FAILED', 0), 0)
            self.assertEqual(automatic['statuses'].get('ADMISSION_FAILED', 0), 0)
            self.assertEqual(automatic['ledger_counts']['completed'], 2)
            events = [json.loads(line) for line in Path(automatic['ledger_path']).read_text(
                encoding='utf-8').splitlines()]
            failures = [row for row in events if row['state'] == 'completed'
                        and row['outcome'] == 'FAILED']
            self.assertTrue(failures)
            for row in failures:
                artifact = row['artifact']
                closed = json.loads((controller.directory / 'artifacts' /
                    (artifact['artifact_id'] + '.json')).read_text(encoding='utf-8'))
                self.assertEqual(closed['path'], artifact['path'])
                self.assertEqual(file_fingerprint(Path(artifact['path']))['sha256'],
                                 artifact['sha256'])
            summary = json.loads(Path(automatic['summary_path']).read_text(encoding='utf-8'))
            self.assertEqual(summary['statuses'], automatic['statuses'])

    def test_background_ledger_finish_failure_preserves_recording_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            _, report, _, _, manifest = record(Path(temporary), finish_error=True)
            self.assertEqual(manifest['exit_code'], 0)
            self.assertEqual(report['registration'], 'STOPPED_COMPLETE')
            self.assertEqual(report['accounting']['unarchived'], 0)
            automatic = report['extensions']['gnss_logger.conversion']
            self.assertGreaterEqual(automatic['statuses']['AUTO_FAILED'], 1)
            self.assertIn('injected ledger background failure', automatic['last_error'])
            self.assertIn('injected ledger background failure', automatic['finalization_error'])
            summary = json.loads(Path(automatic['summary_path']).read_text(encoding='utf-8'))
            self.assertEqual(summary['statuses'], automatic['statuses'])
            self.assertEqual(summary['finalization_error'], automatic['finalization_error'])

    def test_admission_runtime_error_does_not_lose_primary(self):
        with tempfile.TemporaryDirectory() as temporary:
            _, report, _, _, manifest = record(Path(temporary),
                admission_error=RuntimeError('injected ledger unavailable'))
            self.assertEqual(manifest['exit_code'], 0)
            self.assertEqual(report['registration'], 'STOPPED_COMPLETE')
            self.assertEqual(report['accounting']['unarchived'], 0)
            automatic = report['extensions']['gnss_logger.conversion']
            self.assertGreaterEqual(automatic['statuses']['ADMISSION_FAILED'], 1)
            self.assertIn('injected ledger unavailable', automatic['last_error'])
            self.assertIsNone(automatic['ledger_path'])

    def test_rate_mismatch_does_not_create_auto_storm(self):
        with tempfile.TemporaryDirectory() as temporary:
            controller, report, _, _, manifest = record(Path(temporary))
            self.assertEqual(manifest['exit_code'], 0, report)
            self.assertEqual(controller.projection.time.generation, 0)
            automatic = report['extensions']['gnss_logger.conversion']
            self.assertTrue(Path(automatic['ledger_path']).is_file())
            self.assertEqual(automatic['ledger_counts']['completed'], 2)
            self.assertEqual(automatic['deferred'], 0)
            self.assertEqual(report['accounting']['unarchived'], 0)

    def test_disabled_work_requires_explicit_resume_and_profile_is_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            controller, report, backend, profile, _ = record(Path(temporary), enabled=False)
            automatic = report['extensions']['gnss_logger.conversion']
            self.assertEqual(automatic['ledger_counts']['disabled'], 2)
            artifacts = [json.loads(p.read_text(encoding='utf-8')) for p in
                         (controller.directory / 'artifacts').glob('*.json')
                         if '.open.' not in p.name and '.failed.' not in p.name]
            before = {row['path']: file_fingerprint(Path(row['path'])) for row in artifacts}
            result = resume_auto(controller.directory, settings=profile, execute_call=backend.execute)
            self.assertEqual(result['admission']['admitted'], 2)
            self.assertEqual(result['conversion']['ledger_counts']['completed'], 2)
            self.assertEqual(profile.runs_root, Path(temporary) / 'runs')
            self.assertEqual(before, {path: file_fingerprint(Path(path)) for path in before})
            again = resume_auto(controller.directory, settings=profile, execute_call=backend.execute)
            self.assertEqual(again['admission']['admitted'], 0)

    def test_changed_source_is_rejected_before_conversion(self):
        with tempfile.TemporaryDirectory() as temporary:
            controller, _, _, profile, _ = record(Path(temporary), enabled=False)
            closed = [json.loads(p.read_text(encoding='utf-8')) for p in
                      (controller.directory / 'artifacts').glob('*.json')
                      if '.open.' not in p.name and '.failed.' not in p.name]
            self.assertTrue(closed)
            # Resume follows ledger order, while artifact filenames contain
            # random IDs. Change every source so no intact predecessor runs.
            for artifact in closed:
                with Path(artifact['path']).open('ab') as stream:
                    stream.write(b'changed test artifact')
            with patch('gnss_logger.conversion.service.execute') as execute:
                with self.assertRaises((ValueError, RuntimeError)):
                    resume_auto(controller.directory, settings=profile, execute_call=execute)
                execute.assert_not_called()

    def test_admission_storage_error_does_not_lose_primary(self):
        with tempfile.TemporaryDirectory() as temporary:
            _, report, _, _, manifest = record(Path(temporary), admission_error=True)
            self.assertEqual(manifest['exit_code'], 0)
            self.assertEqual(report['accounting']['unarchived'], 0)
            automatic = report['extensions']['gnss_logger.conversion']
            self.assertGreater(automatic['statuses']['ADMISSION_FAILED'], 0)
            self.assertIn('ledger unavailable', automatic['last_error'])
            self.assertIsNone(automatic['ledger_path'])

    def test_bad_limit_is_rejected_before_touching_attempt(self):
        for limit in (0, 33, True, float('nan')):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                resume_auto(Path('does-not-exist'), limit=limit)
