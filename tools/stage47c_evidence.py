"""Isolated Stage 4.7c evidence from saved originals; never distribute the UBX corpus.

Native execution requires explicit parent core-freeze confirmation. --skip-native
only validates and records the protected input inventory and saved operation setup.
"""
from __future__ import annotations

import argparse
from dataclasses import fields
from datetime import datetime, timedelta
import hashlib
from itertools import zip_longest
import json
import mmap
from pathlib import Path
import sqlite3
import struct
import subprocess
import sys
import threading
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from stage47a_evidence import fingerprint, inputs, inventory, load, write
from gnss_logger.conversion.config import Settings
from gnss_logger.conversion.engine import invoke
from gnss_logger.conversion.rinex import header, observations, timestamp
from gnss_logger.conversion.selection import Source
from gnss_logger.conversion.service import ConversionRequest, execute

CONVBIN = Path('C:/Users/user/Desktop/rtk2b/RTKLIB new/convbin.exe')
CONVBIN_SHA = '6d10e7c09ee918b296ed899cceadd502b9ee308bd7e618a59b24a953b66107c5'
ORIGIN = datetime(1980, 1, 6)


def saved_source(record):
    report = load(record['conversion_report'])
    row = report['segments'][0]['source']
    if Path(row['path']).resolve() != Path(record['source']).resolve():
        raise ValueError('Saved source path disagreement')
    if fingerprint(row['path']) != record['fingerprint'] or row['sha256'] != record['fingerprint']['sha256']:
        raise ValueError('Saved reset source fingerprint disagreement')
    return report, Source(path=Path(row['path']), **{key: row.get(key) for key in
        ('run_id', 'attempt_id', 'artifact_id', 'sha256', 'size', 'utc_day', 'receiver_model')})


def saved_settings(report, root, output):
    values = report['settings'].copy()
    values.update(executable=CONVBIN, runs_root=root / 'internal/runs', output_root=output,
                  allow_obs_without_nav=False)
    for key in ('executable', 'runs_root', 'daily_root', 'output_root'):
        values[key] = Path(values[key])
    for key in ('systems', 'observations', 'groups', 'masks'):
        values[key] = tuple(values[key])
    return Settings(**{f.name: values[f.name] for f in fields(Settings)})


def traced_invoke(trace):
    def run(args, cwd, timeout, cancel=None):
        children = []
        original = subprocess.Popen
        def spawn(*args, **kwargs):
            child = original(*args, **kwargs)
            children.append(child)
            return child
        try:
            with patch('gnss_logger.conversion.engine.subprocess.Popen', side_effect=spawn):
                result = invoke(args, cwd, timeout, cancel=cancel)
            return result
        finally:
            trace.append(dict(args=list(map(str, args)), cwd=str(cwd),
                              children=[dict(pid=p.pid, returncode=p.poll(), reaped=p.returncode is not None)
                                        for p in children]))
    return run


def obs_times(path):
    with path.open(encoding='ascii') as stream:
        _, _, scale = header(stream, 'O')
        if scale != 'GPS':
            raise ValueError('OBS time system is not GPS: ' + str(path))
        for line in stream:
            if not line.strip():
                continue
            if not line.startswith('>'):
                raise ValueError('Expected OBS epoch')
            row = line[1:].split()
            flag, count = map(int, row[6:8])
            for _ in range(count):
                if not stream.readline():
                    raise ValueError('Truncated OBS records')
            if flag in (0, 1) and count:
                yield timestamp(row).isoformat(timespec='microseconds')


def primary_times(path):
    with path.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        offset = 0
        while offset < len(data):
            if data[offset:offset+2] != b'\xb5\x62' or offset + 8 > len(data):
                raise ValueError('Invalid primary frame at ' + str(offset))
            cls, msg, length = struct.unpack_from('<BBH', data, offset + 2)
            end = offset + length + 8
            if end > len(data):
                raise ValueError('Truncated primary frame')
            if (cls, msg) == (2, 0x15):
                tow, week = struct.unpack_from('<dH', data, offset + 6)
                yield (ORIGIN + timedelta(weeks=week, seconds=tow)).isoformat(timespec='microseconds')
            offset = end


