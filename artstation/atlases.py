"""Ordered UI states. Membership never owns the source, PSD or texture files."""
from collections import defaultdict
from . import panels
from .library import one, uid

SCOPES = ("auto", "screen", "popup")


def _exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ui_atlas_members'").fetchone()


def memberships(db):
    groups = defaultdict(list)
    if _exists(db):
        for row in db.execute("SELECT atlas,panel,scope FROM ui_atlas_members ORDER BY atlas,position"):
            groups[row["atlas"]].append({"id": row["panel"], "scope": row["scope"]})
    return {m["id"]: {"id": atlas, "members": members} for atlas, members in groups.items() for m in members}


def group(db, key):
    links = memberships(db)
    if key in links:
        return links[key]
    for atlas in links.values():
        if key == atlas["id"]:
            return atlas
    one(db, "SELECT id FROM ui_panels WHERE id=?", (key,))
    return {"id": key, "members": [{"id": key, "scope": "auto"}]}


def _idle(db, members):
    for member in members:
        row = one(db, "SELECT state FROM ui_panels WHERE id=?", (member["id"],))
        if row["state"] in panels.ACTIVE:
            raise ValueError("请等图集拆图完成或暂停")


def detach(db, key):
    if not _exists(db):
        return
    current = group(db, key)
    if len(current["members"]) == 1:
        return
    _idle(db, current["members"])
    db.execute("DELETE FROM ui_atlas_members WHERE panel=?", (key,))
    if len(current["members"]) == 2:
        db.execute("DELETE FROM ui_atlas_members WHERE atlas=?", (current["id"],))


def change(library, key, body):
    """Attach independent originals, change a scope or detach, under one SQLite lock."""
    if (not isinstance(body, dict) or body.keys() - {"expected", "add", "scope", "detach"}
            or type(body.get("detach", False)) is not bool or body.get("detach") and (body.get("add") or body.get("scope"))):
        raise ValueError("图集编辑参数无效")
    with library.connect(True) as db:
        current = group(db, key)
        members = current["members"]
        if body.get("expected") != current:
            raise ValueError("图集已变化，请刷新后再操作")
        if not body.get("add") and not any(member["id"] == key for member in members):
            raise ValueError("请使用具体状态的面板 ID 修改范围或移出图集")
        _idle(db, members)
        if body.get("detach") is True:
            detach(db, key)
            return group(db, key)
        add = body.get("add", [])
        scope = body.get("scope", "auto")
        if not isinstance(add, list) or any(not isinstance(item, str) for item in add) or scope not in SCOPES:
            raise ValueError("图集成员或拆图范围无效")
        if not 2 <= len(members) + len(add) <= 64:
            raise ValueError("图集需包含 2 至 64 个状态")
        if add:
            known = {m["id"] for m in members} | memberships(db).keys()
            if len(set(add)) != len(add) or known.intersection(add):
                raise ValueError("这个状态已有归属，请先从原图集移出")
            _idle(db, [{"id": item} for item in add])
            if len(members) == 1:
                current["id"] = uid()
            members.extend({"id": item, "scope": scope} for item in add)
        else:
            next(m for m in members if m["id"] == key)["scope"] = scope
        db.execute("""CREATE TABLE IF NOT EXISTS ui_atlas_members(
            panel TEXT PRIMARY KEY REFERENCES ui_panels(id) ON DELETE CASCADE, atlas TEXT NOT NULL,
            position INTEGER NOT NULL, scope TEXT NOT NULL, UNIQUE(atlas,position))""")
        db.execute("DELETE FROM ui_atlas_members WHERE atlas=?", (current["id"],))
        db.executemany("INSERT INTO ui_atlas_members VALUES (?,?,?,?)",
                       [(m["id"], current["id"], pos, m["scope"]) for pos, m in enumerate(members)])
        return current


def describe(library, key):
    """One stable inventory in original order. Never substitute these rows for canvas layers."""
    with library.connect() as db:
        atlas = group(db, key)
    textures = {}
    states = []
    for member in atlas["members"]:
        panel = panels.get(library, member["id"])
        states.append(dict(member, name=panel["name"], sourceSha256=panel["sha"], revision=panel["revision"],
                           state=panel["state"], width=panel["width"], height=panel["height"]))
        text = {row.get("partId") for row in panel["tree"] if row["kind"] == "type"}
        for part in panel["parts"]:
            if not part.get("available") or not part.get("alpha") or part["role"] == "label" or part["id"] in text:
                continue
            if (panel["document"] and not part["order"] and not part["visible"]
                    and part["role"] == "background" and part["name"] in ("原图", "原图参考")):
                continue
            texture = textures.setdefault(part["sha"], dict(
                **{k: part[k] for k in ("id", "sha", "filename", "native", "alpha", "byteSize", "role")}, uses=[]))
            texture["uses"].append(dict(panel=panel["id"], id=part["id"], order=part["order"],
                                        bounds=[part[k] for k in ("x", "y", "w", "h")]))
    return dict(id=atlas["id"], members=states, materials=list(textures.values()),
                materialCount=len(textures), byteSize=sum(row["byteSize"] for row in textures.values()))
