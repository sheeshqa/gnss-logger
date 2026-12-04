"""Read-only Stage 4.7a inventory/replay; writes only a new evidence directory.

No recorder, serial device, converter, TEC or ROTI is launched. The production
TimeResolver is deliberately unchanged. Real excerpts stay OUTSIDE Git.
"""
from __future__ import annotations

import argparse
from collections import Counter, deque
from datetime import datetime, timedelta, timezone
import hashlib
import json
import mmap
from pathlib import Path
import struct
import sys
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from gnss_logger.device.ubx import checksum, rawx
from gnss_logger.recording.time_policy import TimeResolver


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)


def fingerprint(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return dict(bytes=Path(path).stat().st_size, sha256=digest.hexdigest())


def production_snapshot():
    return {str(path.relative_to(REPO)): fingerprint(path)
            for path in sorted((REPO / 'gnss_logger').rglob('*.py'))}


def inputs(root):
    f9p = load(root / 'reports/f9p_daily_20261201/verification.json')
    x20p = load(root / 'reports/x20p_daily_20261202/audit.json')
    expected = {}
    def add(path, known=None):
        path = str(Path(path).resolve())
        if known and 'sha256' in known:
            value = dict(bytes=known.get('bytes', known.get('size')), sha256=known['sha256'])
            if expected.get(path) and expected[path] != value:
                raise ValueError('Contradictory saved fingerprint: ' + path)
            expected[path] = value
        else:
            expected.setdefault(path, None)

    datasets = []
    for label, saved, base in (
            ('F9P', f9p, Path(f9p['recording']['paths']['attempt'])),
            ('X20P', x20p, Path(x20p['base']))):
        manifest = load(base / 'manifest.json')
        primary = next(row for row in manifest['artifacts'] if row['kind'] == 'PRIMARY')
        add(primary['path'], primary)
        for filename in ('manifest.json', 'manifest.start.json', 'report.json',
                         'receipts.jsonl', 'projection-ranges.jsonl', 'events.jsonl'):
            add(base / filename)
        for row in saved.get('hash_verified_artifacts', saved.get('checked', [])):
            add(row['path'], row)
        operations = []
        for conversion in saved['conversions']:
            report_path = Path(conversion['report'])
            add(report_path)
            operation = load(report_path)
            operations.append(operation)
            config = Path(operation.get('config_path', ''))
            if config.is_file():
                add(config)
            converter = operation.get('converter', {})
            if converter.get('path'):
                add(converter['path'], converter)
            for segment in operation['segments']:
                add(segment['source']['path'], segment['source'])
                for kind, path in segment.get('published_outputs', {}).items():
                    add(path, segment.get('output_fingerprints', {}).get(kind))
        datasets.append(dict(label=label, saved=saved, manifest=manifest,
                             primary=Path(primary['path']), base=base, operations=operations))
    for path in (root / 'reports/f9p_daily_20261201/verification.json',
                 root / 'reports/x20p_daily_20261202/audit.json',
                 root / 'reports/x20p_daily_20261202/phase_validity_verification.json',
                 root / 'conversion.local.toml'):
        if path.is_file():
            add(path)
    if f9p.get('recovery_report'):
        add(f9p['recovery_report'])
        recovery = load(f9p['recovery_report'])
        for segment in recovery['segments']:
            for kind, path in segment.get('published_outputs', {}).items():
                add(path, segment.get('output_fingerprints', {}).get(kind))
    return datasets, expected


def inventory(expected):
    rows = []
    for name, known in expected.items():
        path = Path(name)
        row = dict(path=name, exists=path.is_file(), expected=known)
        if row['exists']:
            row['actual'] = fingerprint(path)
            row['matches_expected'] = known is None or row['actual'] == known
        else:
            row['matches_expected'] = False
        rows.append(row)
    return rows


def excerpt(primary, receipts, output, label, start, end):
    """Copy an exact SMALL frame-aligned range, never rename/mutate the input."""
    if end - start > 2 * 1024 * 1024:
        raise ValueError('Excerpt budget exceeded')
    path = output / (label + '.ubx')
    with primary.open('rb') as source, path.open('xb') as target:
        source.seek(start)
        payload = source.read(end - start)
        if len(payload) != end - start:
            raise ValueError('Truncated original during excerpt')
        target.write(payload)
    offset = 0
    counts = Counter()
    signals = Counter()
    while offset < len(payload):
        if payload[offset:offset + 2] != b'\xb5\x62':
            raise ValueError('Excerpt is not frame aligned')
        cls, msg, length = struct.unpack_from('<BBH', payload, offset + 2)
        finish = offset + length + 8
        if finish > len(payload) or checksum(payload[offset + 2:finish - 2]) != payload[finish - 2:finish]:
            raise ValueError('Invalid excerpt checksum/tail')
        counts[f'{cls:02X}-{msg:02X}'] += 1
        if (cls, msg) == (2, 0x15):
            for item in rawx(payload[offset + 6:finish - 2])['measurements']:
                signals[f"{item['gnss_id']}:{item['sig_id']}"] += 1
        offset = finish
    schedule = []
    with receipts.open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            if row['end'] > start and row['start'] < end:
                schedule.append(dict(original_start=row['start'], original_end=row['end'],
                    start=max(start, row['start']) - start, end=min(end, row['end']) - start,
                    sequence=row['sequence'], monotonic_ns=row['monotonic_ns'],
                    received_utc=row['received_utc']))
            if row['start'] >= end:
                break
    if (not schedule or schedule[0]['start'] != 0 or schedule[-1]['end'] != end - start
            or any(a['end'] != b['start'] for a, b in zip(schedule, schedule[1:]))):
        raise ValueError('Excerpt receipts do not cover the range')
    result = dict(path=str(path), source=str(primary), source_range=dict(start=start, end=end),
                  fingerprint=fingerprint(path), messages=dict(counts), rawx_signals=dict(signals),
                  receipt_mapping='first original receipt whose end covers frame end',
                  scientific_input=True, git_distribution='NOT APPROVED; external evidence only')
    schedule_path = output / (label + '.receipts.json')
    write(schedule_path, schedule)
    result['receipts'] = str(schedule_path)
    write(output / (label + '.provenance.json'), result)
    return result


def replay(dataset, output):
    started = time.monotonic()
    manifest = dataset['manifest']
    primary = dataset['primary']
    receipts_path = dataset['base'] / 'receipts.jsonl'
    class ObservedResolver(TimeResolver):
        def _drop(self, reason):
            self.last_drop = reason
            super()._drop(reason)
    resolver = ObservedResolver(manifest['parameters']['expected_hz'])
    messages = Counter()
    drops = []
    raw_digest = hashlib.sha256()
    raw_count = 0
    previous_gps = None
    recent_raw = deque(maxlen=3)
    wanted = {}
    windows = []
    receipts_count = 0
    with primary.open('rb') as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data, \
            receipts_path.open(encoding='utf-8') as receipts:
        receipt = json.loads(next(receipts))
        receipts_count += 1
        frontier = receipt['end']
        if receipt['start'] != 0:
            raise ValueError('Receipts do not start at zero')
        offset = 0
        while offset < len(data):
            if data[offset:offset + 2] != b'\xb5\x62':
                raise ValueError('Non-UBX primary byte at ' + str(offset))
            cls, msg, length = struct.unpack_from('<BBH', data, offset + 2)
            end = offset + length + 8
            if end > len(data):
                raise ValueError('Incomplete primary frame')
            while receipt['end'] < end:
                receipt = json.loads(next(receipts))
                receipts_count += 1
                if receipt['start'] != frontier:
                    raise ValueError('Receipt continuity violation')
                frontier = receipt['end']
            frame = (cls, msg, data[offset + 6:end - 2])
            messages[f'{cls:02X}-{msg:02X}'] += 1
            generation = resolver.generation
            anchor = resolver.candidate or resolver.anchor
            resolver.last_drop = None
            resolver.update(frame, receipt['monotonic_ns'])
            gps = None
            if (cls, msg) == (2, 0x15):
                tow, week = struct.unpack_from('<dH', frame[2])
                gps = datetime(1980, 1, 6) + timedelta(weeks=week, seconds=tow)
                raw_digest.update((gps.isoformat() + '\n').encode('ascii'))
                raw_count += 1
                if raw_count == 120:
                    windows.append(('prefix120', 0, end))
            if resolver.generation != generation:
                row = dict(offset=offset, reason=resolver.last_drop, generation=resolver.generation,
                           frame=f'{cls:02X}-{msg:02X}', received_utc=receipt['received_utc'])
                if anchor:
                    row['arrival_since_anchor_s'] = (receipt['monotonic_ns'] - anchor['ns']) / 1e9
                if gps:
                    row.update(rawx_GPS=gps.isoformat(),
                               rawx_delta_s=(gps - previous_gps).total_seconds() if previous_gps else None)
                drops.append(row)
                if row['reason'] not in wanted:
                    wanted[row['reason']] = dict(start=recent_raw[0] if recent_raw else offset,
                                                  until=raw_count + 3, end=None)
            for window in wanted.values():
                if window['end'] is None and raw_count >= window['until']:
                    window['end'] = end
            if gps:
                recent_raw.append(offset)
                previous_gps = gps
            offset = end
        while True:
            line = receipts.readline()
            if not line:
                break
            receipt = json.loads(line)
            receipts_count += 1
            if receipt['start'] != frontier:
                raise ValueError('Trailing receipt continuity violation')
            frontier = receipt['end']
        if frontier != len(data):
            raise ValueError('Receipt frontier does not cover primary exactly')
        for reason, window in wanted.items():
            windows.append((reason, window['start'], window['end'] or len(data)))
    excerpts = [excerpt(primary, receipts_path, output, dataset['label'] + '-' + label, start, end)
                for label, start, end in windows]
    result = dict(label=dataset['label'], bytes=primary.stat().st_size, messages=dict(messages),
                  rawx_epochs=raw_count, rawx_GPS_sequence_sha256=raw_digest.hexdigest(),
                  receipts=receipts_count, drops=drops, drop_counts=dict(Counter(r['reason'] for r in drops)),
                  excerpts=excerpts, elapsed_s=round(time.monotonic() - started, 3),
                  checksum_scope='full-file SHA256 + checksum verification of every extracted frame; '
                                 'full replay checks framing and uses unchanged decoder, not independent decoder')
    if raw_count != dataset['saved']['rawx_epochs']:
        raise ValueError('RAWX count differs from saved audit')
    if dataset['label'] == 'F9P':
        if drops != dataset['saved']['time_resolver_drops']:
            raise ValueError('F9P drop trace differs from saved verification')
        if messages != Counter(dataset['saved']['messages']):
            raise ValueError('F9P message counts differ')
    result['matches_saved_counts_and_available_drop_trace'] = True
    write(output / (dataset['label'] + '-replay.json'), result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gnss-root', type=Path, default=REPO.parents[1])
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.output.resolve()
    root = args.gnss_root.resolve()
    if output == root or output.is_relative_to(root / 'data') or output.is_relative_to(root / 'internal'):
        raise ValueError('Output must not be a source-data directory')
    output.mkdir(parents=True, exist_ok=False)
    code = production_snapshot()
    datasets, expected = inputs(root)
    before = inventory(expected)
    write(output / 'inventory-before.json', before)
    if any(not row['matches_expected'] for row in before):
        raise ValueError('Missing or changed input; see inventory-before.json')
    write(output / 'source-snapshot.json', code)
    replays = []
    for dataset in datasets:
        print('REPLAY_START', dataset['label'], flush=True)
        replays.append(replay(dataset, output))
        print('REPLAY_PASS', dataset['label'], flush=True)
    after = inventory(expected)
    write(output / 'inventory-after.json', after)
    result = dict(passed=before == after and code == production_snapshot(),
                  created_utc=datetime.now(timezone.utc).isoformat(),
                  protected_inputs=len(before), protected_inputs_unchanged=before == after,
                  production_unchanged=code == production_snapshot(),
                  replays=[dict(label=r['label'], rawx=r['rawx_epochs'], drops=r['drop_counts'],
                                elapsed_s=r['elapsed_s']) for r in replays],
                  native_convbin_launched=False, hardware_opened=False,
                  scientific_processing=False, corpus_in_git=False)
    write(output / 'evidence-summary.json', result)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
