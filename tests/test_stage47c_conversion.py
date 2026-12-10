"""Reset-only publication contracts using synthetic capture and a fake converter."""
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import patch

import test_stage31_conversion as fixtures
import test_stage23_projection as projection_fixtures
from test_stage23_time import START, raw
from test_stage2_record import identity, Clock, ScriptReader, USB
from gnss_logger.conversion.config import load
from gnss_logger.conversion.selection import Source
from gnss_logger.conversion.service import ConversionRequest, execute
from gnss_logger.conversion.engine import convert, stage_report, snapshot
from gnss_logger.conversion.reset_policy import verify_obs
from gnss_logger.conversion.rinex import observations
from gnss_logger.recording.contracts import RecordSettings, DeviceBinding
from gnss_logger.recording.controller import RecordController
from gnss_logger.device.ubx import packet
from gnss_logger.mock import synthetic_nav


class ResetConversionTests(unittest.TestCase):
    setUp = fixtures.ConversionTests.setUp

    def owned(self, flags=3, extra=b'', leap=18):
        steps = [(0, identity()), (1, packet(*raw(flags=flags, leap=leap))+synthetic_nav()+extra)]
        controller, _, _, _, _ = projection_fixtures.ProjectionTests().run_record(steps=steps, root=self.root)
        rows = [json.loads(p.read_text()) for p in controller.projection.artifact_directory.glob('*.json')
                if not p.name.endswith(('.open.json', '.failed.json'))]
        row = next(r for r in rows if r['generation'] == 1)
        self.metadata = controller.projection.artifact_directory/(row['artifact_id']+'.json')
        self.attempt = controller.directory
        self.nav = None
        self.obs = fixtures.obs_text().replace('2026 10 28 23 59 00.0000000',
                                               '2026 10 29 00 00 16.0000000')
        return Source(Path(row['path']), run_id=row['run_id'], attempt_id=row['attempt_id'],
                      artifact_id=row['artifact_id'], size=row['bytes'], sha256=row['sha256'])

    def invoke(self, args, cwd, timeout, cancel=None):
        self.calls.append(args)
        text = self.help if len(args) == 1 or args[-1] == '--help' else 'RTKLIB fixture'
        if args[-1] == 'input.ubx':
            if self.obs is not None:
                (Path(cwd)/'output.obs').write_text(self.obs, encoding='ascii')
            if self.nav is not None:
                (Path(cwd)/'output.nav').write_text(self.nav, encoding='ascii')
            if self.aux:
                (Path(cwd)/self.aux).write_text('partial auxiliary NAV')
            if self.side_effect:
                self.side_effect()
        return dict(returncode=0, timed_out=False, stdout=text, stderr='')

    def convert(self, source, auto=True, **kwargs):
        settings = kwargs.pop('settings', load(self.config))
        return execute(ConversionRequest(config=self.config, auto_reset_obs_without_nav=auto),
                       [source], settings=settings, invoke_call=self.invoke, **kwargs)

    def test_strict_on_off_and_counts(self):
        source = self.owned()
        strict = self.convert(source, auto=False)
        self.assertEqual(strict['status'], 'INCOMPLETE_NAVIGATION')
        enabled = self.convert(source)
        self.assertEqual(enabled['status'], 'OBS_ONLY_INCOMPLETE_NAVIGATION', enabled)
        segment = enabled['segments'][0]
        self.assertEqual(segment['epoch_counts'], dict(rawx=1, validated_obs=1, published_obs=1))
        self.assertTrue(segment['reset_policy']['applied'])
        self.assertEqual(segment['missing_outputs'], ['nav'])
        self.assertEqual(enabled['exit_code'], 3)
        self.assertEqual(self.convert(source, auto=False)['segments'][0]['epoch_counts']['published_obs'], 0)

    def test_external_and_mixed_rawx_stay_strict(self):
        source = self.owned(extra=packet(*raw(START+timedelta(seconds=1))))
        for candidate in (source, Source(source.path)):
            with self.subTest(candidate=candidate):
                result = self.convert(candidate)
                self.assertEqual(result['status'], 'INCOMPLETE_NAVIGATION', result)
                self.assertFalse(result['segments'][0]['reset_policy']['applied'])

    def test_invalid_leap_stays_strict(self):
        source = self.owned(flags=2)
        self.assertEqual(self.convert(source)['status'], 'INCOMPLETE_NAVIGATION')

    def test_profile_allow_is_masked_only_in_auto_mode(self):
        source = self.owned(extra=packet(*raw(START+timedelta(seconds=1))))
        settings = replace(load(self.config), allow_obs_without_nav=True)
        self.assertEqual(self.convert(source, settings=settings)['status'], 'INCOMPLETE_NAVIGATION')
        self.assertEqual(self.convert(source, auto=False, settings=settings)['status'],
                         'OBS_ONLY_INCOMPLETE_NAVIGATION')
        self.assertTrue(settings.allow_obs_without_nav)

    def test_bad_or_wrong_time_obs_never_publishes(self):
        source = self.owned()
        for obs in ('broken', fixtures.obs_text(), self.obs+'>'+self.obs.split('>')[1]):
            with self.subTest(obs=obs):
                self.obs = obs
                result = self.convert(source)
                self.assertEqual(result['status'], 'FAILED', result)
                self.assertFalse(result['segments'][0]['published_outputs'])

    def test_existing_bad_nav_is_not_absent(self):
        source = self.owned()
        for nav in ('', 'broken', '\n'.join(fixtures.nav_text().splitlines()[:-1])+'\n'):
            with self.subTest(nav=nav):
                self.nav = nav
                result = self.convert(source)
                self.assertEqual(result['status'], 'INCOMPLETE_NAVIGATION', result)
                self.assertFalse(result['segments'][0]['published_outputs'])

    def test_valid_nav_publishes_pair(self):
        source = self.owned()
        self.nav = fixtures.nav_text()
        result = self.convert(source)
        self.assertEqual(result['exit_code'], 0, result)
        self.assertEqual(set(result['segments'][0]['published_outputs']), {'obs', 'nav'})

    def test_forged_metadata_or_primary_ranges_stay_strict(self):
        source = self.owned()
        original = json.loads(self.metadata.read_text())
        for changes in ({'connection_id': 'f'*32}, {'source_start': original['source_start']+1},
                        {'kind': 'DAILY', 'utc_day': '2026-10-28'}):
            with self.subTest(changes=changes):
                self.metadata.write_text(json.dumps({**original, **changes}))
                result = self.convert(source)
                if 'connection_id' in changes:
                    # Stage47e now rejects forged ownership before invoking a
                    # converter, rather than merely refusing reset-OBS fallback.
                    self.assertEqual(result['status'],'FAILED',result)
                    self.assertTrue(result['unsafe_inputs'])
                    self.assertFalse(result['converter'])
                else:
                    self.assertEqual(result['status'], 'INCOMPLETE_NAVIGATION', result)
                self.assertFalse(result['segments'][0].get('published_outputs'))
        self.metadata.write_text(json.dumps(original))

    def test_cancel_and_commit_failure_publish_no_count(self):
        source = self.owned()
        cancel = Event()
        self.side_effect = cancel.set
        result = self.convert(source, cancel=cancel)
        self.assertEqual(result['status'], 'INTERRUPTED')
        self.assertEqual(result['segments'][0]['epoch_counts']['published_obs'], 0)
        self.side_effect = None
        with patch('gnss_logger.conversion.results.publish_exclusive', side_effect=OSError('commit fixture')):
            result = self.convert(source)
        self.assertEqual(result['status'], 'FAILED')
        self.assertEqual(result['segments'][0]['epoch_counts']['published_obs'], 0)

    def test_repeat_identity_isolated_and_source_counts_restored(self):
        source = self.owned()
        first = self.convert(source)
        def repeat(auto, settings=None):
            settings = settings or load(self.config)
            segment = stage_report(settings, source, Path(first['output_directory']), None)
            convert(settings, source, segment, False, {}, invoke_call=self.invoke,
                    auto_reset_obs_without_nav=auto)
            return segment
        again = repeat(True)
        self.assertEqual(again['status'], 'OBS_ONLY_INCOMPLETE_NAVIGATION', again)
        self.assertEqual(again['epoch_counts'], first['segments'][0]['epoch_counts'])
        self.assertEqual(repeat(False)['status'], 'CONFLICT')
        self.assertEqual(repeat(False, replace(load(self.config), allow_obs_without_nav=True))['status'], 'CONFLICT')
        receipt = json.loads(Path(first['segments'][0]['result_path']).read_text())
        self.assertEqual(receipt['identity']['reset_policy'], 'auto-reset-only/v1')

    def test_auxiliary_nav_refuses_fallback(self):
        source = self.owned()
        self.aux = 'output.gnav'
        result = self.convert(source)
        self.assertEqual(result['status'], 'INCOMPLETE_NAVIGATION', result)
        self.assertEqual(result['segments'][0]['epoch_counts']['published_obs'], 0)

    def test_authority_changed_during_conversion_refuses_fallback(self):
        source = self.owned()
        row = json.loads(self.metadata.read_text())
        self.side_effect = lambda: self.metadata.write_text(json.dumps({**row, 'connection_id': 'f'*32}))
        result = self.convert(source)
        self.assertEqual(result['status'], 'FAILED', result)
        self.assertFalse(result['segments'][0]['published_outputs'])

    def test_closed_internal_primary_before_terminal_manifest(self):
        source = self.owned()
        (self.attempt/'manifest.json').rename(self.attempt/'held-manifest.json')
        result = self.convert(source)
        self.assertEqual(result['status'], 'OBS_ONLY_INCOMPLETE_NAVIGATION', result)
        evidence = result['segments'][0]['reset_policy']['evidence']
        self.assertEqual(evidence['authority'], 'live')
        self.assertEqual(evidence['primary_locator'], 'internal_journal')
        self.assertFalse((self.attempt/'manifest.json').exists())

    def test_terminal_manifest_arriving_during_conversion_preserves_proof(self):
        source = self.owned()
        held = self.attempt/'held-manifest.json'
        (self.attempt/'manifest.json').rename(held)
        self.side_effect = lambda: held.rename(self.attempt/'manifest.json')
        result = self.convert(source)
        self.assertEqual(result['status'], 'OBS_ONLY_INCOMPLETE_NAVIGATION', result)
        self.assertEqual(result['segments'][0]['reset_policy']['evidence']['authority'], 'terminal')

    def test_scan_hash_checks_each_epoch_and_reset_count(self):
        source = self.owned(extra=packet(*raw(START+timedelta(seconds=1))))
        scan = snapshot(source, self.root/'snapshot.ubx')
        self.assertEqual(scan['rawx_epochs'], 2)
        self.assertEqual(scan['rawx_clock_reset_epochs'], 1)
        self.assertEqual(scan['rawx_usable_time_epochs'], 2)

    def test_multi_reset_epoch_hash_detects_changed_middle_time(self):
        self.source.write_bytes(b''.join(packet(*raw(START+timedelta(seconds=i), flags=3)) for i in range(3)))
        scan = snapshot(Source(self.source), self.root/'snapshot.ubx')
        self.assertEqual(scan['rawx_clock_reset_epochs'], 3)
        obs = self.root/'check.obs'
        def text(seconds):
            epochs = [fixtures.obs_text(second=s).split('>')[1] for s in seconds]
            return fixtures.obs_text().split('>')[0] + ''.join('>'+e for e in epochs)
        obs.write_text(text([16,17,18]).replace('2026 10 28 23 59', '2026 10 29 00 00'))
        verify_obs(obs, observations(obs, 1), scan)
        obs.write_text(text([16,17.1,18]).replace('2026 10 28 23 59', '2026 10 29 00 00'))
        with self.assertRaisesRegex(ValueError, 'GPS times'):
            verify_obs(obs, observations(obs, 1), scan)

    def test_policy_is_per_source_in_a_mixed_request(self):
        source = self.owned()
        result = execute(ConversionRequest(config=self.config, auto_reset_obs_without_nav=True),
                         [source, Source(self.source)], invoke_call=self.invoke)
        self.assertEqual([s['status'] for s in result['segments']],
                         ['OBS_ONLY_INCOMPLETE_NAVIGATION', 'INCOMPLETE_NAVIGATION'], result)
        self.assertEqual([s['epoch_counts']['published_obs'] for s in result['segments']], [1,0])

    def test_live_closed_reset_uses_start_authority_and_primary_ranges(self):
        clock = Clock()
        steps = [(0, identity())] + [(i+1, packet(*raw(START+timedelta(seconds=i),
                     flags=3 if i == 2 else 1))+synthetic_nav()) for i in range(6)]
        settings = RecordSettings(self.root/'internal/runs', 'COM_TEST',
            DeviceBinding('ZED-F9P', USB['vid'], USB['pid'], usb_location=USB['usb_location']),
            1000, daily_root=self.root/'data', user_root=self.root/'user')
        controller = RecordController(reader_factory=lambda s,c: ScriptReader(c, steps, clock),
            clock=clock, sync_interval=.01, identity_timeout=1000)
        reports = []
        sources = []
        self.nav = None
        self.obs = fixtures.obs_text().replace('2026 10 28 23 59 00.0000000',
                                               '2026 10 29 00 00 18.0000000')
        def closed(row):
            if row['kind'] != 'UNDATED' or row['generation'] != 1:
                return
            self.assertFalse((controller.directory/'manifest.json').exists())
            source = Source(Path(row['path']), run_id=row['run_id'], attempt_id=row['attempt_id'],
                            artifact_id=row['artifact_id'], size=row['bytes'], sha256=row['sha256'])
            sources.append(source)
            reports.append(self.convert(source))
        controller.on_segment = closed
        controller.run(settings)
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]['status'], 'OBS_ONLY_INCOMPLETE_NAVIGATION', reports)
        self.assertEqual(reports[0]['segments'][0]['reset_policy']['evidence']['authority'], 'live')
        (controller.directory/'manifest.json').rename(controller.directory/'held-manifest.json')
        moved = self.convert(sources[0])
        self.assertEqual(moved['status'], 'OBS_ONLY_INCOMPLETE_NAVIGATION', moved)
        evidence = moved['segments'][0]['reset_policy']['evidence']
        self.assertEqual(evidence['authority'], 'live')
        self.assertEqual(evidence['primary_locator'], 'publication_intent')
        self.assertFalse((controller.directory/'manifest.json').exists())
        intent_path = controller.directory/'primary-publication.json'
        intent = json.loads(intent_path.read_text())
        for changes in ({'run_id': 'f'*32}, {'target': str(self.source)},
                        {'bytes': intent['bytes']+1}, {'sha256': 'x'*64}):
            with self.subTest(changes=changes):
                intent_path.write_text(json.dumps({**intent, **changes}))
                refused = self.convert(sources[0])
                self.assertEqual(refused['status'], 'INCOMPLETE_NAVIGATION', refused)
        intent_path.write_text(json.dumps(intent))

    def test_false_flag_keeps_legacy_identity(self):
        source = self.owned()
        self.nav = fixtures.nav_text()
        result = self.convert(source, auto=False)
        receipt = json.loads(Path(result['segments'][0]['result_path']).read_text())
        self.assertNotIn('reset_policy', receipt['identity'])
        self.assertNotIn('allow_obs_without_nav', receipt['identity'])

    def test_flag_requires_bool(self):
        with self.assertRaises(ValueError):
            ConversionRequest(auto_reset_obs_without_nav=1)
