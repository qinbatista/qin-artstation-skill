# Qin Artstation

[Version 1.1.6](VERSION)

Git installations [check for updates](scripts/companion_update.py) on first Skill use each local day. Qin Unity and direct Skill use share one check. A new commit on the official `main` advances a clean checkout by fast-forward only. Unchanged or offline installations keep working locally. Set `QIN_SKILLS_OFFLINE=1` to skip checks.

A local gallery for named visual styles. Collect images, generate by collection ID, compare results and export editable layers. Each installation starts empty. The interface is in Simplified Chinese.

## Run locally

Use Python 3.11 or later from the repository root.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B station.py serve
```

On Windows, create the environment with `py -3.12 -m venv .venv` and use `.venv\Scripts\python.exe` for both commands. Open [the gallery](http://127.0.0.1:8765). Use `serve --port 8766` to change ports. Press Ctrl+C to stop. The server binds to IPv4 loopback only. Use a trusted local account.

## First collection

Click a collection name or its header to open the references. If the collection has results, a plain number appears on the right. Click it to show or hide the smaller result images below the references. The number has a border only while results are visible. Closing the collection resets both rows. Each row scrolls horizontally on its own.

1. Click **＋** at the bottom of the page, give the collection any nonblank name and choose **创建**. Each collection has its own permanent style ID, even when names repeat. Use **＋** beside the reference thumbnails to select one or more PNG, JPEG or WebP files. You can also drop files onto the collection or focus it and paste. Original bytes are preserved.
2. Click the copy icon beside **⋯** on the right to copy the exact collection ID as plain text. Paste it into Codex or Claude in this repository along with your request. If the server uses `--cache`, give the assistant the same library path. Click **Panel ID** on the right in the UI workspace to copy just the panel ID.
3. The number counts completed results. Opening it loads the newest first. Hover over a result to see its original or selected references. Move away to restore the result. The thumbnail’s **⋯** menu offers **步骤与提示词** and **删除文件**. Touch and keyboard users can switch images there manually. The record lets you switch between versions of the same edit original in this collection. Open the image itself to split, download or promote it.
4. The header’s **⋯** menu offers **重命名** and **删除**. Renaming keeps the ID. Confirming deletion removes the collection from the gallery and CLI list while preserving its files, job records and linked UI panels. Ask Codex or Claude to revise a reference using its style ID and original filename. For an approved revision, **替换原参考图** retires the old image. Use `update STYLE_ID --revision N --enable IMAGE_ID` to restore it. The page menu holds storage and help.
5. Open a reference to see its filename and pixel dimensions above the image. Use the download icon for the original file or the trash icon to remove it from the collection. Removal keeps the original and past jobs. Adding the same file again restores the reference.
6. Choose **拆图** on a reference thumbnail or in a generated image preview, or use **＋** at the bottom of [UI 拆图](http://127.0.0.1:8765/panels) to add one or more screenshots. Each image gets its own panel. Click its name to fold the image and its component list together. You can also drop or paste screenshots without creating a collection.

## Full UI reconstruction

Imports, inspection and export run locally. The web workspace does not start generation. To request automatic splitting explicitly, run `station.py panel-run PANEL_ID` with a signed-in Codex CLI that supports image generation. The command works from Codex, Claude or a terminal and also finds the CLI bundled with the macOS ChatGPT app. Verify the account with `codex login status`. Starting a run sends the full UI to the configured Codex service for analysis and again for each distinct artwork. It may consume image credits. Only submit images you are authorized to share. The CLI may retain its own generated originals.

Use the same configured gallery across games. Name captures with `panel-add FILE --name "GAME · SCREEN.png"`. Open the history button beside **PS** or run `panel-history ID` to review source-bound production steps. For an earlier independent library, see [shared review and migration](skills/ui-split/SKILL.md#earlier-game-libraries). The catalog and native PNGs stay local after handoff.

For a new analysis of a draft or a finished screen, `panel-plan PANEL_ID --record review.json > plan.json` sends the verified original to Codex and saves its recognition record without changing the panel layout or generating any PNGs. Use fresh output paths. Review the proposal and corrections before passing `plan.json` to a draft. See [repeat splits](skills/ui-split/SKILL.md#re-split-a-screen-and-check-repeatability) for the control and reuse checks.

The CLI saves the complete layer plan before drawing. It generates up to three assets concurrently by default. Set `--workers N` from 1 to 6 to change that limit. Each asset appears in its planned position when ready. A plan can include up to 256 entries, including labels and repeated instances, with up to 64 distinct artworks.

To supply an existing analysis, pass `--plan FILE` before the panel has any layers. The JSON object must contain only `sourceSha256` matching the panel's `sha` and `parts` in back-to-front order. Each part needs a name, role, description and integer `x`, `y`, `w`, `h` in original pixels. A label needs `text`. This skips analysis and still sends the full UI for each new artwork.

Plan by behavior and screen anchoring. Consolidate only scenery that stays registered, such as architecture and a fixed empty board. Separate titles, HUD backings, currency icons, changing rule symbols, controls, popups and live text. Each placement has independent bounds and an `anchor` hint for the game. Use `reuseOf` with the earlier original's unique name for scaled copies, including a board illustration shown as a small HUD icon. The game handoff stores one PNG per digest. Read the `file` field of each image in the manifest.

Compare button faces with their icons hidden. If their trim, fill, state and proportions match, use one empty `button` with `reuseOf` for the other placements. Give each button its own group with its plate first, followed by its glyph and any changing indicators as separate `icon` layers anchored to `parent`. The group moves as one control. Other uses of the same PNG move independently.

To share art between screens, use the reviewed source component's `id` and `sha` as `assetId` and `assetSha256` in a supplied plan. Only unbound artwork needs generation. For a draft or finished panel, `panel-rebuild PANEL_ID plan.json` uses only local assets. Include the current `sourceSha256`, `revision` and all `parts`. For a new complete generated PNG, use `nativePng` relative to the plan directory and `nativeSha256` in place of an existing asset ID. Only the offline rebuild command accepts these files. It verifies their bytes and preserves the panel ID and previous layout. Use the current hash and revision with `"restore": true` in place of `parts` to undo. Read back the new component IDs after rebuilding.

To consolidate an existing generated scene, review the layers with `panel PANEL_ID`. Pass `panel-layout PANEL_ID edit.json` with the current `sourceSha256`, `revision` and a `background` array of part IDs including the full background and its fixed details. This creates a derived PNG from the placed artwork. The original PNGs stay intact. Use the new revision and an empty `background` array to restore the original layers.

- In a group of screens, select a thumbnail in the header to change states. Hover for the filename. Scroll the strip horizontally to reach more images. The **＋** beside the strip adds another state.
- The preview switch shows the current format. Turn it on to view the complete PSD or PSB layer stack and off to return to the source. Drag the slider or use the arrow keys to assemble one layer per step. Start with the background, then work down the screen and across each row. Drag left to reverse. Hidden and unfinished layers are skipped. The slider leaves the PSD stacking order intact. Double-click the canvas or focus it and press Enter to toggle actual size. The right side totals the file sizes of distinct available PNGs for this panel. Hover over the total for exact bytes, or a thumbnail for its size and usage. Preview visibility leaves the total unchanged. Select it to locate visible copies on the canvas. Open **⋯** to download the original PNG, copy the component ID or toggle the material in the preview. Click the layer count beside the slider for folders, text, individual visibility controls and pending locations.
- Click **PS** with the download arrow beside **Panel ID** to save a layered PSD at the original canvas size. An imported PSB downloads as PSB. It includes the reference, placed artwork and separate rasterized labels. Unfinished PSDs open on the reference with transparent placeholders for missing artwork. Completed PSDs open on the assembled layers. Inferred details and fonts can differ from the source. UI Toolkit labels remain editable.
- **本步后暂停** stops new requests. After a pause or failure, the CLI saves successful requests already in flight before releasing the panel. Inspect the results and explicitly continue with `panel-run PANEL_ID --resume`. Existing artwork and its layer plan are reused.
- Add a PSD or PSB with the page **＋**. Expand folders and drag grouped controls in the split view. Click the layer count and choose **添加 PNG**, or drop a PNG onto the finished panel to add a layer. Removing an added layer leaves the original file on disk. Unchanged documents download byte-for-byte. Files with artboards or complex effects retain their original structure for composite preview and download.
- Use `panel-inspect` and `panel-patch` for source-bound edits. Use `panel-pack ID [ID ...]` and `panel-verify ZIP` to check folders, instance positions and shared files against the [portable schemas](skills/ui-split/schemas/).
- `panel-handoff PANEL_ID` prepares a local folder and a prompt for an agent in your game project. The CLI command `panel-export PANEL_ID` creates a ZIP of the same UI files plus a source-size layered PSD for art inspection. Copy `Panel.uxml`, `Panel.uss` and `Images/` together. `manifest.json` records IDs, paint order, hashes, native sizes and placement. The layout positions each full texture so its visible bounds align with the source, preserving all PNG bytes. Font choice, behavior and screen adaptation belong in the game.
- Standalone imports keep the original in the library. A panel opened from the gallery points to the selected image. When you confirm **⋯ → 删除文件** on a generated image, the gallery first saves any linked panel's source as a standalone original. Wait for active splitting to finish before deleting. Keep generated components until you have saved your handoff.

## Storage and optional configuration

| Default path | Contents |
| --- | --- |
| `Cache/remote-library/library.sqlite3` | Local SQLite database for collection IDs, references, style prompts, reviews, frozen jobs and verification rounds |
| `Cache/remote-styles/` | Original and promoted references, including inactive ones, and job-only edit originals under each style's `inputs/` |
| `Cache/remote-panels/` | Imported UI originals, native component PNGs and manually added PNGs |
| `Cache/temp-generated/` | Temporary originals returned by generation jobs |
| `Cache/temp-splits/` | Rebuildable PSD previews, handoffs, ZIP exports and legacy PNGs still referenced by older panels |

All storage locations are local. The prefixes describe retention. There is no automatic sync or purge. Stop the service before backing up all lasting folders or moving a library. Keep any temporary images or exports you still need. Removing a temporary file leaves its historical record. Keep private files outside Git.

Confirming **删除文件** permanently deletes only the selected generated file and removes its thumbnail from the list. Submitted inputs, promoted references, prompts and steps remain available. Use `/#job/JOB_ID` to reopen a saved record.

