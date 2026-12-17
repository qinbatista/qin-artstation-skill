"""Full UI sources, ordered component plans and resumable Codex runs."""
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import ExitStack
from hashlib import sha256
import json
import os
import re
import stat
import time

from . import layers, photoshop, reviews
from .library import clean, one, original, uid

ROLES = ("background", "panel", "button", "icon", "illustration", "label")
ANCHORS = ("scene", "board", "top-left", "top", "top-right", "left", "center", "right",
           "bottom-left", "bottom", "bottom-right", "parent")
ACTIVE = ("planning", "generating")
WORKERS = range(1, 7)


def add(library, data, name, image=None):
    if data.startswith(b"8BPS") and image is None:
        return layers.import_document(library, data, name)
    source, ext = original(data)
    key = uid()
    digest = sha256(data).hexdigest()
    written = None
    try:
        with library.connect(True) as db:
            if image:
                # The result may have been deleted between reading it and acquiring the write lock.
                one(db, "SELECT id FROM images WHERE id=? AND sha=? AND (kind='reference' OR active=1)", (image, digest))
                existing = db.execute("SELECT id FROM ui_panels WHERE image=? AND sha=?", (image, digest)).fetchone()
                if existing:
                    return dict(existing)
            else:
                root = library.roots["panels"]
                root.mkdir(parents=True, exist_ok=True)
                path = root / f"{key}.{ext}"
                with path.open("xb") as stream:
                    written = path
                    stream.write(data)
                if path.read_bytes() != data:
                    raise ValueError("UI 原图写入失败")
            db.execute("""INSERT INTO ui_panels(id,name,sha,ext,width,height,image,created)
                          VALUES(?,?,?,?,?,?,?,?)""", (key, clean(name, 255, True), digest, ext, *source.size, image, int(time.time())))
    except Exception:
        if written:
            written.unlink(missing_ok=True)
        raise
    return {"id": key}


def from_image(library, image_id):
    item = library.image(image_id)
    return add(library, library.read(item), item["name"], item["id"])


def listing(library):
    from .atlases import memberships
    with library.connect() as db:
        groups = memberships(db)
        return [dict(r, **({"atlas": groups[r["id"]]} if r["id"] in groups else {})) for r in db.execute("""
            SELECT p.id, p.name, p.width, p.height, p.ext, p.sha, p.state, p.stop,
                   COALESCE((SELECT revision FROM ui_layouts WHERE panel=p.id),0) AS revision,
                   (SELECT count(*) FROM ui_parts WHERE panel=p.id) -
                   COALESCE((SELECT json_array_length(spec,'$.composedFrom')
                             FROM ui_parts WHERE panel=p.id AND seq=-1),0) AS total
            FROM ui_panels p ORDER BY p.rowid DESC""")]


def source_record(library, key):
    """Reading a header thumbnail must not load layouts or rebuild missing PSD channels."""
    with library.connect() as db:
        return one(db, "SELECT id,image,sha,ext FROM ui_panels WHERE id=?", (key,))


def source_bytes(library, panel):
    if panel["image"]:
        data = library.read(library.image(panel["image"]))
    else:
        path = library.roots["panels"] / f"{panel['id']}.{panel['ext']}"
        if path.is_symlink():
            raise ValueError("原图不能是链接")
        data = path.read_bytes()
    if sha256(data).hexdigest() != panel["sha"]:
        raise ValueError("UI 原图内容已改变")
    return data


def asset_path(library, part):
    spec = json.loads(part["spec"]) if "spec" in part.keys() else {}
    root = library.roots["panels"] if spec.get("addition") else library.materials
    # A placement may share its original's file. Older runs stored a file per placement.
    art = json.loads(part["art"]) if "art" in part.keys() and part["art"] else {}
    relative = os.path.join(art.get("assetPanel", part["panel"]), art.get("assetId", part["id"]) + ".png")
    path = root / relative
    # Photoshop channel caches are regenerable even when their files are missing.
    # Old generated panels may still own their only PNG in the former split directory.
    legacy = library.roots["splits"] / relative
    if "locked" in spec or (art and not spec.get("addition") and not path.exists() and legacy.is_file()):
        root = library.roots["splits"]
        path = root / relative
    if path.parent.is_symlink() or path.is_symlink() or not path.resolve().is_relative_to(root):
        raise ValueError("组件路径无效")
    return path


