---
name: testing-skill
description: Verify the local collection, generation, splitting and browser workflows in isolation.
---

# Local verification

Use the Python environment from [the setup guide](../../README.md). Run
`python -B -m unittest discover -s skills/testing-skill/tests -v` from the checkout.
[The runtime tests](tests/test_station.py) own the SQLite, loopback API, local model contract and PSD round-trip cases.
[Panel tests](tests/test_panels.py) cover Codex consent, resume, native image integrity, UI Toolkit placement and the unpacked handoff with a deterministic renderer.
Use a disposable library in `Cache/temp-*`. Leave the user's library untouched.

For interface changes, run a separate server with `--cache` before `serve` and a free port.
Check empty, populated and narrow views. Add an image, open a generation job, collect the result and open it in the UI workbench. Verify standalone import, source, overlay, assembly, visibility and selection. Use isolated test data. Start real generation only when authorized.
Verify downloaded pixels independently. Distinguish a test endpoint from model inference and an agent handoff from a completed image.
