# Local data ownership

The repository holds source, Skills and tests. The [library](../../../artstation/library.py) resolves the selected paths. See [storage options](../../../README.md#storage-and-optional-configuration) before changing them.

- Preserve the SQLite catalog with reference originals and directly imported UI sources across restarts and backups. The default `remote-*` folders are local and have no sync target.
- Every game uses the shared catalog. Keep its panel steps, original sources and native component PNGs together. Native files default to `remote-panels/PANEL_ID/`. A configured split directory remains authoritative. Preserve older PNGs still referenced in `temp-splits/`. Only rebuildable previews, handoffs and exports belong in temporary split storage for new panels. Check pending jobs and retention choices before removing generated candidates.
- A panel opened from the gallery references the existing file by ID. Confirmed gallery deletion of a generated file first gives linked panels their own verified originals. Keep linked files in place when cleaning by hand. Keep the shared originals even after game delivery.
- Isolate verification fixtures in a separate disposable `Cache/temp-*` directory. Remove only that run after closing its connections and reading back the results.
- Ignore private configuration, environments, artwork and operational inventories in Git. Never check in an absolute path from a working machine.
