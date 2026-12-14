# GNSS Logger

Automated acquisition, archiving and RINEX conversion of raw u-blox GNSS data for research and technical monitoring.

[English](README.md) | [Русский](README.ru.md)

![Application 0.5.0.dev3](https://img.shields.io/badge/application-0.5.0.dev3-blue)
![Windows x64 package 0.5.0.47](https://img.shields.io/badge/Windows_x64_package-0.5.0.47-blue)
![Development candidate](https://img.shields.io/badge/status-development_candidate-orange)

**Development candidate, not a stable release.** The current local Windows build is unsigned. Final acceptance is open: the last candidate regression has **676 tests: 674 PASS, 1 FAIL, 1 SKIP**. See [known limitations](#known-limitations).

## Application preview

A publication-ready screenshot of the current application has not been added to this repository. Historical images are not presented as dev3. The [screenshot checklist](docs/screenshots.md) reserves the main application image here and additional Recording, Conversion, History and Settings views. No interface images are simulated or generated.

## About the project

GNSS Logger preserves the original receiver byte stream, produces traceable observation archives, and converts closed UBX files to RINEX through an external converter. It provides a Windows desktop GUI and an independent command-line interface. Current GUI labels are primarily Russian; this English page does not imply a translated interface.

The application supports reproducible data acquisition, including scientific workflows. It is **not** a TEC/ROTI calculator or a guarantee of carrier-phase quality. File integrity, completeness of exported observations and scientific suitability are separate questions.

## Key features

- Raw UBX primary journals with byte accounting, SHA256 fingerprints and recording manifests.
- Optional UTC daily projection, retaining real resets and uncertain-time classification.
- Manual and automatic RINEX OBS/NAV conversion, bounded Auto queues and explicit deferred-work resume.
- Concurrent recording and conversion of proven closed archives, including files in a shared recording directory; active or unverified inputs remain protected.
- Observed RAWX frequency and expected-rate mismatch diagnostics without changing receiver settings.
- Explicit, default-off Auto policy for validated reset-segment OBS without NAV; incomplete results remain visibly incomplete.
- Session history, access to UBX/RINEX artifacts and GUI preferences separate from conversion TOML profiles.
- Station/model/UTC names, session-local segment numbers, collision protection and internal UUID provenance.
- Receipt-verified Auto recovery for supported interrupted finalization cases, without duplicate publication or epoch accounting.
- Windows installer and portable GUI/CLI candidates, plus source installation.

## Supported GNSS receivers

| Receiver | Tested hardware/firmware | Qualification |
| --- | --- | --- |
| u-blox ZED-F9P | HPG 1.13, protocol 27.12 | 24-hour acquisition and RINEX export tested |
| u-blox ZED-X20P | HPG 2.11, protocol 50.11 | 20-hour acquisition tested; BeiDou OBS export remains incomplete |

These are tested combinations, not certification of every board or firmware revision. The receiver must already provide RAWX/SFRBX messages. MON-VER identification and restricted diagnostics are read-only; the application does not automatically configure the receiver or enable missing messages.

## System requirements

| Component | Requirement / validation scope |
| --- | --- |
| Windows packages | x64; installer minimum Windows 10 build 17763; current-host validation, not a complete Windows 10/11 certification matrix |
| Source CLI | Python >=3.9 declared in project metadata; candidate regression executed on CPython 3.15.1 x64 |
| Source GUI | Python 3.10–3.15 enforced at startup; PySide6 Essentials 6.12.0; tested on 3.15.1 |
| Runtime dependencies | pySerial 3.5; tomli on Python <3.11; optional GUI dependencies are separate |
| Conversion | Compatible external `convbin.exe`, explicitly configured |
| Acquisition | Receiver, antenna, USB driver/port access and sufficient disk space |

Windows packages include their Python/Qt runtime. Source portability does **not** establish Linux or ARM64 support. Store observations outside the checkout and installation directory.

## Download and installation

**No public GitHub Release assets are available as of 2026-12-14.** The [Releases page](https://github.com/sheeshqa/gnss-logger/releases) is a publication-status link, not a promised download. Local build paths in engineering reports are not public assets.

If the maintainer supplies the private candidate:

| Route | Procedure |
| --- | --- |
| Windows Installer | Verify the supplied SHA256, close acquisition/conversion tasks and run `GNSSLogger-0.5.0.47-setup.exe`. It is unsigned, not a stable release. |
| Portable ZIP | Verify and extract `GNSSLogger-portable.zip` to a new directory. Keep both EXEs and the complete `_internal` runtime together; one EXE alone is insufficient. |
| Source | Use a fresh checkout and a separate environment with a supported interpreter. |

From the checkout root in PowerShell, with Python 3.10–3.15 selected for the GUI:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[gui]"
.\.venv\Scripts\python.exe -m gnss_logger --version
.\.venv\Scripts\python.exe -m gnss_logger.gui --mock
```

Do not overwrite an existing environment. For CLI-only installation use `pip install -e .` instead of the GUI extra. See the [Installation Guide](docs/installation.md) for converter setup, verification and safe updates. This is a source-checkout installation, not a claim of PyPI publication.

## Quick start

1. Explore safely with `python -m gnss_logger.gui --mock` in a prepared source environment, or `.\gnss-logger-gui.exe --mock` in the portable directory. Mock data are synthetic, not measurements.
2. Before acquisition, close other port owners and start without `--mock`. In **Recording**, select the port, identify the receiver and check RAWX/SFRBX availability.
3. Set station, paths, expected rate and duration. Enable daily projection separately if needed. Start recording, then **Stop** and wait for finalization.
4. In **Conversion**, load a local TOML profile pointing to your converter. Select a closed archive and output directory, run conversion and inspect its report.
5. Prepare **Auto** and its profile before recording; enable projection. Auto Off stops new admissions, not already accepted work. Cancel current Auto and deferred-work resume are separate actions.
6. Use **History** to find sessions and artifacts. Saved `VERIFIED` is historical, not a fresh on-disk hash check.

See the [User Guide (Russian)](docs/user_guide_ru.md) for detailed operation and preferences.

## Data formats and storage organization

Primary UBX journals preserve source bytes; projected UBX segments contain classified messages; RINEX `.obs`/`.nav` are derived outputs. Versioned JSON manifests, layout descriptors, receipts and JSONL indexes retain identities and provenance. `.part` files are not completed archives.

Illustrative Windows layout with named storage and projection enabled and a separate RINEX root:

```text
%LOCALAPPDATA%/GNSS/
  config/gui-preferences.json
  conversion.local.toml
  internal/runs/<run_id>/attempts/<attempt_id>/
    manifest.start.json, manifest.json, report.json, layout.json, ...
  data/recordings/STATION/MODEL/YYYY/MM/BASE/
    session.json
    ubx/primary/BASE_primary_p001.ubx
    ubx/segments/BASE_s001.ubx
    ubx/segments/BASE_undated_s002.ubx
  data/rinex/STATION/MODEL/YYYY/MM/BASE/
    convert_YYYYMMDD_HHMMSS_o001/
      BASE_s001.obs, BASE_s001.nav, operation.json
```

Example `BASE`: `STATION_ZED-F9P_20261203_080000`. Its time is the session UTC reference, not each segment's start. Session collisions use `_rNNN`; repeated conversions get distinct operation directories. Conversion-directory time is operation UTC. Unknown metadata use `UNKNOWN`/`UNDATED`; external UBX identity is not guessed from its location.

Named storage does not enable projection by itself. Legacy archives remain readable and are not migrated. Primary journals and projected segments can represent the same observations and both occupy disk space; naming does not add a cosmetic copy. Primary files are not automatically deleted. Primary-only acquisition excludes current live Auto.

See [Architecture](docs/architecture.md) and the [storage-policy study](docs/stage4_7h_report.md).

## Command-line interface

`gnss-logger` is the installed console entry point; `python -m gnss_logger` invokes the same CLI. In a portable directory use `.\gnss-logger.exe`.

```powershell
python -m gnss_logger --help
python -m gnss_logger record --help
python -m gnss_logger convert --help
python -m gnss_logger auto-resume --help
```

Implemented: `ports`, `serial` (alias `diagnose`), `mock`, `replay`, `record`, `convert`, `auto-resume`. Reserved `status`, `verify` and `recover` return **4 / NOT_IMPLEMENTED**; internal recovery support does not make these CLI contracts operational.

The [CLI Reference](docs/cli_reference.md) covers binding, profiles, dry-run, resume and command-specific results. A `.ubx` extension alone does not prove that an input is closed or safe.

## Hardware validation and testing

| Evidence class | Result and scope |
| --- | --- |
| Historical real F9P acquisition | 24 hours, **86400 RAWX epochs**, complete recorded-byte accounting |
| Historical real X20P acquisition | Intentionally 20 hours, **72000 RAWX epochs**; not an interrupted 24-hour test |
| Subsequent offline replay | Preserved RAWX epochs/order; the opt-in reset-OBS policy recovered aggregate OBS epoch counts of 86400 / 72000 on saved data |
| Last candidate regression, 2026-12-11 | **676 tests: 674 PASS, 1 FAIL, 1 known SKIP**, 0 ERROR |
| Local build checks, 2026-12-14 | 6 packaging checks, 4 portable CLI checks, 6 portable GUI and 6 installed GUI runs; isolated install/update/uninstall passed |

Real acquisition, offline replay and mock tests are distinct evidence. The new candidate has not repeated the historical long hardware runs. GUI scale/restart checks used 100/125/150% and Windows-only PATH; this does not certify a clean machine. The final audit found 93/93 protected files unchanged.

See [Validation](docs/validation.md), [hardware acceptance](docs/stage4_6_cd_report.md) and the [candidate report](docs/stage4_7i_report.md). Some raw evidence is intentionally local and excluded from Git.

## Known limitations

- **GUI shutdown:** a concurrent recording/manual-conversion integration test exceeded its 20-second shutdown deadline. Final acceptance is open; successful mock smoke does not close it.
- **X20P BeiDou export:** observations exist in RAWX, but the working converter/profile does not export all signals to OBS. Diagnostic alternatives are not approved replacements.
- **External converter:** convbin is not bundled. Signal masks, RINEX representation and decoder/build differences affect compatibility; do not silently substitute converters.
- **Recovery/storage:** old processing entries without execution tickets and ambiguous receipt states need manual investigation. No general automatic reconnect, automatic primary deletion or economical cache collector is promised.
- **Scientific interpretation:** byte integrity does not guarantee continuous phase, complete NAV or research-quality TEC. OBS-only results remain navigation-incomplete.
- **Distribution:** unsigned private candidate; clean-machine acceptance, project licensing and dependency redistribution review remain open.
- **Not implemented as product features:** TEC/ROTI calculation, Google Drive synchronization, Linux and ARM64 support.

Use [Troubleshooting](docs/troubleshooting.md) before changing files or receiver configuration.

## Documentation

Start at the [documentation index](docs/index.md): [Installation](docs/installation.md), [User Guide (Russian)](docs/user_guide_ru.md), [CLI Reference](docs/cli_reference.md), [Troubleshooting](docs/troubleshooting.md), [Architecture](docs/architecture.md), [Validation](docs/validation.md), [Changelog](CHANGELOG.md) and [Contributing](CONTRIBUTING.md).

The [Stage 4.7 summary](docs/stage4_7_report.md) and [candidate notes](docs/stage4_7_release_notes.md) provide engineering detail. Older reports describe historical results, not current installation instructions.

## Roadmap

Priorities, **not implemented promises**:

1. Resolve GUI shutdown, rerun full regression and requalify the candidate.
2. Agree and validate a production BeiDou converter/profile solution.
3. Complete clean-Windows acceptance, license/dependency review and signing decisions.
4. Implement approved economical storage/reconstruction policies without automatic primary deletion by default.
5. Design Google Drive integration and later qualify Linux x86-64 / ARM64, including Raspberry Pi 4.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md). Use synthetic or explicitly shareable fixtures, keep physical observations/private profiles out of Git, and distinguish software failures from receiver/phase limitations. Discuss licensing and contribution terms with the maintainer; no project license has been selected.

## License

**No project LICENSE is present; no open-source license grant is claimed.** The maintainer must choose project licensing and contribution terms. Repository visibility is not a substitute for that decision.

Dependencies retain their licenses. [Upstream notice sources](packaging/notices/SOURCES.md) and [packaging notes](packaging/README.md) describe collected notices and unresolved Qt/PySide/source-compliance obligations. Bundling runtime files does not establish redistribution readiness. Public binary release remains blocked pending review.

## Citation

An official DOI or publication citation has not been provided in the repository documentation. Until the maintainer confirms author metadata for `CITATION.cff`, cite **GNSS Logger, version 0.5.0.dev3**, the [repository](https://github.com/sheeshqa/gnss-logger), the exact source commit/build-manifest identity and your access date. Record the converter version/hash and receiver firmware separately. Do not invent author names or treat mock results as hardware measurements.
