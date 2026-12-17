"""Photoshop folder slots, document intake and revisioned placement in source pixels."""
from collections import defaultdict
from contextlib import contextmanager
import json
import shutil
import time

from . import photoshop as ps
from .library import clean, one, original, uid


@contextmanager
def writing_panel_files(library, key):
    """Serialize the final writes with deletion, including exports from a separate CLI process."""
    with library.connect(True) as db:
        one(db, "SELECT id FROM ui_panels WHERE id=?", (key,))
        yield


def is_document(panel):
    return panel["ext"] in ("psd", "psb")


def group_path(value):
    if not isinstance(value, list) or len(value) > 8:
        raise ValueError("图层组路径必须是最多八级的名称数组")
    return [clean(item, 80, True) for item in value]


def generated_tree(parts, paths):
    # The first slot is reserved for the original. Never reorder interleaved runs to merge equal names.
    counts = defaultdict(int, {"": 1})
    stack, rows = [], []

    def append(parent, name, kind, part=None):
        counts[parent] += 1
        slot = f"{parent or 'layer'}-{counts[parent]}"
        row = dict(id=slot, parentId=parent, name=name, kind=kind, visible=True, opacity=255,
                   blendMode="PASS_THROUGH" if kind == "group" else "NORMAL")
        if part is not None:
            row["partId"] = part["id"]
        rows.append(row)
        return slot

    for part in parts:
        path = paths.get(part["id"], part.get("groupPath", []))
        parent = ""
        for depth, name in enumerate(path):
            if depth == len(stack) or stack[depth][0] != name:
                del stack[depth:]
                stack.append((name, append(parent, name, "group")))
            parent = stack[depth][1]
        del stack[len(path):]
        append(parent, part.get("filename", part["name"]), "pixel", part)
    return rows


def project(panel, layout):
    data = json.loads(layout["data"]) if layout else {}
    panel["revision"] = layout["revision"] if layout else 0
    panel["document"] = is_document(panel)
    panel["compositeOnly"] = data.get("compositeOnly", False)
    parts = {p["id"]: p for p in panel["parts"]}
    rows = data.get("tree")
    if rows is None:
        rows = generated_tree(parts.values(), data.get("paths", {}))
    else:
        count = sum(not row["parentId"] for row in rows)
        for part in parts.values():
            if part.get("addition"):
                count += 1
                rows.append(dict(id=f"layer-{count}", parentId="", name=part["name"], kind="pixel",
                                 visible=True, opacity=255, blendMode="NORMAL", partId=part["id"]))
    offsets = data.get("offsets", {})
    parents = {}
    for row in rows:
        parent = row["parentId"]
        row["depth"] = parents[parent]["depth"] + 1 if parent else 0
        parents[row["id"]] = row
        if "partId" not in row:
            continue
        part = parts[row["partId"]]
        part.update(layerId=row["id"], parentId=parent, visible=row["visible"], opacity=row["opacity"])
        if row["partId"] in offsets:
            dx, dy = offsets[row["partId"]]
            part.update(x=part["x"]+dx, y=part["y"]+dy, offset=[dx, dy])
            if "frame" in part:
                frame = part["frame"]
                frame.update(x=frame["x"]+dx, y=frame["y"]+dy)
    panel["tree"] = rows
    # Map the authored controls to their PS slots. Groups spanning the screen
    # contain independent controls, while siblings in a button move together.
    frames = {r["id"] for r in rows if r.get("bounds") and
              r["bounds"]["width"] >= panel["width"]*.95 and r["bounds"]["height"] >= panel["height"]*.95}
    groups = defaultdict(list)
    for part in parts.values():
        if part["parentId"]:
            groups[part["parentId"]].append(part)
        if part["role"] == "background":
            parent = part["parentId"]
            while parent:
                frames.add(parent)
                parent = parents[parent]["parentId"]
    # In generated layouts, bind only a single button and its own overlays.
    # A toolbar, a shared PNG or a coincident rectangle is not a control.
    buttons = {parent for parent, siblings in groups.items()
               if sum(p["role"] == "button" for p in siblings) == 1
               and any(p["role"] == "icon" for p in siblings)
               and all(p["role"] == "button" or
                       (p["role"] in ("icon", "label", "panel") and p.get("anchor") == "parent") for p in siblings)}
    for part in parts.values():
        parent = part["parentId"]
        grouped = parent and parent not in frames and (panel["document"] or parent in buttons)
        part["controlId"] = parent if grouped else part["layerId"]
        if part["role"] == "background" or not part["visible"] or panel["compositeOnly"]:
            part["controlId"] = ""


