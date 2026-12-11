"""Exact durable Auto execution locators; no output discovery or legacy fallback."""
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import re

from ..recording.layout import _unaliased
from ..recording.schema import validate_record
from ..session import file_fingerprint, write_new_json, utc_now
from .engine import check_cancel, command
from .naming import output_stem, operation_parent
from .results import existing, identity, OBS_ONLY


def canonical(value):
    return json.loads(json.dumps(value,default=lambda v: str(v) if isinstance(v,Path) else v,
                                 sort_keys=True,allow_nan=False))


def guarded(path, *, regular=False):
    if '..' in Path(path).parts:
        raise ValueError('Auto recovery refuses parent traversal')
    path=_unaliased(path)
    if path.exists() and path.is_file() and path.stat().st_nlink != 1:
        raise ValueError('Auto recovery refuses hardlinked files: '+str(path))
    if regular and not path.is_file():
        raise ValueError('Auto recovery requires a regular file: '+str(path))
    return path


def read(path):
    value=json.loads(guarded(path,regular=True).read_text(encoding='utf-8-sig'))
    if not isinstance(value,dict):
        raise ValueError('Auto recovery requires a JSON object: '+str(path))
    return value


def prepare(request, settings, sources):
    if len(sources)!=1:
        raise ValueError('Auto recovery requires exactly one owned source')
    source=sources[0]
    if any(not isinstance(v,str) or re.fullmatch('[a-f0-9]{32}',v) is None
           for v in (source.run_id,source.attempt_id,source.artifact_id)):
        raise ValueError('Auto recovery requires owned source UUIDs')
    attempt=guarded(request.auto_recovery_directory)
    expected=guarded(settings.runs_root/source.run_id/'attempts'/source.attempt_id)
    if attempt!=expected or not attempt.is_dir():
        raise ValueError('Auto recovery directory does not match source metadata attempt')
    for name in ('manifest.json','manifest.start.json','layout.json'):
        candidate=attempt/name
        if os.path.lexists(candidate):
            guarded(candidate,regular=True)
    metadata=validate_record(read(attempt/'artifacts'/(source.artifact_id+'.json')))
    if (metadata['state']!='CLOSED_COMPLETE' or any(metadata.get(k)!=v for k,v in
            dict(run_id=source.run_id,attempt_id=source.attempt_id,artifact_id=source.artifact_id,
                 path=str(source.path),bytes=source.size,sha256=source.sha256,utc_day=source.utc_day).items())):
        raise ValueError('Auto recovery source differs from authoritative metadata')
    path=guarded(source.path,regular=True)
    if file_fingerprint(path)!=dict(bytes=source.size,sha256=source.sha256):
        raise ValueError('Auto recovery source fingerprint changed')
    executable=guarded(settings.executable)
    executable_fingerprint=(file_fingerprint(guarded(executable,regular=True))
                            if os.path.lexists(executable) else None)
    guarded(request.output or settings.output_root)
    # file_identity is transient; IDs, content, metadata and naming are durable.
    source_key=asdict(source)
    source_key.pop('file_identity',None)
    profile=asdict(settings)
    profile['output_root']=guarded(request.output or settings.output_root)
    context=canonical(dict(source=source_key,metadata=metadata,settings=profile,
        request=dict(auto_reset_obs_without_nav=request.auto_reset_obs_without_nav,
            human_names=request.human_names or source.naming is not None,
            recording_roots=request.recording_roots,protected_roots=request.protected_roots),
        executable=executable_fingerprint))
    folder=guarded(attempt/'auto-executions')
    ticket_path=guarded(folder/(source.artifact_id+'.json'))
    if request.auto_recovery_require_ticket and not os.path.lexists(ticket_path):
        raise ValueError('Prior Auto processing has no durable execution ticket; manual reconciliation required')
    state=dict(path=ticket_path,context=context)
    return state,read(ticket_path) if os.path.lexists(ticket_path) else None


