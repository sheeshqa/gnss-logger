# Screenshot publication checklist

[Documentation](index.md)

## Current status

The repository's tracked screenshots are historical Stage 4.4/4.5 images, not current dev3 promotional images. Real dev3 screenshots do exist in the local 2026-12-14 portable/installed GUI acceptance evidence, but they are not public repository assets. They show mock mode, minimum-window scroll areas and, in some views, local paths.

This documentation-only change does **not** copy, crop, edit or generate any binary image. No old image is relabeled dev3 and no broken Markdown image URL is inserted. The two README pages reserve a preview section near the top and link here until approved current images are available.

## Required images and placement

The following are proposed filenames, **not files claimed to exist**:

| Proposed path | Content | Placement |
| --- | --- | --- |
| `docs/images/gnss-logger-dev3-overview.png` | Main window at a readable normal size, version identifiable, no personal paths | Both READMEs immediately below badges/status |
| `docs/images/gnss-logger-dev3-recording.png` | Recording controls, observed/expected rate, projection and Auto state | User Guide or screenshot gallery linked from Key features |
| `docs/images/gnss-logger-dev3-conversion.png` | Completed conversion status, explicit warnings, published OBS/NAV | User Guide / Conversion section |
| `docs/images/gnss-logger-dev3-history.png` | Session and artifact navigation, distinct operation results | User Guide / History section |
| `docs/images/gnss-logger-dev3-settings.png` | Separate user/internal roots and preferences/TOML roles | User Guide / Settings section |

## Capture and review rules

1. Use the actual 0.5.0.dev3 GUI; never synthesize UI with image generation or draw controls over another version.
2. Prefer a new isolated mock root with neutral station/path names, visibly labeled **MOCK — synthetic data**. Do not present synthetic conversion as hardware evidence.
3. Use a readable window size. The existing minimum-window acceptance images prove scaling/scrolling, not ideal presentation composition. A new capture session needs separate authorization if it creates test data or changes binaries.
4. For a live image, obtain permission for station data, filenames, USB identity and any coordinates. Do not disclose machine/account paths or scientific observations unintentionally.
5. Caption model, version, mode and relevant status. Preserve incomplete-navigation warnings; never alter a failure label for appearance.
6. Save original screenshots independently. Publish reviewed PNG assets using relative paths, verify both README renders and check 100/125/150% readability where relevant.

## Existing evidence suitable for review

The [candidate report](stage4_7i_report.md) identifies real portable and installed GUI screenshots from `stage47i-frozen-gui-20261214-01` and `stage47i-installed-gui-20261214-01`. Their `frozen-1-write` / `frozen-1_5-write` Recording, Conversion, History and Settings captures are provenance references, not public download links. Maintainer approval is needed before copying appropriate originals into this repository.
