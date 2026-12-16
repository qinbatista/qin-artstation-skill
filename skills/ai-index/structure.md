# Implementation routes

- [CLI](../../station.py) and [HTTP](../../artstation/server.py) translate user input and share the same library. The [gallery](../../web/app.js) presents collections and jobs. Keep local path selection out of HTTP writes.
- [Library](../../artstation/library.py) owns SQL, revision checks, original bytes and approval. [Generation](../../artstation/generation.py) freezes the selected Codex inputs in order, runs optional local rendering and binds the result. Use the [style workflow](../artstation/SKILL.md).
- [UI workbench](../../web/panels.js) displays the full image, overlay and assembled layers. [Panels](../../artstation/panels.py) stores the source, owns resumable runs and maps native alpha bounds to source pixels. [Codex](../../artstation/codex_panel.py) reads the whole UI and generates each visual component. [Toolkit](../../artstation/toolkit.py) prepares the game handoff and layered ZIP. Follow the [UI workflow](../ui-split/SKILL.md).
- The [legacy sheet utility](../../artstation/splitting.py) handles existing non-UI sheets and archives separately. Keep it out of panel generation.
