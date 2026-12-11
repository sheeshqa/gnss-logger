"""New layout across recording, Auto, conversion, and history; no hardware."""
from datetime import timedelta
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_stage2_record import Clock, ScriptReader, USB, identity
from test_stage23_time import START
from gnss_logger.application.history import HistoryService
from gnss_logger.application.recording import run_recording
from gnss_logger.conversion.service import ConversionRequest
from gnss_logger.conversion.service import execute
from gnss_logger.gui.conversions import MockConversionBackend
from gnss_logger.mock import synthetic_epoch, synthetic_nav
from gnss_logger.recording.contracts import DeviceBinding, RecordSettings
from gnss_logger.recording.controller import RecordController
from gnss_logger.session import file_fingerprint


class LayoutIntegrationTests(unittest.TestCase):
    def test_record_auto_history_and_repeat_share_owned_namespace(self):
        self._record_auto_history_and_repeat()

    def test_custom_metadata_root_auto_keeps_owned_namespace(self):
        self._record_auto_history_and_repeat(custom_metadata=True)

    def test_metadata_root_override_does_not_change_loaded_profile(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            profile = MockConversionBackend(root).load_settings()
            with self.assertRaises(ValueError):
                MockConversionBackend(root).execute(ConversionRequest(runs_root=root.parent), sources=[])
            for supplied_settings in (profile, None):
                with self.subTest(settings_supplied=supplied_settings is not None), patch(
                        'gnss_logger.conversion.service.load', return_value=profile):
                    result = execute(ConversionRequest(runs_root=root / 'custom_metadata'),
                                     sources=[], settings=supplied_settings)
                    self.assertEqual(result['settings']['runs_root'], str(root / 'custom_metadata'))
                    self.assertEqual(profile.runs_root, root / 'runs')

    def test_live_auto_retries_transient_windows_manifest_access_denial(self):
        original = Path.read_text
        injected = []

        def transient(path, *args, **kwargs):
            if (path.name == 'manifest.json' and 'attempts' in path.parts and not injected):
                injected.append(path)
                error = PermissionError('synthetic Windows sharing violation')
                error.winerror = 5
                raise error
            return original(path, *args, **kwargs)

        with patch.object(Path, 'read_text', transient):
            self._record_auto_history_and_repeat()
        self.assertEqual(len(injected), 1)

    def _record_auto_history_and_repeat(self, custom_metadata=False):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            clock = Clock()
            steps = [(0.0, identity())] + [
                (i + 1, synthetic_epoch(START + timedelta(seconds=i)) + synthetic_nav())
                for i in range(4)]
            readers = []

            def reader(settings, connection):
                source = ScriptReader(connection, steps, clock)
                readers.append(source)
                return source

            settings = RecordSettings(root / ('custom_metadata' if custom_metadata else 'runs'), 'COM_TEST',
                DeviceBinding('ZED-F9P', USB['vid'], USB['pid'],
                              usb_location=USB['usb_location']),
                1000, station='MOCK', daily_root=root / 'data',
                user_root=root / 'data' / 'recordings')
            controller = RecordController(reader_factory=reader, clock=clock,
                sync_interval=.01, identity_timeout=1000)
            backend = MockConversionBackend(root)
            conversion_settings = backend.load_settings()
            worker = backend.worker_factory(settings=conversion_settings)
            report = run_recording(settings, controller=controller, worker=worker)
            self.assertEqual(conversion_settings.runs_root, root / 'runs')
            self.assertEqual(report['accounting']['unarchived'], 0)
            manifest = json.loads((controller.directory / 'manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['exit_code'], 0, report)
            self.assertEqual(manifest['artifacts'][0]['state'], 'CLOSED_COMPLETE', report)
            primary = Path(manifest['artifacts'][0]['path'])
            self.assertEqual(primary.read_bytes(), readers[0].returned)
            self.assertIn('_primary_p001.ubx', primary.name)
            self.assertTrue(primary.is_relative_to(settings.user_root))
            self.assertFalse(list((controller.directory / 'primary').glob('*.ubx')))
            layout = json.loads((controller.directory / 'layout.json').read_text(encoding='utf-8'))
            session = Path(layout['session_directory'])
            self.assertIn('ZED-F9P', session.parts)
            auto_reports = list(conversion_settings.output_root.rglob('operation.json'))
            self.assertTrue(auto_reports)
            for path in auto_reports:
                result = json.loads(path.read_text(encoding='utf-8'))
                self.assertEqual(result['errors'], [], result)
                self.assertNotIn('external', path.relative_to(conversion_settings.output_root).parts)
                self.assertTrue(path.parent.name.startswith('convert_'))
                self.assertNotIn('conversion-', path.parent.name)
            history = HistoryService([settings.output], [conversion_settings.output_root])
            sessions = history.list_sessions()
            self.assertEqual(len(sessions), 1)
            self.assertEqual(sessions[0]['run_id'], controller.run_id)
            self.assertTrue(sessions[0]['ubx_files'])
            before = file_fingerprint(primary)
            repeat = backend.execute(ConversionRequest(input=primary,
                output=conversion_settings.output_root, human_names=True),
                settings=replace(conversion_settings, runs_root=settings.output))
            self.assertIn(repeat['status'], ('SUCCESS', 'SUCCESS_WITH_WARNINGS'))
            self.assertEqual(repeat['segments'][0]['source']['naming']['role'], 'PRIMARY')
            self.assertNotIn('external', Path(repeat['report_path']).relative_to(
                conversion_settings.output_root).parts)
            self.assertEqual(file_fingerprint(primary), before)
            self.assertNotIn(Path(repeat['report_path']), auto_reports)
            self.assertTrue(all(Path(path).stem == primary.stem
                                for path in repeat['segments'][0]['published_outputs'].values()))


if __name__ == '__main__':
    unittest.main()
