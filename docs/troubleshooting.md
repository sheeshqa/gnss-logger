# Troubleshooting

[Documentation](index.md) · [User Guide (Russian)](user_guide_ru.md)

For 0.5.0.dev3. Preserve original bytes, manifests, operation reports and logs before investigating. Do not change receiver configuration, signal masks or converters simply to remove a warning.

| Symptom | Interpretation and safe next step |
| --- | --- |
| GUI does not start from source | Check the selected interpreter and GUI extra. Startup supports Python 3.10–3.15 and requires PySide6 Essentials. Use `python -m gnss_logger.gui --help` and the [installation procedure](installation.md). |
| Portable EXE cannot find runtime/DLLs | Keep the entire extracted directory, including `_internal`. Re-extract the original verified archive into a new directory; do not copy only EXEs. |
| Setup is unsigned or blocked by policy | The private candidate is unsigned. Verify provenance/checksum and consult local approval policy; do not disable security controls. |
| Port cannot be opened / identity changed | Close other port owners, re-enumerate and re-identify. COM numbers are hints, not receiver identities. Do not bypass identity checks. |
| No RAWX/SFRBX | Confirm the connected receiver is already configured to emit them on the selected interface. The logger does not enable missing messages. Mock mode cannot validate a real receiver. |
| Expected/observed rate mismatch | Check the independent observed RAWX rate and the intended diagnostic expectation. Do not interpret the expected-rate gap count alone as byte loss; expected_hz does not reconfigure the device. |
| Auto is idle while recording | Prepare Auto/profile and projection before starting. It processes completed segments, not the current open journal. User-root does not enable projection. |
| Deferred tasks do not restart after Auto Off/On | Use the explicit deferred resume action or `auto-resume` for a completed attempt. Inspect the ledger and admission limit. |
| Conversion refused during recording | Select a proven closed source. Mixed directories with unsafe inputs are refused even if some entries are closed. Preserve the listed reasons. |
| `INCOMPLETE_NAVIGATION` / `OBS_ONLY_INCOMPLETE_NAVIGATION` | NAV is missing/incomplete; a published valid OBS is not full OBS+NAV success. Auto's reset-only exception is opt-in and requires proof. Do not label the result successful merely because OBS exists. |
| X20P BeiDou absent from OBS | RAWX can contain BeiDou while converter/masks/RINEX omit signals. See the [isolated investigation](stage4_7d_report.md); do not change the working converter/profile without approval. |
| Phase warnings with VERIFIED bytes | Recording integrity and carrier-phase quality are separate. Do not filter or alter measurements to improve a status label. |
| History shows VERIFIED or no metric | These are saved metadata, not a fresh on-disk verification. “No data” is not a measured zero. Inspect the exact artifact/operation. |
| Exit appears slow | Let safe finalization finish and retain logs. The candidate has an unresolved integration shutdown timeout; do not weaken safety checks, remove locks or assume this is fixed by successful smoke tests. |
| Auto recovery blocked | Preserve tickets/ledger/receipts and sources. Missing/ambiguous ownership or committed-output evidence requires investigation, not unconditional retry. |

## Reporting a problem

Use [Contributing](../CONTRIBUTING.md) to prepare a minimal report: app/package version, source commit or build manifest, OS/Python mode, receiver firmware/protocol, configured versus observed rate, operation status and sanitized paths/logs. Include whether the problem is live, replay or mock.

Do not post raw observations, station coordinates, USB serials, local account paths or credentials without authorization. A redacted report should still retain error text and the structural relationship of paths. Source data must stay unchanged; prepare a separately approved excerpt if needed.
