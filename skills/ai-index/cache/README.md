# Local data ownership

The repository holds source, Skills and tests. The [library](../../../artstation/library.py) resolves the selected paths. See [storage options](../../../README.md#storage-and-optional-configuration) before changing them.

- Preserve the SQLite catalog with reference originals and directly imported UI sources across restarts and backups. The default `remote-*` folders are local and have no sync target.
- Generated candidates, native components, game handoffs and split archives stay in their separate `temp-*` folders. Check pending tasks and the user's retention choices before any removal. Promote accepted references through the library.
- A panel opened from the gallery references the existing file by ID. Confirmed gallery deletion of a generated file first gives linked panels their own verified originals. Keep linked files in place when cleaning by hand. Transfer accepted components to lasting game storage before cleaning temporary files.
- Isolate verification fixtures in a separate disposable `Cache/temp-*` directory. Remove only that run after closing its connections and reading back the results.
- Ignore private configuration, environments, artwork and operational inventories in Git. Never check in an absolute path from a working machine.