def repeat_observation_proof(first, second):
    """Permit only converter run-date header differences, never measurement edits."""
    digest = hashlib.sha256()
    differences = 0
    in_header = True
    with Path(first).open('rb') as left, Path(second).open('rb') as right:
        for a, b in zip_longest(left, right):
            if a is None or b is None:
                raise ValueError('Repeated OBS has different line count')
            label_a, label_b = a[60:80].strip(), b[60:80].strip()
            if in_header and label_a == label_b == b'PGM / RUN BY / DATE':
                differences += a != b
                continue
            if a != b:
                raise ValueError('Repeated OBS differs outside converter run-date header')
            digest.update(a)
            if label_a == b'END OF HEADER':
                in_header = False
    if in_header:
        raise ValueError('Repeated OBS has no END OF HEADER')
    return dict(passed=True, ignored_header_label='PGM / RUN BY / DATE',
                differing_run_date_lines=differences,
                all_other_lines_sha256=digest.hexdigest())


def aggregate(dataset, references, new_report, database):
    label = dataset['label']
    candidates = []
    for ref in references:
        if ref['label'] != label or not ref['source'].get('utc_day'):
            continue
        path = (ref.get('published_outputs') or {}).get('obs')
        if path:
            historical = load(ref['report'])
            segment = next(s for s in historical['segments'] if s['source']['path'] == ref['source']['path'])
            candidates.append((Path(path), segment['output_fingerprints']['obs'], ref['settings']['interval_s']))
    segment = new_report['segments'][0]
    path = segment.get('published_outputs', {}).get('obs')
    if not path:
        raise ValueError(label + ': reset OBS was not published')
    candidates.append((Path(path), segment['output_fingerprints']['obs'], new_report['settings']['interval_s']))
    unique = {}
    for path, expected, interval in candidates:
        actual = fingerprint(path)
        if actual != expected:
            raise ValueError('Published OBS fingerprint mismatch: ' + str(path))
        unique.setdefault(actual['sha256'], (path, actual, interval))
    rows = []
    with sqlite3.connect(database) as db:
        db.execute('CREATE TABLE primary_epochs (seq INTEGER PRIMARY KEY, t TEXT NOT NULL)')
        db.execute('CREATE TABLE obs_epochs (t TEXT NOT NULL)')
        db.executemany('INSERT INTO primary_epochs(t) VALUES (?)', ((t,) for t in primary_times(dataset['primary'])))
        for path, actual, interval in unique.values():
            validation = observations(path, interval)
            count = 0
            for value in obs_times(path):
                db.execute('INSERT INTO obs_epochs VALUES (?)', (value,))
                count += 1
            if count != validation['epochs']:
                raise ValueError('Indexed OBS count differs from full validator: ' + str(path))
            rows.append(dict(path=str(path), fingerprint=actual, validation=validation, indexed=count))
        primary_count, primary_unique = db.execute('SELECT count(*), count(DISTINCT t) FROM primary_epochs').fetchone()
        obs_count, obs_unique = db.execute('SELECT count(*), count(DISTINCT t) FROM obs_epochs').fetchone()
        primary_digest, obs_digest = hashlib.sha256(), hashlib.sha256()
        for (value,) in db.execute('SELECT t FROM primary_epochs ORDER BY seq'):
            primary_digest.update((value+'\n').encode('ascii'))
        for (value,) in db.execute('SELECT t FROM obs_epochs ORDER BY t'):
            obs_digest.update((value+'\n').encode('ascii'))
        expected = dataset['saved']['rawx_epochs']
        passed = (primary_count == primary_unique == obs_count == obs_unique == expected
                  and primary_digest.digest() == obs_digest.digest())
    return dict(label=label, passed=passed, expected=expected, primary_count=primary_count,
                primary_unique=primary_unique, published_obs_count=obs_count, published_obs_unique=obs_unique,
                primary_order_sha256=primary_digest.hexdigest(), obs_time_order_sha256=obs_digest.hexdigest(),
                timestamp_precision='GPS datetime rounded to nearest microsecond by Python datetime/timedelta; no additional tolerance',
                files=rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--gnss-root', type=Path, default=REPO.parents[1])
    parser.add_argument('--skip-native', action='store_true')
    parser.add_argument('--parent-core-frozen', action='store_true', help='Assert explicit parent core-freeze confirmation')
    args = parser.parse_args(argv)
    if not args.skip_native and not args.parent_core_frozen:
        parser.error('Native execution requires explicit parent core-freeze confirmation')
    root, output = args.gnss_root.resolve(), args.output.resolve()
    if (output == root or output.is_relative_to(root / 'data')
            or output.is_relative_to(root / 'internal') or output.is_relative_to(REPO)
            or output.is_relative_to(root / 'reports/stage47a-20261203-01')):
        raise ValueError('Output must be separate from protected source data')
    output.mkdir(parents=True, exist_ok=False)
    datasets, expected = inputs(root)
    references = load(root / 'reports/stage47a-20261203-01/conversion-references.json')
    records = load(root / 'reports/stage47a-20261203-01/reset-segments.json')
    for path in (CONVBIN, root / 'conversion.local.toml', root / 'reports/stage47a-20261203-01/reset-segments.json',
                 root / 'reports/stage47a-20261203-01/conversion-references.json'):
        expected.setdefault(str(path.resolve()), None)
    before = inventory(expected)
    write(output / 'inventory-before.json', before)
    if any(not row['matches_expected'] for row in before) or fingerprint(CONVBIN)['sha256'] != CONVBIN_SHA:
        raise ValueError('Protected input missing or fingerprint mismatch')
    setup = []
    for record in records:
        report, source = saved_source(record)
        settings = saved_settings(report, root, output)
        setup.append(dict(label=record['label'], source=report['segments'][0]['source'],
                          saved_settings=report['settings'], saved_args=report['segments'][0]['args'],
                          effective_allow_obs_without_nav=settings.allow_obs_without_nav))
    write(output / 'setup.json', setup)
    if args.skip_native:
        after = inventory(expected)
        write(output / 'inventory-after.json', after)
        write(output / 'summary.json', dict(native_executed=False, protected_inputs_unchanged=before == after))
        return 0 if before == after else 1
    all_results, traces, aggregates, repeats = {}, [], [], []
    try:
        for record in records:
            label = record['label']
            historical, source = saved_source(record)
            all_results[label] = {}
            for mode in ('strict', 'on', 'repeat-on'):
                folder = output / label / mode
                folder.mkdir(parents=True, exist_ok=False)
                request = ConversionRequest(output=folder, runs_root=root / 'internal/runs',
                    auto_reset_obs_without_nav=mode != 'strict')
                result = execute(request, sources=[source], settings=saved_settings(historical, root, folder),
                                 cancel=threading.Event(), invoke_call=traced_invoke(traces))
                all_results[label][mode] = result
                write(folder / 'evidence-result.json', result)
            strict, on, repeat = (all_results[label][m] for m in ('strict', 'on', 'repeat-on'))
            if (strict['exit_code'] != 3 or strict['status'] != 'INCOMPLETE_NAVIGATION'
                    or strict['segments'][0]['epoch_counts']['published_obs'] != 0
                    or any(r['exit_code'] != 3 or r['status'] != 'OBS_ONLY_INCOMPLETE_NAVIGATION'
                           or r['segments'][0]['epoch_counts']['published_obs'] != 1 for r in (on, repeat))):
                raise ValueError(label + ': unexpected strict/on outcomes')
            repeats.append(dict(label=label, **repeat_observation_proof(
                on['segments'][0]['published_outputs']['obs'],
                repeat['segments'][0]['published_outputs']['obs'])))
            aggregates.append(aggregate(next(d for d in datasets if d['label'] == label), references, on,
                                        output / (label + '-epochs.sqlite')))
    finally:
        after = inventory(expected)
        write(output / 'inventory-after.json', after)
        write(output / 'process-trace.json', traces)
        write(output / 'aggregate.json', aggregates)
        write(output / 'repeat-proof.json', repeats)
    passed = before == after and all(a['passed'] for a in aggregates) and len(aggregates) == 2 and all(
        child['reaped'] for call in traces for child in call['children']) and all(call['children'] for call in traces)
    write(output / 'summary.json', dict(passed=passed, native_executed=True, protected_inputs_unchanged=before == after,
        protected_inputs=len(before), aggregates=aggregates, native_children_reaped=all(
            child['reaped'] for call in traces for child in call['children']), corpus_in_git=False))
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
