# Changelog

This document records development snapshots. It does not imply published GitHub releases or stable acceptance.

## 0.5.0.dev3 — unreleased candidate

Windows local package **0.5.0.47** was built and mock-qualified on 2026-12-14. The last full regression remains **676 tests / 674 PASS / 1 FAIL / 1 SKIP**. The GUI shutdown failure prevents final acceptance.

### Added and changed

- Measurement-time continuity independent of delivery lag and expected_hz; observed-rate/mismatch diagnostics.
- Bounded Auto admission, durable deferred-work accounting and explicit resume.
- Opt-in validated reset-only OBS publication without NAV, with incomplete status and cumulative epoch accounting.
- Proven-closed archive conversion alongside active recording, including shared roots; unsafe mixed inputs explicitly refused.
- Verified Auto execution recovery after committed receipt/ledger finalization failure without duplicate output/accounting.
- Named user archive separated from internal UUID metadata; session segment indices, collision claims, repeated operations and History artifact access.
- Fixes for midnight naming, bounded Windows metadata sharing/access retry and equivalent Windows namespace representations.
- Isolated GUI/CLI freeze, portable ZIP, installer, manifests/checksums and current-host mock validation.

### Investigated, not implemented as production fixes

- X20P BeiDou decoder/mask/RINEX/build limitations; working converter/profile unchanged.
- Storage policies: keep_all retained; economical cache/GC and primary deletion not implemented.

### Still open

- GUI shutdown regression; production BeiDou export; unsigned setup; clean-machine acceptance; project-license and dependency redistribution review.
- No integrated TEC/ROTI, Google Drive, Linux or ARM64 product support.

See the [Stage 4.7 summary](docs/stage4_7_report.md) and [candidate notes](docs/stage4_7_release_notes.md) for precise qualification.

## Earlier development snapshots

0.5.0.dev2 introduced the desktop workflow described in the [historical Stage 4.5 report](docs/stage4_5_report.md). Earlier CLI, recording and conversion work is preserved in dated stage reports through the [documentation index](docs/index.md). These dates/versions are not fabricated stable releases.
