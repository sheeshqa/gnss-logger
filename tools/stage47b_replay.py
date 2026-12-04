"""Offline production projection against immutable 4.7a inputs; no converter/COM.

Large replay payloads live in a TemporaryDirectory and are removed only after
byte/range/fingerprint verification. JSON evidence remains. No original moves.
"""
import argparse
from collections import Counter
from datetime import datetime, timedelta
import hashlib
import json
import mmap
from pathlib import Path
import shutil
import struct
import tempfile
import time

from stage47a_evidence import (REPO, fingerprint, inputs, inventory, load,
                               production_snapshot, write)
from gnss_logger.recording.projection import Projection


def replay_snapshot():
    # GUI/Auto integration may proceed independently; freeze only the actual
    # dependency tree used by this direct offline Projection execution.
    result = {path: value for path, value in production_snapshot().items()
            if path.replace('\\', '/').startswith(('gnss_logger/recording/', 'gnss_logger/capture/',
                                'gnss_logger/device/'))
            or path.replace('\\', '/') in ('gnss_logger/session.py', 'gnss_logger/timebase.py')}
    if not result:
        raise ValueError('Replay dependency snapshot cannot be empty')
    return result


def project(dataset, evidence):
    started = time.monotonic()
    source = dataset['primary']
    if shutil.disk_usage(evidence).free < source.stat().st_size + 256 * 1024 * 1024:
        raise OSError('Insufficient free space for isolated projection plus 256 MiB reserve')
    with tempfile.TemporaryDirectory(prefix='projection-' + dataset['label'] + '-', dir=evidence) as temporary:
        scratch = Path(temporary)
        internal = scratch / 'metadata'
        internal.mkdir()
        receipt_path = dataset['base'] / 'receipts.jsonl'
        with receipt_path.open(encoding='utf-8') as stream:
            first = json.loads(next(stream))
        owners = {key: first[key] for key in ('run_id', 'attempt_id', 'connection_id', 'journal_id')}
        events = Counter()
        def emit(kind, reason, details):
            events[kind + ':' + reason] += 1
        projection = Projection(internal, scratch / 'user', dataset['manifest']['parameters']['station'],
            owners, source, dataset['manifest']['parameters']['expected_hz'], emit)
        completed = False
        receipt_count = 0
        try:
            with receipt_path.open(encoding='utf-8') as stream:
                for line in stream:
                    receipt = json.loads(line)
                    projection.receipts.append(receipt)
                    projection.received_end = receipt['end']
                    receipt_count += 1
                    if receipt_count % 1024 == 0:
                        projection.primary_end = receipt['end']
                        projection.sync_receipts(receipt['end'])
                        while projection.read_offset < projection.receipt_frontier:
                            projection.advance()
            projection.primary_end = source.stat().st_size
            projection.sync_receipts(projection.primary_end)
            projection.finish(True, 'offline_replay_end')
            completed = True
        finally:
            if not completed:
                projection.finish(False, 'offline_replay_failure')
        snapshot = projection.snapshot()
        records = {}
        for path in projection.artifact_directory.glob('*.json'):
            if '.open.' in path.name or '.failed.' in path.name:
                continue
            row = load(path)
            actual = fingerprint(Path(row['path']))
            if actual != dict(bytes=row['bytes'], sha256=row['sha256']) or row['state'] != 'CLOSED_COMPLETE':
                raise ValueError('Replay output is not closed/read-back verified')
            records[row['artifact_id']] = row
        raw_count = 0
        gps_digest = hashlib.sha256()
        raw_by_kind = Counter()
        messages = Counter()
        by_artifact = Counter()
        frontier = 0
        with source.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as original, \
                projection.ranges.path.open(encoding='utf-8') as ranges:
            for line in ranges:
                span = json.loads(line)
                if span['start'] != frontier:
                    raise ValueError('Source ranges have a hole or duplicate')
                frontier = span['end']
                if span['kind'] != 'FRAME':
                    raise ValueError('These clean reference primaries must contain FRAME ranges only')
                artifact = records[span['artifact_id']]
                if by_artifact[span['artifact_id']] != span['destination_offset']:
                    raise ValueError('Destination ranges overlap or omit bytes')
                with Path(artifact['path']).open('rb') as target:
                    target.seek(span['destination_offset'])
                    cursor = span['start']
                    while cursor < span['end']:
                        end = min(cursor + 1024 * 1024, span['end'])
                        if target.read(end - cursor) != original[cursor:end]:
                            raise ValueError('Projected bytes differ from primary source range')
                        cursor = end
                by_artifact[span['artifact_id']] += span['end'] - span['start']
                cursor = span['start']
                while cursor < span['end']:
                    cls, msg, length = struct.unpack_from('<BBH', original, cursor + 2)
                    end = cursor + length + 8
                    if original[cursor:cursor + 2] != b'\xb5\x62' or end > span['end']:
                        raise ValueError('Range boundary cuts a UBX frame')
                    messages[f'{cls:02X}-{msg:02X}'] += 1
                    if (cls, msg) == (2, 0x15):
                        tow, week = struct.unpack_from('<dH', original, cursor + 6)
                        gps = datetime(1980, 1, 6) + timedelta(weeks=week, seconds=tow)
                        gps_digest.update((gps.isoformat() + '\n').encode('ascii'))
                        raw_count += 1
                        raw_by_kind[artifact['kind']] += 1
                    cursor = end
        if frontier != source.stat().st_size:
            raise ValueError('Ranges do not cover the whole input')
        if any(by_artifact[key] != row['bytes'] for key, row in records.items()):
            raise ValueError('Output bytes are not fully explained by source ranges')
        if raw_count != dataset['saved']['rawx_epochs']:
            raise ValueError('RAWX count changed')
        baseline_path = REPO.parents[1] / 'reports/stage47a-20261203-01' / (dataset['label'] + '-replay.json')
        baseline = load(baseline_path)
        if gps_digest.hexdigest() != baseline['rawx_GPS_sequence_sha256']:
            raise ValueError('RAWX time/order differs from fixed 4.7a baseline')
        dated = sum(row['kind'] == 'DAILY' for row in records.values())
        if dated != 3:
            raise ValueError(f'Expected reset and UTC-midnight to give three dated sections, got {dated}')
        if not snapshot['finished'] or snapshot['failed'] or snapshot['pending_bytes'] or snapshot['backlog_bytes']:
            raise ValueError('Replay did not fully finish')
        result = dict(label=dataset['label'], rawx_epochs=raw_count, rawx_by_kind=dict(raw_by_kind),
            rawx_GPS_sequence_sha256=gps_digest.hexdigest(), messages=dict(messages),
            receipt_count=receipt_count, source=fingerprint(source), dated_segments=dated,
            total_segments=len(records), events=dict(events), time_policy=projection.time.policy(),
            time_checkpoint=projection.time.snapshot(), byte_ranges_exact=True,
            all_outputs_read_back_verified=True, eligible_bytes=snapshot['eligible_bytes'],
            projected_bytes=snapshot['projected_bytes'], pending_bytes=snapshot['pending_bytes'],
            backlog_bytes=snapshot['backlog_bytes'], payloads_retained=False,
            artifacts=[{key: row.get(key) for key in ('artifact_id', 'kind', 'bytes', 'sha256',
                        'utc_day', 'generation', 'close_reason', 'first_rawx_utc', 'last_rawx_utc')}
                       for row in records.values()],
            elapsed_s=round(time.monotonic() - started, 3))
        write(evidence / (dataset['label'] + '-projection.json'), result)
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    root = REPO.parents[1]
    before_code = replay_snapshot()
    datasets, expected = inputs(root)
    before = inventory(expected)
    write(output / 'inventory-before.json', before)
    if any(not row['matches_expected'] for row in before):
        raise ValueError('Reference input changed or missing')
    write(output / 'source-snapshot.json', before_code)
    results = []
    for dataset in datasets:
        print('PROJECTION_START', dataset['label'], flush=True)
        results.append(project(dataset, output))
        print('PROJECTION_PASS', dataset['label'], flush=True)
    after = inventory(expected)
    write(output / 'inventory-after.json', after)
    result = dict(passed=before == after and before_code == replay_snapshot(),
        inputs_unchanged=before == after, replay_dependencies_unchanged=before_code == replay_snapshot(),
        protected_inputs=len(before), rawx_epochs=[row['rawx_epochs'] for row in results],
        dated_segments=[row['dated_segments'] for row in results],
        native_convbin_launched=False, hardware_opened=False, scientific_processing=False,
        payloads_retained=False)
    write(output / 'summary.json', result)
    print(json.dumps(result), flush=True)
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
