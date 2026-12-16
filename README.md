# Qin Artstation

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

1. Type any name and select **创建画风**. The suggestions only fill the name field. Add PNG, JPEG or WebP files by selecting, dropping or pasting them. Original bytes are preserved. Click the ID to copy it.
2. Select **生成新图**. **交给 Codex** creates a task on disk. Choose up to five active originals for the built-in image tool. By default the first five are selected in import order, with the edit source first when revising an image. The collection can hold more. For an explicit CLI selection repeat `--reference IMAGE_ID` on `generate`. Paste the instruction into a conversation opened in this repository. An agent can inspect the task and return the original, or you can use **回填**. Preparing this style task keeps its files local. A text-only task can start an empty collection.
3. **本地纹样** creates a deterministic mirrored pattern from reference pixels. Its text is a seed. **本机模型** supports prompt-based generation when a compatible local model is configured below. No model weights are bundled.
4. Compare **生成记录** with the references directly above it. Click **图集**, **参考图** or **生成记录** to collapse or expand that area. The tab remembers the reference and history views separately for each collection. Open **⋯** for editing, reviews, inactive images, storage and help. **AI 审查** prepares a review request for Codex. Open a result and choose **设为参考图** to make a lasting copy. To revise a reference, open it and choose **修订参考图**. **替换原参考图** retires the old image only after approval. Restore it under **查看停用**.
5. Choose **拆图** on an image or open [UI 拆图](http://127.0.0.1:8765/panels) to import a complete UI directly. You can drop or paste a screenshot without creating a collection.

## Full UI reconstruction

Imports, inspection and export run locally. **Codex 自动拆图** requires a signed-in Codex CLI with image generation available on the server's PATH. Verify the account with `codex login status`. Starting a run sends the full UI to the configured Codex service for analysis and again for each visual component. It may consume image credits. Only submit images you are authorized to share. The CLI may retain its own generated originals.

- Codex identifies the stack and generates complete components, including inferred hidden regions. Live text becomes editable labels. Review the result in **原图**, **叠加** or **拼合**. Select a layer to compare its placement with its native dimensions. The eye toggles only affect inspection. Inferred art and fonts can differ from the reference.
- Pause after the current step. If a run fails, check existing output before resuming. Completed images stay registered. The service never silently resubmits a failed generation.
- **复制游戏拼接指令** prepares a local folder and copies a prompt for an agent in your game project. **导出 Unity 包** downloads a ZIP of the same UI files plus a source-size layered PSD for art inspection. Copy `Panel.uxml`, `Panel.uss` and `Images/` together. `manifest.json` records IDs, paint order, hashes, native sizes and placement. The layout positions each full texture so its visible bounds align with the source, preserving all PNG bytes. Font choice, behavior and screen adaptation belong in the game.
- Standalone imports keep the original in the library. A panel opened from the gallery points to the selected image. Keep that image and generated components until you have saved your handoff.

## Storage and optional configuration

| Default path | Contents |
| --- | --- |
| `Cache/remote-library/` | SQLite catalog including collection IDs, reviews, snapshots and job status |
| `Cache/remote-styles/` | Original and promoted references, including inactive ones |
| `Cache/remote-panels/` | Directly imported UI originals |
| `Cache/temp-generated/` | Temporary originals returned by generation jobs |
| `Cache/temp-splits/` | Native generated components, unpacked handoffs and CLI ZIP exports |

All storage locations are local. The prefixes describe retention. There is no automatic sync or purge. Stop the service before backing up all lasting folders or moving a library. Keep any temporary images or exports you still need. Removing a temporary file leaves its historical record. Keep private files outside Git.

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

Use the same environment as the server. Commands print JSON.

```sh
.venv/bin/python station.py create "Ink wash"
.venv/bin/python station.py add STYLE_ID reference.png
.venv/bin/python station.py generate STYLE_ID "A garden at dusk"
.venv/bin/python station.py job JOB_ID
.venv/bin/python station.py finish JOB_ID result.png
.venv/bin/python station.py show STYLE_ID
.venv/bin/python station.py panel-add ui.png
.venv/bin/python station.py panel-run PANEL_ID
.venv/bin/python station.py panel PANEL_ID
.venv/bin/python station.py panel-handoff PANEL_ID
.venv/bin/python station.py panel-export PANEL_ID
```

Replace IDs with values from the preceding commands. Only run `panel-run` with consent to send the source to Codex. The separate `split` CLI handles legacy non-UI sprite sheets only. See the [style Skill](skills/artstation/SKILL.md), [split Skill](skills/ui-split/SKILL.md) and [test guide](skills/testing-skill/SKILL.md). The [MIT license](LICENSE) covers the code. Users retain responsibility for their own artwork and model terms.