def control_offsets(panel):
    return {p["controlId"]: p["offset"] for p in panel["parts"]
            if p["controlId"] and not p.get("addition") and p.get("offset") and any(p["offset"])}


def assembly_order(panel):
    """Return reveal steps only. Keep the PSD's paint order and group tree intact."""
    if panel["compositeOnly"]:
        return []
    backgrounds, items = [], []
    for part in panel["parts"]:
        if not part["opacity"] or (part["role"] != "label" and not part.get("available")):
            continue
        x, y, w, h = (part[k] for k in ("x", "y", "w", "h"))
        if panel["document"] and not part.get("addition"):
            if not part["alpha"]:
                continue
            left, top, right, bottom = part["alpha"]
            x, y, w, h = x+left, y+top, right-left, bottom-top
        if part["role"] == "background":
            backgrounds.append(part["id"])
        else:
            items.append((part["id"], x, y, w, h))

    # Group near-aligned icons into rows despite small differences in transparent padding.
    rows = []
    for item in sorted(items, key=lambda el: el[2]):
        _, _, y, _, h = item
        for row in reversed(rows):
            _, _, top, _, height = row[0]
            if y - top > h:
                rows.append([item])
                break
            if max(h, height) <= 2*min(h, height) and abs(y+h/2 - top-height/2) <= .35*min(h, height):
                row.append(item)
                break
        else:
            rows.append([item])
    order = [item for row in rows for item in sorted(row, key=lambda el: el[1])]

    # A caption or overhanging icon must wait for its plate. Resolve overlapping
    # layers from front to back so nested controls retain their dependencies.
    ranks = {item[0]: i for i, item in enumerate(order)}
    for i in reversed(range(len(items))):
        key, x, y, w, h = items[i]
        for base, bx, by, bw, bh in items[:i]:
            if ranks[base] <= ranks[key]:
                continue
            dx = min(x+w, bx+bw) - max(x, bx)
            dy = min(y+h, by+bh) - max(y, by)
            if dx > 0 and dy > 0 and 2*dx*dy >= min(w*h, bw*bh):
                ranks[base] = ranks[key]
    return backgrounds + [item[0] for item in sorted(items, key=lambda el: ranks[el[0]])]


def translate(panel, offsets, part, dx, dy):
    if not part or not part["controlId"] or not all(type(i) is int for i in (dx, dy)):
        raise ValueError("请选择可移动的控件和整数坐标")
    for item in panel["parts"]:
        if item["controlId"] != part["controlId"]:
            continue
        if item.get("locked"):
            raise ValueError("此控件包含固定图层")
        x, y = item["x"] + dx, item["y"] + dy
        left, top, right, bottom = 0, 0, item["w"], item["h"]
        if panel["document"] and not item.get("addition") and item.get("alpha"):
            left, top, right, bottom = item["alpha"]
        if x+left < 0 or y+top < 0 or x+right > panel["width"] or y+bottom > panel["height"]:
            raise ValueError("控件不能移出画布")
        old_x, old_y = item.get("offset", [0, 0])
        offsets[item["id"]] = [old_x+dx, old_y+dy]


