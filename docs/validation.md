# Validation

[Documentation](index.md) · [Candidate report](stage4_7i_report.md)

Status as of **2026-12-14**: a local Windows candidate exists, but final acceptance is **open**. Evidence categories must not be combined into a blanket “all tests passed” claim.

## Real receiver acquisition

| Receiver | Historical hardware run | RAWX epochs | Tested firmware / protocol |
| --- | --- | ---: | --- |
| ZED-F9P | 24 hours | 86400 | HPG 1.13 / 27.12 |
| ZED-X20P | Intentionally 20 hours | 72000 | HPG 2.11 / 50.11 |

[Hardware acceptance](stage4_6_cd_report.md) records complete received-byte accounting and recorded integrity for those runs. The X20P duration was chosen by the operator, not a four-hour loss. These are historical receiver tests, not fresh 24/20-hour tests of the newly built dev3 package or certification of all firmware/boards.

## Offline replay and converter experiments

[Time/Auto replay](stage4_7b_report.md) preserved the 86400/72000 RAWX epochs and order. The [opt-in reset-OBS policy](stage4_7c_report.md) published aggregate OBS epoch counts of 86400/72000 on saved data; missing NAV remained explicitly incomplete.

[BeiDou diagnostics](stage4_7d_report.md) distinguished recorded X20P signals from converter/profile limitations. Diagnostic alternatives were isolated; production converter/profile replacement has not been accepted.

[Native cancellation/fault checks](stage4_7f_report.md) included 6/6 Cancel and 2/2 timeout cases with child PID and confirmed process termination. Cancel-to-wait was 0.023–0.074 seconds on that host, below its preliminary 5-second criterion. This does not bound hashing, validation or finalization of an entire conversion operation. Recovery tests also covered interrupted publication/report/ledger boundaries.

## Automated regression

The candidate's last full regression on **2026-12-11**, with CPython 3.15.1 x64 and Qt offscreen:

| Total | PASS | FAIL | ERROR | SKIP |
| ---: | ---: | ---: | ---: | ---: |
| 676 | 674 | 1 | 0 | 1 |

The FAIL is `test_manual_recording_and_shutdown_are_independent`: simultaneous recording/manual-conversion shutdown did not finish within the existing 20-second test wait. The SKIP concerns an optional local user log not distributed with the repository. Neither is hidden behind a passing CI badge. The prior successful baseline was 673 tests / 672 PASS / 1 SKIP; it is not the current candidate result.

No full regression was repeated during the 2026-12-14 build continuation; source/test snapshots were compared. [The candidate report](stage4_7i_report.md) retains earlier failing runs and the Windows namespace normalization fix.

## Packaged application checks

On 2026-12-14, the isolated build and mock qualification passed:

- 6 packaging checks; 4 portable CLI checks including F9P/X20P mock diagnostics.
- 6 portable GUI and 6 installed GUI runs: 100/125/150% scale, settings write/read restart and safe mock lifecycle.
- Windows-only PATH without Python, no PYTHONHOME/PYTHONPATH, outside AppRoot; native Qt.
- Isolated install/update/uninstall with synthetic data/preferences sentinels, mutex refusal and preserved unknown AppRoot content. Both package versions used the same payload and a random test AppId.
- Final integrity audit: 93/93 protected files unchanged; source/build/payload/ZIP/setup hashes checked.

These are mock/current-host checks, not clean-machine certification, hardware acquisition or resolution of the full-regression FAIL. The production-AppId installer was not applied over the user's actual installation. It is unsigned. Some evidence files linked by engineering reports live outside the repository and are available only in the maintainer's lab archive.

## Acceptance remaining

Resolve the shutdown failure, rerun full regression and requalify any changed build inputs. Keep production BeiDou open unless independently approved and validated. Complete clean-Windows and licensing/compliance decisions before public binary distribution. File integrity does not certify carrier-phase continuity or scientific TEC quality.
