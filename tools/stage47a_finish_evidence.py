"""Add small reset fixtures and frozen diagnostic references, never run convbin."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from stage47a_evidence import REPO, fingerprint, load, write
from gnss_logger.device.ubx import UBXParser, rawx


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--gnss-root', type=Path, default=REPO.parents[1])
    args = parser.parse_args(argv)
    root, output = args.gnss_root.resolve(), args.output.resolve()
    if not output.is_dir() or output == root or output.is_relative_to(root / 'data') or output.is_relative_to(root / 'internal'):
        raise ValueError('Expected an existing separate evidence directory')
    records = []
    for label, name, operation in (
            ('F9P', 'GNSS_undated_079.ubx', '73e7d4d5a199471a8a7faf30d743c2d5'),
            ('X20P', 'GNSS_undated_083.ubx', 'f8967b22c291460b88e5e784f65e617a')):
        source = root / 'data/GNSS/undated' / name
        data = source.read_bytes()
        if len(data) > 16384:
            raise ValueError('Unexpected reset fixture size')
        operation_path = root / f'data/rinex/conversion-{operation}/conversion-{operation}.json'
        report = load(operation_path)
        segment = report['segments'][0]
        original_fp = fingerprint(source)
        if original_fp['sha256'] != segment['source']['sha256']:
            raise ValueError('Reset source differs from historical operation')
        parser_ubx = UBXParser()
        frames = parser_ubx.feed(data)
        raw = [rawx(frame[2]) for frame in frames if frame[:2] == (2, 0x15)]
        if parser_ubx.bad_checksums or parser_ubx.discarded_bytes or parser_ubx.buffer or len(raw) != 1 or not raw[0]['clock_reset']:
            raise ValueError('Reset fixture is not exactly one clean reset RAWX')
        target = output / (label + '-reset-segment.ubx')
        with target.open('xb') as stream:
            stream.write(data)
        records.append(dict(label=label, source=str(source), target=str(target),
            fingerprint=original_fp, copied_exactly=fingerprint(target) == original_fp,
            messages=dict(Counter(f'{c:02X}-{m:02X}' for c, m, _ in frames)),
            primary_provenance='artifact/source_ranges in original recording manifest/projection-ranges.jsonl',
            conversion_report=str(operation_path), historical_status=segment['status'],
            historical_validated_obs_epochs=segment.get('validation', {}).get('obs', {}).get('epochs'),
            historical_published_outputs=segment.get('published_outputs', {}),
            scientific_input=True, git_distribution='NOT APPROVED; external evidence only'))
    references = []
    for label, saved_path in (
            ('F9P', root / 'reports/f9p_daily_20261201/verification.json'),
            ('X20P', root / 'reports/x20p_daily_20261202/audit.json')):
        saved = load(saved_path)
        for operation in saved['conversions']:
            report_path = Path(operation['report'])
            report = load(report_path)
            for segment in report['segments']:
                reference = dict(label=label, report=str(report_path),
                    status=segment['status'], source=segment['source'],
                    settings=report.get('settings'), converter=report.get('converter'),
                    validation=segment.get('validation'), command=segment.get('args'),
                    warnings=segment.get('warnings', []), published_outputs=segment.get('published_outputs'))
                reference['obs_headers_current'] = {}
                for kind, name in segment.get('published_outputs', {}).items():
                    if kind != 'obs':
                        continue
                    systems = []
                    with Path(name).open(encoding='ascii') as stream:
                        for line in stream:
                            if line[60:].strip() == 'SYS / # / OBS TYPES' and line[0].strip():
                                systems.append(line[0])
                            if 'END OF HEADER' in line:
                                break
                    reference['obs_headers_current'][name] = sorted(set(systems))
                references.append(reference)
    write(output / 'reset-segments.json', records)
    write(output / 'conversion-references.json', references)
    write(output / 'tooling.json', dict(python=sys.version, executable=sys.executable,
        tools={str(path.relative_to(REPO)): fingerprint(path)
               for path in (Path(__file__).resolve(), REPO / 'tools/stage47a_evidence.py')},
        git_raw_data='not added; no license/distribution authorization presumed',
        historical_profile_snapshot='NOT ESTABLISHED; operation settings/args are authoritative'))
    print(json.dumps(dict(reset_segments=len(records), conversion_references=len(references))))


if __name__ == '__main__':
    main()
