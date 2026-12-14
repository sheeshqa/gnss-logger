# Contributing

GNSS Logger is a development candidate with unresolved acceptance and licensing questions. No project license or contribution agreement is selected. Discuss contribution terms and intended changes with the maintainer before substantial work; this document does not grant or select a license.

## Useful issue reports

Use the repository's available Issues/discussion channel. Include:

- Application/package version and exact source commit or build-manifest identity.
- Windows version/architecture, source versus packaged mode, and interpreter version if relevant.
- Receiver model, firmware/protocol, interface and expected/observed rate where needed.
- Reproduction steps, expected versus actual result, operation status and sanitized errors.
- Whether evidence comes from real hardware, saved replay or a mock fixture.

Do not post credentials, OAuth files, USB serials, station coordinates, personal absolute paths, private profiles or physical UBX/RINEX without explicit permission. Report byte integrity and phase/measurement quality separately.

## Source workflow

Use a separate branch/checkout and environment; follow [Installation](docs/installation.md), not historical stage setup instructions. Source CLI and GUI dependencies are separate. Do not copy a working receiver configuration, venv or production dataset into the repository.

After changes, select focused unittest cases and run the complete suite when appropriate, from the checkout root:

```powershell
python -B -m unittest discover -s tests -v
```

Run with the intended environment executable if `python` resolves elsewhere. The candidate's GUI-inclusive baseline used Python 3.15.1 and Qt; CLI-only environments do not reproduce the whole GUI baseline. Current results are documented in [Validation](docs/validation.md): **one known failure remains**, plus one optional local-log skip. Do not weaken assertions, extend deadlines blindly or convert real failures to skips to obtain a green result.

Prefer deterministic synthetic fixtures and isolated fault injection. Native converter tests require an explicitly configured compatible binary; real receiver tests, configuration writes and scientific-data changes require separate authorization. Mock results do not prove hardware compatibility.

## Review checklist

- Keep scope explicit; preserve existing user data and unrelated changes.
- Check parser/API behavior against current code; document unsupported paths honestly.
- Avoid Windows-only dependencies in reusable logic; portability plans are not platform certification.
- Preserve primary data, UUID ownership, hashes, range provenance and incomplete-result status.
- Keep local reports, real observations, credentials and build outputs out of Git; review `.gitignore` and the staged diff.
- Update both README languages and the relevant guide/changelog for user-facing changes.
- Review documentation links, screenshots, version labels and release qualification.

Never commit, push, tag, build or publish a release on someone else's behalf without authorization. Public binary distribution also needs maintainer decisions on licensing, dependency compliance, signing and clean-machine acceptance. See [Architecture](docs/architecture.md) and [Validation](docs/validation.md) before proposing recovery/storage changes.
