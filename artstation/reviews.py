"""Source-bound production history for the local UI gallery."""
from contextlib import closing, ExitStack
from hashlib import sha256
import json
import re
import sqlite3
import time

from .library import clean, one, original
from . import photoshop


def log(db, key, title, detail="", payload=None):
    db.execute("INSERT INTO ui_steps(panel,created,title,detail,payload) VALUES (?,?,?,?,?)",
               (key, int(time.time()), title, detail, photoshop.canonical(payload or {}).decode()))


def snapshot(db, key, title):
    parts = []
    for row in db.execute("SELECT id,spec,art FROM ui_parts WHERE panel=? ORDER BY seq", (key,)):
        parts.append(dict(id=row["id"], **json.loads(row["spec"]), **json.loads(row["art"] or "{}")))
    distinct = {p["sha"] for p in parts if "sha" in p}
    revision = db.execute("SELECT revision FROM ui_layouts WHERE panel=?", (key,)).fetchone()
    log(db, key, title, f"{len(parts)} 层 · {len(distinct)} 张独立素材",
        dict(revision=revision[0] if revision else 0, parts=parts))


def history(library, key):
    with library.connect() as db:
        source = one(db, "SELECT id,name,sha,width,height,created FROM ui_panels WHERE id=?", (key,))
        steps = [dict(id=r["id"], created=r["created"], title=r["title"], detail=r["detail"],
                      data=json.loads(r["payload"])) for r in
                 db.execute("SELECT * FROM ui_steps WHERE panel=? ORDER BY id DESC", (key,))]
    return dict(source=source, steps=steps)


def note(library, key, record):
    """Attach an externally reviewed, explicitly selected receipt. Never follow paths in it."""
    if not isinstance(record, dict) or set(record) - {"sourceSha256", "title", "detail", "data"}:
        raise ValueError("请提供原图摘要、记录名称、说明和可选的复核数据")
    title = clean(record.get("title"), 100, True)
    detail = clean(record.get("detail", ""), 2000)
    payload = record.get("data", {})
    if not isinstance(payload, dict):
        raise ValueError("复核数据需为对象")
    with library.connect(True) as db:
        if record.get("sourceSha256") != one(db, "SELECT sha FROM ui_panels WHERE id=?", (key,))["sha"]:
            raise ValueError("记录与原图摘要不匹配")
        log(db, key, title, detail, payload)
    return {"id": key}


def _copy(path, data, rollback):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("不能通过链接迁入文件")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            rollback.callback(path.unlink, missing_ok=True)
            stream.write(data)
    if path.read_bytes() != data:
        raise ValueError("已有同名文件或写入内容不符")


def _id(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{12}", value):
        raise ValueError("无效的拆图或素材 ID")
    return value


def import_panel(library, cache, key, name=None):
    """Adopt a completed legacy split with its original IDs. The source catalog stays read-only."""
    from . import panels
    _id(key)
    cache = cache.resolve(strict=True)
    filename = cache / "remote-library" / "library.sqlite3"
    if filename.resolve() == library.database or filename.is_symlink():
        raise ValueError("请指定独立的旧资料库")
    with closing(sqlite3.connect(filename.as_uri() + "?mode=ro", uri=True)) as old, ExitStack() as undo:
        old.row_factory = sqlite3.Row
        old.execute("PRAGMA trusted_schema=OFF")
        old.execute("BEGIN")
        src = one(old, "SELECT * FROM ui_panels WHERE id=?", (key,))
        if src["state"] != "ready" or src["image"] or src["ext"] not in ("png", "jpg", "webp"):
            raise ValueError("只可迁入已完成的独立原图拆图")
        if old.execute("SELECT 1 FROM ui_layouts WHERE panel=?", (key,)).fetchone():
            raise ValueError("请用 panel-pack 交接含布局修订的面板")
        def read(relative):
            path = cache / relative
            if path.resolve() != path or path.stat().st_size > photoshop.MAX_DOCUMENT:
                raise ValueError("请检查原件目录或文件大小")
            return path.read_bytes()
        source = read(f"remote-panels/{key}.{src['ext']}")
        raster, ext = original(source)
        if (sha256(source).hexdigest(), ext, *raster.size) != (src["sha"], src["ext"], src["width"], src["height"]):
            raise ValueError("旧库原图校验失败")
        parts = old.execute("SELECT * FROM ui_parts WHERE panel=? ORDER BY seq", (key,)).fetchall()
        raw = []
        for row in parts:
            spec = json.loads(row["spec"])
            if row["seq"] != len(raw) or spec.get("addition"):
                raise ValueError("需要连续的生成组件")
            if "reuseOf" in spec:
                index = spec["reuseOf"]
                if type(index) is not int or not 1 <= index <= len(raw):
                    raise ValueError("复用关系无效")
                spec["reuseOf"] = raw[index-1]["name"]
            raw.append(spec)
        specs = panels.validate_plan(raw, *raster.size)
        rows = []
        for row, spec in zip(parts, specs, strict=True):
            part_id = _id(row["id"])
            art = None
            if spec["role"] != "label":
                saved = json.loads(row["art"] or "{}")
                owner, asset = _id(saved.get("assetPanel", key)), _id(saved.get("assetId", part_id))
                file = f"{owner}/{asset}.png"
                base = "remote-panels" if (cache / "remote-panels" / file).exists() else "temp-splits"
                png = read(base + "/" + file)
                art = panels.art_info(png, spec, src)
                if any(art[k] != saved.get(k) for k in art):
                    raise ValueError("组件摘要或原生尺寸不符")
                if "assetId" in saved:
                    art["assetId"] = asset
                if "assetPanel" in saved:
                    art["assetPanel"] = owner
                if "reuseOf" in spec and art["sha"] != json.loads(rows[spec["reuseOf"]-1][4])["sha"]:
                    raise ValueError("旧库复用组件内容不符")
                _copy(library.materials / file, png, undo)
            rows.append((part_id, key, row["seq"], photoshop.canonical(spec).decode(),
                         photoshop.canonical(art).decode() if art else None))
        title = clean(name or src["name"], 255, True)
        with library.connect(True) as db:
            prior = db.execute("SELECT sha FROM ui_panels WHERE id=?", (key,)).fetchone()
            if prior:
                existing = db.execute("SELECT * FROM ui_parts WHERE panel=? ORDER BY seq", (key,))
                if prior[0] != src["sha"] or [tuple(r) for r in existing] != rows:
                    raise ValueError("同名面板 ID 已有不同的拆图，未覆盖")
            _copy(library.roots["panels"] / f"{key}.{ext}", source, undo)
            if not prior:
                db.execute("""INSERT INTO ui_panels(id,name,sha,ext,width,height,state,created)
                              VALUES (?,?,?,?,?,?,'ready',?)""",
                           (key, title, src["sha"], ext, *raster.size, src["created"]))
                db.executemany("INSERT INTO ui_parts(id,panel,seq,spec,art) VALUES (?,?,?,?,?)", rows)
                if old.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ui_steps'").fetchone():
                    for step in old.execute("SELECT * FROM ui_steps WHERE panel=? ORDER BY id", (key,)):
                        if not isinstance(json.loads(step["payload"]), dict):
                            raise ValueError("旧库的拆图记录无效")
                        db.execute("INSERT INTO ui_steps(panel,created,title,detail,payload) VALUES(?,?,?,?,?)",
                                   (key, step["created"], step["title"], step["detail"], step["payload"]))
                snapshot(db, key, "迁入旧库拆图")
        undo.pop_all()
    return {"id": key, "imported": not prior, "parts": len(rows)}
