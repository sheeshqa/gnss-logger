"""Stage 2.2 record plus reserved status/verify/recover contracts."""

import json
from pathlib import Path

from . import CONTRACT_VERSION
from .contracts import DeviceBinding, RecordSettings

COMMANDS = ("record", "status", "verify", "recover", "auto-resume")
UNAVAILABLE = 4


def usb_id(text):
    import argparse
    try:
        value = int(text, 0)
    except ValueError:
        raise argparse.ArgumentTypeError("Use a decimal number or 0x-prefixed USB ID") from None
    if not 0 <= value <= 65535:
        raise argparse.ArgumentTypeError("USB ID must fit uint16")
    return value


def add_commands(sub, positive):
    resume = sub.add_parser('auto-resume', help='Explicitly resume bounded durable Auto work; no receiver access')
    resume.add_argument('--attempt', type=Path, required=True, help='Exact completed run/attempt directory')
    resume.add_argument('--config', type=Path, help='Conversion TOML, never modified')
    resume.add_argument('--limit', type=int, default=32, help='Maximum admissions in this call, 1..32')
    resume.add_argument('--json', type=Path, help='Optional new report file; never overwritten')
    resume.add_argument('--auto-reset-obs-without-nav', action='store_true',
                        help='Explicit Auto policy: publish validated reset-only OBS if NAV is absent')
    description = "Stage 2.1 contracts only. NOT IMPLEMENTED: no hardware access or file operations."
    record = sub.add_parser("record", help="Read-only primary recording with optional UTC daily projection", description="Stage 2.3: primary journal; opt-in daily rotation; no reconnect/recovery")
    record.add_argument("--output", type=Path, required=True)
    record.add_argument('--user-root', type=Path, help='Opt-in named session storage; --output remains internal metadata')
    record.add_argument('--daily-root', type=Path, help='Opt-in UTC daily/undated projection; primary stays in --output')
    record.add_argument('--convert-config', type=Path,
                        help='Convert verified closed daily segments in the background using this TOML')
    record.add_argument('--auto-reset-obs-without-nav', action='store_true',
                        help='Explicit Auto reset-only OBS policy; requires --convert-config')
    record.add_argument("--port", required=True, help="Initial port hint, never receiver identity")
    record.add_argument("--model", required=True, choices=("ZED-F9P", "ZED-X20P"))
    record.add_argument("--vid", type=usb_id, required=True)
    record.add_argument("--pid", type=usb_id, required=True)
    binding = record.add_mutually_exclusive_group(required=True)
    binding.add_argument("--usb-serial")
    binding.add_argument("--usb-location")
    duration = record.add_mutually_exclusive_group(required=True)
    duration.add_argument("--seconds", type=positive)
    duration.add_argument("--until-stopped", action="store_true")
    record.add_argument("--baud", type=int, default=115200)
    record.add_argument("--expected-hz", type=positive, default=1)
    record.add_argument("--station", default="UBX1")
    record.add_argument("--retention-policy", choices=("keep_all",), default="keep_all")
    record.add_argument("--queue-bytes", type=int, default=8*1024*1024)
    record.add_argument("--sync-interval", type=positive, default=1.0)
    record.add_argument("--identity-timeout", type=positive, default=5.0)
    for name in ("status", "verify", "recover"):
        command = sub.add_parser(name, help="Stage 2 contract only; operation is not implemented", description=description)
        command.add_argument("path", type=Path, help="Stage 2 recording directory; Stage 1 is never migrated in place")
        if name == "recover":
            mode = command.add_mutually_exclusive_group(required=True)
            mode.add_argument("--check", action="store_true", help="Future read-only inspection")
            mode.add_argument("--output", type=Path, help="Future new destination; source stays immutable")


def preview(args, parser):
    """Run record; status/verify/recover remain explicitly unavailable and I/O-free."""
    if args.command == 'auto-resume':
        from ..application.auto_resume import resume_auto
        from ..session import write_new_json
        try:
            report = resume_auto(args.attempt, config=args.config, limit=args.limit,
                **({'auto_reset_obs_without_nav': True} if args.auto_reset_obs_without_nav else {}))
            states = report['conversion'].get('ledger_counts', {})
            statuses = report['conversion'].get('statuses', {})
            failed = any(count for status, count in statuses.items()
                         if status not in ('SUCCESS', 'SUCCESS_WITH_WARNINGS', 'SKIPPED', 'ALREADY_CONVERTED',
                                           'OBS_ONLY_INCOMPLETE_NAVIGATION'))
            code = 1 if failed else (3 if statuses.get('OBS_ONLY_INCOMPLETE_NAVIGATION', 0)
                or any(states.get(key, 0) for key in ('deferred', 'disabled', 'accepted', 'processing')) else 0)
            report['exit_code'] = code
            if args.json is not None:
                write_new_json(args.json, report)
        except (OSError, ValueError, KeyError, RuntimeError) as error:
            report, code = dict(status='FAILED', exit_code=1, errors=[str(error)]), 1
        print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))
        return code
    if args.command == "record":
        try:
            settings = RecordSettings(args.output, args.port,
                DeviceBinding(args.model, args.vid, args.pid, args.usb_serial, args.usb_location),
                args.seconds, args.baud, args.expected_hz, args.station, args.retention_policy, args.daily_root,
                getattr(args, 'user_root', None))
        except ValueError as error:
            parser.error(str(error))
        if args.queue_bytes<=0:
            parser.error('--queue-bytes must be positive')
        from .controller import RecordController, run_with_signals
        controller=RecordController(queue_bytes=args.queue_bytes,sync_interval=args.sync_interval,
                                    identity_timeout=args.identity_timeout)
        if args.convert_config is not None and settings.daily_root is None:
            parser.error('--convert-config requires --daily-root')
        if args.auto_reset_obs_without_nav and args.convert_config is None:
            parser.error('--auto-reset-obs-without-nav requires --convert-config')
        from ..application.recording import run_recording
        report=run_recording(settings,controller=controller,convert_config=args.convert_config,
                             runner=run_with_signals,
                             auto_reset_obs_without_nav=args.auto_reset_obs_without_nav)
        code=report['extensions']['gnss_logger.recording']['exit_code']
        print(json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2))
        return code
    else:
        parameters = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    print(json.dumps(dict(contract_version=CONTRACT_VERSION, command=args.command,
        status="NOT_IMPLEMENTED", exit_code=UNAVAILABLE, read_only=True,
        hardware_validation="NOT TESTED", parameters=parameters,
        message="Stage 2.1 defines contracts only. No ports opened, input files read, or outputs created."),
        ensure_ascii=False, allow_nan=False, indent=2))
    return UNAVAILABLE
