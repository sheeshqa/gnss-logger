"""Fail-closed, per-source authority and epoch proof for Auto reset OBS."""
from datetime import datetime
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re

from ..recording.layout import _unaliased, read_layout
from ..recording.schema import validate_record
from .rinex import header

POLICY = 'auto-reset-only/v1'
TICKS = 10_000_000  # RINEX's seven fractional second digits; GPS, never UTC.
GPS_ORIGIN = datetime(1980, 1, 6)


def epoch_digest_update(digest, ticks):
    digest.update((str(ticks)+'\n').encode('ascii'))


def rawx_ticks(epoch):
    return epoch['week']*604800*TICKS + round(epoch['tow_s']*TICKS)


def obs_epoch_proof(path):
    """Called only after structural validation; compare ordered observation epochs."""
    digest = hashlib.sha256()
    count = 0
    with path.open(encoding='ascii') as stream:
        _, _, timescale = header(stream, 'O')
        if timescale != 'GPS':
            raise ValueError('Reset OBS requires explicit GPS time system')
        for line in stream:
            if not line.strip():
                continue
            if not line.startswith('>'):
                raise ValueError('Expected reset OBS epoch')
            fields = line[1:].split()
            if len(fields) < 8:
                raise ValueError('Truncated reset OBS epoch')
            flag, records = map(int, fields[6:8])
            for _ in range(records):
                if not stream.readline():
                    raise ValueError('Truncated reset OBS records')
            if flag in (0, 1) and records:
                date = datetime(*map(int, fields[:3]))
                seconds = Decimal(fields[5])*TICKS
                if not seconds.is_finite() or seconds != int(seconds):
                    raise ValueError('Reset OBS epoch exceeds RINEX time precision')
                ticks = ((date-GPS_ORIGIN).days*86400 + int(fields[3])*3600
                         + int(fields[4])*60)*TICKS + int(seconds)
                epoch_digest_update(digest, ticks)
                count += 1
    return count, digest.hexdigest()


def _read(path):
    return validate_record(json.loads(_unaliased(path).read_text(encoding='utf-8-sig')))


def _plain_file(path):
    path = _unaliased(path)
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError('Reset authority requires an unaliased regular file')
    return path


def _live_primary(directory, source, row, cancel):
    """Resolve only controller-owned locators across close/publication moves.

    A published PRIMARY can precede manifest.json. Its locator is established
    by the publication intent and owner claim, never by assuming a terminal run.
    Selected PRIMARY bytes are independently hashed by _authority below.
    """
    descriptor = directory/'layout.json'
    if not descriptor.exists():
        stem = directory/'primary'/(row['connection_id']+'_'+row['journal_id']+'.ubx')
        candidates = [stem.with_suffix('.ubx.part'), stem]
        kind = 'internal_journal'
    else:
        layout = read_layout(_plain_file(descriptor))
        if (layout.get('schema_id') != 'gnss_logger.data_layout' or layout.get('schema_version') != 1
                or layout['run_id'] != source.run_id or layout['attempt_id'] != source.attempt_id
                or Path(layout['metadata_directory']) != directory):
            raise ValueError('Live PRIMARY layout ownership mismatch')
        root, session = Path(layout['user_root']), Path(layout['session_directory'])
        if not root.is_absolute() or not session.is_absolute() or root not in session.parents:
            raise ValueError('Live PRIMARY session escapes user root')
        root, session = _unaliased(root), _unaliased(session)
        claim = json.loads(_plain_file(session/'.owner.json').read_text(encoding='utf-8'))
        owners = ('run_id','attempt_id','connection_id','journal_id')
        if any(claim.get(k) != row[k] for k in owners):
            raise ValueError('Live PRIMARY session owner claim mismatch')
        stem = root/'.staging'/source.run_id/source.attempt_id/(row['journal_id']+'.ubx')
        candidates = [stem.with_suffix('.ubx.part'), stem]
        kind = 'staging_journal'
        intent_path = directory/'primary-publication.json'
        if intent_path.exists():
            intent = json.loads(_plain_file(intent_path).read_text(encoding='utf-8'))
            if (intent.get('schema_id') != 'gnss_logger.data_layout.publication'
                    or intent.get('schema_version') != 1
                    or any(intent.get(k) != row[k] for k in owners)
                    or any(intent.get(k) != layout[k] for k in
                           ('metadata_directory','user_root','session_directory'))
                    or Path(intent['source']) not in candidates
                    or type(intent.get('bytes')) is not int or intent['bytes'] < row['source_end']
                    or not isinstance(intent.get('sha256'),str)
                    or re.fullmatch('[a-f0-9]{64}',intent['sha256']) is None):
                raise ValueError('Live PRIMARY publication intent ownership mismatch')
            target = _unaliased(intent['target'])
            expected = session/'ubx'/'primary'/(layout['base']+'_primary_p001.ubx')
            if target != expected:
                raise ValueError('Live PRIMARY publication target escapes owned locator')
            committed = directory/'primary-publication.committed.json'
            if committed.exists() and json.loads(_plain_file(committed).read_text(encoding='utf-8')) != intent:
                raise ValueError('Live PRIMARY publication commit differs from intent')
            candidates.append(target)
            if target.exists() and target.stat().st_size != intent['bytes']:
                raise ValueError('Live PRIMARY publication target size mismatch')
            if target.exists() and not committed.exists():
                # The rename can precede its commit marker. Verify the intent's
                # full fingerprint in bounded blocks rather than infer completion.
                from .engine import check_cancel
                digest = hashlib.sha256()
                with _plain_file(target).open('rb') as primary:
                    while block := primary.read(16384):
                        check_cancel(cancel)
                        digest.update(block)
                if digest.hexdigest() != intent['sha256']:
                    raise ValueError('Uncommitted PRIMARY publication fingerprint mismatch')
            kind = 'publication_intent'
    present = [p for p in candidates if _unaliased(p).exists()]
    if len(present) != 1:
        raise ValueError('Live PRIMARY locator missing or ambiguous')
    return _plain_file(present[0]), kind