For a separate empty library pass `--cache /path/to/library` **before** any subcommand. This overrides all storage paths. Otherwise, an optional ignored `artstation.local.json` at the repository root can set individual locations. Relative paths resolve from the repository root. Move the existing contents yourself before switching a path.

```json
{
  "cache": "Cache",
  "reference": "Cache/remote-styles",
  "panels": "Cache/remote-panels",
  "generated": "Cache/temp-generated",
  "splits": "Cache/temp-splits"
}
```

To use an existing local Stable Diffusion WebUI-compatible API, add the numeric property `"sd_port": 7860` with its actual port and restart. Use a trusted local endpoint. Requests go directly to `127.0.0.1` without proxies or redirects. Empty styles use text-to-image. With references, image-to-image uses a square contact sheet and the style notes. Revisions use the chosen source image. The model controls fidelity. A failed or interrupted request is never replayed automatically. Verify its status before submitting again.

## Automation

Use the same environment and library as the server. Commands print JSON. By default, `generate` prepares an assistant task with up to five active originals in import order. Use `--edit IMAGE_ID` to put a revision source first. Repeat `--reference IMAGE_ID` to select specific inputs. Codex or Claude registers the original output with `finish`. The gallery displays results automatically.

### Reuse the gallery

The [portable manifest](artstation/portable.json) lists the gallery modules to copy together. Keep the relative paths and install Pillow. The Python entry point is `artstation.library.Library(cache)`. It creates an empty local SQLite database on first use and upgrades compatible older libraries on open. [Shared commands](artstation/commands.py) call `Library.execute`. A host can provide its own storage and navigation without editing these modules. Keep the database, local settings and artwork outside the source bundle.

