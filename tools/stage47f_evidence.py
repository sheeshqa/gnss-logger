"""Exclusive Stage 4.7f matrix and final audit; protected inputs are read only."""
import argparse
import contextlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
import unittest

from stage47a_evidence import REPO, fingerprint, load, write
from stage47a_regression import snapshot

BASELINE = REPO.parents[1]/'reports/stage47d-final-20261210-01/inventory-final.json'
MODULES = ('test_stage47f_faults', 'test_stage47f_crash', 'test_stage47f_gui', 'test_stage47f_recovery',
           'test_conversion_cancel_integration', 'test_gui_conversion', 'test_stage23_crash')
CASES = (
    'test_stage31_conversion.ConversionTests.test_record_dispatches_only_committed_segments_to_worker',
    'test_stage31_conversion.ConversionTests.test_record_worker_publishes_outputs_and_batch_can_reuse_them',
    'test_stage44_integration.IntegrationTests.test_real_auto_queue_off_and_cancel_keep_already_accepted_work',
    'test_stage44_integration.IntegrationTests.test_manual_recording_and_shutdown_are_independent',
    'test_stage2_record.RecordTests.test_short_write_retains_accepted_prefix_and_reports_remainder',
    'test_stage2_record.RecordTests.test_write_flush_and_close_errors_never_succeed',
    'test_stage2_record.RecordTests.test_fsync_failure_reports_unsynced_bytes',
    'test_stage2_record.RecordTests.test_checkpoint_publication_error_preserves_all_received_bytes',
    'test_stage2_record.RecordTests.test_report_failure_is_reflected_by_authoritative_manifest',
    'test_stage23_projection.ProjectionTests.test_short_write_fsync_and_index_failures',
    'test_stage23_projection.ProjectionTests.test_artifact_metadata_failure_keeps_primary',
    'test_stage47g_layout.LayoutTests.test_crash_after_move_requires_explicit_mapping_reconciliation',
)


class MatrixResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.rows = []

    def startTest(self, test):
        self.test_started = time.monotonic()
        super().startTest(test)

    def record(self, test, outcome, detail=None):
        row = dict(test=test.id(), outcome=outcome, detail=detail,
                   elapsed_s=round(time.monotonic()-self.test_started, 6))
        if outcome in ('FAIL', 'ERROR') and isinstance(getattr(test, 'root', None), Path):
            from itertools import islice
            diagnostics = []
            for path in islice(test.root.rglob('report.json'), 5):
                try:
                    diagnostics.append(dict(path=str(path), report=load(path)))
                except (OSError, ValueError) as error:
                    diagnostics.append(dict(path=str(path), error=str(error)))
            row['fixture_diagnostics'] = diagnostics
        self.rows.append(row)

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, 'PASS')

    def addFailure(self, test, error):
        super().addFailure(test, error)
        self.record(test, 'FAIL', self._exc_info_to_string(error, test))

    def addError(self, test, error):
        super().addError(test, error)
        self.record(test, 'ERROR', self._exc_info_to_string(error, test))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.record(test, 'SKIP', reason)

    def addSubTest(self, test, subtest, error):
        super().addSubTest(test, subtest, error)
        if error is not None:
            self.record(subtest, 'SUBTEST_FAILURE', self._exc_info_to_string(error, test))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=('matrix', 'final'))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--native', type=Path)
    args = parser.parse_args()
    directory = args.output.resolve()
    if not directory.is_dir():
        parser.error('Output directory must already contain protected-before.json')
    if args.phase == 'matrix':
        os.environ['QT_QPA_PLATFORM'] = 'offscreen'
        sys.path[:0] = [str(REPO/'tests'), str(REPO)]
        before = snapshot()
        with (directory/'fault-matrix.txt').open('x', encoding='utf-8') as stream, \
                contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            suite = unittest.defaultTestLoader.loadTestsFromNames(MODULES + CASES)
            result = unittest.TextTestRunner(stream=stream, verbosity=2,
                                            resultclass=MatrixResult).run(suite)
        summary = dict(schema='stage47f.matrix.v1', tests=result.testsRun,
                       failures=len(result.failures), errors=len(result.errors),
                       rows=result.rows, source_snapshot_match=before == snapshot(),
                       created_utc=datetime.now(timezone.utc).isoformat())
        summary['passed'] = result.wasSuccessful() and summary['source_snapshot_match']
        write(directory/'fault-matrix.json', summary)
    else:
        if args.native is None:
            parser.error('--native summary JSON required for final audit')
        expected = load(BASELINE)
        before = load(directory/'protected-before.json')
        current = {p: fingerprint(Path(p)) for p in expected}
        regression = load(directory/'regression-final.json')
        tested = load(directory/'regression-source-snapshot.json')
        matrix = load(directory/'fault-matrix.json')
        native = load(args.native)
        summary = dict(schema='stage47f.final.v1', protected_count=len(current),
                       protected_unchanged=current == before == expected,
                       regression=regression, matrix_passed=matrix['passed'],
                       regression_source_match_now=tested == snapshot(),
                       native_summary=str(args.native.resolve()), native=native,
                       created_utc=datetime.now(timezone.utc).isoformat())
        summary['audit_passed'] = (len(current) == 93 and summary['protected_unchanged'] and
                                  summary['regression_source_match_now'] and
                                  matrix['source_snapshot_match'] and
                                  native.get('fingerprints_unchanged') is True)
        summary['acceptance_blockers'] = [row['test'] for row in matrix['rows']
                                          if row['outcome'] not in ('PASS', 'SKIP')]
        summary['passed'] = (len(current) == 93 and summary['protected_unchanged'] and
                             regression['passed'] and summary['regression_source_match_now'] and
                             matrix['passed'] and native.get('passed') is True)
        write(directory/'protected-after.json', current)
        write(directory/'summary.json', summary)
    console = {k: v for k, v in summary.items() if k not in ('rows', 'native')}
    if 'native' in summary:
        console['native_passed'] = summary['native'].get('passed')
    print(json.dumps(console, ensure_ascii=False))
    return 0 if summary['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
