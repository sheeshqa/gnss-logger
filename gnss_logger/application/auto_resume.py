"""Explicit recovery of durable Auto work; never opens a receiver or edits TOML."""
from dataclasses import replace
from pathlib import Path
import json

from ..recording.contracts import identifier
from ..recording.layout import _unaliased
from ..recording.schema import validate_record
from ..conversion.worker import SegmentWorker
from ..conversion.config import load


def _read(path):
    with _unaliased(path).open(encoding='utf-8') as stream:
        value = json.load(stream)
    validate_record(value)
    return value


def validate_auto_artifact(artifact, ledger_path):
    """The ledger is a locator, not authority to convert arbitrary local files."""
    directory = _unaliased(Path(ledger_path).parent)
    for key in ('run_id', 'attempt_id', 'artifact_id'):
        identifier(artifact[key])
    if (artifact['run_id'] != directory.parent.parent.name
            or artifact['attempt_id'] != directory.name
            or directory.parent.name != 'attempts'):
        raise ValueError('Auto artifact does not belong to this attempt')
    terminal = directory / 'manifest.json'
    authority = _read(terminal if terminal.is_file() else directory / 'manifest.start.json')
    if (authority['run_id'], authority['attempt_id']) != (artifact['run_id'], artifact['attempt_id']):
        raise ValueError('Auto manifest ownership mismatch')
    record = _read(directory / 'artifacts' / (artifact['artifact_id'] + '.json'))
    if record.get('state') != 'CLOSED_COMPLETE' or record.get('kind') not in ('DAILY', 'UNDATED'):
        raise ValueError('Auto requires a proven closed derived artifact')
    if any(record.get(key) != artifact.get(key) for key in
           ('run_id', 'attempt_id', 'artifact_id', 'bytes', 'sha256', 'utc_day')):
        raise ValueError('Auto artifact identity/fingerprint differs from closed metadata')
    source = _unaliased(Path(artifact['path']))
    if source != _unaliased(Path(record['path'])) or source.stat().st_nlink != 1:
        raise ValueError('Auto source alias or path mismatch')
    if terminal.is_file():
        primaries = {row['artifact_id'] for row in authority['artifacts'] if row['kind'] == 'PRIMARY'}
        if record['journal_id'] not in primaries:
            raise ValueError('Auto artifact journal is not owned by the terminal manifest')
    return True


def resume_auto(attempt, *, config=None, settings=None, limit=32, execute_call=None,
                auto_reset_obs_without_nav=False):
    """Admit at most limit recoverable artifacts; Off/On never calls this API."""
    if type(auto_reset_obs_without_nav) is not bool:
        raise ValueError('auto_reset_obs_without_nav must be boolean')
    if type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError('Auto resume limit must be an integer from 1 to 32')
    directory = _unaliased(Path(attempt))
    manifest = _read(directory / 'manifest.json')
    if (manifest['state'] != 'STOPPED' or directory.parent.name != 'attempts'
            or manifest['run_id'] != directory.parent.parent.name
            or manifest['attempt_id'] != directory.name):
        raise ValueError('Offline Auto resume requires the exact terminal attempt directory')
    ledger_path = directory / 'auto-ledger.jsonl'
    if not ledger_path.is_file():
        raise ValueError('This attempt has no durable Auto ledger; no work is inferred from filenames')
    profile = replace(settings if settings is not None else load(config),
                      runs_root=directory.parent.parent.parent)
    worker = SegmentWorker(config, receiver_model=manifest['binding']['model'],
                           settings=profile, execute_call=execute_call,
                           **({'auto_reset_obs_without_nav': True} if auto_reset_obs_without_nav else {}))
    try:
        worker.configure_ledger(ledger_path, validator=validate_auto_artifact)
        admission = worker.resume_deferred(limit=limit)
    finally:
        summary = worker.finish()
    return dict(schema_id='gnss_logger.auto_resume', schema_version=1,
                attempt=str(directory), ledger_path=str(ledger_path), limit=limit,
                admission=admission, conversion=summary,
                note='Explicit bounded resume; earlier recording summaries remain historical snapshots')
