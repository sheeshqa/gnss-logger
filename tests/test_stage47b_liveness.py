"""Source silence is measured before post-stop drain/close delays, offline."""
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest

from test_stage2_record import Clock, ScriptReader, USB, stream
from gnss_logger.recording.contracts import DeviceBinding, RecordSettings
from gnss_logger.recording.controller import RecordController


class SourceEndLivenessTests(unittest.TestCase):
    def record(self, *, silence=0, drain_delay=0, close_delay=0, expected_hz=1):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        clock, reader_done = Clock(), Event()
        original = stream()
        steps = [(0.1, original)]
        if silence:
            steps.append((0.1 + silence, b''))

        class Reader(ScriptReader):
            def close(self):
                clock.value += close_delay
                super().close()
                reader_done.set()

        class Controller(RecordController):
            def _process(self, chunk):
                if not reader_done.wait(5):
                    raise TimeoutError('Synthetic producer did not finish')
                clock.value += drain_delay
                super()._process(chunk)

        root = Path(temporary.name)
        controller = Controller(reader_factory=lambda settings, connection:
            Reader(connection, steps, clock), clock=clock)
        settings = RecordSettings(root, 'COM_TEST', DeviceBinding('ZED-F9P',
            USB['vid'], USB['pid'], usb_location=USB['usb_location']), 1000,
            expected_hz=expected_hz)
        report = controller.run(settings)
        manifest = json.loads((controller.directory / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(Path(manifest['artifacts'][0]['path']).read_bytes(), original)
        self.assertEqual(report['accounting']['unarchived'], 0)
        return report, manifest

    def test_slow_post_stop_drain_does_not_make_fresh_source_stale(self):
        report, manifest = self.record(drain_delay=12)
        self.assertEqual(manifest['exit_code'], 0, report)
        self.assertEqual(report['registration'], 'STOPPED_COMPLETE')
        live = report['extensions']['gnss_logger.diagnostics']['live_arrival']
        self.assertEqual(live['rawx_age_s'], 0)
        self.assertEqual(live['age_basis'], 'source_end_before_close_and_drain')
        self.assertAlmostEqual(live['finalization_delay_s'], 12)

    def test_real_silence_before_source_end_is_still_an_error(self):
        report, manifest = self.record(silence=10, drain_delay=12)
        self.assertEqual(manifest['exit_code'], 1)
        self.assertEqual(report['registration'], 'PARTIAL')
        live = report['extensions']['gnss_logger.diagnostics']['live_arrival']
        self.assertEqual(live['rawx_age_s'], 10)
        self.assertTrue(live['rawx_stale'])
        self.assertAlmostEqual(live['finalization_delay_s'], 12)

    def test_slow_reader_close_is_not_source_silence(self):
        report, manifest = self.record(close_delay=20)
        self.assertEqual(manifest['exit_code'], 0, report)
        live = report['extensions']['gnss_logger.diagnostics']['live_arrival']
        self.assertEqual(live['rawx_age_s'], 0)
        self.assertAlmostEqual(live['finalization_delay_s'], 20)

    def test_expected_rate_does_not_reintroduce_drain_staleness(self):
        for expected in (.001, 7, 1000):
            with self.subTest(expected=expected):
                report, manifest = self.record(drain_delay=12, expected_hz=expected)
                self.assertEqual(manifest['exit_code'], 0, report)
                self.assertEqual(report['registration'], 'STOPPED_COMPLETE')