### Learn a collection's style

The first assistant request with active references returns `needsStylePrompt` with the complete set of verified originals. In the current Codex or Claude session, follow the [visual analysis workflow](skills/artstation/SKILL.md#learn-the-shared-visual-style) to distill recurring traits across all images. Save the synthesis using the returned revision and batch digest. Repeat the request. Future generations reuse the synthesis until the enabled originals change. Running the CLI alone does not start another AI session.

### Edit an attached image

Use the two commands below around one authorized image generation. The first returns the ordered files and composed prompt. The second registers the native result and returns a verified receipt.

```sh
.venv/bin/python -B station.py generate STYLE_ID "Improve contrast without changing labels" --source screen.png --request "Make this easier to read"
.venv/bin/python -B station.py finish JOB_ID result.png --used-prepared --check "Compared labels and selection against the source"
```

`--source` stores a job-only original first, followed by up to four distinct style references. The collection revision and active references stay unchanged. The original and output cannot replace a reference implicitly. The task brief is combined with the shared rules and style notes once in `snapshot.prompts.final`. Send this text verbatim with `snapshot.references`. If the final text changed, use `--sent-prompt "exact text"` instead of `--used-prepared`. Without a confirmation the gallery labels the agent prompt as prepared.

To record a rejected image and prepare its revision use `retry JOB_ID draft.png --round 1 --used-prepared --check "observed issue" --next-prompt "full revised prompt"`. Use the returned `nextPrompt` and increment the round for each attempt. Both `retry` and `finish` accept `--check-prompt` for the exact validation prompt. Use `step` for other observed actions. The local history keeps earlier prompts, checks and image digests even after the files are cleaned up. Future style changes leave earlier jobs intact.

For local generation, `--engine pattern` creates a deterministic mirrored pattern from reference pixels using the prompt as a seed. `--engine local` uses the configured model. Both register their own results. No model weights are bundled.

```sh
.venv/bin/python station.py create "Ink wash"
.venv/bin/python station.py add STYLE_ID reference.png
.venv/bin/python station.py style-inputs STYLE_ID
.venv/bin/python station.py style-prompt STYLE_ID --revision N --basis HASH --text "Shared traits observed in the originals"
.venv/bin/python station.py generate STYLE_ID "A garden at dusk"
.venv/bin/python station.py job JOB_ID
.venv/bin/python station.py finish JOB_ID result.png --used-prepared --check "Checked composition and colors"
.venv/bin/python station.py show STYLE_ID
.venv/bin/python station.py panel-add ui.png
.venv/bin/python station.py panel-run PANEL_ID
.venv/bin/python station.py panel PANEL_ID
.venv/bin/python station.py panel-handoff PANEL_ID
.venv/bin/python station.py panel-export PANEL_ID
```

Replace IDs with values from the preceding commands. Run `panel-plan` or `panel-run` only with consent to send the source to Codex. For complete generated splits without manually added layers, run `panel-replay ZIP` on a `panel-pack` archive to reconstruct it offline and compare control groups, image placement, text and PSD pixels. It leaves the current panels untouched. The separate `split` CLI handles legacy non-UI sprite sheets only. See the [style Skill](skills/artstation/SKILL.md), [split Skill](skills/ui-split/SKILL.md) and [test guide](skills/testing-skill/SKILL.md). The [MIT license](LICENSE) covers the code. Users retain responsibility for their own artwork and model terms.