def add_png(library, panel, request, name, raw, *, center=None):
    """Retain original component bytes. Only the PSD preview scales down to fit the canvas."""
    if panel["state"] not in ("document", "ready") or panel["compositeOnly"]:
        raise ValueError("请选择已完成的拆图或可编辑的 PSD")
    if set(request) != {"sourceSha256", "revision"}:
        raise ValueError("添加图层需要当前原图和布局版本")
    image, ext = original(raw)
    alpha = image.getchannel("A").getbbox()
    if ext != "png" or not alpha or ps.digest(raw) == panel["sha"]:
        raise ValueError("请选择单独的非空 PNG 组件")
    name = clean(name, 120, True)
    if any(ord(c) < 32 for c in name):
        raise ValueError("图层名称无效")
    scale = min(1, panel["width"]/image.width, panel["height"]/image.height)
    w, h = max(1, int(image.width*scale+.5)), max(1, int(image.height*scale+.5))
    cx, cy = center or (panel["width"]/2, panel["height"]/2)
    frame = dict(x=max(0, min(panel["width"]-w, int(cx-w/2+.5))),
                 y=max(0, min(panel["height"]-h, int(cy-h/2+.5))), w=w, h=h)
    parts = panel["parts"]
    total = sum(p.get("frame", p)["w"]*p.get("frame", p)["h"] for p in parts)
    if not panel["document"]:
        total += panel["width"] * panel["height"]
    if (sum(bool(p.get("addition")) for p in parts) >= 64 or
            len(panel["tree"])+int(not panel["document"]) >= ps.MAX_LAYERS or total+w*h > ps.MAX_LAYER_PIXELS):
        raise ValueError("超出图层或像素上限")
    spec = dict(name=name, role="illustration", addition=True, description="", text="", **frame)
    info = dict(sha=ps.digest(raw), native=list(image.size), alpha=alpha, frame=frame)
    return _store_png(library, panel, request, spec, info, raw)


def _store_png(library, panel, request, spec, info, raw):
    key = uid()
    root = library.roots["panels"] if spec.get("addition") else library.materials
    target = root / panel["id"] / (key+".png")
    if not target.resolve().is_relative_to(root) or target.parent.is_symlink():
        raise ValueError("组件路径无效")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as stream:
        stream.write(raw)
    try:
        if target.read_bytes() != raw:
            raise ValueError("组件原件校验失败")
        values = (key, ps.canonical(spec).decode(), ps.canonical(info).decode())
        return dict(_commit(library, panel, request, values), id=key)
    except Exception:
        target.unlink(missing_ok=True)
        raise


def save(library, panel, request):
    if not isinstance(request, dict) or set(request) not in (
            {"revision", "sourceSha256", "paths"}, {"revision", "sourceSha256", "move"},
            {"revision", "sourceSha256", "offsets"}, {"revision", "sourceSha256", "remove"},
            {"revision", "sourceSha256", "background"}):
        raise ValueError("布局请求字段无效")
    if "background" in request:
        from .toolkit import fixed_background
        selection = request["background"]
        if panel["state"] != "ready" or panel["document"] or not isinstance(selection, list):
            raise ValueError("只能为已完成的生成面板指定固定底图")
        if selection:
            spec, info, raw = fixed_background(library, panel, selection)
            return _store_png(library, panel, request, spec, info, raw)
        if not panel["parts"][0].get("composedFrom"):
            raise ValueError("当前没有合并的底图")
    return _commit(library, panel, request)


