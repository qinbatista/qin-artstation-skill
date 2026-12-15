"""Non-overlapping pixel regions on the original canvas."""
from io import BytesIO
import json
import time
from zipfile import ZIP_STORED, ZipFile

from PIL import Image, ImageChops
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer

from .library import clean, one, original, uid

MAX_PARTS = 100


def automatic(image):
    """Recursively cut along empty rows and columns in the alpha channel."""
    alpha = image.getchannel("A")
    pending = [alpha.getbbox()] if alpha.getbbox() else []
    found = []
    while pending:
        x, y, right, bottom = pending.pop()
        tile = alpha.crop((x, y, right, bottom))
        columns, rows = tile.getprojection()
        if 0 in rows:
            cut = rows.index(0)
            box1, box2 = (0, 0, tile.width, cut), (0, cut, tile.width, tile.height)
        elif 0 in columns:
            cut = columns.index(0)
            box1, box2 = (0, 0, cut, tile.height), (cut, 0, tile.width, tile.height)
        else:
            found.append((x, y, right, bottom))
            continue
        for box in (box2, box1):
            a, b, c, d = tile.crop(box).getbbox()
            left, top = x + box[0], y + box[1]
            pending.append((left + a, top + b, left + c, top + d))
        if len(pending) + len(found) > MAX_PARTS:
            raise ValueError("检测到过多区域，请使用网格或手动框选")
    if len(found) < 2:
        raise ValueError("未找到透明间隔，请改用网格或手动框选")
    return found


def plan(image, spec):
    if not isinstance(spec, dict):
        raise ValueError("请检查拆图参数")
    width, height = image.size
    mode = spec.get("mode")
    names = []
    if mode == "grid":
        rows, columns = spec.get("rows"), spec.get("columns")
        if (type(rows) is not int or type(columns) is not int or not 1 <= rows <= height
                or not 1 <= columns <= width or rows * columns > MAX_PARTS):
            raise ValueError("请检查行列数，最多拆成 100 块")
        boxes = [(x * width // columns, y * height // rows, (x + 1) * width // columns, (y + 1) * height // rows)
                 for y in range(rows) for x in range(columns)]
    elif mode == "auto":
        boxes = automatic(image)
    elif mode == "manual":
        regions = spec.get("regions")
        if not isinstance(regions, list) or not 1 <= len(regions) <= MAX_PARTS:
            raise ValueError("请框选 1 到 100 个区域")
        boxes = []
        for region in regions:
            if not isinstance(region, dict) or any(type(region.get(k)) is not int for k in ("x", "y", "w", "h")):
                raise ValueError("区域坐标必须是整数")
            x, y, w, h = (region[k] for k in ("x", "y", "w", "h"))
            if not (0 <= x < x + w <= width and 0 <= y < y + h <= height):
                raise ValueError("框选区域超出原图")
            if any(x < c and x + w > a and y < d and y + h > b for a, b, c, d in boxes):
                raise ValueError("框选区域不能重叠")
            boxes.append((x, y, x + w, y + h))
            names.append(clean(region.get("name", ""), 80))
    else:
        raise ValueError("请指定拆图方式")
    return [dict(name=(names[i] if names else "") or f"Part {i + 1:02}", x=x, y=y, w=c - x, h=d - y)
            for i, (x, y, c, d) in enumerate(boxes)]


def layers(source, regions):
    remaining = source.copy()
    parts = []
    for region in regions:
        x, y = region["x"], region["y"]
        box = (x, y, x + region["w"], y + region["h"])
        piece = source.crop(box)
        remaining.paste((0, 0, 0, 0), box)
        parts.append((region, piece))
    if remaining.getbbox():
        parts.insert(0, (dict(name="Remainder", x=0, y=0, w=source.width, h=source.height, remainder=True), remaining))
    return parts


def export(source, item, regions):
    parts = layers(source, regions)
    document = PSDImage.frompil(source)
    manifest = dict(source=item["id"], sha=item["sha"], width=source.width, height=source.height, layers=[])
    archive = BytesIO()
    with ZipFile(archive, "w", compression=ZIP_STORED) as bundle:
        for i, (region, piece) in enumerate(parts):
            layer = PixelLayer.frompil(piece, document, top=region["y"], left=region["x"])
            layer.name = region["name"]
            filename = f"layers/{i + 1:03}.png"
            manifest["layers"].append({**region, "file": filename})
            with bundle.open(filename, "w") as file:
                piece.save(file, "PNG")
        stream = BytesIO()
        document.save(stream)
        stream.seek(0)
        check = PSDImage.open(stream)
        if check.size != source.size or len(check) != len(parts):
            raise ValueError("PSD 画布或图层数量不匹配")
        rebuilt = Image.new("RGBA", source.size)
        for layer, (region, piece) in zip(check, parts):
            if (layer.name, layer.left, layer.top, layer.size) != (region["name"], region["x"], region["y"], piece.size):
                raise ValueError("PSD 图层位置不匹配")
            rebuilt.paste(layer.topil().convert("RGBA"), (layer.left, layer.top))
        diff = ImageChops.difference(source, rebuilt)
        visible = source.getchannel("A").point(lambda alpha: 255 if alpha else 0)
        if diff.getchannel("A").getbbox() or any(ImageChops.multiply(band, visible).getbbox() for band in diff.split()[:3]):
            raise ValueError("PSD 重建与原图不匹配")
        bundle.writestr("layers.psd", stream.getvalue())
        bundle.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return archive.getvalue()


def split(library, image_id, spec, *, preview=False):
    item = library.image(image_id)
    source, extension = original(library.read(item))
    regions = plan(source, spec)
    if preview:
        return {"regions": regions}
    data = export(source, item, regions)
    key = uid()
    path = library.roots["splits"] / (key + ".zip")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as output:
        output.write(data)
    try:
        with library.connect(True) as db:
            db.execute("INSERT INTO splits VALUES(?,?,?,?)", (key, image_id, len(regions), int(time.time())))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return {"id": key, "total": len(regions)}


def archive_path(library, key):
    with library.connect() as db:
        row = one(db, "SELECT id FROM splits WHERE id=?", (key,))
    path = library.roots["splits"] / (row["id"] + ".zip")
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError("拆图文件已清理")
    return path
