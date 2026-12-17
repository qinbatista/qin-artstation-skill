"""Shared SQLite schema, upgrades and the reusable portion of a style library."""
from contextlib import closing, contextmanager
from functools import lru_cache
import sqlite3


SCHEMA_VERSION = 1
SCHEMA = """
CREATE TABLE IF NOT EXISTS styles(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, notes TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS deleted_styles(
    style TEXT PRIMARY KEY NOT NULL REFERENCES styles
);
CREATE TABLE IF NOT EXISTS style_prompts(
    style TEXT PRIMARY KEY REFERENCES styles, basis TEXT NOT NULL, text TEXT NOT NULL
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
CREATE TABLE IF NOT EXISTS job_steps(
    job TEXT NOT NULL REFERENCES jobs, created INTEGER NOT NULL,
    name TEXT NOT NULL, detail TEXT NOT NULL, prompt TEXT NOT NULL, kind TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS steps_by_job ON job_steps(job);
CREATE TABLE IF NOT EXISTS job_rounds(
    job TEXT NOT NULL REFERENCES jobs, number INTEGER NOT NULL, created INTEGER NOT NULL,
    sentPrompt TEXT NOT NULL, checkPrompt TEXT NOT NULL, feedback TEXT NOT NULL,
    verdict TEXT NOT NULL CHECK(verdict IN ('retry','accepted','unchecked')),
    nextPrompt TEXT NOT NULL, sha TEXT NOT NULL, ext TEXT NOT NULL,
    PRIMARY KEY(job, number)
);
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
CREATE TABLE IF NOT EXISTS ui_steps(
 id INTEGER PRIMARY KEY, panel TEXT NOT NULL REFERENCES ui_panels, created INTEGER NOT NULL,
 title TEXT NOT NULL, detail TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS panel_steps ON ui_steps(panel,id);
CREATE TABLE IF NOT EXISTS projection (slot INTEGER PRIMARY KEY, sha TEXT, body BLOB);
CREATE TABLE IF NOT EXISTS private_inputs (id TEXT PRIMARY KEY);
"""


def definitions(db):
    """Compare full definitions, including keys, constraints and partial indexes."""
    return {name: " ".join(sql.split()) for name, sql in db.execute(
        "SELECT name,sql FROM sqlite_master WHERE type IN ('table','index') AND sql IS NOT NULL")}


@lru_cache(maxsize=1)
def _expected():
    with closing(sqlite3.connect(":memory:")) as empty:
        empty.executescript(SCHEMA)
        return definitions(empty)


def _schema_state(db):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise ValueError(f"图库数据库版本 {version} 需要更新的程序")
    existing = definitions(db)
    for name, sql in _expected().items():
        if name in existing and existing[name] != sql:
            raise ValueError(f"图库数据库结构不兼容，已保留原库: {name}")
    return version, _expected().keys() - existing.keys()


def initialize(path):
    """Open a new or unversioned library without replacing any existing data."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as db:
        version, missing = _schema_state(db)
        db.execute("PRAGMA journal_mode=WAL")
        if version != SCHEMA_VERSION or missing:
            with db:
                db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
                # Recheck after obtaining the write lock, including concurrent upgrades.
                _, missing = _schema_state(db)
                if missing:
                    raise ValueError("图库数据库升级不完整")
                db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")


@contextmanager
def connect(path, write=False):
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db


def collections(db):
    """Only reusable fields leave the library. Never serialize a job, review or generated image."""
    albums = {row["id"]: dict(row, references=[]) for row in db.execute(
        "SELECT id,name,notes,revision FROM styles ORDER BY rowid")}
    for row in db.execute("SELECT style FROM deleted_styles"):
        albums[row["style"]]["deleted"] = True
    for row in db.execute("SELECT style,basis,text FROM style_prompts"):
        albums[row["style"]]["stylePrompt"] = dict(basis=row["basis"], text=row["text"])
    for row in db.execute("""SELECT id,style,name,ext,width,height,sha,active,created
                             FROM images WHERE kind='reference' ORDER BY rowid"""):
        albums[row["style"]]["references"].append(dict(row))
    return list(albums.values())


def restore(db, albums):
    """Refresh reusable records inside the caller's transaction. Keep all local history."""
    existing = {row["id"]: row for row in db.execute("SELECT id,style,sha FROM images WHERE kind='reference'")}
    incoming = {ref["id"] for album in albums for ref in album["references"]}
    db.executemany("DELETE FROM images WHERE id=?", ((key,) for key in existing.keys() - incoming))
    db.execute("DELETE FROM deleted_styles")
    db.execute("DELETE FROM style_prompts")
    # A retired collection can still own local jobs. Do not resurrect it on the next save.
    missing = {row["id"] for row in db.execute("SELECT id FROM styles")} - {album["id"] for album in albums}
    db.executemany("INSERT INTO deleted_styles(style) VALUES(?)", ((key,) for key in missing))
    for album in albums:
        key = album["id"]
        db.execute("""INSERT INTO styles(id,name,notes,revision) VALUES(:id,:name,:notes,:revision)
            ON CONFLICT(id) DO UPDATE SET name=excluded.name,notes=excluded.notes,revision=excluded.revision""", album)
        if album.get("deleted"):
            db.execute("INSERT INTO deleted_styles(style) VALUES(?)", (key,))
        if "stylePrompt" in album:
            prompt = album["stylePrompt"]
            db.execute("INSERT INTO style_prompts(style,basis,text) VALUES(?,?,?)", (key, prompt["basis"], prompt["text"]))
        for ref in album["references"]:
            if ref["style"] != key:
                raise ValueError("参考图与画风 ID 不匹配")
            old = existing.pop(ref["id"], None)
            if old:
                if old["style"] != key or old["sha"] != ref["sha"]:
                    raise ValueError("参考图 ID 已绑定其他原件")
                db.execute("""UPDATE images SET name=:name,ext=:ext,width=:width,height=:height,
                              active=:active,created=:created WHERE id=:id""", ref)
                continue
            db.execute("""INSERT INTO images(id,style,kind,name,ext,width,height,sha,active,created)
                VALUES(:id,:style,'reference',:name,:ext,:width,:height,:sha,:active,:created)""", ref)


def projection(db):
    return db.execute("SELECT sha,body FROM projection WHERE slot=1").fetchone()


def save_projection(db, sha, body):
    db.execute("INSERT OR REPLACE INTO projection(slot,sha,body) VALUES(1,?,?)", (sha, body))


def restrict_inputs(db, ids):
    # Remember retired inputs too. Slot 2 distinguishes a verified empty set from a fresh library.
    db.executemany("INSERT OR IGNORE INTO private_inputs(id) VALUES(?)", ((key,) for key in ids))
    db.execute("INSERT OR IGNORE INTO projection(slot) VALUES(2)")


def restricted_inputs(db):
    saved = {row["id"] for row in db.execute("SELECT id FROM private_inputs")}
    return saved if saved or db.execute("SELECT 1 FROM projection WHERE slot=2").fetchone() else None
