"""Real recording/Auto integration with synthetic receiver and converter only."""
from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path
import struct
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from test_stage2_record import Clock, ScriptReader, USB, identity
from test_stage23_time import START, raw
from test_stage31_conversion import obs_text, nav_text
from gnss_logger.application.auto_resume import resume_auto
from gnss_logger.application.recording import RecordingHandle
from gnss_logger.conversion.worker import SegmentWorker
from gnss_logger.device.ubx import UBXParser, packet
from gnss_logger.gui.conversions import MockConversionBackend
from gnss_logger.mock import synthetic_nav
from gnss_logger.recording.contracts import DeviceBinding, RecordSettings
from gnss_logger.recording.controller import RecordController
from gnss_logger.recording.layout import SessionLayout
from gnss_logger.recording.storage import PrimaryJournal
from gnss_logger.session import file_fingerprint


class IntegrationTests(unittest.TestCase):
    def exercise(self, policy, mode='live', enabled=True):
        temporary = tempfile.TemporaryDirectory(prefix='stage47c-integration-')
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        clock = Clock()
        steps = [(0, identity())] + [(i + 1, packet(*raw(
            START + timedelta(seconds=i), flags=3 if i == 2 else 1)) + synthetic_nav())
            for i in range(5)]
        readers = []
        done_reset, moved, release = Event(), Event(), Event()
        class Reader(ScriptReader):
            pass
        def factory(settings, connection):
            reader = Reader(connection, steps, clock)
            readers.append(reader)
            return reader
        controller = RecordController(reader_factory=factory, clock=clock,
                                      identity_timeout=1000, sync_interval=.01)
        settings = RecordSettings(root/'runs', 'COM_TEST',
            DeviceBinding('ZED-F9P', USB['vid'], USB['pid'], usb_location=USB['usb_location']),
            1000, daily_root=root/'data',
            user_root=None if mode.startswith('legacy') else root/'data/recordings')
        backend = MockConversionBackend(root)
        profile = replace(backend.load_settings(), allow_obs_without_nav=True)
        reports = []
        live_snapshots = []
        original_execute = backend.execute
        def execute(request, sources=None, **kwargs):
            source = sources[0]
            row = json.loads((controller.directory/'artifacts'/
                              (source.artifact_id+'.json')).read_text())
            reset = row['kind'] == 'UNDATED' and row['generation'] == 1
            if reset and mode in ('race', 'legacy_race'):
                if not moved.wait(15):
                    raise RuntimeError('PRIMARY publication gate timed out')
                self.assertFalse((controller.directory/'manifest.json').exists())
            try:
                result = original_execute(request, sources, **kwargs)
                reports.append((row, result))
                return result
            finally:
                if reset:
                    done_reset.set()
                    release.set()
        def worker_factory(config=None, receiver_model=None, settings=None, **kwargs):
            return SegmentWorker(config, receiver_model=receiver_model, settings=settings,
                                 execute_call=execute, **kwargs)
        original_invoke = MockConversionBackend.invoke
        def invoke(instance, args, cwd, timeout, cancel=None, *, scenario=None):
            if args[-1] != 'input.ubx':
                return original_invoke(instance, args, cwd, timeout, cancel, scenario=scenario)
            frames = UBXParser().feed((Path(cwd)/'input.ubx').read_bytes())
            epochs = []
            reset = False
            for cls, msg, body in frames:
                if (cls, msg) == (2, 0x15):
                    tow, week = struct.unpack_from('<dH', body)
                    stamp = datetime(1980, 1, 6) + timedelta(weeks=week, seconds=tow)
                    epochs.append(stamp)
                    reset |= bool(body[12] & 2)
            text = obs_text().split('>')[0]
            observation = obs_text().split('>')[1].splitlines()[1]
            for stamp in epochs:
                seconds = stamp.second + stamp.microsecond / 1e6
                text += (f'> {stamp.year:04d} {stamp.month:02d} {stamp.day:02d} '
                         f'{stamp.hour:02d} {stamp.minute:02d} {seconds:010.7f}  0  1\n'
                         + observation + '\n')
            (Path(cwd)/'output.obs').write_text(text, encoding='ascii')
            if not reset:
                (Path(cwd)/'output.nav').write_text(nav_text(), encoding='ascii')
            return dict(returncode=0, timed_out=False, stdout='', stderr='')
        original_publish = SessionLayout.publish_primary
        original_submit = SegmentWorker.submit
        def submit(worker, artifact):
            admitted = original_submit(worker, artifact)
            if mode in ('live', 'legacy_live') and artifact['kind'] == 'UNDATED' and artifact['generation'] == 1:
                if not done_reset.wait(15):
                    raise RuntimeError('reset conversion did not finish while recording')
                # The worker may finish its ledger append just after execute returns.
                # finish() is not called here: this snapshot is genuinely live.
                live_snapshots.append(worker.snapshot())
            return admitted
        def publish(layout, artifact):
            result = original_publish(layout, artifact)
            if mode == 'race':
                moved.set()
                if not release.wait(15):
                    raise RuntimeError('reset conversion did not finish in publication window')
            return result
        original_close = PrimaryJournal.close
        def close(journal, reason):
            result = original_close(journal, reason)
            if mode == 'legacy_race':
                moved.set()
                if not release.wait(15):
                    raise RuntimeError('reset conversion did not finish after legacy rename')
            return result
        handle = RecordingHandle(settings, controller=controller, conversion_settings=profile,
                                 worker_factory=worker_factory, auto_reset_obs_without_nav=policy)
        handle.set_auto_conversion(enabled)
        try:
            with patch.object(MockConversionBackend, 'invoke', invoke), patch.object(SessionLayout, 'publish_primary', publish), patch.object(PrimaryJournal, 'close', close), patch.object(SegmentWorker, 'submit', submit):
                handle.start()
                report = handle.result(wait=True, timeout=40)
                self.assertIsNotNone(report, 'recording did not complete')
                rows = [json.loads(p.read_text()) for p in (controller.directory/'artifacts').glob('*.json')
                        if not p.name.endswith(('.open.json', '.failed.json'))]
                fingerprints = {r['path']: file_fingerprint(Path(r['path'])) for r in rows}
                if not enabled:
                    resume = resume_auto(controller.directory, settings=profile, execute_call=execute,
                                         auto_reset_obs_without_nav=policy)
                    again = resume_auto(controller.directory, settings=profile, execute_call=execute,
                                        auto_reset_obs_without_nav=policy)
                else:
                    resume = again = None
        finally:
            done_reset.set(); moved.set(); release.set()
            handle.shutdown(wait=True, timeout=40)
        manifest = json.loads((controller.directory/'manifest.json').read_text())
        primary = Path(manifest['artifacts'][0]['path'])
        self.assertEqual(primary.read_bytes(), readers[0].returned)
        self.assertTrue(readers[0].closed)
        self.assertTrue(profile.allow_obs_without_nav)
        self.assertEqual(fingerprints, {r['path']: file_fingerprint(Path(r['path'])) for r in rows})
        return report, reports, resume, again, live_snapshots

    def test_live_policy_and_strict_default(self):
        for policy in (False, True):
            with self.subTest(policy=policy):
                report, reports, _, _, live = self.exercise(policy)
                summary = report['extensions']['gnss_logger.conversion']
                self.assertEqual(summary['ledger_stats']['epochs']['rawx_epochs'], 5)
                self.assertEqual(summary['ledger_stats']['epochs']['validated_obs_epochs'], 5)
                self.assertEqual(summary['ledger_stats']['epochs']['published_obs_epochs'], 5 if policy else 4)
                self.assertTrue(live)
                reset = next(result for row, result in reports if row['kind'] == 'UNDATED' and row['generation'] == 1)
                self.assertEqual(reset['status'], 'OBS_ONLY_INCOMPLETE_NAVIGATION' if policy else 'INCOMPLETE_NAVIGATION', reset)
                if policy:
                    self.assertEqual(reset['exit_code'], 3)
                    self.assertEqual(reset['segments'][0]['reset_policy']['evidence']['authority'], 'live')
                    self.assertTrue(summary['obs_only_incomplete'])

    def test_terminal_resume_is_idempotent(self):
        report, reports, resume, again, _ = self.exercise(True, mode='terminal', enabled=False)
        self.assertGreater(resume['admission']['admitted'], 0)
        self.assertEqual(again['admission']['admitted'], 0)
        stats = resume['conversion']['ledger_stats']
        self.assertEqual(stats, again['conversion']['ledger_stats'])
        self.assertEqual(stats['epochs'], dict(rawx_epochs=5, validated_obs_epochs=5, published_obs_epochs=5))
        self.assertTrue(resume['conversion']['obs_only_incomplete'])
        reset = next(result for row, result in reports if row['kind'] == 'UNDATED' and row['generation'] == 1)
        self.assertEqual(reset['segments'][0]['reset_policy']['evidence']['authority'], 'terminal')

    def test_primary_moved_before_manifest_does_not_lose_policy(self):
        for mode in ('race', 'legacy_race'):
            with self.subTest(mode=mode):
                report, reports, _, _, _ = self.exercise(True, mode=mode)
                reset = next(result for row, result in reports if row['kind'] == 'UNDATED' and row['generation'] == 1)
                self.assertEqual(reset['status'], 'OBS_ONLY_INCOMPLETE_NAVIGATION', reset)
                self.assertEqual(report['extensions']['gnss_logger.conversion']['ledger_stats']['epochs']['published_obs_epochs'], 5)

    def test_legacy_live_range_index_is_available_at_callback(self):
        report, reports, _, _, _ = self.exercise(True, mode='legacy_live')
        reset = next(result for row, result in reports if row['kind'] == 'UNDATED' and row['generation'] == 1)
        self.assertEqual(reset['status'], 'OBS_ONLY_INCOMPLETE_NAVIGATION', reset)
        self.assertEqual(reset['segments'][0]['reset_policy']['evidence']['authority'], 'live')