def _commit(library, panel, request, image=None):
    """Compare-and-swap one panel, keeping the captured plan and immutable original intact."""
    if request["sourceSha256"] != panel["sha"] or type(request["revision"]) is not int or request["revision"] != panel["revision"]:
        raise ValueError("布局已更新，请刷新")
    parts = {part["id"]: part for part in panel["parts"]}
    with library.connect(True) as db:
        current = one(db, "SELECT sha,state FROM ui_panels WHERE id=?", (panel["id"],))
        if current["state"] in ("generating", "planning") or current["sha"] != panel["sha"]:
            raise ValueError("拆图中或原图已更换")
        old = db.execute("SELECT * FROM ui_layouts WHERE panel=?", (panel["id"],)).fetchone()
        if (old["revision"] if old else 0) != panel["revision"]:
            raise ValueError("布局已更新，请刷新")
        data = json.loads(old["data"]) if old else {}
        if image is not None:
            key, spec, art = image
            seq = -1 if "background" in request else db.execute(
                "SELECT COALESCE(max(seq),-1)+1 FROM ui_parts WHERE panel=?", (panel["id"],)).fetchone()[0]
            db.execute("INSERT INTO ui_parts(id,panel,seq,spec,art) VALUES(?,?,?,?,?)",
                       (key, panel["id"], seq, spec, art))
        elif "background" in request:
            db.execute("DELETE FROM ui_parts WHERE panel=? AND seq=-1", (panel["id"],))
            data.get("paths", {}).pop(panel["parts"][0]["id"], None)
        elif "remove" in request:
            key = request["remove"]
            if not isinstance(key, str) or not parts.get(key, {}).get("addition"):
                raise ValueError("只能移除新增的组件")
            db.execute("DELETE FROM ui_parts WHERE panel=? AND id=?", (panel["id"], key))
            for source in ("offsets", "paths"):
                data.get(source, {}).pop(key, None)
        elif "paths" in request:
            paths = request["paths"]
            if is_document(panel) or not isinstance(paths, dict) or set(paths) != parts.keys():
                raise ValueError("分组必须逐项绑定当前拆图的全部组件")
            data["paths"] = {key: group_path(value) for key, value in paths.items()}
        elif "offsets" in request:
            controls = {p["controlId"]: p for p in parts.values() if p["controlId"] and not p.get("addition")}
            offsets = request["offsets"]
            if not isinstance(offsets, dict) or offsets.keys() - controls.keys():
                raise ValueError("控件不属于当前画布")
            data["offsets"] = {p["id"]: p["offset"] for p in parts.values() if p.get("addition") and p.get("offset")}
            for key, part in controls.items():
                xy = offsets.get(key, [0, 0])
                if not isinstance(xy, list) or len(xy) != 2 or any(type(n) is not int for n in xy):
                    raise ValueError("位移必须为两个整数")
                old_x, old_y = part.get("offset", [0, 0])
                if any(xy):
                    translate(panel, data["offsets"], part, xy[0]-old_x, xy[1]-old_y)
        else:
            move = request["move"]
            if not isinstance(move, dict) or set(move) != {"id", "x", "y"} or not isinstance(move["id"], str):
                raise ValueError("移动目标无效")
            part = parts.get(move["id"])
            x, y = move["x"], move["y"]
            if not part or type(x) is not int or type(y) is not int:
                raise ValueError("需要控件与整数坐标")
            translate(panel, data.setdefault("offsets", {}), part, x-part["x"], y-part["y"])
        db.execute("INSERT OR REPLACE INTO ui_layouts VALUES(?,?,?)",
                   (panel["id"], panel["revision"]+1, ps.canonical(data).decode()))
    return {"revision": panel["revision"]+1}


