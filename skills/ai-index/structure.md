# Implementation routes

- [CLI](../../station.py) and [HTTP](../../artstation/server.py) translate user input and share the same library. The [browser](../../web/app.js) presents collections and jobs. Keep local path selection out of HTTP writes.
- [Library](../../artstation/library.py) owns SQL, revision checks, original bytes and approval. [Generation](../../artstation/generation.py) freezes inputs, runs optional local rendering and binds the result. Use the [style workflow](../artstation/SKILL.md).
- [Split controls](../../web/split.js) translate displayed coordinates to original pixels. [Export](../../artstation/splitting.py) validates regions and verifies the layered document. Use the [split workflow](../ui-split/SKILL.md).
