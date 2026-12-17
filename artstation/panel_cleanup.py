"""Permanent removal of one local UI panel and its private files."""
from contextlib import ExitStack
from hashlib import file_digest
import json
import re
import shutil
from zipfile import BadZipFile, ZipFile

from . import panels, photoshop
from .library import EXTENSIONS, one, uid


def _id(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{12}", value):
        raise ValueError("拆图或素材 ID 无效")
    return value


def _check_file(path, digest):
    if path.resolve() != path or not path.is_file():
        raise ValueError("拆图文件路径无效")
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("拆图文件已改变，请先核对原件")


def _transfer_shared(library, db, key, undo):
    """Keep one native PNG per asset, including links held only by undo layouts."""
    moved = {}

    def transfer(panel, encoded):
        if not encoded:
            return encoded
        art = json.loads(encoded)
        if art.get("assetPanel") != key:
            return encoded
        asset = _id(art["assetId"])
        if asset not in moved:
            source = panels.asset_path(library, dict(panel=key, id=asset, art=encoded))
            _check_file(source, art["sha"])
            target = source.parent.parent / _id(panel) / source.name
            if target.parent.resolve() != target.parent or target.is_symlink() or target.exists():
                raise ValueError("共享素材目标路径冲突，未删除面板")
            if not target.parent.exists():
                target.parent.mkdir()
                undo.callback(target.parent.rmdir)
            source.rename(target)
            undo.callback(target.rename, source)
            moved[asset] = (panel, art["sha"])
        owner, digest = moved[asset]
        if art["sha"] != digest:
            raise ValueError("共享素材摘要不一致")
        return photoshop.canonical(dict(art, assetPanel=owner)).decode()

    links = db.execute("""SELECT id,panel,art FROM ui_parts
                          WHERE panel<>? AND json_extract(art,'$.assetPanel')=?""", (key, key)).fetchall()
    for row in links:
        db.execute("UPDATE ui_parts SET art=? WHERE id=?", (transfer(row["panel"], row["art"]), row["id"]))
    for row in db.execute("SELECT panel,data FROM ui_layouts WHERE panel<>? AND instr(data,?)", (key, key)).fetchall():
        data = json.loads(row["data"])
        previous = data.get("beforeRebuild")
        changed = False
        while previous:
            for part in previous["rows"]:
                updated = transfer(row["panel"], part[3])
                if updated != part[3]:
                    part[3] = updated
                    changed = True
            previous = previous["layout"].get("beforeRebuild")
        if changed:
            db.execute("UPDATE ui_layouts SET data=? WHERE panel=?", (photoshop.canonical(data).decode(), row["panel"]))


def _exports(root, key, digest):
    """Match export receipts, never a filename prefix or a multi-panel archive."""
    for path in root.glob("*.zip"):
        pack = re.fullmatch(r"Panels-[0-9a-f]{12}", path.stem)
        if not pack and not re.fullmatch(key + r"(?:-[0-9a-f]{12})?", path.stem):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        try:
            with ZipFile(path) as archive:
                entry = archive.getinfo("collection.json" if pack else "manifest.json")
                if entry.file_size > 16 * 1024 * 1024:
                    continue
                receipt = json.loads(archive.read(entry))
            if pack:
                members = receipt["members"]
                if len(members) == 1 and members[0]["memberId"] == key and members[0]["sourceSha256"] == digest:
                    yield path
            elif receipt["source"]["id"] == key and receipt["source"]["sha"] == digest:
                yield path
        except (BadZipFile, KeyError, TypeError, ValueError, RuntimeError):
            continue


def _owned_paths(library, panel):
    key = panel["id"]
    originals, splits = library.roots["panels"], library.roots["splits"]
    for root in {originals, splits}:
        folder = root / key
        if root.resolve() != root or folder.is_symlink() or (folder.exists() and not folder.is_dir()):
            raise ValueError("拆图目录无效，不能通过链接删除")
        if folder.exists():
            if any(p.is_relative_to(folder) for p in (*library.roots.values(), library.database)):
                raise ValueError("拆图目录包含其他资料库路径")
            yield folder
    if not panel["image"]:
        if panel["ext"] not in (*EXTENSIONS.values(), "psd", "psb"):
            raise ValueError("拆图原件格式无效")
        source = originals / f"{key}.{panel['ext']}"
        if source.exists() or source.is_symlink():
            _check_file(source, panel["sha"])
            yield source
    yield from _exports(splits, key, panel["sha"])


def delete_panel(library, key, request):
    """Stage files beside their originals until the catalog transaction commits."""
    _id(key)
    if (set(request) != {"confirm", "revision", "sourceSha256", "state"} or
            request["confirm"] is not True or type(request["revision"]) is not int):
        raise ValueError("请确认要彻底删除的拆图面板")
    staged = []
    with ExitStack() as undo:
        with library.connect(True) as db:
            panel = one(db, """SELECT p.*, coalesce(l.revision,0) AS revision
                               FROM ui_panels p LEFT JOIN ui_layouts l ON l.panel=p.id WHERE p.id=?""", (key,))
            if panel["state"] in panels.ACTIVE or panel["run"]:
                raise ValueError("正在拆图，请等任务暂停或结束后再删除")
            if (request["sourceSha256"] != panel["sha"] or request["revision"] != panel["revision"]
                    or request["state"] != panel["state"]):
                raise ValueError("面板已更新，请刷新后重新确认")
            from .atlases import detach
            detach(db, key)
            paths = list(_owned_paths(library, panel))
            _transfer_shared(library, db, key, undo)
            for path in paths:
                pending = path.with_name(f".delete-{uid()}-{path.name}")
                path.rename(pending)
                undo.callback(pending.rename, path)
                staged.append(pending)
            db.execute("DELETE FROM ui_parts WHERE panel=?", (key,))
            db.execute("DELETE FROM ui_layouts WHERE panel=?", (key,))
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ui_steps'").fetchone():
                db.execute("DELETE FROM ui_steps WHERE panel=?", (key,))
            db.execute("DELETE FROM ui_panels WHERE id=?", (key,))
        undo.pop_all()
    for path in staged:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    return {"id": key}
