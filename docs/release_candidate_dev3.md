# GNSS Logger 0.5.0.dev3 — local release candidate

Application: **0.5.0.dev3**. Windows package: **0.5.0.47**.

**Private evaluation candidate, not an accepted stable release.** Public binary
distribution remains gated by maintainer licensing/dependency-compliance decisions.
This document is release preparation, not confirmation of a GitHub Release.

## Contents

- Windows GUI and CLI with a shared bundled runtime, portable ZIP and unsigned setup.
- Source archive of the exact committed checkout, including the English/Russian
  README, installation, CLI, troubleshooting, validation and architecture guides.
- SHA256 lists, build manifest and a local smoke-validation report.

The packaging step may reuse the completed prior frozen runtime only after exact
freeze-input and EXE/runtime fingerprint verification. This avoids implying that
documentation updates change the application binary. Newly added public guides
are supplied in the source archive; the Windows payload retains its shipped guide
and candidate notes. See [the documentation index](index.md).

## Qualification and known limitations

- Last full candidate regression: **676 tests / 674 PASS / 1 FAIL / 1 SKIP**.
  The GUI shutdown deadline failure remains unresolved. A new packaging smoke
  run does not replace full regression or close that failure.
- Historical real acquisitions: F9P **24 hours / 86400 RAWX epochs**;
  X20P **20 hours / 72000 RAWX epochs**, intentionally not a 24-hour test.
- The working converter/profile still has X20P BeiDou export limitations.
  `convbin.exe` is external and excluded; no receiver/profile replacement occurs.
- The installer is unsigned. Current-host tests without Python in PATH are not
  clean-machine certification or a guarantee of all Windows/receiver combinations.
- No integrated TEC/ROTI, Google Drive, Linux or ARM64 product support is claimed.
- No project LICENSE has been selected; collected third-party notices do not
  establish redistribution readiness.

Use the build manifest/source archive and exact source commit to identify this
candidate, not the version label alone. Local tag creation is not a push or a
published GitHub Release. [Stage 4.7 summary](stage4_7_report.md),
[candidate acceptance](stage4_7i_report.md), [changelog](../CHANGELOG.md).
