"""Manual archive admission beside a live GUI recording; synthetic I/O only."""
import json
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import patch

import test_stage44_integration as gui_fixtures
import test_stage23_projection as projection_fixtures
import test_stage2_record as recording_fixtures
from gnss_logger.conversion import engine
from gnss_logger.recording.contracts import DeviceBinding, RecordSettings
from gnss_logger.recording.controller import RecordController
from gnss_logger.session import file_fingerprint


@unittest.skipUnless(gui_fixtures.HAS_QT, 'Optional GUI extra is not installed')
class Stage47eGuiTests(unittest.TestCase):
    # Borrow lifecycle helpers without inheriting or collecting their test cases.
    setUpClass = classmethod(gui_fixtures.IntegrationTests.setUpClass.__func__)
    setUp = gui_fixtures.IntegrationTests.setUp
    tearDown = gui_fixtures.IntegrationTests.tearDown
    wait = gui_fixtures.IntegrationTests.wait

    def _previous_archive(self):
        clock = recording_fixtures.Clock()
        steps = projection_fixtures.ProjectionTests().midnight()
        usb = recording_fixtures.USB
        settings = RecordSettings(
            self.root/'runs', 'COM_TEST',
            DeviceBinding('ZED-F9P', usb['vid'], usb['pid'],
                          usb_location=usb['usb_location']),
            8, daily_root=self.root/'daily-recording')
        controller = RecordController(
            reader_factory=lambda value, connection: recording_fixtures.ScriptReader(
                connection, steps, clock),
            clock=clock, sync_interval=.01, identity_timeout=1000)
        controller.run(settings)
        manifest = json.loads((controller.directory/'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['exit_code'], 0, manifest)
        self.assertEqual(manifest['integrity'], 'VERIFIED')
        primary = next(row for row in manifest['artifacts'] if row['kind'] == 'PRIMARY')
        self.assertEqual(primary['state'], 'CLOSED_COMPLETE')
        archive = Path(primary['path'])
        self.assertEqual(file_fingerprint(archive),
                         dict(bytes=primary['bytes'], sha256=primary['sha256']))
        return archive

    def _start_window_recording(self):
        window = gui_fixtures.MainWindow(
            gui_fixtures.MockReceiverBackend(interval=.01), operational=True,
            conversion_backend=self.backend)
        self.owners.append(window)
        self.wait(lambda: not window.conversion_coordinator.busy)
        recording = window.coordinator
        recording.refresh_devices()
        self.wait(lambda: not recording.busy)
        recording.identify(seconds=1)
        self.wait(lambda: not recording.busy)
        page = window.recording
        page.output.setText(str(self.root/'runs'))
        page.daily_root.setText(str(self.root/'daily-recording'))
        page.daily_enabled.setChecked(True)
        page.user_root.clear()
        page.auto_configured.setChecked(False)
        page.auto_enabled.setChecked(False)
        page.duration_unit.setCurrentIndex(page.duration_unit.findData(None))
        # Deliberately different metadata settings exercise the GUI's additional
        # recording_roots context rather than accidental default-root discovery.
        window.conversion.runs_root.setText(str(self.root/'conversion-metadata'))
        window.conversion.scenario.setCurrentIndex(window.conversion.scenario.findData('success'))
        window._start_recording()
        self.wait(lambda: recording._handle is not None and
                  self._counts(recording._handle)[1] >= 2)
        handle = recording._handle
        self.assertIsNone(handle.settings.user_root)
        self.assertEqual(handle.settings.output.resolve(), (self.root/'runs').resolve())
        self.assertFalse((handle.controller.directory/'manifest.json').exists())
        return window, handle

    def _counts(self, handle):
        report = handle.snapshot()['recording']
        return (report['accounting']['received'],
                report['extensions']['gnss_logger.diagnostics']['RAWX']['epochs'])

    def _assert_recording_advances(self, window, handle, before):
        self.wait(lambda: all(now > old for now, old in zip(self._counts(handle), before)))
        self.assertIs(window.coordinator._handle, handle)
        self.assertTrue(window.coordinator.busy)
        self.assertFalse(handle.snapshot()['stop_requested'])
        self.assertFalse((handle.controller.directory/'manifest.json').exists())

    def _select_file(self, window, path):
        page = window.conversion
        page.source_kind.setCurrentIndex(page.source_kind.findData('file'))
        page.source.setText(str(path))

    def _gated_invoke(self, entered, release):
        original = self.backend.invoke

        def invoke(args, cwd, timeout, cancel=None, **options):
            if args[-1] == 'input.ubx':
                entered.set()
                while not release.wait(.01):
                    engine.check_cancel(cancel)
                engine.check_cancel(cancel)
            return original(args, cwd, timeout, cancel, **options)

        return invoke

    def test_proven_previous_archive_converts_while_shared_root_recording_advances(self):
        with patch('serial.Serial', side_effect=AssertionError('physical COM open')):
            archive = self._previous_archive()
            saved = file_fingerprint(archive)
            window, handle = self._start_window_recording()
            self.assertTrue(archive.is_relative_to(handle.settings.output))
            self._select_file(window, archive)
            entered, release = Event(), Event()
            try:
                with patch.object(self.backend, 'invoke', side_effect=self._gated_invoke(entered, release)), \
                        patch.object(self.backend, 'create_job', wraps=self.backend.create_job) as create:
                    window._run_conversion()
                    self.assertTrue(window.conversion_coordinator.busy)
                    self.wait(entered.is_set)
                    request = create.call_args.args[0]
                    self.assertIsInstance(request.recording_roots, tuple)
                    self.assertIn(handle.settings.output.resolve(), request.recording_roots)
                    self.assertIn(handle.settings.daily_root.resolve(), request.protected_roots)
                    self._assert_recording_advances(window, handle, self._counts(handle))
                    release.set()
                    self.wait(lambda: not window.conversion_coordinator.busy)
            finally:
                release.set()
            report = window.conversion_coordinator.result
            self.assertEqual(report['exit_code'], 0, report)
            self.assertIn(report['status'], ('SUCCESS', 'SUCCESS_WITH_WARNINGS'))
            self.assertEqual(report['source_eligibility'][0]['basis'], 'CLOSED_COMPLETE')
            self.assertEqual(report['selected_inputs'], [str(archive)])
            self.assertTrue(report['segments'][0]['published_outputs'])
            for path in report['segments'][0]['published_outputs'].values():
                self.assertTrue(Path(path).is_file())
            self.assertEqual(file_fingerprint(archive), saved)
            self._assert_recording_advances(window, handle, self._counts(handle))
            self.assertTrue(window.delivery_on_ui_thread)

    def test_cancel_manual_archive_conversion_does_not_stop_shared_root_recording(self):
        with patch('serial.Serial', side_effect=AssertionError('physical COM open')):
            archive = self._previous_archive()
            saved = file_fingerprint(archive)
            window, handle = self._start_window_recording()
            self._select_file(window, archive)
            entered, release = Event(), Event()
            try:
                with patch.object(self.backend, 'invoke', side_effect=self._gated_invoke(entered, release)):
                    window._run_conversion()
                    self.assertTrue(window.conversion_coordinator.busy)
                    self.wait(entered.is_set)
                    self._assert_recording_advances(window, handle, self._counts(handle))
                    before = self._counts(handle)
                    self.assertTrue(window.conversion_coordinator.cancel())
                    self.wait(lambda: not window.conversion_coordinator.busy)
                    self._assert_recording_advances(window, handle, before)
            finally:
                release.set()
            report = window.conversion_coordinator.result
            self.assertEqual(report['status'], 'INTERRUPTED', report)
            self.assertEqual(report['exit_code'], 130)
            self.assertEqual(report['segments'][0]['published_outputs'], {})
            self.assertEqual(file_fingerprint(archive), saved)
            self.assertFalse(list(self.root.rglob('.convbin-*')))

    def test_active_and_unregistered_neighbors_fail_async_without_invoke_or_stop(self):
        with patch('serial.Serial', side_effect=AssertionError('physical COM open')):
            archive = self._previous_archive()
            window, handle = self._start_window_recording()
            primary = handle.controller.directory/'primary'
            parts = list(primary.glob('*.ubx.part'))
            self.assertEqual(len(parts), 1)
            neighbor = primary/'unregistered.ubx'
            neighbor.write_bytes(archive.read_bytes())
            for kind, source in (('file', neighbor), ('directory', primary)):
                with self.subTest(kind=kind):
                    page = window.conversion
                    page.source_kind.setCurrentIndex(page.source_kind.findData(kind))
                    page.source.setText(str(source))
                    before = self._counts(handle)
                    with patch.object(self.backend, 'invoke', side_effect=AssertionError('unsafe invoke')) as invoke, \
                            patch.object(self.backend, 'create_job', wraps=self.backend.create_job) as create:
                        window._run_conversion()
                        self.assertTrue(window.conversion_coordinator.busy)
                        self.assertEqual(create.call_count, 1)
                        self.wait(lambda: not window.conversion_coordinator.busy)
                        invoke.assert_not_called()
                    report = window.conversion_coordinator.result
                    self.assertIsNotNone(report)
                    self.assertEqual(report['status'], 'FAILED', report)
                    self.assertEqual(report['exit_code'], 1)
                    unsafe = {row['path'] for row in report['unsafe_inputs']}
                    if kind == 'directory':
                        self.assertEqual(unsafe, {str(parts[0]), str(neighbor)})
                    else:
                        self.assertEqual(unsafe, {str(neighbor)})
                    self.assertTrue(report['segments'])
                    self.assertEqual({segment['source']['path'] for segment in report['segments']}, unsafe)
                    for segment in report['segments']:
                        self.assertEqual(segment['status'], 'FAILED', segment)
                        self.assertFalse(segment.get('published_outputs'), segment)
                        self.assertTrue(segment['errors'], segment)
                    self.assertEqual(report['summary'], {'FAILED': len(report['segments'])})
                    self._assert_recording_advances(window, handle, before)
            self.assertTrue(neighbor.is_file())
