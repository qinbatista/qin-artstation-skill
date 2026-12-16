---
name: ui-split
description: Split a local gallery image into named PNGs, original-position PSD layers and a placement manifest using transparent gutters, a grid or explicit rectangles.
---

# Split an image

Use the [project interpreter](../../README.md) and the current library. Resolve the exact source with `station.py show STYLE_ID`. Inspect its original pixels, dimensions and transparency. Select a reference or a generated image by its own ID.

Use `station.py split IMAGE_ID` with one option. Add `--preview` to inspect regions before export.

- `--grid ROWS COLUMNS` for regular sheets.
- `--auto` for components separated by fully transparent rows or columns.
- `--regions FILE` for a JSON array of source-pixel rectangles. Each entry has integer `x`, `y`, `w`, `h` and an optional `name`. Measure from the top left of the orientation-corrected original. Keep the plan in a task directory under `Cache/temp-*`.

Choose meaningful, non-overlapping parts. Inspect gutters, boundaries and labels. Pixels outside the selection are retained on a remainder layer. Report occlusion or missing artwork. Never claim a rectangular crop reconstructs hidden content.

Run the same command without `--preview`. Reopen the returned ZIP. Verify source SHA, dimensions, layer order, transparency and offsets against the original. Provide the ZIP path and any limitations.
