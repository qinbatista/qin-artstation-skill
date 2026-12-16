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
2. Select **生成新图**. **交给 Codex** creates a task on disk. Paste the instruction into a conversation opened in this repository. An agent can inspect the task and return the original, or you can use **回填**. No file is sent to a provider by the gallery. A text-only task can start an empty collection.
3. **本地纹样** creates a deterministic mirrored pattern from reference pixels. Its text is a seed. **本机模型** supports prompt-based generation when a compatible local model is configured below. No model weights are bundled.
4. Compare the generated gallery with the references directly above it. Use **设为参考图** to make a lasting copy. **AI 审查** copies a review request for Codex. To revise one reference, open it and choose **修订参考图**. **替换原参考图** retires the old image only after you approve the result. Restore it under **查看停用**.
5. Choose **拆图** on any image. Pick a grid, detect fully transparent gutters or draw non-overlapping rectangles. Rename the parts, export and download the ZIP. It contains transparent PNGs, a source-size layered PSD and a placement manifest. Reopen the image for previous exports. Splitting preserves visible pixels. It cannot recover artwork hidden behind another object.

## Storage and optional configuration

| Default path | Contents |
| --- | --- |
| `Cache/remote-library/` | SQLite catalog including collection IDs, reviews, snapshots and job status |
| `Cache/remote-styles/` | Original and promoted references, including inactive ones |
| `Cache/temp-generated/` | Temporary originals returned by generation jobs |
| `Cache/temp-splits/` | Temporary ZIP exports |

All four locations are local. The prefixes describe retention. There is no automatic sync or purge. Stop the service before backing up both lasting folders or moving a library. Keep any temporary images or exports you still need. Removing a temporary file leaves its historical record. Keep private files outside Git.

For a separate empty library pass `--cache /path/to/library` **before** any subcommand. This overrides all storage paths. Otherwise, an optional ignored `artstation.local.json` at the repository root can set individual locations. Relative paths resolve from the repository root. Move the existing contents yourself before switching a path.

```json
{
  "cache": "Cache",
  "reference": "Cache/remote-styles",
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
.venv/bin/python station.py split IMAGE_ID --grid 2 3
```

Replace IDs with values from the preceding commands. See the [style Skill](skills/artstation/SKILL.md), [split Skill](skills/ui-split/SKILL.md) and [test guide](skills/testing-skill/SKILL.md). The [MIT license](LICENSE) covers the code. Users retain responsibility for their own artwork and model terms.
