"""Durable Auto execution recovery contracts; synthetic UBX and converter only."""
from dataclasses import replace
import errno
import json
import os
from pathlib import Path
import subprocess
import threading
import unittest
from unittest.mock import patch

import test_stage31_conversion as fixtures
import test_stage47c_conversion as resets
import test_stage47g_conversion as layouts
import test_stage47b_auto as auto_fixtures
from gnss_logger.conversion.config import load
from gnss_logger.conversion.service import ConversionRequest, execute
from gnss_logger.conversion.selection import Source
from gnss_logger.conversion.engine import snapshot
from gnss_logger.conversion.epoch_accounting import from_report
from gnss_logger.conversion.worker import SegmentWorker, AutoWorkerError
from gnss_logger.conversion.auto_ledger import AutoLedger
from gnss_logger.recording.storage import publish_exclusive
from gnss_logger.session import file_fingerprint


class RecoveryTests(unittest.TestCase):
    setUp = fixtures.ConversionTests.setUp
    owned = resets.ResetConversionTests.owned
    invoke = resets.ResetConversionTests.invoke

    def prepare(self, *, obs_only=False):
        source = self.owned()
        if not obs_only:
            self.nav = fixtures.nav_text()
        request = ConversionRequest(config=self.config, auto_reset_obs_without_nav=True,
                                    auto_recovery_directory=self.attempt)
        return source, request

    def run_service(self, source, request, **kwargs):
        return execute(request, [source], invoke_call=self.invoke, **kwargs)

    def conversions(self):
        return sum(args[-1] == 'input.ubx' for args in self.calls)

    def fingerprints(self):
        return {str(p): file_fingerprint(p) for p in self.output.rglob('*')
                if p.is_file() and (p.suffix in ('.obs', '.nav') or p.name.endswith('.conversion.json'))}

    def assert_recovery_refused(self, report, before, calls):
        self.assertNotEqual(report['exit_code'], 0, report)
        self.assertTrue(report['errors'] or any(s['errors'] for s in report['segments']), report)
        self.assertEqual(self.fingerprints(), before)
        self.assertEqual(self.conversions(), calls)

    def test_pair_and_obs_only_repeat_verify_receipt_without_converter_or_publication(self):
        for obs_only in (False, True):
            with self.subTest(obs_only=obs_only):
                source, request = self.prepare(obs_only=obs_only)
                first = self.run_service(source, request)
                self.assertEqual(first['exit_code'], 3 if obs_only else 0, first)
                saved, calls = self.fingerprints(), self.conversions()
                names = {str(p.relative_to(self.output)) for p in self.output.rglob('*')}
                source_fp = file_fingerprint(source.path)
                for _ in range(2):
                    with patch('gnss_logger.conversion.results.publish_exclusive') as publish:
                        again = self.run_service(source, request)
                    publish.assert_not_called()
                    self.assertEqual(again['operation_id'], first['operation_id'])
                    self.assertEqual(again['output_directory'], first['output_directory'])
                    self.assertEqual(again['segments'][0]['published_outputs'],
                                     first['segments'][0]['published_outputs'])
                    self.assertEqual(again['segments'][0]['epoch_counts']['published_obs'], 1)
                    errors = []
                    self.assertEqual(from_report(again, source=source, errors=errors)['published_obs_epochs'], 1)
                    self.assertEqual(errors, [])
                    self.assertEqual(self.fingerprints(), saved)
                    self.assertEqual(self.conversions(), calls)
                    self.assertEqual({str(p.relative_to(self.output)) for p in self.output.rglob('*')}, names)
                    self.assertEqual(file_fingerprint(source.path), source_fp)

    def test_commit_without_operation_report_can_be_reconciled_without_republication(self):
        source, request = self.prepare()
        with patch('gnss_logger.conversion.service.publish_exclusive',
                   side_effect=OSError(errno.ENOSPC, 'operation report unavailable')):
            first = self.run_service(source, request)
        self.assertEqual(first['exit_code'], 1)
        self.assertTrue(first['segments'][0]['published_outputs'])
        saved, calls = self.fingerprints(), self.conversions()
        again = self.run_service(source, request)
        self.assertEqual(again['exit_code'], 0, again)
        self.assertEqual(again['operation_id'], first['operation_id'])
        self.assertEqual(self.fingerprints(), saved)
        self.assertEqual(self.conversions(), calls)

    def test_changed_profile_converter_and_output_root_refuse_without_new_outputs(self):
        source, request = self.prepare()
        first = self.run_service(source, request)
        self.assertEqual(first['exit_code'], 0, first)
        saved, calls = self.fingerprints(), self.conversions()
        profile = load(self.config)
        for changed in (replace(profile, interval_s=2), replace(profile, nav=False),
                        replace(profile, output_root=self.root/'different-output')):
            with self.subTest(settings=changed):
                self.assert_recovery_refused(self.run_service(source, request, settings=changed), saved, calls)
                self.assertFalse(list((self.root/'different-output').rglob('*.obs')))
                self.assertFalse(list((self.root/'different-output').rglob('*.nav')))
        original = self.exe.read_bytes()
        try:
            self.exe.write_bytes(original+b'changed converter')
            self.assert_recovery_refused(self.run_service(source, request), saved, calls)
        finally:
            self.exe.write_bytes(original)
        restored = self.run_service(source, request)
        self.assertEqual(restored['exit_code'], 0, restored)

    def test_changed_output_and_forged_receipt_refuse_without_overwrite(self):
        source, request = self.prepare()
        first = self.run_service(source, request)
        segment = first['segments'][0]
        obs = Path(segment['published_outputs']['obs'])
        receipt = Path(segment['result_path'])
        original_obs, original_receipt = obs.read_bytes(), receipt.read_bytes()
        calls = self.conversions()
        try:
            obs.write_bytes(original_obs+b'tampered')
            self.assert_recovery_refused(self.run_service(source, request), self.fingerprints(), calls)
            obs.write_bytes(original_obs)
            forged = json.loads(original_receipt)
            forged['identity']['source_sha256'] = '0'*64
            receipt.write_text(json.dumps(forged), encoding='utf-8')
            self.assert_recovery_refused(self.run_service(source, request), self.fingerprints(), calls)
        finally:
            obs.write_bytes(original_obs)
            receipt.write_bytes(original_receipt)

    def test_receipt_epoch_count_is_checked_against_actual_obs(self):
        source, request = self.prepare()
        first = self.run_service(source, request)
        receipt = Path(first['segments'][0]['result_path'])
        original = receipt.read_bytes()
        calls = self.conversions()
        try:
            forged = json.loads(original)
            forged['validation']['obs']['epochs'] += 100
            if 'epoch_counts' in forged:
                forged['epoch_counts']['validated_obs'] += 100
                forged['epoch_counts']['published_obs'] += 100
            receipt.write_text(json.dumps(forged), encoding='utf-8')
            self.assert_recovery_refused(self.run_service(source, request), self.fingerprints(), calls)
        finally:
            receipt.write_bytes(original)

    def test_ticket_copied_to_other_artifact_cannot_authorize_recovery(self):
        source, request = self.prepare()
        first = self.run_service(source, request)
        self.assertEqual(first['exit_code'], 0, first)
        saved, calls = self.fingerprints(), self.conversions()
        row = next(json.loads(p.read_text(encoding='utf-8'))
                   for p in (self.attempt/'artifacts').glob('*.json')
                   if not p.name.endswith(('.open.json', '.failed.json'))
                   and p.stem != source.artifact_id)
        other = Source(Path(row['path']), run_id=row['run_id'], attempt_id=row['attempt_id'],
                       artifact_id=row['artifact_id'], size=row['bytes'], sha256=row['sha256'])
        ticket = self.attempt/'auto-executions'/(source.artifact_id+'.json')
        other_ticket = ticket.with_name(other.artifact_id+'.json')
        other_ticket.write_bytes(ticket.read_bytes())
        self.assert_recovery_refused(self.run_service(other, request), saved, calls)
        self.assertEqual(other_ticket.read_bytes(), ticket.read_bytes())

    def test_hardlinked_ticket_is_rejected(self):
        source, request = self.prepare()
        first = self.run_service(source, request)
        self.assertEqual(first['exit_code'], 0, first)
        saved, calls = self.fingerprints(), self.conversions()
        ticket = self.attempt/'auto-executions'/(source.artifact_id+'.json')
        linked = self.root/'ticket-alias.json'
        os.link(ticket, linked)
        try:
            self.assert_recovery_refused(self.run_service(source, request), saved, calls)
        finally:
            linked.unlink()

    def test_malformed_ticket_fields_fail_closed_without_replacing_ticket(self):
        source, request = self.prepare()
        first = self.run_service(source, request)
        self.assertEqual(first['exit_code'], 0, first)
        saved, calls = self.fingerprints(), self.conversions()
        path = self.attempt/'auto-executions'/(source.artifact_id+'.json')
        original = path.read_bytes()
        changes = ({'schema_version': True}, {'started_utc': []}, {'started_utc': None},
                   {'started_utc': '2026-12-10T12:00:00'}, {'output_directory': 'relative'},
                   {'context': []}, {'unexpected': 'extra'})
        try:
            for change in changes:
                with self.subTest(change=change):
                    value = json.loads(original)
                    value.update(change)
                    encoded = json.dumps(value).encode('utf-8')
                    path.write_bytes(encoded)
                    self.assert_recovery_refused(self.run_service(source, request), saved, calls)
                    self.assertEqual(path.read_bytes(), encoded)
        finally:
            path.write_bytes(original)

    def test_read_only_source_scan_equals_snapshot_without_creating_files(self):
        source = Source(self.source)
        target = self.root/'snapshot.ubx'
        copied = snapshot(source, target)
        before = {str(p) for p in self.root.rglob('*')}
        scanned = snapshot(source, None)
        self.assertEqual(scanned, copied)
        self.assertEqual({str(p) for p in self.root.rglob('*')}, before)
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_live_named_ticket_restores_with_equivalent_offline_request(self):
        reports = []
        source_holder = []
        def closed(row):
            if reports or row.get('first_rawx_utc') is None:
                return True
            attempt = self.root/'internal/runs'/row['run_id']/'attempts'/row['attempt_id']
            self.assertFalse((attempt/'manifest.json').exists())
            source = Source(Path(row['path']), run_id=row['run_id'], attempt_id=row['attempt_id'],
                            artifact_id=row['artifact_id'], size=row['bytes'], sha256=row['sha256'],
                            utc_day=row['utc_day'], receiver_model='ZED-F9P')
            request = ConversionRequest(config=self.config, human_names=True,
                                        runs_root=self.root/'internal/runs',
                                        auto_recovery_directory=attempt)
            report = self.run_service(source, request)
            self.assertEqual(report['exit_code'], 0, report)
            reports.append(report)
            source_holder.append(source)
            return True
        controller = layouts.HumanConversionTests.record_owned(self, closed)
        self.assertEqual(len(reports), 1)
        saved, calls = self.fingerprints(), self.conversions()
        request = ConversionRequest(config=self.config, auto_recovery_directory=controller.directory)
        restored = self.run_service(source_holder[0], request)
        self.assertEqual(restored['exit_code'], 0, restored)
        self.assertEqual(restored['operation_id'], reports[0]['operation_id'])
        self.assertEqual(self.fingerprints(), saved)
        self.assertEqual(self.conversions(), calls)

    def test_partial_publication_keeps_original_ticket_and_refuses_new_operation(self):
        for kinds in (('obs',), ('obs', 'nav')):
            with self.subTest(kinds=kinds):
                source, request = self.prepare()
                def interrupted_commit(work, receipt, key, segment):
                    for kind in kinds:
                        publish_exclusive(work/('output.'+kind), Path(segment['outputs'][kind]))
                    raise SystemExit('simulated process death before receipt')
                with patch('gnss_logger.conversion.engine.commit', interrupted_commit):
                    with self.assertRaises(SystemExit):
                        self.run_service(source, request)
                ticket = self.attempt/'auto-executions'/(source.artifact_id+'.json')
                ticket_bytes = ticket.read_bytes()
                names = {str(p) for p in self.output.rglob('*')}
                saved, calls = self.fingerprints(), self.conversions()
                self.assert_recovery_refused(self.run_service(source, request), saved, calls)
                self.assertEqual(ticket.read_bytes(), ticket_bytes)
                self.assertEqual({str(p) for p in self.output.rglob('*')}, names)

    def test_blocked_worker_remains_recoverable_after_original_output_is_restored(self):
        source, request = self.prepare()
        first = self.run_service(source, request)
        obs = Path(first['segments'][0]['published_outputs']['obs'])
        original_obs = obs.read_bytes()
        calls = self.conversions()
        profile = load(self.config)
        path = self.attempt/'auto-ledger.jsonl'
        row = json.loads((self.attempt/'artifacts'/(source.artifact_id+'.json')).read_text(encoding='utf-8'))
        def service(request, sources, cancel, settings):
            return execute(request, sources, settings=settings, cancel=cancel, invoke_call=self.invoke)
        worker = SegmentWorker(settings=profile, execute_call=service,
                               auto_reset_obs_without_nav=True)
        try:
            worker.configure_ledger(path)
            obs.write_bytes(original_obs+b'tampered')
            self.assertTrue(worker.submit(row))
            with self.assertRaises(AutoWorkerError):
                worker.finish()
            self.assertFalse(worker.thread.is_alive())
            ledger = AutoLedger(path)
            try:
                self.assertEqual(ledger.latest(source.artifact_id)['state'], 'processing')
            finally:
                ledger.close()
        finally:
            obs.write_bytes(original_obs)
            if not worker.closed.is_set():
                worker.finish()
        recovered = SegmentWorker(settings=profile, execute_call=service,
                                  auto_reset_obs_without_nav=True)
        try:
            recovered.configure_ledger(path)
            self.assertEqual(recovered.resume_deferred()['admitted'], 1)
        finally:
            summary = recovered.finish()
        self.assertFalse(recovered.thread.is_alive())
        self.assertEqual(summary['ledger_counts']['completed'], 1)
        self.assertEqual(summary['ledger_stats']['epochs']['published_obs_epochs'], 1)
        self.assertEqual(self.conversions(), calls)

    def test_pre_ticket_processing_is_blocked_without_republishing_legacy_commit(self):
        source, request = self.prepare()
        profile = load(self.config)
        path = self.attempt/'auto-ledger.jsonl'
        row = json.loads((self.attempt/'artifacts'/(source.artifact_id+'.json')).read_text(encoding='utf-8'))
        def old_service(request, sources, cancel, settings):
            # Model the pre-ticket implementation without modifying saved data.
            return execute(replace(request, auto_recovery_directory=None), sources,
                           settings=settings, cancel=cancel, invoke_call=self.invoke)
        worker = SegmentWorker(settings=profile, execute_call=old_service,
                               auto_reset_obs_without_nav=True)
        worker.configure_ledger(path)
        append = worker._ledger.append
        def failed_completion(artifact, state, *args, **kwargs):
            if state == 'completed':
                raise OSError(errno.ENOSPC, 'legacy completion ledger failure')
            return append(artifact, state, *args, **kwargs)
        with patch.object(worker._ledger, 'append', failed_completion):
            self.assertTrue(worker.submit(row))
            with self.assertRaises(AutoWorkerError):
                worker.finish()
        self.assertFalse((self.attempt/'auto-executions').exists())
        saved, calls = self.fingerprints(), self.conversions()
        self.assertEqual(len(list(self.output.rglob('*.conversion.json'))), 1)
        def current_service(request, sources, cancel, settings):
            return execute(request, sources, settings=settings, cancel=cancel, invoke_call=self.invoke)
        recovered = SegmentWorker(settings=profile, execute_call=current_service,
                                  auto_reset_obs_without_nav=True)
        recovered.configure_ledger(path)
        blocked = None
        try:
            self.assertEqual(recovered.resume_deferred()['admitted'], 1)
            try:
                recovered.finish()
            except AutoWorkerError as error:
                blocked = error
        finally:
            if not recovered.closed.is_set():
                recovered.finish()
        self.assertFalse(recovered.thread.is_alive())
        self.assertEqual(self.fingerprints(), saved)
        self.assertEqual(self.conversions(), calls)
        self.assertIsNotNone(blocked, 'Ambiguous pre-ticket processing must surface a recovery error')
        self.assertFalse((self.attempt/'auto-executions').exists())
        ledger = AutoLedger(path)
        try:
            self.assertEqual(ledger.latest(source.artifact_id)['state'], 'processing')
        finally:
            ledger.close()

    def test_worker_uses_authoritative_ledger_root_instead_of_profile_default(self):
        source, request = self.prepare()
        profile = replace(load(self.config), runs_root=self.root/'different-profile-runs')
        row = json.loads((self.attempt/'artifacts'/(source.artifact_id+'.json')).read_text(encoding='utf-8'))
        def service(request, sources, cancel, settings):
            return execute(request, sources, settings=settings, cancel=cancel, invoke_call=self.invoke)
        worker = SegmentWorker(settings=profile, execute_call=service,
                               auto_reset_obs_without_nav=True)
        try:
            worker.configure_ledger(self.attempt/'auto-ledger.jsonl')
            self.assertTrue(worker.submit(row))
        finally:
            summary = worker.finish()
        self.assertFalse(worker.thread.is_alive())
        self.assertEqual(summary['ledger_counts']['completed'], 1, summary)
        self.assertEqual(summary['ledger_stats']['epochs']['published_obs_epochs'], 1, summary)
        self.assertEqual(profile.runs_root, self.root/'different-profile-runs')

    def test_wrong_attempt_external_and_dry_run_do_not_create_ticket(self):
        source, request = self.prepare()
        wrong = self.root/'wrong-attempt'
        wrong.mkdir()
        for changed, selected in ((replace(request, auto_recovery_directory=wrong), source),
                                  (request, Source(self.source))):
            with self.subTest(request=changed, source=selected):
                report = self.run_service(selected, changed)
                self.assertNotEqual(report['exit_code'], 0, report)
                self.assertEqual(self.conversions(), 0)
        self.assertFalse((wrong/'auto-executions').exists())
        self.assertFalse((self.attempt/'auto-executions').exists())
        report = self.run_service(source, replace(request, dry_run=True))
        self.assertNotEqual(report.get('status'), 'SUCCESS')
        self.assertFalse((self.attempt/'auto-executions').exists())

    def test_manual_repeat_keeps_separate_operations(self):
        source, request = self.prepare()
        first = self.run_service(source, request)
        saved = self.fingerprints()
        manual = self.run_service(source, replace(request, auto_recovery_directory=None))
        self.assertEqual(manual['exit_code'], 0, manual)
        self.assertNotEqual(manual['operation_id'], first['operation_id'])
        self.assertNotEqual(manual['output_directory'], first['output_directory'])
        self.assertEqual(len(list(self.output.rglob('*.conversion.json'))), 2)
        for path, fingerprint in saved.items():
            self.assertEqual(file_fingerprint(Path(path)), fingerprint)

    def test_ticket_failure_prevents_converter_and_partial_ticket_is_not_replaced(self):
        source, request = self.prepare()
        original_open = Path.open
        def guarded_open(path, *args, **kwargs):
            if 'auto-executions' in path.parts and any('x' in str(value) for value in args):
                raise OSError(errno.ENOSPC, 'execution ticket unavailable')
            return original_open(path, *args, **kwargs)
        with patch.object(Path, 'open', guarded_open):
            failed = self.run_service(source, request)
        self.assertNotEqual(failed['exit_code'], 0)
        self.assertEqual(self.conversions(), 0)
        ticket = self.attempt/'auto-executions'/(source.artifact_id+'.json')
        ticket.parent.mkdir(exist_ok=True)
        ticket.write_bytes(b'{truncated')
        failed = self.run_service(source, request)
        self.assertNotEqual(failed['exit_code'], 0)
        self.assertEqual(ticket.read_bytes(), b'{truncated')
        self.assertEqual(self.conversions(), 0)

    def test_aliased_ticket_directory_never_writes_redirected_target(self):
        source, request = self.prepare()
        redirected = self.root/'redirected'
        redirected.mkdir()
        alias = self.attempt/'auto-executions'
        if os.name == 'nt':
            result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(alias), str(redirected)],
                                    capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            alias.symlink_to(redirected, target_is_directory=True)
        try:
            failed = self.run_service(source, request)
            self.assertNotEqual(failed['exit_code'], 0)
            self.assertEqual(list(redirected.iterdir()), [])
            self.assertEqual(self.conversions(), 0)
        finally:
            if os.name == 'nt':
                alias.rmdir()
            else:
                alias.unlink()