def import_document(library, raw, name):
    """Keep the authored file immutable. PNGs are full, cached layer channels, never screenshot slices."""
    doc = ps.open_document(raw)
    key = uid()
    name = clean(name, 255, True)
    ext = "psb" if raw[4:6] == b"\x00\x02" else "psd"
    folder = library.roots["panels"]
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / f"{key}.{ext}"
    cache = library.roots["splits"] / key
    cache.mkdir(parents=True)
    rows, parts = [], []
    complex_art = doc.depth != 8 or doc.color_mode.name != "RGB"
    created = False
    try:
        with source.open("xb") as stream:
            created = True
            stream.write(raw)
        if source.read_bytes() != raw:
            raise ValueError("Photoshop 原件校验失败")
        for layer, row in ps.walk(doc):
            row.update(opacity=layer.opacity, blendMode=layer.blend_mode.name, localVisible=layer.visible)
            rows.append(row)
            if layer.kind == "artboard" or layer.has_mask() or layer.has_vector_mask() or layer.has_effects() or layer.clipping or (
                    layer.blend_mode.name not in ("NORMAL", "PASS_THROUGH") or layer.is_group() and layer.opacity != 255):
                complex_art = True
            if layer.is_group():
                continue
            image = ps.pixels(layer)
            if image is None:
                complex_art = True
                continue
            part_id = uid()
            row["partId"] = part_id
            is_base = layer.bbox == (0, 0, *doc.size) and (
                not parts or image.getchannel("A").getextrema() == (255, 255))
            spec = dict(name=layer.name or row["id"], role="background" if is_base else "illustration",
                        x=layer.left, y=layer.top, w=layer.width, h=layer.height,
                        locked=is_base or layer.kind != "pixel", description="", text="")
            data = ps.png(image)
            path = cache / (part_id + ".png")
            path.write_bytes(data)
            if path.read_bytes() != data:
                raise ValueError("图层缓存校验失败")
            info = dict(sha=ps.digest(data), native=list(image.size), alpha=image.getchannel("A").getbbox(),
                        frame={k: spec[k] for k in ("x", "y", "w", "h")})
            parts.append((part_id, key, len(parts), ps.canonical(spec).decode(), ps.canonical(info).decode()))
        if not rows:
            complex_art = True
        with library.connect(True) as db:
            db.execute("""INSERT INTO ui_panels(id,name,sha,ext,width,height,state,created)
                          VALUES(?,?,?,?,?,?,'document',?)""",
                       (key, name, ps.digest(raw), ext, *doc.size, int(time.time())))
            db.executemany("INSERT INTO ui_parts(id,panel,seq,spec,art) VALUES(?,?,?,?,?)", parts)
            db.execute("INSERT INTO ui_layouts VALUES(?,0,?)", (key, ps.canonical(
                dict(tree=rows, compositeOnly=complex_art)).decode()))
    except Exception:
        if created:
            source.unlink(missing_ok=True)
        shutil.rmtree(cache)
        raise
    return {"id": key}


def restore_channels(library, panel, raw, missing):
    """Rebuild missing temporary channel files from a verified original, never from a flattened preview."""
    with writing_panel_files(library, panel["id"]):
        folder = library.roots["splits"] / panel["id"]
        if folder.is_symlink():
            raise ValueError("组件路径无效")
        folder.mkdir(parents=True, exist_ok=True)
        for layer, row in ps.walk(ps.open_document(raw)):
            item = missing.get(row["id"])
            if not item:
                continue
            path = folder / (item["id"] + ".png")
            if path.is_symlink():
                raise ValueError("组件路径无效")
            if not path.exists():
                data = ps.png(ps.pixels(layer))
                if ps.digest(data) != item["sha"]:
                    continue
                with path.open("xb") as stream:
                    stream.write(data)
            data = path.read_bytes()
            item["available"] = ps.digest(data) == item["sha"]
            if item["available"]:
                item["byteSize"] = len(data)


def edited_document(raw, panel, read_image):
    moved = {p["layerId"]: p for p in panel["parts"] if not p.get("addition") and any(p.get("offset", []))}
    additions = [p for p in panel["parts"] if p.get("addition")]
    if not moved and not additions:
        return raw
    doc = ps.open_document(raw)
    for layer, row in ps.walk(doc):
        if row["id"] in moved:
            part = moved[row["id"]]
            layer.offset = (part["x"], part["y"])
    for part in additions:
        image = read_image(part)
        new = ps.PixelLayer.frompil(image, doc, left=part["x"], top=part["y"], compression=ps.Compression.ZIP)
        new.name = part["name"]
    return ps.write(doc)