def asset_bytes(library, part_id):
    with library.connect() as db:
        part = one(db, "SELECT * FROM ui_parts WHERE id=? AND art IS NOT NULL", (part_id,))
    data = asset_path(library, part).read_bytes()
    if sha256(data).hexdigest() != json.loads(part["art"])["sha"]:
        raise ValueError("生成的组件内容已改变")
    return data


def png_filename(name, used):
    """Choose a portable download name while leaving the stored ID and PNG intact."""
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', name).strip(' .')
    stem = re.sub(r'\.png$', '', stem, flags=re.I).strip(' .') or 'Layer'
    if re.match(r'^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)', stem, re.I):
        stem = '_' + stem
    stem = stem.encode('utf-8')[:230].decode('utf-8', 'ignore')
    result = stem + '.png'
    number = 1
    while result.casefold() in used:
        number += 1
        result = f'{stem}-{number}.png'
    used.add(result.casefold())
    return result


def get(library, key, *, paths=False):
    with library.connect() as db:
        panel = one(db, "SELECT * FROM ui_panels WHERE id=?", (key,))
        parts = db.execute("SELECT * FROM ui_parts WHERE panel=? ORDER BY seq", (key,)).fetchall()
        layout = db.execute("SELECT * FROM ui_layouts WHERE panel=?", (key,)).fetchone()
    panel.pop("owner")
    panel.pop("run")
    panel["parts"] = []
    names = set()
    # The optional flattened background occupies a reserved slot. Leave the
    # original plan, files and placement IDs intact so a layout edit can undo it.
    if parts and parts[0]["seq"] == -1:
        merged = set(json.loads(parts[0]["spec"])["composedFrom"])
        parts = [row for row in parts if row["id"] not in merged]
    positions = {row["seq"] + 1: i for i, row in enumerate(parts, 1)}
    for row in parts:
        part = {"id": row["id"], "order": len(panel["parts"]), **json.loads(row["spec"])}
        if "reuseOf" in part:
            part["reuseOf"] = positions[part["reuseOf"]]
        if part["role"] != "label":
            part["filename"] = png_filename(part["name"], names)
        if row["art"]:
            part.update(json.loads(row["art"]))
            path = asset_path(library, row)
            try:
                file = path.stat()
            except FileNotFoundError:
                file = None
            part["available"] = file is not None and stat.S_ISREG(file.st_mode)
            if part["available"]:
                part["byteSize"] = file.st_size
            if paths:
                part["path"] = str(path)
        panel["parts"].append(part)
    layers.project(panel, layout)
    if panel["document"]:
        missing = {part["layerId"]: part for part in panel["parts"]
                   if not part["available"] and not part.get("addition")}
        if missing:
            layers.restore_channels(library, panel, source_bytes(library, panel), missing)
    if paths:
        if panel["image"]:
            path = library.path(library.image(panel["image"]))
        else:
            path = library.roots["panels"] / f"{key}.{panel['ext']}"
        panel["path"] = str(path)
    return panel


