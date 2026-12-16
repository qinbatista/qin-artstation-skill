# Local data ownership

The repository holds source, Skills and tests. The [library](../../../artstation/library.py) resolves the selected paths. See [storage options](../../../README.md#storage-and-optional-configuration) before changing them.

- Preserve the SQLite catalog and reference originals together across restarts and backups. The default `remote-*` folders are local and have no sync target.
- Generated candidates and split archives stay in their separate `temp-*` folders. Check pending tasks and the user's retention choices before any removal. Promote accepted references through the library.
- Isolate verification fixtures in a separate disposable `Cache/temp-*` directory. Remove only that run after closing its connections and reading back the results.
- Ignore private configuration, environments, artwork and operational inventories in Git. Never check in an absolute path from a working machine.
