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
Check empty, populated and narrow views. Use the bottom **＋** to add two panels. Check independent names, style IDs, prompts and references. Copy an ID and prepare a job through the CLI in that library. Check that no generation controls or pending cards appear. Register a fixture with `finish`. Check that the reference strip has no toolbar. Hover over **生成记录** and verify it stays closed without loading results. Click to expand it, move away and confirm it stays open. Click again to close it. Check Enter and Space, independent collections and a fresh reload with the strip closed. Open a result in the UI workbench. Verify standalone import, source, overlay, assembly, visibility and selection. Use isolated test data. Start real generation only when authorized.
Check that the header has no chevron or hover background. Press the name or ID and verify that only the pressed text changes color. Click the name, the gap and the space above or below the ID to fold or unfold the panel without highlighting blank space. Tab to the name and toggle it with Enter or Space. The lighter monospace ID and its small uppercase label must fit beside **⋯** on the right even on narrow screens. Verify that only clicking the ID copies it and that neither the ID nor **⋯** toggles the panel. The menu must offer only **重命名** and **删除**. Rename a collection and check its ID. Cancel deletion, then confirm it on a disposable collection. Reload and verify that a same-named neighbor and linked UI source survive.
Check that the header has no upload button. Use the reference row's **＋** in empty and populated collections, select multiple files and drop files onto a second collection. Verify the correct collection receives each file. Keep **＋** visible while scrolling long rows.
Open a reference on desktop and a narrow screen. Verify the filename and dimensions sit on the left and the download, remove and close icons share one top row on the right with equal spacing and size. The full image has no footer. Check long names, unknown dimensions, read-only examples and archive links. Compare a download with the original bytes. Remove a disposable reference and add it again to verify the same ID and original survive. Check that the thumbnail still offers splitting. Open a generated image and cancel its file deletion.
Check the small **Style ID** label, right-aligned collection ID and centered split panel ID on desktop and narrow screens with long names, duplicate names and folded panels. For each ID, click and read back the clipboard. Expect a single plain-text value equal to the ID, with no label, name, whitespace, HTML or link. Repeat after a rename, with Shift-click and with the keyboard. Verify direct links separately.
Check the active workspace tab on both pages. With more images than fit, verify that references and results each stay on one line at desktop and phone widths. Scroll each row independently to the last image and back. Check that short rows have no arrows and the page has no horizontal overflow.
Switch tabs and use Back and Forward. Check the gallery's scroll position and open history, the selected UI and component, and the overlay mode. Open both URLs directly and confirm only the active workspace receives imports.
In UI Split, add multiple images with the bottom **＋**. Check equal tab sizes and equal-height image and layer columns. Each header should show only the name, its copyable ID and the right-aligned PSD download, all on one line even when folded or narrow. Exercise the blend slider, switch, thumbnails, filenames, selection and eyes. Fold one panel and reload. Confirm that the panels stay independent. Download and reopen a PSD, checking the source size, layer order, positions and visibility. Paused panels must keep unfinished art transparent and offer no resume button.
Verify downloaded pixels independently. Distinguish a test endpoint from model inference and an agent handoff from a completed image.

For generation changes, [station tests](tests/test_station.py) cover job-only input isolation, frozen and submitted prompts, idempotent completion, archived jobs and missing files. Check **生成记录 → ⋯ → 步骤与提示词** and the direct `/#job/JOB_ID` route at desktop and phone widths. Compare copied text with the exact saved prompt. Include long unbroken text, escaped markup and a missing output.

Hover over a generated image and move away quickly. Verify the original appears only while requested, the generated image returns and the layout stays fixed. Exercise keyboard and touch comparison, paired previews, inactive originals, missing inputs and reference-only jobs. Text-only jobs should keep their prompts inside the record.

The result thumbnail has no footer. Check **⋯** on hover and keyboard focus, dismissal with Escape, menu positioning and the manual switch back to the generated image. Edit the same original twice and switch versions inside **步骤与提示词**. Check that each version shows its own prompts. Use only disposable fixtures for **删除文件**. Cancel once, then confirm removal of an older output linked to a panel. Verify the list refreshes and the historical job, submitted inputs and pixel-identical panel source survive.