def validate_plan(plan, width, height, *, rebuilding=False):
    if not isinstance(plan, list) or not 1 <= len(plan) <= 256:
        raise ValueError("组件清单数量应在 1 至 256 之间")
    result = []
    for part in plan:
        if not isinstance(part, dict) or part.get("role") not in ROLES:
            raise ValueError("未识别的组件类型")
        if any(type(part.get(k)) is not int for k in ("x", "y", "w", "h")):
            raise ValueError("请使用原图像素坐标")
        x, y, w, h = (part[k] for k in ("x", "y", "w", "h"))
        role = part["role"]
        # A detail view can show a small part of a larger shared scene. Keep
        # the complete texture off canvas and clip only at the viewport.
        zoomed = (rebuilding and role == "background" and x <= 0 and y <= 0
                  and x+w >= width and y+h >= height and w*h <= photoshop.MAX_PIXELS)
        if not zoomed and not (0 < w <= width * 2 and 0 < h <= height * 2 and -w < x < width and -h < y < height):
            raise ValueError("组件未落在原图画布上")
        name = clean(part.get("name"), 80, True)
        description = clean(part.get("description"), 1200, True)
        text = clean(part.get("text", ""), 250, role == "label")
        if any(ord(c) < 32 and c not in "\n\t" for c in name + text):
            raise ValueError("组件文字无效")
        spec = dict(name=name, role=role, description=description, text=text, x=x, y=y, w=w, h=h)
        anchor = part.get("anchor", "scene" if role == "background" else "parent")
        if anchor not in ANCHORS or anchor == "scene" and role not in ("background", "panel", "illustration"):
            raise ValueError("组件锚点无效，控件、图标和文字不能绑定到固定场景")
        spec["anchor"] = anchor
        if "groupPath" in part:
            spec["groupPath"] = layers.group_path(part["groupPath"])
        reuse = clean(part.get("reuseOf", ""), 80)
        if reuse:
            matches = [p for p in result if p["name"] == reuse]
            if len(matches) != 1 or matches[0].get("reuseOf") or not compatible_art(role, matches[0]["role"]):
                raise ValueError("复用组件必须绑定先前唯一且类型兼容的原件")
            owner = matches[0]
            # Allow proportional scaling and rounding to whole source pixels.
            if abs(owner["w"] * h - owner["h"] * w) > max(w, h, owner["w"], owner["h"]):
                raise ValueError("复用组件需保持原件的宽高比")
            spec["reuseOf"] = result.index(owner) + 1
        if role == "label":
            color = part.get("color", "")
            spec["color"] = color if isinstance(color, str) and re.fullmatch(r"#[a-fA-F0-9]{6}", color) else "#ffffff"
            spec["fontSize"] = max(1, round(h * (1.3 if text.isascii() else 1.08) / len(text.splitlines())))
        result.append(spec)
    originals = sum(p["role"] != "label" and "reuseOf" not in p for p in result)
    if not 1 <= originals <= 64:
        raise ValueError("独立生成的视觉组件数量应在 1 至 64 之间")
    rows = layers.generated_tree((dict(part, id=i) for i, part in enumerate(result)), {})
    if len(rows) + 1 > photoshop.MAX_LAYERS:
        raise ValueError("组件和图层组总数超过 PSD 图层上限")
    return result


def compatible_art(role, original_role):
    # A board illustration may also appear as a small HUD icon.
    return role not in ("label", "background") and (
        role == original_role or {role, original_role} == {"illustration", "icon"})


def supplied_plan(library, panel, plan):
    if panel["parts"]:
        raise ValueError("已有组件清单，不能覆盖。继续原任务请仅使用 --resume")
    if not isinstance(plan, dict) or set(plan) != {"sourceSha256", "parts"} or plan["sourceSha256"] != panel["sha"]:
        raise ValueError("请提供与原图 SHA-256 匹配的组件清单 sourceSha256 和 parts")
    return _plan_rows(library, panel, plan["parts"], allow_generation=True)


def art_info(data, part, source):
    raster, ext = original(data)
    if ext != "png" or sha256(data).hexdigest() == source["sha"]:
        raise ValueError("需要独立生成的 PNG 原件")
    alpha = raster.getchannel("A")
    # Stray, nearly transparent pixels must not move the visible silhouette.
    box = alpha.point(lambda a: 255 if a > 8 else 0).getbbox() or alpha.getbbox()
    if not box or (part["role"] != "background" and alpha.getextrema()[0] != 0):
        raise ValueError("该组件为空或缺少透明背景，请检查生成结果")
    return placement(part, dict(sha=sha256(data).hexdigest(), native=list(raster.size), alpha=list(box)))


def placement(part, art):
    left, top, right, bottom = art["alpha"]
    # Map the painted bounds exactly. Transparent margins remain in the image
    # and extend beyond the design rectangle at the same scale on each axis.
    sx, sy = part["w"] / (right - left), part["h"] / (bottom - top)
    x, y = part["x"] - round(left * sx), part["y"] - round(top * sy)
    w, h = max(1, round(art["native"][0] * sx)), max(1, round(art["native"][1] * sy))
    if w * h > 36_000_000 or max(w, h) > 30000:
        raise ValueError("生成图的透明边距过大，请检查原件")
    return dict(sha=art["sha"], native=art["native"], alpha=art["alpha"], frame=dict(x=x, y=y, w=w, h=h))


