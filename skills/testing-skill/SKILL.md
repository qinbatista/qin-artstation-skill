---
name: testing-skill
description: Verify the local collection, generation, splitting and browser workflows in isolation.
---

# Local verification

Use the Python environment from [the setup guide](../../README.md). Run
`python -B -m unittest discover -s skills/testing-skill/tests -v` from the checkout.
[Photoshop tests](tests/test_photoshop.py) check folders, identical names, revision conflicts, selective replacement, shared textures and package integrity.

[The runtime tests](tests/test_station.py) own the SQLite, loopback API, local model contract and PSD round-trip cases.
[Panel tests](tests/test_panels.py) cover Codex consent, resume, native image integrity, UI Toolkit placement and the unpacked handoff with a deterministic renderer.
Use a disposable library in `Cache/temp-*`. Leave the user's library untouched.

For interface changes, run a separate server with `--cache` before `serve` and a free port.
Check empty, populated and narrow views. Use the bottom **＋** to add two panels. Check independent names, style IDs, prompts and references. Copy an ID and prepare a job through the CLI in that library. Check that no generation controls or pending cards appear. Register a fixture with `finish`. Verify that **生成记录** stays closed until clicked, opens independently for each panel and closes on reload. Open a result in the UI workbench. Verify standalone import, source, overlay, assembly, visibility and selection. Use isolated test data. Start real generation only when authorized.
Check that the header has no upload button. Use the reference row's **＋** in empty and populated collections, select multiple files and drop files onto a second collection. Verify the correct collection receives each file. Keep **＋** visible while scrolling long rows.
Measure both centered ID buttons on desktop and narrow screens with long names, duplicate names and folded panels. Click to copy a named link, read back both text and HTML and follow the link. Check that renaming updates the copied name, that markup stays literal and that Shift-click copies only the exact ID.
Check the active workspace tab on both pages. With more images than fit, verify that references and results each stay on one line at desktop and phone widths. Scroll each row independently to the last image and back. Check that short rows have no arrows and the page has no horizontal overflow.
Switch tabs and use Back and Forward. Check the gallery's scroll position and open history, the selected UI and component, and the overlay mode. Open both URLs directly and confirm only the active workspace receives imports.
In UI Split, add multiple images with the bottom **＋**. Check equal tab sizes and equal-height image and layer columns. Each header should show only the name, its copyable ID and the right-aligned PSD download, all on one line even when folded or narrow. Exercise the blend slider, switch, thumbnails, filenames, selection and eyes. Fold one panel and reload. Confirm that the panels stay independent. Download and reopen a PSD, checking the source size, layer order, positions and visibility. Paused panels must keep unfinished art transparent and offer no resume button.
Verify downloaded pixels independently. Distinguish a test endpoint from model inference and an agent handoff from a completed image.

For generation changes, [station tests](tests/test_station.py) cover job-only input isolation, frozen and submitted prompts, idempotent completion, archived jobs and missing files. Check **生成记录 → ⋯ → 步骤与提示词** and the direct `/#job/JOB_ID` route at desktop and phone widths. Compare copied text with the exact saved prompt. Include long unbroken text, escaped markup and a missing output.

Hover over a generated image and move away quickly. Verify the original appears only while requested, the generated image returns and the layout stays fixed. Exercise the manual switches, paired previews, inactive originals, missing inputs, reference-only and text-only jobs.

The result thumbnail has no footer. Check **⋯** on hover and keyboard focus, dismissal with Escape, menu positioning and the manual switch back to the generated image. Use only disposable fixtures for **删除文件**. Cancel once, then confirm removal of an older output linked to a panel. Verify the list refreshes and the historical job, submitted inputs and pixel-identical panel source survive.
