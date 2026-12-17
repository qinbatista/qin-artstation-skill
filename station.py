"""Command line for local style and layer work."""
import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import sqlite3
import sys

from artstation import commands
from artstation.library import Library, ROOT, uid


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--cache", type=Path, help="Use an independent library with default subdirectories")
    sub = cli.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--port", type=int, default=8765)
    commands.register(sub, engines=("agent", "local", "pattern"))
    add = sub.add_parser("panel-add")
    add.add_argument("file", type=Path)
    add.add_argument("--name", help="Game and screen title shown in this gallery")
    adopt = sub.add_parser("panel-import", help="Keep a completed original split from an older local cache")
    adopt.add_argument("cache_dir", type=Path)
    adopt.add_argument("id")
    adopt.add_argument("--name")
    history = sub.add_parser("panel-history", help="Read a panel's local production history or append a reviewed receipt")
    history.add_argument("id")
    history.add_argument("--append", type=Path)
    sub.add_parser("panels")
    sub.add_parser("panel").add_argument("id")
    plan = sub.add_parser("panel-plan", help="Analyze the full source with Codex without generating art or editing the panel")
    plan.add_argument("id")
    plan.add_argument("--record", type=Path, help="Keep the prompt and raw and aligned plans in a new JSON file")
    auto = sub.add_parser("panel-run", help="Send the original to Codex for analysis and complete image generation")
    auto.add_argument("id")
    auto.add_argument("--resume", action="store_true")
    auto.add_argument("--workers", type=int, choices=range(1, 7), default=3, help="Maximum simultaneous component generations (default: 3)")
    auto.add_argument("--plan", type=Path, help="Use a source-bound JSON plan instead of requesting analysis")
    sub.add_parser("panel-handoff").add_argument("id")
    sub.add_parser("panel-export").add_argument("id")
    sub.add_parser("panel-pack").add_argument("ids", nargs="+")
    group = sub.add_parser("panel-atlas", help="Group existing originals, set split scope or inspect all shared art")
    group.add_argument("id")
    group.add_argument("add", nargs="*")
    group.add_argument("--scope", choices=("auto", "screen", "popup"))
    group.add_argument("--detach", action="store_true")
    for action in ("atlas-plan", "atlas-run", "atlas-pack"):
        atlas = sub.add_parser(action)
        atlas.add_argument("id", help="Any member panel ID")
        if action == "atlas-run":
            inputs = atlas.add_mutually_exclusive_group()
            inputs.add_argument("--plan", type=Path)
            inputs.add_argument("--resume", action="store_true")
            atlas.add_argument("--workers", type=int, choices=range(1, 7), default=3)
    sub.add_parser("panel-verify").add_argument("archive", type=Path)
    replay = sub.add_parser("panel-replay", help="Rebuild an archive in isolation and compare layers and pixels")
    replay.add_argument("archive", type=Path)
    layout = sub.add_parser("panel-layout", help="Apply a source-bound group assignment or move")
    layout.add_argument("id")
    layout.add_argument("changes", type=Path)
    rebuild = sub.add_parser("panel-rebuild", help="Rebuild from verified local PNGs or restore the preceding layout")
    rebuild.add_argument("id")
    rebuild.add_argument("plan", type=Path)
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


def main(args):
    settings = ROOT / "artstation.local.json"
    config = json.loads(settings.read_text(encoding="utf-8")) if settings.exists() else {}
    cache = args.cache.expanduser().resolve() if args.cache else None
    library = Library(cache, config)
    if args.command in commands.ACTIONS:
        # Keep the original CLI's job alias with resolved input paths.
        action = "recipe" if args.command == "job" else args.command
        return commands.run(library, action, {k: v for k, v in vars(args).items() if k not in ("command", "cache")})
    if args.command.startswith(("panel", "atlas-")):
        from artstation import atlas_split, atlases
        from artstation import exchange, layers, panels, photoshop, reviews, toolkit
        from artstation.codex_panel import Codex
    match args.command:
        case "panel-atlas":
            if args.detach and (args.add or args.scope):
                raise ValueError("移出图集需单独操作")
            if args.add or args.detach or args.scope:
                with library.connect() as db:
                    expected = atlases.group(db, args.id)
                edits = dict(detach=True) if args.detach else dict(add=args.add, scope=args.scope or "auto")
                atlases.change(library, args.id, dict(expected=expected, **edits))
            return atlases.describe(library, args.id)
        case "atlas-plan":
            return atlas_split.plan(library, args.id, Codex(library.cache, library=library))
        case "atlas-run":
            recipe = json.loads(args.plan.read_bytes()) if args.plan else None
            return atlas_split.run(library, args.id, Codex(library.cache, library=library), recipe,
                                   workers=args.workers, resume=args.resume)
        case "atlas-pack":
            with library.connect() as db:
                members = atlases.group(db, args.id)["members"]
            return exchange.collection(library, [m["id"] for m in members])
        case "serve":
            from artstation.server import serve
            return serve(library, args.port)
        case "panel-add":
            if args.file.stat().st_size > photoshop.MAX_DOCUMENT:
                raise ValueError("图片文件过大")
            return panels.add(library, args.file.read_bytes(), args.name or args.file.name)
        case "panel-import":
            return reviews.import_panel(library, args.cache_dir, args.id, args.name)
        case "panel-history":
            if args.append:
                if args.append.stat().st_size > 4 * 1024 * 1024:
                    raise ValueError("拆图记录不能超过 4 MB")
                return reviews.note(library, args.id, json.loads(args.append.read_bytes()))
            return reviews.history(library, args.id)
        case "panels":
            return panels.listing(library)
        case "panel":
            return panels.get(library, args.id, paths=True)
        case "panel-plan":
            panel = panels.get(library, args.id)
            if panel["document"] or panel["state"] in panels.ACTIVE:
                raise ValueError("请使用空闲的完整界面原图")
            data = panels.source_bytes(library, panel)
            with args.record.open("x", encoding="utf-8") if args.record else nullcontext() as record:
                parts = Codex(library.cache, library=library).analyze(data, panel, record=record)
            return dict(sourceSha256=panel["sha"], parts=parts)
        case "panel-run":
            plan = None
            if args.plan is not None:
                path = args.plan.expanduser()
                if path.stat().st_size > 4 * 1024 * 1024:
                    raise ValueError("组件清单不能超过 4 MB")
                plan = json.loads(path.read_bytes())
                panel = panels.get(library, args.id)
                panels.source_bytes(library, panel)
                panels.supplied_plan(library, panel, plan)
            token = panels.claim(library, args.id, args.resume)
            panels.process(library, args.id, token, Codex(library.cache, library=library), workers=args.workers, plan=plan)
            return panels.get(library, args.id, paths=True)
        case "panel-handoff":
            return toolkit.handoff(library, args.id)
        case "panel-rebuild":
            if args.plan.stat().st_size > 4 * 1024 * 1024:
                raise ValueError("组件清单不能超过 4 MB")
            return panels.rebuild(library, args.id, json.loads(args.plan.read_bytes()), folder=args.plan.resolve().parent)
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
        case "panel-replay":
            from artstation import replay
            return replay.check(library, args.archive)
        case "panel-export":
            data = toolkit.bundle(library, args.id)
            with layers.writing_panel_files(library, args.id):
                path = library.roots["splits"] / (args.id + ".zip")
                path.parent.mkdir(parents=True, exist_ok=True)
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
            print(json.dumps(output, ensure_ascii=False, indent=2, default=str))
    except (ValueError, OSError, LookupError, sqlite3.Error) as error:
        sys.exit(str(error))
