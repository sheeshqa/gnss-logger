"""Stage4.7f fault isolation; fake converter only, no native or receiver access."""
import errno
import json
import tempfile
from dataclasses import replace
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import patch

import test_stage31_conversion as fixtures
import test_stage47b_auto as auto_fixtures
import test_stage47b_integration as integration_fixtures
import test_stage47g_conversion as conversion_fixtures
from gnss_logger.conversion.auto_ledger import AutoLedger
from gnss_logger.conversion.config import load
from gnss_logger.conversion.engine import convert as convert_segment, stage_report
from gnss_logger.conversion.service import ConversionRequest, execute
from gnss_logger.conversion.selection import Source
from gnss_logger.conversion.worker import AutoWorkerError, SegmentWorker
from gnss_logger.session import file_fingerprint
from gnss_logger.recording.storage import publish_exclusive


class FaultTests(unittest.TestCase):
    setUp = fixtures.ConversionTests.setUp
    invoke = conversion_fixtures.HumanConversionTests.invoke

    def conversion_calls(self):
        return sum(args[-1] == 'input.ubx' for args in self.calls)

    def run_conversion(self, sources=None, operation_id=None, invoke_call=None):
        return execute(ConversionRequest(config=self.config),
                       sources or [Source(self.source)], operation_id=operation_id,
                       invoke_call=invoke_call or self.invoke)

    def snapshot(self, paths):
        return {str(p): file_fingerprint(Path(p)) for p in paths}

    def committed(self, report):
        segment = report['segments'][0]
        return self.snapshot([*segment['published_outputs'].values(), segment['result_path']])

    def assert_snapshot(self, snapshot):
        self.assertEqual(self.snapshot(snapshot), snapshot)

    def assert_no_products(self, report):
        root = Path(report['output_directory'])
        self.assertFalse(list(root.rglob('*.obs')))
        self.assertFalse(list(root.rglob('*.nav')))
        self.assertFalse(list(root.rglob('*.conversion.json')))
        self.assertEqual(report['segments'][0]['published_outputs'], {})
        self.assertEqual(report['segments'][0]['epoch_counts']['published_obs'], 0)

    def test_converter_error_isolated_from_next_source_and_prior_commit(self):
        prior = self.committed(self.run_conversion())
        other = self.root/'second.ubx'
        other.write_bytes(self.original)
        sources = self.snapshot([self.source, other])
        def invoke(args, cwd, timeout, cancel=None):
            if args[-1] == 'input.ubx' and not getattr(self, 'failed_once', False):
                self.failed_once = True
                raise PermissionError(errno.EACCES, 'isolated converter denied')
            return self.invoke(args, cwd, timeout, cancel)
        report = self.run_conversion([Source(self.source), Source(other)], invoke_call=invoke)
        self.assertEqual(report['status'], 'FAILED')
        self.assertEqual(report['segments'][0]['status'], 'FAILED')
        self.assertIn('isolated converter denied', ' '.join(report['segments'][0]['errors']))
        self.assertIn(report['segments'][1]['status'], {'SUCCESS', 'SUCCESS_WITH_WARNINGS'})
        self.assertEqual(len(list(Path(report['output_directory']).rglob('*.obs'))), 1)
        self.assert_snapshot(sources)
        self.assert_snapshot(prior)

    def test_output_and_receipt_publication_failures_roll_back_then_retry(self):
        prior = self.committed(self.run_conversion())
        source = self.snapshot([self.source])
        for suffix in ('.obs', '.nav', '.conversion.json'):
            for number in (errno.EACCES, errno.ENOSPC):
                with self.subTest(suffix=suffix, errno=number):
                    operation = f'{len(self.calls):032x}'
                    attempted = []
                    def publish(src, dst):
                        attempted.append(Path(dst).name)
                        if str(dst).endswith(suffix):
                            raise OSError(number, 'injected publication failure')
                        return publish_exclusive(src, dst)
                    with patch('gnss_logger.conversion.results.publish_exclusive', publish):
                        failed = self.run_conversion(operation_id=operation)
                    self.assertEqual(failed['status'], 'FAILED')
                    self.assertTrue(any(name.endswith(suffix) for name in attempted))
                    self.assert_no_products(failed)
                    recovered = self.run_conversion(operation_id=operation)
                    self.assertIn(recovered['segments'][0]['status'], {'SUCCESS', 'SUCCESS_WITH_WARNINGS'})
                    committed = self.committed(recovered)
                    calls = self.conversion_calls()
                    replay = self.run_conversion(operation_id=operation)
                    self.assertEqual(replay['segments'][0]['status'], 'ALREADY_CONVERTED')
                    self.assertEqual(self.conversion_calls(), calls)
                    self.assert_snapshot(committed)
                    self.assertEqual(len(list(Path(replay['output_directory']).rglob('*.obs'))), 1)
                    self.assert_snapshot(source)
                    self.assert_snapshot(prior)

    def test_report_failure_preserves_commit_and_restart_does_not_publish_again(self):
        for number in (errno.EACCES, errno.ENOSPC):
            with self.subTest(errno=number):
                operation = f'{number:032x}'
                source = self.snapshot([self.source])
                with patch('gnss_logger.conversion.service.publish_exclusive',
                           side_effect=OSError(number, 'report unavailable')):
                    failed = self.run_conversion(operation_id=operation)
                self.assertEqual(failed['status'], 'FAILED')
                self.assertNotIn('report_path', failed)
                self.assertIn('Report publication failed', ' '.join(failed['errors']))
                committed = self.committed(failed)
                calls = self.conversion_calls()
                with patch('gnss_logger.conversion.results.publish_exclusive') as publish:
                    recovered = self.run_conversion(operation_id=operation)
                publish.assert_not_called()
                self.assertEqual(recovered['segments'][0]['status'], 'ALREADY_CONVERTED')
                self.assertEqual(self.conversion_calls(), calls)
                self.assert_snapshot(committed)
                self.assert_snapshot(source)

    def test_malformed_outputs_never_commit(self):
        prior = self.committed(self.run_conversion())
        source = self.snapshot([self.source])
        for kind in ('obs', 'nav'):
            with self.subTest(kind=kind):
                original = getattr(self, kind)
                setattr(self, kind, 'malformed RINEX\n')
                try:
                    report = self.run_conversion()
                finally:
                    setattr(self, kind, original)
                self.assertIn(report['status'], {'FAILED', 'INCOMPLETE_NAVIGATION'})
                self.assertTrue(report['segments'][0]['errors'])
                self.assert_no_products(report)
                self.assert_snapshot(prior)
                self.assert_snapshot(source)

    def test_cleanup_error_after_commit_preserves_receipt_and_restart(self):
        source = self.snapshot([self.source])
        cleanup = tempfile.TemporaryDirectory.__exit__
        failures = []
        def exit_directory(directory, *args):
            result = cleanup(directory, *args)
            if Path(directory.name).parent == self.output/('conversion-'+'e'*32):
                failures.append(directory.name)
                raise PermissionError(errno.EACCES, 'work cleanup denied')
            return result
        with patch.object(tempfile.TemporaryDirectory, '__exit__', exit_directory):
            failed = self.run_conversion(operation_id='e'*32)
        self.assertEqual(len(failures), 1)
        self.assertFalse(Path(failures[0]).exists())
        self.assertEqual(failed['status'], 'FAILED')
        self.assertIn('work cleanup denied', ' '.join(failed['segments'][0]['errors']))
        committed = self.committed(failed)
        calls = self.conversion_calls()
        with patch('gnss_logger.conversion.results.publish_exclusive') as publish:
            recovered = self.run_conversion(operation_id='e'*32)
        publish.assert_not_called()
        self.assertEqual(recovered['segments'][0]['status'], 'ALREADY_CONVERTED')
        self.assertEqual(self.conversion_calls(), calls)
        self.assert_snapshot(committed)
        self.assert_snapshot(source)