def _linked_art(library, db, raw, spec, panel):
    """Resolve a reviewed component by ID and digest, never by file name or visual similarity."""
    if not isinstance(raw.get("assetId"), str) or not isinstance(raw.get("assetSha256"), str):
        raise ValueError("需要已核对的素材 ID 和 SHA-256")
    row = one(db, """SELECT a.* FROM ui_parts a JOIN ui_panels p ON a.panel=p.id
                     WHERE a.id=? AND a.art IS NOT NULL AND p.state='ready'""", (raw["assetId"],))
    owner, art = json.loads(row["spec"]), json.loads(row["art"])
    if owner.get("addition") or not (compatible_art(spec["role"], owner["role"]) or
                                    spec["role"] == owner["role"] == "background"):
        raise ValueError("请选择角色兼容的已生成素材")
    if art["sha"] != raw["assetSha256"] or art["sha"] == panel["sha"]:
        raise ValueError("复用素材摘要不匹配")
    if sha256(asset_path(library, row).read_bytes()).hexdigest() != art["sha"]:
        raise ValueError("生成的组件内容已改变")
    return dict(art, assetPanel=art.get("assetPanel", row["panel"]), assetId=art.get("assetId", row["id"]))


def _plan_rows(library, panel, plan, *, allow_generation=False, import_png=None):
    """Only an explicitly supplied plan may link art from another local panel."""
    specs = validate_plan(plan, panel["width"], panel["height"], rebuilding=not allow_generation)
    rows, textures = [], {}
    pixels = panel["width"] * panel["height"]
    with library.connect() as db:
        for index, (raw, spec) in enumerate(zip(plan, specs, strict=True)):
            part_id = uid()
            info = None
            linked = "assetId" in raw or "assetSha256" in raw
            native = "nativePng" in raw or "nativeSha256" in raw
            if native and (linked or import_png is None):
                raise ValueError("仅本地重排时可指定新 PNG，不能同时引用其他素材")
            if (spec.get("reuseOf") or spec["role"] == "label") and (linked or native):
                raise ValueError("文字和复用实例不能另指定素材")
            if spec["role"] != "label":
                source = textures.get(spec.get("reuseOf"))
                if linked:
                    source = _linked_art(library, db, raw, spec, panel)
                elif native:
                    source = import_png(part_id, raw, spec)
                if linked or native:
                    textures[index + 1] = source
                if source:
                    info = dict(placement(spec, source), assetPanel=source["assetPanel"], assetId=source["assetId"])
                elif not allow_generation:
                    raise ValueError("本地重排需要为每张独立图片指定素材 ID 或原生 PNG，以及对应的 SHA-256")
            frame = info["frame"] if info else spec
            pixels += frame["w"] * frame["h"]
            if pixels > photoshop.MAX_LAYER_PIXELS or max(frame["w"], frame["h"]) > 30000:
                raise ValueError("组件尺寸超过 PSD 导出上限")
            rows.append((part_id, index, photoshop.canonical(spec).decode(),
                         photoshop.canonical(info).decode() if info else None))
    return rows


def rebuild(library, key, request, *, folder=None):
    """Publish a source-bound offline layout or restore the preceding layout. PNGs never change."""
    panel = get(library, key)
    if panel["state"] not in ("draft", "ready") or panel["document"]:
        raise ValueError("只能重排空白或已完成的生成面板")
    if not isinstance(request, dict) or set(request) not in (
            {"revision", "sourceSha256", "parts"}, {"revision", "sourceSha256", "restore"}):
        raise ValueError("请提供原图摘要、版本和完整组件清单或恢复操作")
    if (request["sourceSha256"] != panel["sha"] or type(request["revision"]) is not int
            or request["revision"] != panel["revision"]):
        raise ValueError("原图或布局已更新，请重新核对")
    source_bytes(library, panel)
    # Only the local rebuild command can supply a folder. Keep new originals
    # byte-for-byte and roll them back if any later part or the commit fails.
    with ExitStack() as rollback:
        def import_png(part_id, raw, spec):
            data = photoshop.native_bytes(folder, raw)
            art = art_info(data, spec, panel)
            path = asset_path(library, {"panel": key, "id": part_id})
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                rollback.callback(path.unlink, missing_ok=True)
                stream.write(data)
            if path.read_bytes() != data:
                raise ValueError("原生 PNG 写入校验失败")
            return dict(art, assetPanel=key, assetId=part_id)

        rows = None
        if "parts" in request:
            rows = _plan_rows(library, panel, request["parts"], import_png=import_png if folder else None)
        _publish_layout(library, panel, request, rows)
        rollback.pop_all()
    return {"id": key, "revision": panel["revision"] + 1}