def persist(state, operation, root, started, human):
    folder=guarded(state['path'].parent)
    folder.mkdir(exist_ok=True)
    guarded(folder)
    guarded(root)
    write_new_json(guarded(state['path']),dict(schema_id='gnss_logger.auto.execution',schema_version=1,
        context=state['context'],operation_id=operation,output_directory=str(root),
        started_utc=started,human_names=human))


def pinned_invocation(state, settings, invoke_call):
    """Keep control-only skips independent of converter availability."""
    from .engine import invoke
    runner=invoke_call or invoke
    expected=state['context']['executable']
    def checked(*args, **kwargs):
        if expected is None or file_fingerprint(guarded(settings.executable,regular=True))!=expected:
            raise ValueError('Auto execution converter changed after ticket creation')
        return runner(*args, **kwargs)
    return checked


def restore(state,ticket,request,settings,sources,report,cancel):
    check_cancel(cancel)
    if state['context']['executable'] is None:
        raise ValueError('Auto execution ticket has no pinned converter; manual reconciliation required')
    if (not isinstance(ticket,dict) or ticket.get('schema_id')!='gnss_logger.auto.execution'
            or set(ticket)!={'schema_id','schema_version','context','operation_id','output_directory',
                             'started_utc','human_names'}
            or type(ticket.get('schema_version')) is not int or ticket.get('schema_version')!=1
            or json.dumps(ticket.get('context'),sort_keys=True)!=json.dumps(state['context'],sort_keys=True)
            or not isinstance(ticket.get('operation_id'),str)
            or re.fullmatch('[a-f0-9]{32}',ticket['operation_id']) is None
            or type(ticket.get('human_names')) is not bool
            or ticket['human_names']!=state['context']['request']['human_names']
            or not isinstance(ticket.get('started_utc'),str)
            or not isinstance(ticket.get('output_directory'),str)
            or not Path(ticket['output_directory']).is_absolute()):
        raise ValueError('Auto execution ticket identity/context mismatch')
    from datetime import datetime, timezone, timedelta
    moment=datetime.fromisoformat(ticket['started_utc'].replace('Z','+00:00'))
    if moment.tzinfo is None or moment.utcoffset()!=timedelta(0):
        raise ValueError('Auto execution timestamp must be aware UTC')
    root=guarded(Path(ticket['output_directory']))
    base=guarded(request.output or settings.output_root)
    if not root.is_absolute() or not root.is_relative_to(base):
        raise ValueError('Auto execution output directory escapes current output root')
    # Bind the directory to its exclusive claim, not merely a client locator.
    if ticket['human_names']:
        match=re.fullmatch(r'convert_\d{8}_\d{6}_o([0-9]+)',root.name)
        if match is None or int(match[1])<1:
            raise ValueError('Auto execution directory is not an operation namespace')
        moment=moment.astimezone(timezone.utc)
        stamp=moment.strftime('%Y%m%d_%H%M%S')
        if (root.parent!=operation_parent(base,sources,ticket['started_utc'])
                or root.name!=f'convert_{stamp}_o{int(match[1]):03d}'):
            raise ValueError('Auto execution canonical namespace mismatch')
        claim=read(root.parent/'.operation-claims'/('o'+f'{int(match[1]):09d}'+'.json'))
        if (claim!=dict(schema_id='gnss_logger.conversion.claim',schema_version=1,
                operation_id=ticket['operation_id'],ordinal=int(match[1]),directory=str(root),
                started_utc=ticket['started_utc']) or type(claim.get('schema_version')) is not int
                or type(claim.get('ordinal')) is not int):
            raise ValueError('Auto execution namespace claim mismatch')
    elif root!=base/('conversion-'+ticket['operation_id']):
        raise ValueError('Auto execution directory/UUID mismatch')
    source=sources[0]
    outputs={k:str(root/(output_stem(source)+'.'+k)) for k in ('obs','nav') if getattr(settings,k)}
    receipt=guarded(root/(output_stem(source)+'.conversion.json'),regular=True)
    prior=read(receipt)
    if (type(prior.get('schema_version')) is not int
            or any(not isinstance(prior.get(k),dict) for k in
                ('source','validation','published_outputs','output_fingerprints','identity','epoch_counts'))
            or ('reset_policy' in prior and not isinstance(prior['reset_policy'],dict))):
        raise ValueError('Auto execution malformed committed receipt')
    if any(not isinstance(value,dict) for value in prior['validation'].values()):
        raise ValueError('Auto execution malformed validation evidence')
    for path in outputs.values():
        guarded(path)
    from .engine import snapshot
    from .rinex import observations, navigation
    from .reset_policy import evaluate, stable_evidence, verify_obs
    scan=snapshot(source,None)
    if scan['opaque_bytes'] or scan['tail_bytes'] or scan['decode_errors']:
        raise ValueError('Auto recovery source is not fully decodable')
    effective=settings
    policy=prior.get('reset_policy',{})
    if policy.get('applied'):
        if not request.auto_reset_obs_without_nav:
            raise ValueError('Auto execution reset policy mismatch')
        current=evaluate(settings,source,scan,cancel)
        if not current['applied'] or stable_evidence(current)!=stable_evidence(policy):
            raise ValueError('Auto execution reset evidence mismatch')
        effective=replace(settings,allow_obs_without_nav=True)
    segment=dict(source={'sha256':source.sha256,'bytes':source.size},
        args=command(effective,source,{'-hr'}),reset_policy=policy)
    key=identity(effective,segment,{'sha256':state['context']['executable']['sha256']})
    if existing(receipt,key,outputs) is None:
        raise ValueError('Auto execution has no matching verified committed receipt')
    for kind,path in prior['published_outputs'].items():
        guarded(path,regular=True)
        verified=observations(Path(path),settings.interval_s) if kind=='obs' else navigation(Path(path))
        if verified!=prior['validation'].get(kind):
            raise ValueError('Auto execution receipt validation does not match output')
    if prior['status']==OBS_ONLY:
        verify_obs(Path(outputs['obs']),prior['validation']['obs'],scan)
    expected_epochs=dict(rawx=scan['rawx_epochs'],
        validated_obs=prior['validation'].get('obs',{}).get('epochs',0),
        published_obs=prior['validation'].get('obs',{}).get('epochs',0)
            if 'obs' in prior['published_outputs'] else 0)
    if (prior.get('epoch_counts')!=expected_epochs
            or any(type(v) is not int for v in prior['epoch_counts'].values())
            or ('obs' in prior['validation'] and type(prior['validation']['obs'].get('epochs')) is not int)):
        raise ValueError('Auto execution receipt epoch accounting mismatch')
    if any(prior.get('source',{}).get(k)!=v for k,v in scan.items()):
        raise ValueError('Auto execution receipt source scan mismatch')
    saved=prior.get('source',{})
    if any(saved.get(k)!=v for k,v in state['context']['source'].items() if k!='size'):
        raise ValueError('Auto execution receipt source/context mismatch')
    check_cancel(cancel)
    prior['result_path']=str(receipt)
    report.update(operation_id=ticket['operation_id'],started_utc=ticket['started_utc'],
        ended_utc=utc_now(),output_directory=str(root),selected_inputs=[str(source.path)],
        segments=[prior],status=prior['status'],exit_code=3 if prior['status']==OBS_ONLY else 0,
        summary={prior['status']:1},auto_recovery={'restored':True},
        converter={'sha256':key['executable_sha256']})
    report['settings']['output_root']=str(root)
    destination=guarded(root/('operation.json' if ticket['human_names'] else
                              'conversion-'+ticket['operation_id']+'.json'))
    if destination.exists():
        old=read(destination)
        if old.get('operation_id')!=ticket['operation_id'] or old.get('output_directory')!=str(root):
            raise ValueError('Auto execution operation report identity mismatch')
        report['report_path']=str(destination)
    return report