class AutoFaultTests(unittest.TestCase):
    # Reuse fixtures without inheriting their test methods.
    fixture = auto_fixtures.AutoTests.fixture
    worker = auto_fixtures.AutoTests.worker
    setUp = FaultTests.setUp
    invoke = FaultTests.invoke
    conversion_calls = FaultTests.conversion_calls
    run_conversion = FaultTests.run_conversion
    snapshot = FaultTests.snapshot
    committed = FaultTests.committed
    assert_snapshot = FaultTests.assert_snapshot

    def test_actual_service_restart_does_not_repeat_publication_after_ledger_failure(self):
        controller, recording, _, _, manifest = integration_fixtures.record(
            self.root/'owned', enabled=False)
        self.assertEqual(manifest['exit_code'], 0)
        path = Path(recording['extensions']['gnss_logger.conversion']['ledger_path'])
        profile = replace(load(self.config), runs_root=controller.settings.output)
        artifacts = [json.loads(p.read_text(encoding='utf-8'))
                     for p in (controller.directory/'artifacts').glob('*.json')
                     if '.open.' not in p.name and '.failed.' not in p.name]
        sources = self.snapshot([row['path'] for row in artifacts])
        # Match the eight real synthetic RAWX epochs in the owned recording.
        base = fixtures.obs_text().replace('23 59 ', '12 00 ')
        header, epoch = base.split('> ', 1)
        self.obs = header + ''.join('> '+epoch.replace('00.0000000', f'{i:010.7f}', 1)
                                   for i in range(8))
        reports = []
        def real_service(request, sources, cancel, settings):
            report = execute(request, sources=sources, settings=settings,
                             cancel=cancel, invoke_call=self.invoke)
            reports.append(report)
            return report
        worker = self.worker(settings=profile, execute_call=real_service)
        worker.configure_ledger(path)
        append = worker._ledger.append
        failures = []
        def fail_after_commit(artifact, state, outcome=None, **kwargs):
            if state == 'completed' and outcome in {'SUCCESS', 'SUCCESS_WITH_WARNINGS'}:
                failures.append(artifact['artifact_id'])
                raise OSError(errno.ENOSPC, 'actual service committed; ledger full')
            return append(artifact, state, outcome, **kwargs)
        with patch.object(worker._ledger, 'append', fail_after_commit):
            self.assertEqual(worker.resume_deferred()['admitted'], 2)
            with self.assertRaises(AutoWorkerError):
                worker.finish()
        self.assertFalse(worker.thread.is_alive())
        self.assertEqual(len(failures), 1, reports)
        committed_report = next(r for r in reports if r['status'] in
                                {'SUCCESS', 'SUCCESS_WITH_WARNINGS'})
        self.assertIsNotNone(committed_report['segments'][0]['source']['naming'])
        self.assertEqual(committed_report['source_eligibility'][0]['basis'], 'CLOSED_COMPLETE')
        committed = self.committed(committed_report)
        receipts_before = sorted(self.output.rglob('*.conversion.json'))
        self.assertEqual(len(receipts_before), 1)
        ledger = AutoLedger(path)
        try:
            self.assertEqual(ledger.latest(failures[0])['state'], 'processing')
        finally:
            ledger.close()
        conversion_calls_before_resume = self.conversion_calls()
        recovered = self.worker(settings=profile, execute_call=real_service)
        recovered.configure_ledger(path)
        self.assertEqual(recovered.resume_deferred()['admitted'], 1)
        summary = recovered.finish()
        self.assertFalse(recovered.thread.is_alive())
        self.assert_snapshot(sources)
        self.assert_snapshot(committed)
        # A durable execution identity must survive the missing ledger completion.
        self.assertEqual(reports[-1]['operation_id'], committed_report['operation_id'])
        self.assertEqual(self.conversion_calls(), conversion_calls_before_resume)
        self.assertEqual(summary['ledger_counts']['completed'], 2)
        self.assertEqual(summary['ledger_stats']['epochs']['published_obs_epochs'], 8)
        receipts_after = sorted(self.output.rglob('*.conversion.json'))
        self.assertEqual(len(receipts_after), len(receipts_before),
                         f'duplicate publication: before={receipts_before}, after={receipts_after}')
        self.assertEqual(receipts_after, receipts_before)
        self.assertEqual(self.snapshot(self.output.rglob('*.obs')),
                         {p: fp for p, fp in committed.items() if p.endswith('.obs')})
        self.assertEqual(self.snapshot(self.output.rglob('*.nav')),
                         {p: fp for p, fp in committed.items() if p.endswith('.nav')})
        repeated = self.worker(settings=profile, execute_call=real_service)
        repeated.configure_ledger(path)
        self.assertEqual(repeated.resume_deferred()['admitted'], 0)
        self.assertEqual(repeated.finish()['ledger_stats']['epochs']['published_obs_epochs'], 8)
        self.assertFalse(repeated.thread.is_alive())
        self.assertEqual(self.conversion_calls(), conversion_calls_before_resume)

    def test_cancel_current_retains_next_and_off_drains_then_explicit_resume(self):
        path, rows = self.fixture()
        sources = self.snapshot([r['path'] for r in rows])
        entered, release = Event(), Event()
        calls = []
        def convert(request, sources, cancel):
            identifier = sources[0].artifact_id
            calls.append(identifier)
            if identifier == rows[0]['artifact_id']:
                entered.set()
                self.assertTrue(release.wait(5))
                self.assertTrue(cancel.is_set())
                return dict(status='CANCELLED', errors=[], segments=[])
            return dict(status='SUCCESS', errors=[], segments=[])
        worker = self.worker(execute_call=convert)
        worker.configure_ledger(path)
        try:
            self.assertTrue(worker.submit(rows[0]))
            self.assertTrue(entered.wait(5))
            self.assertTrue(worker.submit(rows[1]))
            self.assertTrue(worker.cancel_current())
            worker.set_enabled(False)
            self.assertFalse(worker.submit(rows[2]))
            self.assertEqual(worker._ledger.latest(rows[1]['artifact_id'])['state'], 'accepted')
            self.assertEqual(worker._ledger.latest(rows[2]['artifact_id'])['state'], 'disabled')
        finally:
            release.set()
            summary = worker.finish()
        self.assertFalse(worker.thread.is_alive())
        self.assertEqual(calls, [r['artifact_id'] for r in rows[:2]])
        self.assertEqual(summary['ledger_counts']['completed'], 2)
        self.assertEqual(summary['ledger_stats']['outcomes'], {'CANCELLED': 1, 'SUCCESS': 1})
        recovered = self.worker(execute_call=convert)
        recovered.configure_ledger(path)
        recovered.set_enabled(False)
        self.assertEqual(recovered.resume_deferred()['admitted'], 0)
        recovered.set_enabled(True)
        self.assertEqual(recovered.resume_deferred()['admitted'], 1)
        self.assertEqual(recovered.finish()['ledger_counts']['completed'], 3)
        self.assertFalse(recovered.thread.is_alive())
        self.assertEqual(calls, [r['artifact_id'] for r in rows[:3]])
        self.assert_snapshot(sources)

    def test_real_receipt_then_ledger_failure_reopens_without_duplicate_publication(self):
        path, rows = self.fixture()
        row = rows[0]
        Path(row['path']).write_bytes(self.original)
        row.update(file_fingerprint(Path(row['path'])))
        row.update(synced_bytes=row['bytes'], synced_sha256=row['sha256'], source_end=row['bytes'])
        (path.parent/'artifacts'/(row['artifact_id']+'.json')).write_text(json.dumps(row))
        sources = self.snapshot([r['path'] for r in rows])
        reports = []
        def convert(request, sources, cancel):
            if not reports:
                report = self.run_conversion(sources, operation_id='f'*32)
            else:
                # Replay the engine against its committed destination. Operation
                # reports themselves are exclusive, immutable publications.
                settings = load(self.config)
                segment = stage_report(settings, sources[0],
                                       Path(reports[0]['output_directory']), None)
                engine = {}
                convert_segment(settings, sources[0], segment, False, engine,
                                cancel=cancel, invoke_call=self.invoke)
                report = {**reports[0], 'status': 'SUCCESS', 'segments': [segment],
                          'converter': engine}
            reports.append(report)
            return report
        worker = self.worker(execute_call=convert)
        worker.configure_ledger(path)
        append = worker._ledger.append
        def fail_completed(artifact, state, *args, **kwargs):
            if state == 'completed':
                raise OSError(errno.ENOSPC, 'ledger full after real receipt')
            return append(artifact, state, *args, **kwargs)
        with patch.object(worker._ledger, 'append', fail_completed):
            self.assertTrue(worker.submit(row))
            with self.assertRaises(AutoWorkerError) as caught:
                worker.finish()
        self.assertFalse(worker.thread.is_alive())
        self.assertIn('ledger full', caught.exception.summary['background_error'])
        committed = self.committed(reports[0])
        ledger = AutoLedger(path)
        try:
            self.assertEqual(ledger.latest(row['artifact_id'])['state'], 'processing')
        finally:
            ledger.close()
        calls = self.conversion_calls()
        recovered = self.worker(execute_call=convert)
        recovered.configure_ledger(path)
        with patch('gnss_logger.conversion.results.publish_exclusive') as publish:
            self.assertEqual(recovered.resume_deferred()['admitted'], 1)
            summary = recovered.finish()
        publish.assert_not_called()
        self.assertFalse(recovered.thread.is_alive())
        self.assertEqual(reports[-1]['segments'][0]['status'], 'ALREADY_CONVERTED')
        self.assertEqual(summary['ledger_counts']['completed'], 1)
        self.assertEqual(summary['ledger_stats']['epochs']['published_obs_epochs'], 1)
        self.assertEqual(self.conversion_calls(), calls)
        self.assert_snapshot(committed)
        self.assert_snapshot(sources)


if __name__ == '__main__':
    unittest.main()