def _insert_plan(library, db, key, rows):
    # A different panel may have been deleted since its artworks were selected.
    # Recheck the links under the same write lock as the new placements.
    for part_id, _, spec, art in rows:
        if art and json.loads(art).get("assetPanel", key) != key:
            if not asset_path(library, dict(panel=key, id=part_id, spec=spec, art=art)).is_file():
                raise ValueError("共享素材已移除，请重新选择")
    db.executemany("INSERT INTO ui_parts(panel,id,seq,spec,art) VALUES(?,?,?,?,?)",
                   [(key, *row) for row in rows])


def _publish_layout(library, panel, request, rows):
    key = panel["id"]
    with library.connect(True) as db:
        current = one(db, "SELECT sha,state FROM ui_panels WHERE id=?", (key,))
        old = db.execute("SELECT revision,data FROM ui_layouts WHERE panel=?", (key,)).fetchone()
        if (current["state"] != panel["state"] or current["sha"] != panel["sha"]
                or (old["revision"] if old else 0) != panel["revision"]):
            raise ValueError("原图或布局已更新，请重新核对")
        data = json.loads(old["data"]) if old else {}
        if rows is None:
            if request["restore"] is not True or "beforeRebuild" not in data:
                raise ValueError("没有可恢复的拆图版本")
            previous = data["beforeRebuild"]
            data, rows = previous["layout"], previous["rows"]
        elif panel["state"] == "draft":
            db.execute("UPDATE ui_panels SET state='ready' WHERE id=?", (key,))
        else:
            # Keep the complete original plan, including hidden backdrop members and control offsets.
            previous = db.execute("SELECT id,seq,spec,art FROM ui_parts WHERE panel=? ORDER BY seq", (key,))
            data = {"beforeRebuild": {"layout": data, "rows": [tuple(row) for row in previous]}}
        db.execute("DELETE FROM ui_parts WHERE panel=?", (key,))
        _insert_plan(library, db, key, rows)
        db.execute("INSERT OR REPLACE INTO ui_layouts VALUES(?,?,?)",
                   (key, panel["revision"] + 1, photoshop.canonical(data).decode()))
        reviews.snapshot(db, key, "恢复上版" if request.get("restore") else "离线拆图")


def claim(library, key, resume=False, *, guard=None):
    from . import atlases
    token = uid()
    with library.connect(True) as db:
        if guard:
            guard(db)
        elif key in atlases.memberships(db) and not resume:
            raise ValueError("请使用 atlas-run 联合拆图，避免重复生成")
        panel = one(db, "SELECT state FROM ui_panels WHERE id=?", (key,))
        allowed = ("failed", "paused") if resume else ("draft",)
        if panel["state"] not in allowed:
            raise ValueError("任务状态已变化，不能重复提交")
        planned = db.execute("SELECT 1 FROM ui_parts WHERE panel=?", (key,)).fetchone()
        state = "generating" if planned else "planning"
        db.execute("UPDATE ui_panels SET state=?,run=?,owner=?,stop=0,error=NULL WHERE id=?", (state, token, os.getpid(), key))
    return token


def pause(library, key):
    with library.connect(True) as db:
        row = one(db, "SELECT owner,state FROM ui_panels WHERE id=?", (key,))
        if row["state"] not in ACTIVE:
            raise ValueError("当前没有进行中的任务")
        try:
            if os.name == "posix":
                os.kill(row["owner"], 0)
        except ProcessLookupError:
            db.execute("UPDATE ui_panels SET state='paused',run=NULL,owner=NULL,stop=0 WHERE id=?", (key,))
        else:
            db.execute("UPDATE ui_panels SET stop=1 WHERE id=?", (key,))
    return {"id": key}


def original_placement(part, info):
    if part.get("offset"):
        dx, dy = part["offset"]
        info["frame"]["x"] -= dx
        info["frame"]["y"] -= dy
    return json.dumps(info)


