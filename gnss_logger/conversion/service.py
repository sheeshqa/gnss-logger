"""Application conversion orchestration and per-operation JSON reports."""
from dataclasses import asdict, dataclass, replace
from typing import Optional
from copy import deepcopy
from collections import Counter
from pathlib import Path
import subprocess
import uuid

from .. import __version__
from ..session import utc_now, write_new_json
from ..recording.storage import publish_exclusive
from .config import default_root, load
from .engine import boundaries, check_cancel, convert, probe, stage_report
from .selection import select
from .results import SUCCESS
from .naming import output_stem, reserve_operation, owned_naming, operation_parent
from .eligibility import Eligibility, UnsafeSources

HANDLED = (OSError, ValueError, subprocess.SubprocessError, KeyError, ImportError, TypeError)


@dataclass(frozen=True)
class ConversionRequest:
    """CLI-independent inputs for one conversion operation."""

    config: Optional[Path] = None
    output: Optional[Path] = None
    input: Optional[Path] = None
    run_id: Optional[str] = None
    dry_run: bool = False
    allow_obs_without_nav: bool = False
    human_names: bool = False
    runs_root: Optional[Path] = None
    auto_reset_obs_without_nav: bool = False
    recording_roots: tuple = ()
    protected_roots: tuple = ()
    auto_recovery_directory: Optional[Path] = None
    auto_recovery_require_ticket: bool = False

    def __post_init__(self):
        for name in ('config', 'output', 'input', 'runs_root', 'auto_recovery_directory'):
            value = getattr(self, name)
            if value is not None and not isinstance(value, Path):
                raise ValueError(name+' must be a Path or None')
        for name in ('dry_run', 'allow_obs_without_nav', 'human_names', 'auto_reset_obs_without_nav',
                     'auto_recovery_require_ticket'):
            if type(getattr(self, name)) is not bool:
                raise ValueError(name+' must be boolean')
        for name in ('recording_roots','protected_roots'):
            value=getattr(self,name)
            if not isinstance(value,tuple) or any(not isinstance(p,Path) or not p.is_absolute() for p in value):
                raise ValueError(name+' must be a tuple of absolute Paths')

    @classmethod
    def from_args(cls, args):
        """Adapt legacy attribute-based callers without a parser dependency."""
        if isinstance(args, cls):
            return args
        return cls(**{name: getattr(args, name, field.default)
                      for name, field in cls.__dataclass_fields__.items()})


