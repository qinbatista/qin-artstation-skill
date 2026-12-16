"""Command line for local style and layer work."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

from artstation import generation
from artstation.library import Library, MAX_BYTES, ROOT, uid


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--cache", type=Path, help="Use an independent library with default subdirectories")
    sub = cli.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--port", type=int, default=8765)
    create = sub.add_parser("create")
    create.add_argument("name")
    create.add_argument("--notes", default="")
    sub.add_parser("list")
    sub.add_parser("show").add_argument("style")
    sub.add_parser("style-inputs", help="Inspect every enabled reference for visual analysis").add_argument("style")
    synthesis = sub.add_parser("style-prompt", help="Save reusable visual direction for the reviewed originals")
    synthesis.add_argument("style")
    synthesis.add_argument("--revision", required=True, type=int)
    synthesis.add_argument("--basis", required=True)
    synthesis.add_argument("--text", required=True)
    edit = sub.add_parser("update")
    edit.add_argument("style")
    edit.add_argument("--revision", type=int, required=True)
    edit.add_argument("--name")
    edit.add_argument("--notes")
    edit.add_argument("--comment", default="")
    edit.add_argument("--enable", action="append", default=[])
    edit.add_argument("--disable", action="append", default=[])
    add = sub.add_parser("add")
    add.add_argument("style")
    add.add_argument("files", type=Path, nargs="+")
    promote = sub.add_parser("promote")
    promote.add_argument("image")
    promote.add_argument("--replace", action="store_true", help="Deactivate the edited reference after approval")
    generate = sub.add_parser("generate")
    generate.add_argument("style")
    generate.add_argument("prompt")
    target = generate.add_mutually_exclusive_group()
    target.add_argument("--edit", help="Active reference image ID to revise")
    target.add_argument("--source", type=Path, help="Job-only edit original, outside the reference collection")
    generate.add_argument("--request", help="Original user request when the prompt is a refined brief")
    generate.add_argument("--reference", action="append", help="Choose an active image ID for this Codex request. Repeat up to five times.")
    generate.add_argument("--engine", choices=["agent", "local", "pattern"], default="agent")
    sub.add_parser("job").add_argument("job")
    step = sub.add_parser("step", help="Log an observed action, intermediate prompt or retrospective note")
    step.add_argument("job")
    step.add_argument("name")
    step.add_argument("--detail", default="")
    step.add_argument("--prompt", default="")
    for action in ("retry", "finish"):
        render = sub.add_parser(action)
        render.add_argument("job")
        render.add_argument("file", type=Path)
        sent = render.add_mutually_exclusive_group(required=True)
        sent.add_argument("--used-prepared", action="store_true", help="Confirm the current handoff was used verbatim")
        sent.add_argument("--sent-prompt", help="Exact prompt used if it differed from the handoff")
        render.add_argument("--round", dest="number", type=int, required=action == "retry")
        render.add_argument("--check", required=True, help="Observed visual checks")
        render.add_argument("--check-prompt", default="", help="Exact validation prompt, if one was used")
        if action == "retry":
            render.add_argument("--next-prompt", required=True, help="Complete revised prompt to use next")
    sub.add_parser("cancel").add_argument("job")
    sub.add_parser("panel-add").add_argument("file", type=Path)
    sub.add_parser("panels")
    sub.add_parser("panel").add_argument("id")
    auto = sub.add_parser("panel-run", help="Send the original to Codex for analysis and complete image generation")
    auto.add_argument("id")
    auto.add_argument("--resume", action="store_true")
    sub.add_parser("panel-handoff").add_argument("id")
    sub.add_parser("panel-export").add_argument("id")
    sub.add_parser("panel-pack").add_argument("ids", nargs="+")
    sub.add_parser("panel-verify").add_argument("archive", type=Path)
    layout = sub.add_parser("panel-layout", help="Apply a source-bound group assignment or move")
    layout.add_argument("id")
    layout.add_argument("changes", type=Path)
    for command in ("panel-inspect", "panel-patch"):
        item = sub.add_parser(command)
        item.add_argument("id")
        item.add_argument("--member")
        item.add_argument("--material")
        if command == "panel-patch":
            item.add_argument("changes", type=Path)
    split = sub.add_parser("split", help="Legacy sheet utility, separate from UI panels")
    split.add_argument("image")
    options = split.add_mutually_exclusive_group(required=True)
    options.add_argument("--grid", type=int, nargs=2, metavar=("ROWS", "COLUMNS"))
    options.add_argument("--auto", action="store_true")
    options.add_argument("--regions", type=Path, help="JSON array of named x,y,w,h regions")
    split.add_argument("--preview", action="store_true")
    return cli


def load(path):
    with path.expanduser().open("rb") as source:
        return source.read(MAX_BYTES + 1)


def main(args):
    settings = ROOT / "artstation.local.json"
    config = json.loads(settings.read_text(encoding="utf-8")) if settings.exists() else {}
    cache = args.cache.expanduser().resolve() if args.cache else None
    library = Library(cache, config)
    if args.command.startswith("panel"):
        from artstation import exchange, layers, panels, photoshop, toolkit
        from artstation.codex_panel import Codex
    match args.command:
        case "serve":
            from artstation.server import serve
            return serve(library, args.port)
        case "create":
            return library.create(args.name, args.notes)
        case "list":
            return library.listing()
        case "show":
            return library.show(args.style, paths=True)
        case "style-inputs":
            return generation.style_inputs(library, args.style)
        case "style-prompt":
            return library.set_style_prompt(args.style, args.revision, args.basis, args.text)
        case "update":
            return library.update(args.style, args.revision, name=args.name, notes=args.notes, comment=args.comment, enable=args.enable, disable=args.disable)
        case "add":
            return [library.add(args.style, load(path), path.name) for path in args.files]
        case "promote":
            return library.promote(args.image, args.replace)
        case "generate":
            source = (args.source.name, load(args.source)) if args.source else None
            if args.engine == "agent":
                return generation.agent_job(library, args.style, args.prompt, edit=args.edit, selected=args.reference,
                                            source=source, request=args.request)
            key = generation.prepare(library, args.style, args.prompt, args.engine, args.edit, args.reference, source=source, request=args.request)
            generation.run(library, key)
            return generation.recipe(library, key)
        case "job":
            return generation.recipe(library, args.job)
        case "step":
            return generation.step(library, args.job, args.name, args.detail, args.prompt)
        case "retry" | "finish":
            details = dict(used_prepared=args.used_prepared, sent_prompt=args.sent_prompt, check=args.check,
                           check_prompt=args.check_prompt, number=args.number)
            if args.command == "retry":
                return generation.retry(library, args.job, load(args.file), next_prompt=args.next_prompt, **details)
            item = generation.finish(library, args.job, load(args.file), args.file.name, **details)
            record = generation.history(library, args.job)
            return dict(item, path=str(library.path(item)), job=args.job, state=record["state"],
                        result=record["result"], steps=record["steps"], rounds=record["rounds"])
        case "cancel":
            return generation.cancel(library, args.job)
        case "panel-add":
            if args.file.stat().st_size > photoshop.MAX_DOCUMENT:
                raise ValueError("图片文件过大")
            return panels.add(library, args.file.read_bytes(), args.file.name)
        case "panels":
            return panels.listing(library)
        case "panel":
            return panels.get(library, args.id, paths=True)
        case "panel-run":
            token = panels.claim(library, args.id, args.resume)
            panels.process(library, args.id, token, Codex(library.cache))
            return panels.get(library, args.id, paths=True)
        case "panel-handoff":
            return toolkit.handoff(library, args.id)
        case "panel-layout":
            panel = panels.get(library, args.id)
            panels.source_bytes(library, panel)
            return layers.save(library, panel, json.loads(args.changes.read_bytes()))
        case "panel-inspect" | "panel-patch":
            panel = panels.get(library, args.id)
            raw = toolkit.document_bytes(library, panel)
            if args.command == "panel-inspect":
                return photoshop.inventory(raw, panel["sha"], args.member, args.material)
            changed, report = photoshop.patch_document(raw, panel["sha"], args.changes, args.member, args.material)
            suffix = ".psb" if panel["ext"] == "psb" else ".psd"
            return {**panels.add(library, changed, Path(panel["name"]).stem + "-revision" + suffix), **report}
        case "panel-pack":
            return exchange.collection(library, args.ids)
        case "panel-verify":
            return exchange.verify(args.archive)
        case "panel-export":
            data = toolkit.bundle(library, args.id)
            path = library.roots["splits"] / (args.id + ".zip")
            if path.exists():
                path = path.with_name(f"{args.id}-{uid()}.zip")
            with path.open("xb") as stream:
                stream.write(data)
            return {"path": str(path)}
        case "split":
            from artstation import splitting
            if args.grid:
                spec = dict(mode="grid", rows=args.grid[0], columns=args.grid[1])
            elif args.auto:
                spec = dict(mode="auto")
            else:
                spec = dict(mode="manual", regions=json.loads(args.regions.read_text(encoding="utf-8")))
            result = splitting.split(library, args.image, spec, preview=args.preview)
            if not args.preview:
                result["path"] = str(splitting.archive_path(library, result["id"]))
            return result


if __name__ == "__main__":
    try:
        output = main(parser().parse_args())
        if output is not None:
            print(json.dumps(output, ensure_ascii=False, indent=2))
    except (ValueError, OSError, LookupError, sqlite3.Error) as error:
        sys.exit(str(error))