class WorkerHistoryTests(unittest.TestCase):
    fixture = auto_fixtures.AutoTests.fixture

    def test_prior_history_scan_does_not_hold_ui_snapshot_lock(self):
        path, rows = self.fixture()
        entered, release, snapshot_done = threading.Event(), threading.Event(), threading.Event()
        worker = SegmentWorker(execute_call=lambda *args, **kwargs:
                               dict(status='SUCCESS', errors=[], segments=[]))
        worker.configure_ledger(path)
        original = worker._ledger.events
        def events(end=None):
            if threading.current_thread() is worker.thread and not entered.is_set():
                entered.set()
                self.assertTrue(release.wait(5))
            yield from original(end)
        reader = None
        with patch.object(worker._ledger, 'events', events):
            try:
                self.assertTrue(worker.submit(rows[0]))
                self.assertTrue(entered.wait(5))
                def snapshot():
                    worker.snapshot()
                    snapshot_done.set()
                reader = threading.Thread(target=snapshot)
                reader.start()
                self.assertTrue(snapshot_done.wait(1), 'History scan blocks UI snapshot lock')
            finally:
                release.set()
                worker.finish()
                if reader is not None:
                    reader.join(timeout=3)
        self.assertFalse(worker.thread.is_alive())
        if reader is not None:
            self.assertFalse(reader.is_alive())
