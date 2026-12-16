---
name: artstation
description: Create named style collections, generate artwork by collection ID, review actual reference and gallery images, and revise a selected reference.
---

# Style collection workflow

Run `station.py` with the [project interpreter](../../README.md). Use the same `--cache` prefix as the active gallery if one was specified. All arguments below follow the script name.

## Assemble a style

Run `list` and `show STYLE_ID`. Each gallery panel is one collection. Use the exact ID even when names repeat. Create a collection with `create NAME` and add optional direction with `--notes DIRECTION`. The panel's **画风提示词** edits the same notes for future jobs. Use `add STYLE_ID FILE [FILE ...]` for approved references. Keep a collection empty when no original has been approved. The job snapshot determines generation inputs.

## Generate or revise

Start from the style ID and the user's request in Codex. Run `show STYLE_ID` in the selected library first. Resolve a named revision source to a unique active image ID. If ambiguous, ask which image to use. The gallery shows completed results only.

1. For an existing task run `job JOB_ID`. For a new request run `generate STYLE_ID PROMPT`. Add `--edit IMAGE_ID` to revise one active reference. Use `--engine local` for an explicitly configured local model, or `--engine pattern` for an offline decorative pattern. The default agent mode prepares a pending job.
2. For the built-in image tool, use up to five original inputs. Read the exact selection from the job snapshot. The CLI takes the first five active images in import order unless you repeat `--reference IMAGE_ID`. Include the actual revision source for edits. It always comes first. Additional active files remain in the collection. A per-job selection does not change the collection.
3. Read the frozen snapshot, prompt and reference paths. Inspect the files in `snapshot.references`. Only submit those files, in that order. The optional `activeReferences` list preserves the larger collection for audit. Use the prompt for subject and layout, style notes and references for palette, shapes, edges, value range and materials. For edits, use the reference matching `snapshot.edit` as the source. Preserve content outside the requested change. With no references, start from the supplied text.
4. For a pending agent task, use the user's permitted image tool with the actual inputs. Keep local-only material on the device. If no permitted tool is available, retain the pending job and give its ID. Never claim an image exists from the request alone. Resolve uncertain submissions before retrying.
5. Inspect the native output. Register it with `finish JOB_ID FILE`. Verify the result ID with `job JOB_ID` and the original path and hash with `show STYLE_ID`. Completed local jobs are already registered. Do not submit a completed, cancelled or running task again.

## Review and improve

Compare active references with the relevant outputs and their job snapshots. Inspect pixels at normal size and at the intended display size. Identify consistent traits, visible deviations and the specific image IDs involved. Separate observations from recommended changes. Record the findings with `update STYLE_ID --revision N --comment TEXT`.

For approved changes use the latest revision with `update STYLE_ID --revision N --notes TEXT --disable IMAGE_ID`. Re-enable a reference with `--enable IMAGE_ID`. For an approved new anchor use `promote GENERATED_ID`. For an approved replacement use `promote GENERATED_ID --replace` on the revision output. Recheck active IDs and the preserved original. On a revision conflict, reread the collection before taking further action.
