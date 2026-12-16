"""SQLite owns relationships. Disk files keep the original bytes."""
from contextlib import closing, contextmanager
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import secrets
import sqlite3
import time

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 32 * 1024 * 1024
MAX_PIXELS = 20_000_000
EXTENSIONS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS styles(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, notes TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS images(
    id TEXT PRIMARY KEY, style TEXT NOT NULL REFERENCES styles, kind TEXT NOT NULL,
    name TEXT NOT NULL, ext TEXT NOT NULL, width INTEGER, height INTEGER, sha TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1, created INTEGER NOT NULL,
    CHECK(kind IN ('reference','generated'))
);
CREATE INDEX IF NOT EXISTS style_images ON images(style,kind);
CREATE UNIQUE INDEX IF NOT EXISTS reference_sha ON images(style,sha) WHERE kind='reference';
CREATE TABLE IF NOT EXISTS jobs(
    id TEXT PRIMARY KEY, style TEXT NOT NULL REFERENCES styles, engine TEXT NOT NULL,
    prompt TEXT NOT NULL, snapshot TEXT NOT NULL, state TEXT NOT NULL, error TEXT,
    result TEXT UNIQUE REFERENCES images, created INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS style_jobs ON jobs(style);
CREATE TABLE IF NOT EXISTS reviews(
    style TEXT NOT NULL REFERENCES styles, revision INTEGER, comment TEXT NOT NULL, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS splits(
    id TEXT PRIMARY KEY, image TEXT NOT NULL REFERENCES images, total INTEGER NOT NULL, created INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS image_splits ON splits(image);

CREATE TABLE IF NOT EXISTS ui_panels(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, sha TEXT NOT NULL, ext TEXT NOT NULL,
 width INTEGER NOT NULL, height INTEGER NOT NULL, image TEXT REFERENCES images,
 state TEXT NOT NULL DEFAULT 'draft', run TEXT, owner INTEGER, stop INTEGER DEFAULT 0,
 error TEXT, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ui_parts(
 id TEXT PRIMARY KEY, panel TEXT NOT NULL REFERENCES ui_panels, seq INTEGER NOT NULL,
 spec TEXT NOT NULL, art TEXT, UNIQUE(panel,seq)
);
CREATE TABLE IF NOT EXISTS ui_layouts(
 panel TEXT PRIMARY KEY REFERENCES ui_panels, revision INTEGER NOT NULL, data TEXT NOT NULL
);
"""


def clean(value, limit, required=False):
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise ValueError(f"请检查文本内容，长度上限为 {limit} 个字符")
    return value.strip()


def album_name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("请输入画风集合名称")
    return value.strip()


def original(data):
    if not data or len(data) > MAX_BYTES:
        raise ValueError("单张图片需在 32 MB 以内")
    try:
        with Image.open(BytesIO(data), formats=list(EXTENSIONS)) as source:
            if source.width * source.height > MAX_PIXELS or max(source.size) > 16384:
                raise ValueError("图片不可超过 2000 万像素，单边不超过 16384 像素")
            if getattr(source, "is_animated", False):
                raise ValueError("请使用静态图片")
            return ImageOps.exif_transpose(source).convert("RGBA"), EXTENSIONS[source.format]
    except (OSError, Image.DecompressionBombError, SyntaxError) as exc:
        raise ValueError("图片无法解码，请使用 PNG、JPEG 或 WebP") from exc


def one(db, sql, params):
    row = db.execute(sql, params).fetchone()
    if row is None:
        raise LookupError("未找到相应记录，请检查 ID")
    return dict(row)


def uid():
    return secrets.token_hex(6)


class Library:
    def __init__(self, cache=None, config=None):
        config = config or {}
        self.cache = (ROOT / Path(cache or config.get("cache", "Cache")).expanduser()).resolve()
        self.cache_override = str(self.cache) if cache is not None else None
        self.roots = {}
        for key, default in (("reference", "remote-styles"), ("generated", "temp-generated"), ("splits", "temp-splits"), ("panels", "remote-panels")):
            path = Path(config[key]).expanduser() if key in config and cache is None else self.cache / default
            self.roots[key] = (ROOT / path).resolve()
        self.sd_port = config.get("sd_port")
        if self.sd_port is not None and (type(self.sd_port) is not int or not 1 <= self.sd_port <= 65535):
            raise ValueError("sd_port 必须是本机有效端口")
        self.database = self.cache / "remote-library" / "library.sqlite3"
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.database, timeout=10)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self, write=False):
        with closing(sqlite3.connect(self.database, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db

    def path(self, item):
        root = self.roots[item["kind"]]
        path = root / item["style"] / f"{item['id']}.{item['ext']}"
        if not path.resolve().is_relative_to(root) or path.is_symlink():
            raise ValueError("文件路径无效")
        return path

    def read(self, item):
        data = self.path(item).read_bytes()
        if sha256(data).hexdigest() != item["sha"]:
            raise ValueError("原图内容已变动，请重新导入")
        return data

    def image(self, image_id):
        with self.connect() as db:
            return one(db, "SELECT * FROM images WHERE id=?", (image_id,))

    def create(self, name, notes=""):
        style = uid()
        with self.connect(True) as db:
            db.execute("INSERT INTO styles(id,name,notes) VALUES(?,?,?)", (style, album_name(name), clean(notes, 2000)))
        return {"id": style}

    def listing(self):
        with self.connect() as db:
            rows = db.execute("""
              SELECT s.*, (SELECT id FROM images WHERE style=s.id AND kind='reference' AND active=1
              ORDER BY rowid LIMIT 1) AS cover,
              (SELECT count(*) FROM images WHERE style=s.id AND kind='reference' AND active=1) AS total
              FROM styles s ORDER BY s.rowid DESC""")
            return [dict(row) for row in rows]

    def describe(self, item, paths=False):
        path = self.path(item)
        item["available"] = path.is_file()
        if paths:
            item["path"] = str(path)

    def gallery(self):
        """List panels in creation order. Leave job details and results for expansion."""
        with self.connect() as db:
            rows = db.execute("""
                SELECT s.*,
                  (SELECT id FROM images WHERE style=s.id AND kind='generated'
                   ORDER BY rowid DESC LIMIT 1) AS latest,
                  EXISTS(SELECT 1 FROM reviews WHERE style=s.id) AS reviewed
                FROM styles s ORDER BY s.rowid""")
            styles = {row["id"]: dict(row, references=[]) for row in rows}
            for row in db.execute("""
                SELECT id,style,kind,name,ext,width,height,active
                FROM images WHERE kind='reference' ORDER BY rowid"""):
                item = dict(row)
                self.describe(item)
                styles[item["style"]]["references"].append(item)
            return list(styles.values())

    def show(self, style, paths=False):
        with self.connect() as db:
            result = one(db, "SELECT * FROM styles WHERE id=?", (style,))
            images = [dict(row) for row in db.execute("SELECT * FROM images WHERE style=? ORDER BY rowid", (style,))]
            for item in images:
                self.describe(item, paths)
            result["images"] = images
            result["jobs"] = [dict(row) for row in db.execute("SELECT id,engine,prompt,state,error,result,created,json_extract(snapshot,'$.edit') AS edit FROM jobs WHERE style=? ORDER BY rowid DESC", (style,))]
            result["reviews"] = [dict(row) for row in db.execute("SELECT * FROM reviews WHERE style=? ORDER BY rowid DESC", (style,))]
            result["splits"] = [dict(row) for row in db.execute("SELECT * FROM splits WHERE image IN (SELECT id FROM images WHERE style=?) ORDER BY rowid DESC", (style,))]
            return result

    def update(self, style, revision, *, name=None, notes=None, comment="", enable=(), disable=()):
        with self.connect(True) as db:
            current = one(db, "SELECT * FROM styles WHERE id=?", (style,))
            if revision != current["revision"]:
                raise ValueError("画风已更新，请刷新后重新核对")
            if set(enable).intersection(disable):
                raise ValueError("同一张图只能选择一种状态")
            for active, ids in ((1, enable), (0, disable)):
                for image_id in ids:
                    item = one(db, "SELECT * FROM images WHERE style=? AND id=? AND kind='reference'", (style, image_id))
                    if active:
                        self.read(item)
                    db.execute("UPDATE images SET active=? WHERE id=?", (active, image_id))
            db.execute("UPDATE styles SET name=?,notes=?,revision=revision+1 WHERE id=?",
                       (current["name"] if name is None else album_name(name),
                        current["notes"] if notes is None else clean(notes, 2000), style))
            if clean(comment, 2000):
                db.execute("INSERT INTO reviews VALUES(?,?,?,?)", (style, revision, comment.strip(), int(time.time())))
        return {"id": style, "revision": revision + 1}

    decode_reference = staticmethod(original)

    def add(self, style, data, filename, *, job=None, replace=None):
        image, ext = original(data) if job else self.decode_reference(data)
        kind = "generated" if job else "reference"
        item = dict(id=uid(), style=style, kind=kind, name=clean(filename, 255, True), ext=ext, width=image.width, height=image.height, sha=sha256(data).hexdigest(), created=int(time.time()))
        old = None
        target = None
        try:
            with self.connect(True) as db:
                current = one(db, "SELECT revision FROM styles WHERE id=?", (style,))
                if replace:
                    if current["revision"] != replace["revision"]:
                        raise ValueError("画风已变化，请手动选择参考图")
                    before = one(db, "SELECT sha FROM images WHERE id=? AND style=? AND kind='reference' AND active=1", (replace["edit"], style))
                    if before["sha"] == item["sha"]:
                        raise ValueError("修订图与原图相同")
                    db.execute("UPDATE images SET active=0 WHERE id=?", (replace["edit"],))
                if job:
                    record = one(db, "SELECT * FROM jobs WHERE id=? AND style=?", (job, style))
                    if record["state"] == "done":
                        return one(db, "SELECT * FROM images WHERE id=? AND sha=?", (record["result"], item["sha"]))
                    if record["state"] not in ("pending", "running", "failed"):
                        raise ValueError("任务已经关闭")
                else:
                    old = db.execute("SELECT * FROM images WHERE style=? AND kind='reference' AND sha=?", (style, item["sha"])).fetchone()
                    if old:
                        item = dict(old)
                        if not item["active"]:
                            db.execute("UPDATE images SET active=1 WHERE id=?", (item["id"],))
                            item["active"] = 1
                        if self.path(old).exists():
                            self.read(old)
                            if replace or not old["active"]:
                                db.execute("UPDATE styles SET revision=revision+1 WHERE id=?", (style,))
                            return {**item, "duplicate": bool(old["active"] and not replace)}
                    db.execute("UPDATE styles SET revision=revision+1 WHERE id=?", (style,))
                path = self.path(item)
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as output:
                    target = path
                    output.write(data)
                self.read(item)
                if old is None:
                    db.execute("""INSERT INTO images(id,style,kind,name,ext,width,height,sha,created) VALUES(:id,:style,:kind,:name,:ext,:width,:height,:sha,:created)""", item)
                if job:
                    db.execute("UPDATE jobs SET state='done',result=?,error=NULL WHERE id=?", (item["id"], job))
        except Exception:
            if target is not None:
                target.unlink(missing_ok=True)
            raise
        return item

    def promote(self, image_id, replace=False):
        item = self.image(image_id)
        if item["kind"] != "generated":
            raise ValueError("请选择生成图")
        snapshot = None
        if replace:
            with self.connect() as db:
                record = one(db, "SELECT snapshot FROM jobs WHERE result=?", (image_id,))
            snapshot = json.loads(record["snapshot"])
            if not snapshot.get("edit"):
                raise ValueError("请选择修订图")
        return self.add(item["style"], self.read(item), item["name"], replace=snapshot)