def execute(request, sources=None, settings=None, cancel=None, progress=None, *, operation_id=None, invoke_call=None):
    request=ConversionRequest.from_args(request)
    operation=operation_id or uuid.uuid4().hex
    if operation_id is not None and (not isinstance(operation_id,str) or len(operation_id) != 32
            or any(c not in '0123456789abcdef' for c in operation_id)):
        raise ValueError('operation_id must be a lowercase UUID hex string')
    root=(request.output or default_root()/'data/rinex').resolve()/('conversion-'+operation)
    output_base=root.parent
    report=dict(schema_version=2,schema_id='gnss_logger.conversion',operation_id=operation,
        started_utc=utc_now(),gnss_logger_version=__version__,status='FAILED',dry_run=request.dry_run,
        config_path=str(request.config.resolve() if request.config else default_root()/'conversion.local.toml'),
        converter={},selected_inputs=[],segments=[],errors=[],warnings=[],boundaries=[])
    code=1
    human=request.human_names
    reserved=False
    recovery_guard=request.auto_recovery_directory is not None and not request.dry_run
    ticket_context=None
    recovery_new=False
    try:
        settings=load(request.config) if settings is None else replace(settings)
        if request.runs_root is not None:
            settings=replace(settings,runs_root=request.runs_root)
        if request.allow_obs_without_nav:
            if not (settings.obs and settings.nav):
                raise ValueError('--allow-obs-without-nav requires OBS and NAV enabled')
            settings=replace(settings,allow_obs_without_nav=True)
        if request.auto_reset_obs_without_nav:
            # Auto permission is decided independently for each immutable source.
            settings=replace(settings,allow_obs_without_nav=False)
            report['auto_reset_obs_without_nav']=True
        root=(request.output or settings.output_root).resolve()/('conversion-'+operation)
        output_base=root.parent
        report['output_directory']=str(root)
        report['settings']={key:str(value) if isinstance(value,Path) else value
                            for key,value in asdict(settings).items()}
        report['settings']['output_root']=str(root)
        check_cancel(cancel)
        if request.input is not None:
            from ..recording.layout import _unaliased
            _unaliased(request.input)
        policy=Eligibility(settings,request.recording_roots,request.protected_roots)
        def directory_members():
            if request.input is None or not request.input.is_dir():
                return None
            return {str(p.absolute()) for p in request.input.iterdir()
                    if p.suffix.lower()=='.ubx' or p.name.lower().endswith('.ubx.part')}
        members=directory_members()
        if members is not None and not any(Path(p).suffix.lower()=='.ubx' for p in members):
            policy.admit((),request.input)
        sources=select(settings,request.input,request.run_id) if sources is None else sources
        sources,evidence=policy.admit(sources,request.input)
        report['source_eligibility']=evidence
        ticket_context=None
        if recovery_guard:
            from .auto_execution import prepare, restore, persist, pinned_invocation
            ticket_context, ticket=prepare(request,settings,sources)
            if ticket is not None:
                return restore(ticket_context,ticket,request,settings,sources,report,cancel)
        human=human or any(source.naming is not None for source in sources)
        if human:
            root=reserve_operation(operation_parent(root.parent,sources,report['started_utc']),
                                   operation,report['started_utc'],dry_run=request.dry_run,trusted_root=output_base)
            reserved=True
            report['output_directory']=str(root)
            report['settings']['output_root']=str(root)
        report['selected_inputs']=[str(source.path) for source in sources]
        report['segments']=[dict(source={**asdict(source),'path':str(source.path)},
                                 status='NOT_RUN',validation={},warnings=[],errors=[],
                                 epoch_counts=dict(rawx=None,validated_obs=0,published_obs=0))
                            for source in sources]
        if ticket_context is not None:
            persist(ticket_context,operation,root,report['started_utc'],human)
            recovery_new=True
            invoke_call=pinned_invocation(ticket_context,settings,invoke_call)
        if request.dry_run:
            probe(settings,report['converter'], **({'cancel':cancel} if cancel is not None else {}),
                  **({'invoke_call':invoke_call} if invoke_call is not None else {}))
        if not request.dry_run:
            root.mkdir(parents=True,exist_ok=True)
        mixed=len({s.naming['session_directory'] if s.naming else None for s in sources})>1
        for index,(source,segment) in enumerate(zip(sources,report['segments'])):
            check_cancel(cancel)
            current_members=directory_members()
            if members!=current_members:
                raise UnsafeSources([dict(path=p,reason='Directory membership changed since selection')
                                     for p in sorted(set(members or ()) ^ set(current_members or ()))])
            # A newly unsafe source aborts remaining work; prior committed outputs stay visible.
            Eligibility(settings,request.recording_roots,request.protected_roots).admit((source,),request.input)
            try:
                segment_root=root
                if mixed or sum(output_stem(s).casefold()==output_stem(source).casefold() for s in sources)>1:
                    segment_root=root/('segment-'+str(index+1))
                    if not request.dry_run:
                        segment_root.mkdir()
                segment.update(stage_report(settings,source,segment_root,report['converter'].get('options')))
                convert(settings,source,segment,request.dry_run,report['converter'],
                        **({'cancel':cancel} if cancel is not None else {}),
                        **({'auto_reset_obs_without_nav':True} if request.auto_reset_obs_without_nav else {}),
                        **({'invoke_call':invoke_call} if invoke_call is not None else {}))
            except HANDLED as error:
                segment['status']='FAILED'
                segment['errors'].append(str(error))
            except KeyboardInterrupt:
                segment['status']='INTERRUPTED'
                raise
            if progress is not None:
                progress(deepcopy(report))
        check_cancel(cancel)
        report['boundaries']=boundaries(report['segments'],settings.interval_s)
        statuses={segment['status'] for segment in report['segments']}-{'SKIPPED'}
        if report['segments'] and not statuses:
            report['status'],code='SKIPPED',0
        elif request.dry_run and statuses and statuses<= {'DRY_RUN','ALREADY_CONVERTED'}:
            report['status'],code='DRY_RUN',0
        elif statuses and statuses<=SUCCESS:
            report['status']='SUCCESS_WITH_WARNINGS' if any(s['warnings'] for s in report['segments']) or report['boundaries'] else 'SUCCESS'
            code=0
        elif statuses<=SUCCESS|{'OBS_ONLY_INCOMPLETE_NAVIGATION'} and 'OBS_ONLY_INCOMPLETE_NAVIGATION' in statuses:
            report['status'],code='OBS_ONLY_INCOMPLETE_NAVIGATION',3
        elif statuses<=SUCCESS|{'INCOMPLETE_NAVIGATION','OBS_ONLY_INCOMPLETE_NAVIGATION'} and 'INCOMPLETE_NAVIGATION' in statuses:
            report['status'],code='INCOMPLETE_NAVIGATION',3
        elif statuses=={'CONFLICT'}:
            report['status']='CONFLICT'
    except HANDLED as error:
        if recovery_guard and not recovery_new:
            report['auto_recovery']={'blocked':True}
            report['status']='FAILED'
        if isinstance(error,UnsafeSources):
            report['unsafe_inputs']=error.rows
            if not report['segments']:
                report['segments']=[dict(source=dict(path=row['path']),status='FAILED',
                    errors=[row['reason']],warnings=[],validation={},
                    epoch_counts=dict(rawx=None,validated_obs=0,published_obs=0)) for row in error.rows]
            else:
                reasons={row['path']:row['reason'] for row in error.rows}
                for segment in report['segments']:
                    reason=reasons.get(segment['source']['path'])
                    if reason is not None and segment['status']=='NOT_RUN':
                        segment.update(status='FAILED',errors=[reason])
        report['errors'].append(str(error))
    except KeyboardInterrupt:
        report['status'],code='INTERRUPTED',130
    report.update(ended_utc=utc_now(),exit_code=code,
                  summary=dict(Counter(segment['status'] for segment in report['segments'])))
    if not request.dry_run:
        if recovery_guard and not recovery_new:
            return report
        try:
            if human and not reserved:
                root=reserve_operation(root.parent/'failed_operations',operation,report['started_utc'],
                                       trusted_root=output_base)
                report['output_directory']=str(root)
            root.mkdir(parents=True,exist_ok=True)
            destination=root/('operation.json' if human else 'conversion-'+operation+'.json')
            temporary=destination.with_suffix('.json.tmp')
            report['report_path']=str(destination)
            write_new_json(temporary,report)
            publish_exclusive(temporary,destination)
        except OSError as error:
            report.pop('report_path',None)
            report['errors'].append('Report publication failed: '+str(error))
            report.update(status='FAILED',exit_code=1)
    return report