def stable_evidence(decision):
    """Authority locators may change while source ownership/content stays fixed."""
    evidence = decision['evidence']
    return {k:evidence.get(k) for k in ('run_id','attempt_id','artifact_id','bytes','sha256',
        'connection_id','journal_id','source_start','source_end','range_count',
        'rawx_epochs','rawx_clock_reset_epochs','rawx_gps_epoch_sha256')}


def _authority(settings, source, scan, cancel):
    """Verify v2 closed projection, exact PRIMARY mapping and original range bytes.

    Scan JSONL with bounded lines and memory. No presentation name grants policy.
    Live authority uses the start manifest, matched connection event, and the
    controller's registered internal/staging journal location.
    """
    from .engine import check_cancel
    for value in (source.run_id, source.attempt_id, source.artifact_id):
        if not isinstance(value, str) or re.fullmatch('[a-f0-9]{32}', value) is None:
            raise ValueError('No owned artifact identifiers')
    directory = _unaliased(Path(settings.runs_root)/source.run_id/'attempts'/source.attempt_id)
    row_path = _plain_file(directory/'artifacts'/(source.artifact_id+'.json'))
    row = _read(row_path)
    expected = dict(run_id=source.run_id, attempt_id=source.attempt_id,
                    artifact_id=source.artifact_id, bytes=source.size, sha256=source.sha256)
    if (row['schema_id'] != 'gnss_logger.stage2.artifact' or row['schema_version'] != 2
            or row['state'] != 'CLOSED_COMPLETE' or row['kind'] != 'UNDATED'
            or row['utc_day'] is not None or source.utc_day is not None
            or any(row.get(k) != v for k, v in expected.items())
            or row['synced_sha256'] != row['sha256']
            or Path(row['path']) != source.path or Path(row['final_path']) != source.path
            or scan['bytes'] != row['bytes'] or scan['sha256'] != row['sha256']):
        raise ValueError('Closed UNDATED artifact identity differs from source/snapshot')
    _plain_file(source.path)
    terminal = (directory/'manifest.json').exists()
    manifest_path = _plain_file(directory/('manifest.json' if terminal else 'manifest.start.json'))
    manifest = _read(manifest_path)
    if (manifest['schema_id'] != 'gnss_logger.stage2.manifest' or manifest['schema_version'] != 2
            or any(manifest[k] != expected[k] for k in ('run_id', 'attempt_id'))
            or Path(manifest['projection']['artifact_directory']) != directory/'artifacts'):
        raise ValueError('Reset manifest ownership mismatch')
    if terminal:
        primaries = [a for a in manifest['artifacts'] if a['kind'] == 'PRIMARY'
                     and a['artifact_id'] == row['journal_id'] and a['connection_id'] == row['connection_id']]
        if len(primaries) != 1:
            raise ValueError('Reset artifact has no unique owned PRIMARY')
        primary = primaries[0]
        if primary['state'] != 'CLOSED_COMPLETE' or row['source_end'] > primary['bytes']:
            raise ValueError('Reset ranges exceed completed PRIMARY')
        if not any(c['connection_id'] == row['connection_id'] and c['identity_status'] == 'MATCHED'
                   for c in manifest['connections']):
            raise ValueError('Reset connection was not identified')
        primary_path = _plain_file(primary['path'])
        if primary_path.stat().st_size != primary['bytes']:
            raise ValueError('Completed PRIMARY size differs from authority')
        primary_locator = 'terminal_manifest'
        index = manifest['projection']['range_index']
        if index is None or Path(index['path']) != directory/'projection-ranges.jsonl':
            raise ValueError('Reset range index is not authoritative')
        limit = index['bytes']
    else:
        matched = False
        with _plain_file(directory/'events.jsonl').open('rb') as events:
            for line in iter(lambda: events.readline(16385), b''):
                check_cancel(cancel)
                if len(line) > 16384 or not line.endswith(b'\n'):
                    break  # Only complete live events may authorize work.
                event = validate_record(json.loads(line))
                if (event['run_id'] == source.run_id and event['attempt_id'] == source.attempt_id
                        and event['connection_id'] == row['connection_id']
                        and event['kind'] == 'IDENTITY_CHECKED'
                        and event['details']['identity_status'] == 'MATCHED'):
                    matched = True
        if not matched:
            raise ValueError('Live reset connection has no matched identity authority')
        primary_path, primary_locator = _live_primary(directory,source,row,cancel)
        limit = _plain_file(directory/'projection-ranges.jsonl').stat().st_size
        index = None
    selected = hashlib.sha256()
    index_digest = hashlib.sha256()
    destination = 0
    first = last = None
    range_count = 0
    with _plain_file(directory/'projection-ranges.jsonl').open('rb') as ranges, primary_path.open('rb') as primary:
        while ranges.tell() < limit:
            check_cancel(cancel)
            line = ranges.readline(min(16385, limit-ranges.tell()))
            if len(line) > 16384 or not line.endswith(b'\n'):
                raise ValueError('Incomplete reset range index')
            index_digest.update(line)
            span = validate_record(json.loads(line))
            if span.get('artifact_id') != source.artifact_id:
                continue
            if (any(span[k] != row[k] for k in ('run_id', 'attempt_id', 'connection_id', 'journal_id'))
                    or span['kind'] != 'FRAME' or span['destination_offset'] != destination
                    or span['start'] < row['source_start'] or span['end'] > row['source_end']
                    or (last is not None and span['start'] < last)):
                raise ValueError('Reset source range ownership/order mismatch')
            first = span['start'] if first is None else first
            last = span['end']
            remaining = span['end']-span['start']
            primary.seek(span['start'])
            while remaining:
                check_cancel(cancel)
                block = primary.read(min(16384, remaining))
                if not block:
                    raise ValueError('Reset source range exceeds PRIMARY bytes')
                selected.update(block)
                remaining -= len(block)
                destination += len(block)
            range_count += 1
    if (index is not None and index_digest.hexdigest() != index['sha256']):
        raise ValueError('Reset range index fingerprint mismatch')
    if (destination != scan['bytes'] or selected.hexdigest() != scan['sha256']
            or first != row['source_start'] or last != row['source_end']):
        raise ValueError('Reset source ranges do not reproduce the snapshot')
    return dict(**expected, connection_id=row['connection_id'], journal_id=row['journal_id'],
                source_start=first, source_end=last, range_count=range_count,
                metadata_path=str(row_path), manifest_path=str(manifest_path),
                authority='terminal' if terminal else 'live',
                primary_path=str(primary_path), primary_locator=primary_locator,
                rawx_epochs=scan['rawx_epochs'], rawx_clock_reset_epochs=scan['rawx_clock_reset_epochs'],
                rawx_gps_epoch_sha256=scan['rawx_gps_epoch_sha256'])


