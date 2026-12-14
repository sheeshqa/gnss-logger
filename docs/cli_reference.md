# CLI Reference

[Documentation](index.md) · [Installation](installation.md)

For **0.5.0.dev3**. `python -m gnss_logger` and installed `gnss-logger` call the same entry point. The portable equivalent is `.\gnss-logger.exe`. Run commands from a prepared source environment or the complete extracted application directory, respectively.

## Discover commands safely

```powershell
python -m gnss_logger --version
python -m gnss_logger --help
python -m gnss_logger record --help
python -m gnss_logger convert --help
python -m gnss_logger auto-resume --help
python -m gnss_logger.gui --help
```

These commands print metadata/help without opening receiver ports. GUI `--help` returns before creating an application window.

## Implemented command groups

| Command | Purpose | Important conditions |
| --- | --- | --- |
| `ports` | Enumerate USB/port identities | Does not open receiver ports; `--format json` is available |
| `serial`, alias `diagnose` | Read a selected port and report diagnostics | Requires `--port`; `--poll-mon-ver` and `--inspect` enable restricted read-only requests, not receiver configuration |
| `mock` | Synthetic F9P/X20P diagnostics | `--profile f9p` or `x20p`; no physical COM; not scientific data |
| `replay` | Read saved bytes without transmitting logged commands | Positional file path; `--speed 0` is unpaced, 1 is real-time epoch pacing |
| `record` | Primary journal with optional daily projection and Auto | Explicit device binding and duration; details below |
| `convert` | Convert a completed UBX file/directory or owned run | Requires a valid profile/converter for execution; mutable/unsafe sources are rejected |
| `auto-resume` | Explicitly resume bounded durable Auto work | Exact completed attempt directory; no receiver access |

`status`, `verify` and `recover` are **reserved, NOT_IMPLEMENTED**, returning exit code **4**. They are not the public entry points for the internal verification/publication-recovery mechanisms. Do not advertise them as working repair tools.

## Recording contract

Use `record --help` for the complete current parser. Required parameters:

- `--output`: internal run/attempt metadata root.
- `--port`: initial port hint; not persistent identity.
- `--model`: `ZED-F9P` or `ZED-X20P`, plus verified `--vid` and `--pid`.
- Exactly one verified `--usb-serial` or `--usb-location` binding.
- Exactly one `--seconds` or `--until-stopped` duration mode.

Obtain identity from the actual connected device; do not reuse another receiver's COM number or USB binding. Further options:

| Option | Meaning |
| --- | --- |
| `--station` | Station component for metadata/names |
| `--expected-hz` | Diagnostic expectation; does not configure the receiver or create measurement-time discontinuities |
| `--user-root` | Opt into named user storage; default absent preserves legacy behavior |
| `--daily-root` | Enable daily/undated projection; with user-root enabled, projected files are routed into its session tree |
| `--convert-config` | Prepare Auto using a conversion TOML; requires daily projection |
| `--auto-reset-obs-without-nav` | Explicit Auto reset-only OBS exception; requires convert-config |
| `--retention-policy keep_all` | Only supported retention policy; no automatic deletion |

User-root alone does not enable projection or live Auto. In CLI, recording can end on the specified duration or operator interruption; do not equate its exit code with the status of each Auto conversion.

## Conversion

`convert --config` selects a local TOML. Select exactly one `--input` closed file/directory or `--run-id` owned run. With neither, selection uses the latest eligible run according to metadata, not arbitrary filename order. `--output` overrides the operation output root.

- `--dry-run`: plan/validate without invoking conversion or publishing outputs; not proof of executable/signal compatibility.
- `--human-names`: human-readable operation directories. Validated owned layouts enable them automatically; external metadata are not guessed.
- `--allow-obs-without-nav`: manual opt-in for incomplete OBS-only publication. This is **different** from Auto's reset-only policy.

A directory containing unsafe/active sources is refused with reasons, rather than silently skipping those sources. A `.ubx` suffix or copying a sidecar does not establish ownership/completion. Use History or the exact closed artifact referenced by the manifest.

For configuration, see [external convbin setup](installation.md#configure-the-external-rinex-converter). Dry-run does not replace inspecting the final OBS/NAV validation and warnings.

## Auto resume

`auto-resume` requires `--attempt` pointing to the exact completed attempt directory, accepts `--config`, and admits at most `--limit 32` tasks per call (valid range 1–32). It can also take `--auto-reset-obs-without-nav` explicitly.

Auto Off/On governs new admissions and is not deferred resume. Existing ledger/ticket/receipt evidence must validate; older processing entries without a suitable execution ticket or verified receipt may remain blocked for investigation. Do not delete the ledger/claims or resubmit blindly. Resume does not rewrite a historical recording report.

## Results and exit codes

Exit codes are **command-specific**. Always retain the JSON report and status, not just the process code.

- Conversion code 0 can mean successful output, already converted, skipped or dry-run; examine the status and published files.
- Conversion code 3 denotes incomplete navigation, including explicitly published `OBS_ONLY_INCOMPLETE_NAVIGATION`; not complete OBS+NAV success.
- `auto-resume` can return 3 for incomplete navigation or work still deferred/disabled/accepted/processing.
- Recording's code describes recording itself. Per-artifact Auto results are separate.
- Error/interrupt handling differs by command; `serial`/`replay`/`mock` diagnostic codes are not a universal mapping for recording/conversion. The reserved CLI contracts return 4.

The application prints JSON for operational reports; some diagnostics/progress go to stderr. Keep reports together with the original archive. Do not rename UUID metadata or delete `.part` files to manufacture a successful result.
