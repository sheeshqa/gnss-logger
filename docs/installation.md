# Installation Guide

[Documentation](index.md) · [English overview](../README.md) · [Русский обзор](../README.ru.md)

Applies to application **0.5.0.dev3**, Windows candidate **0.5.0.47**. The candidate is not accepted as stable; see [Validation](validation.md). No public binary assets were available on the [Releases page](https://github.com/sheeshqa/gnss-logger/releases) when checked on 2026-12-14. Do not interpret workstation paths in reports as download links.

## Windows Installer

Use this route only if the maintainer supplies the private candidate and its checksum list.

1. Compare the supplied setup SHA256 with the independently supplied `SHA256SUMS.txt`:

   ```powershell
   Get-FileHash .\GNSSLogger-0.5.0.47-setup.exe -Algorithm SHA256
   ```

2. Stop acquisition safely, wait for conversion/finalization, and close the application before installation or updates. Setup refuses active GUI/CLI mutexes; do not kill an acquisition process to bypass this safeguard.
3. Run the setup interactively. It is per-user and targets Windows x64, with a default application directory under `%LOCALAPPDATA%/Programs/GNSSLogger`.
4. Launch GNSS Logger from its shortcut. Measurement storage and preferences are outside AppRoot; choose storage paths before acquisition.

The setup is **unsigned**. A matching checksum detects a mismatch, not publisher authenticity. Follow your organization's software approval policy; no instructions to bypass Windows security are provided. Real-installation upgrade over an earlier public release and clean-machine acceptance are not claimed. Tests used a random isolated AppId and the same payload for package-version upgrade fixtures.

## Portable ZIP

1. Verify the supplied ZIP against its checksum list:

   ```powershell
   Get-FileHash .\GNSSLogger-portable.zip -Algorithm SHA256
   ```

2. Extract into a new directory. Keep `gnss-logger-gui.exe`, `gnss-logger.exe`, `_internal`, templates, notices and documentation together.
3. In the extracted `GNSSLogger` directory, a safe first launch is:

   ```powershell
   .\gnss-logger.exe --version
   .\gnss-logger-gui.exe --mock
   ```

The GUI and CLI share bundled runtime files. “Portable” describes the application folder, **not** USB-stick-contained data/preferences: normal defaults still use `%LOCALAPPDATA%/GNSS`. Move the complete application folder, not individual EXEs. Keep real observations outside AppRoot. Extract updates separately rather than overwriting a running copy.

## From source

Obtain this repository and open PowerShell at its root. Select a supported interpreter explicitly: CLI metadata declares Python >=3.9; GUI startup permits 3.10–3.15. The candidate was tested with CPython 3.15.1 x64. If `python` resolves to another interpreter, use the absolute path of the intended executable.

For a **fresh** environment, not over an existing working environment:

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[gui]"
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m gnss_logger --version
.\.venv\Scripts\python.exe -m gnss_logger.gui --mock
```

For CLI only, replace the installation step with:

```powershell
.\.venv\Scripts\python.exe -m pip install -e .
```

Activation and execution-policy changes are unnecessary. pip needs access to the declared dependencies/build backend or a properly prepared local package source. No PyPI publication of GNSS Logger is assumed. The editable install remains tied to this checkout; do not copy an existing venv between computers. Do not update source files or dependencies during acquisition.

## Configure the external RINEX converter

The application does not bundle or download convbin. Recording/replay/mock do not require a converter; real RINEX conversion does.

1. Obtain a converter through an approved source and establish its provenance, license and compatibility. Retain the binary version/hash with the experiment.
2. Copy the [neutral template](../config/conversion.template.toml) to a **new local** profile, or use GUI Save As. Never overwrite an existing working profile blindly.
3. Set its real absolute executable path, for example:

   ```toml
   [engine]
   executable = 'C:\Tools\RTKLIB\bin\convbin.exe'
   ```

   This is an example path, not an installed location. Preserve the other template sections and choose your actual input/output roots. Profiles support `%LOCALAPPDATA%`; a profile in the current directory is not automatically used unless selected explicitly. The normal implicit profile is `%LOCALAPPDATA%/GNSS/conversion.local.toml`.
4. Load that TOML in Conversion. First inspect CLI help and use dry-run on a real, closed archive; then explicitly run conversion and inspect warnings, published outputs and epoch counts. [CLI Reference](cli_reference.md) describes the flags. Dry-run is not a successful converter test.

The supported working profile is RINEX 3.02; X20P BeiDou export is incomplete. Decoder, compiled frequency limits, masks and RINEX representation all matter. Alternative converters tested in isolation are not automatically approved production replacements. See the [BeiDou investigation](stage4_7d_report.md); changing the executable/profile requires separate validation. A valid OBS without NAV remains an incomplete navigation result.

## Acquisition prerequisites and updates

The receiver must already emit RAWX/SFRBX over the selected interface. GNSS Logger does not configure these messages automatically. Install the appropriate device driver, close other port owners, identify the receiver again after connection changes, and use [the User Guide](user_guide_ru.md) for recording/Auto operation.

Keep user data outside the checkout/AppRoot. Before updating, stop and finalize work, retain manifests and data, review local changes, and verify the new candidate independently. Uninstall tests preserved synthetic preferences, TOML, UBX, RINEX and an unknown AppRoot file; this is not a reason to omit backups of real observations.

The older [Windows deployment document](windows10_deployment.md) is historical: its old test counts and statements about unimplemented recording are not current instructions.