def save_art(library, panel, part, data, token):
    info = art_info(data, part, panel)
    records = [(original_placement(part, info), part["id"], panel["id"])]
    for copy in panel["parts"]:
        if copy.get("reuseOf") == part["order"] + 1 and "sha" not in copy:
            item = dict(placement(copy, info), assetId=part["id"])
            records.append((original_placement(copy, item), copy["id"], panel["id"]))
    path = asset_path(library, {"panel": panel["id"], "id": part["id"]})
    path.parent.mkdir(parents=True, exist_ok=True)
    with library.connect(True) as db:
        one(db, "SELECT id FROM ui_panels WHERE id=? AND run=?", (panel["id"], token))
        if path.exists():
            if path.read_bytes() != data:
                raise ValueError("已有未登记原件，请先核对本机文件")
        else:
            with path.open("xb") as stream:
                stream.write(data)
        if path.read_bytes() != data:
            raise ValueError("组件写入校验失败")
        db.executemany("UPDATE ui_parts SET art=? WHERE id=? AND panel=? AND art IS NULL", records)
        reviews.log(db, panel["id"], "保存原件", part["name"], dict(partId=part["id"], sha256=info["sha"]))


def should_pause(library, key, token):
    with library.connect() as db:
        return bool(one(db, "SELECT stop FROM ui_panels WHERE id=? AND run=?", (key, token))["stop"])


def generate_parts(library, panel, data, token, renderer, workers):
    # Keep writes on the coordinator. Placement order is fixed by the saved plan.
    originals = deque()
    missing = set()
    for part in panel["parts"]:
        if part["role"] == "label" or "sha" in part:
            continue
        if "reuseOf" in part:
            missing.add(part["reuseOf"])
        else:
            originals.append(part)
    for part in panel["parts"]:
        if "sha" in part and part["order"] + 1 in missing:
            save_art(library, panel, part, asset_bytes(library, part["id"]), token)

    pending = {}
    failure = None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while pending or originals:
            while originals and len(pending) < workers:
                if should_pause(library, panel["id"], token):
                    originals.clear()
                    break
                if any(future.done() for future in pending):
                    break
                part = originals.popleft()
                pending[pool.submit(renderer.generate, data, panel, part)] = part
            if not pending:
                break
            done = wait(pending, return_when=FIRST_COMPLETED).done
            for future in done:
                part = pending.pop(future)
                try:
                    asset = future.result()
                    save_art(library, panel, part, asset, token)
                except Exception as error:
                    # Stop dispatch but finish recording any other paid requests in flight.
                    failure = failure or error
                    originals.clear()
    if failure:
        raise failure


def process(library, key, token, renderer, *, workers=3, plan=None):
    try:
        if type(workers) is not int or workers not in WORKERS:
            raise ValueError("并行任务数应在 1 至 6 之间")
        panel = get(library, key)
        data = source_bytes(library, panel)
        rows = supplied_plan(library, panel, plan) if plan is not None else None
        if not panel["parts"] and not should_pause(library, key, token):
            if rows is None:
                specs = validate_plan(renderer.analyze(data, panel), panel["width"], panel["height"])
                rows = [(uid(), i, photoshop.canonical(spec).decode(), None) for i, spec in enumerate(specs)]
            with library.connect(True) as db:
                one(db, "SELECT id FROM ui_panels WHERE id=? AND run=?", (key, token))
                _insert_plan(library, db, key, rows)
                db.execute("UPDATE ui_panels SET state='generating' WHERE id=?", (key,))
                reviews.snapshot(db, key, "拆图计划")
            panel = get(library, key)
        generate_parts(library, panel, data, token, renderer, workers)
        with library.connect(True) as db:
            updated = db.execute("UPDATE ui_panels SET state=CASE WHEN stop THEN 'paused' ELSE 'ready' END,run=NULL,owner=NULL,stop=0 WHERE id=? AND run=?", (key, token))
            if updated.rowcount:
                state = one(db, "SELECT state FROM ui_panels WHERE id=?", (key,))["state"]
                reviews.snapshot(db, key, "拆图完成" if state == "ready" else "已暂停")
    except Exception as error:
        message = str(error) if type(error) is ValueError else "拆图中断，请检查 Codex 登录、服务和输出文件"
        with library.connect(True) as db:
            if db.execute("UPDATE ui_panels SET state='failed',error=?,run=NULL,owner=NULL,stop=0 WHERE id=? AND run=?", (message, key, token)).rowcount:
                reviews.log(db, key, "拆图中断", message)
        raise ValueError(message) from error