def evaluate(settings, source, scan, cancel=None):
    decision = dict(policy=POLICY, applied=False, reason='not_reset_only', evidence={})
    if not (settings.obs and settings.nav):
        decision['reason'] = 'requires_obs_and_nav'
    elif (scan['rawx_epochs'] and scan['rawx_clock_reset_epochs'] == scan['rawx_epochs']
          and scan['rawx_usable_time_epochs'] == scan['rawx_epochs']
          and scan['rawx_usable_measurement_epochs'] == scan['rawx_epochs']):
        # A close/move/terminal publication may race one locator read. Retry only
        # that transient class, at most three times, without waiting or repair.
        for _ in range(3):
            try:
                decision['evidence'] = _authority(settings, source, scan, cancel)
            except (OSError, ValueError, KeyError, TypeError) as error:
                decision['reason'] = 'unverified_ownership_or_ranges: '+str(error)
                if not isinstance(error, FileNotFoundError) and str(error) != 'Live PRIMARY locator missing or ambiguous':
                    break
            else:
                decision.update(applied=True, reason='verified_owned_reset_only')
                break
    return decision


def verify_obs(path, validation, scan):
    count, digest = obs_epoch_proof(path)
    if (count != validation['epochs'] or count != scan['rawx_epochs']
            or digest != scan['rawx_gps_epoch_sha256']):
        raise ValueError('Reset OBS epoch count/GPS times differ from immutable RAWX snapshot')
