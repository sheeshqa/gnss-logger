"""Read-only storage-policy research; only new evidence and synthetic fixtures.

No retention policy is applied. Existing primary, segment and RINEX files are
never renamed, deleted, rewritten or copied by this tool.
"""
import argparse
import contextlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import unittest

from stage47a_evidence import REPO, fingerprint, inputs, load, write
from stage47a_regression import snapshot
from stage47e_evidence import BASELINE


CASES = [
    'test_stage47g_recording.RecordingLayoutTests.test_primary_only_root_does_not_enable_projection',
    'test_stage47g_recording.RecordingLayoutTests.test_projection_descriptor_precedes_callback_and_replays_prefix',
    'test_stage47g_layout.LayoutTests.test_primary_moves_once_and_recovery_is_idempotent',
    'test_stage47g_layout.LayoutTests.test_crash_after_move_requires_explicit_mapping_reconciliation',
    'test_stage47g_history.HumanHistoryTests.test_legacy_roles_preserve_identity_integrity_and_presence',
    'test_stage47f_recovery.RecoveryTests.test_pair_and_obs_only_repeat_verify_receipt_without_converter_or_publication',
    'test_stage47f_recovery.RecoveryTests.test_changed_output_and_forged_receipt_refuse_without_overwrite',
    'test_stage47f_recovery.RecoveryTests.test_blocked_worker_remains_recoverable_after_original_output_is_restored',
]


def sizes(paths):
    return {str(path): path.stat().st_size for path in sorted(set(paths))}


def dataset_storage(dataset):
    from gnss_logger.recording.schema import validate_record
    manifest = validate_record(dataset['manifest'])
    base = dataset['base']
    primary = next(row for row in manifest['artifacts'] if row['kind'] == 'PRIMARY')
    segments = {}
    for path in sorted((base/'artifacts').glob('*.json')):
        if path.name.endswith(('.open.json', '.failed.json')):
            continue
        record = validate_record(load(path))
        if record['kind'] not in ('DAILY', 'UNDATED') or record['state'] != 'CLOSED_COMPLETE':
            continue
        if (record['run_id'], record['attempt_id'], record['journal_id']) != (
                manifest['run_id'], manifest['attempt_id'], primary['artifact_id']):
            raise ValueError('Derived artifact ownership mismatch: '+str(path))
        artifact = Path(record['path'])
        if artifact.stat().st_size != record['bytes']:
            raise ValueError('Derived artifact size mismatch: '+str(artifact))
        segments[record['artifact_id']] = dict(path=str(artifact), kind=record['kind'],
                                              bytes=record['bytes'], sha256=record['sha256'])
    metadata = sizes(path for path in base.rglob('*')
                     if path.is_file() and '.ubx' not in path.name.lower())
    operations = list(dataset['operations'])
    if dataset['saved'].get('recovery_report'):
        operations.append(load(Path(dataset['saved']['recovery_report'])))
    published = sizes(Path(path) for operation in operations for segment in operation['segments']
                      for kind, path in segment.get('published_outputs', {}).items()
                      if kind in ('obs', 'nav'))
    projection = manifest['projection']
    indices = {name: dict(path=projection[name]['path'], bytes=projection[name]['bytes'])
               for name in ('receipt_index', 'range_index')}
    primary_bytes = Path(primary['path']).stat().st_size
    if primary_bytes != primary['bytes']:
        raise ValueError('Primary size differs from manifest')
    segment_bytes = sum(row['bytes'] for row in segments.values())
    metadata_bytes = sum(metadata.values())
    rinex_bytes = sum(published.values())
    full = primary_bytes + segment_bytes + metadata_bytes + rinex_bytes
    return dict(label=dataset['label'], run_id=manifest['run_id'], attempt_id=manifest['attempt_id'],
                manifest_path=str(base/'manifest.json'), primary=dict(path=str(dataset['primary']),
                bytes=primary_bytes, sha256=primary['sha256']), segments=list(segments.values()),
                derived_bytes=segment_bytes, metadata_files=metadata, metadata_bytes=metadata_bytes,
                indices=indices, published_rinex_files=published, published_rinex_bytes=rinex_bytes,
                measured_total_bytes=full, derived_fraction_of_measured_total=segment_bytes/full,
                projection_accounting={key: projection[key] for key in (
                    'projected_bytes', 'opaque_bytes', 'tail_bytes', 'pending_bytes', 'backlog_bytes')},
                model=dict(primary_only_same_metadata_and_selected_rinex_bytes=full-segment_bytes,
                           economical_after_all_segment_evictions_bytes=full-segment_bytes,
                           warning='MODELS ONLY; no artifact was evicted; metadata retained; RINEX subset as listed'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    evidence = args.output.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    protected = load(BASELINE)
    before = {path: fingerprint(Path(path)) for path in protected}
    write(evidence/'protected-before.json', before)
    if len(before) != 93 or before != protected:
        raise ValueError('Protected inventory changed before storage study')
    code = snapshot()
    write(evidence/'source-snapshot.json', code)
    datasets, _ = inputs(REPO.parents[1])
    rows = [dataset_storage(dataset) for dataset in datasets]
    write(evidence/'storage-study.json', dict(created_utc=datetime.now(timezone.utc).isoformat(),
        datasets=rows, measurement_scope='Existing attempts and published OBS/NAV referenced by saved daily audits; '
        'not all conversions, disk allocation or prediction of future receiver traffic',
        retention_applied=False, primary_deleted=False))
    sys.path[:0] = [str(REPO/'tests'), str(REPO)]
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    with (evidence/'focused-tests.txt').open('x', encoding='utf-8') as stream, \
            contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        suite = unittest.defaultTestLoader.loadTestsFromNames(CASES)
        result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    from gnss_logger.application.recording import run_recording
    from gnss_logger.recording.contracts import DeviceBinding, RecordSettings
    settings = RecordSettings(evidence/'unused-metadata', 'SYNTHETIC',
        DeviceBinding('ZED-F9P', 1, 2, usb_serial='synthetic'), 1)
    rejected = False
    try:
        run_recording(settings, worker=object())
    except ValueError as error:
        rejected = str(error) == 'Automatic conversion requires daily_root'
    after = {path: fingerprint(Path(path)) for path in protected}
    previous = REPO.parents[1]/'reports/stage47g-acceptance-20261211-02/regression-final.json'
    prior = load(previous)
    prior_snapshot = load(previous.with_name('regression-source-snapshot.json'))
    summary = dict(schema_id='stage47h.research', schema_version=1,
        created_utc=datetime.now(timezone.utc).isoformat(), tests=result.testsRun,
        failures=len(result.failures), errors=len(result.errors), skips=len(result.skipped),
        primary_only_auto_rejected=rejected,
        protected_count=len(after), protected_unchanged=after == before == protected,
        source_snapshot_match=code == snapshot(), previous_regression=str(previous),
        previous_regression_matches_current=prior['passed'] and prior_snapshot == code,
        retention_applied=False, new_policies_implemented=False)
    summary['passed'] = (result.wasSuccessful() and summary['protected_unchanged']
                         and summary['source_snapshot_match'] and rejected
                         and summary['previous_regression_matches_current'])
    write(evidence/'protected-after.json', after)
    write(evidence/'summary.json', summary)
    print(json.dumps(dict(summary=summary, dataset_totals=[{k: row[k] for k in (
        'label', 'derived_bytes', 'metadata_bytes', 'published_rinex_bytes', 'measured_total_bytes',
        'derived_fraction_of_measured_total')} for row in rows]), ensure_ascii=False))
    return 0 if summary['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
