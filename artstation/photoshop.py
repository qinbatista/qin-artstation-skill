"""Source-bound Photoshop documents and stable, bottom-to-top layer slots."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
import struct

from PIL import Image
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer
from psd_tools.constants import Compression

from .library import MAX_BYTES, original

MAX_DOCUMENT = 160 * 1024 * 1024
MAX_PIXELS = 36_000_000
MAX_LAYER_PIXELS = 96_000_000
MAX_LAYERS = 1024


def digest(data):
    return sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def open_document(raw):
    if not 26 <= len(raw) <= MAX_DOCUMENT:
        raise ValueError("PSD/PSB 最大 160 MB")
    signature, version, channels, h, w = struct.unpack_from(">4sH6xHII", raw)
    if signature != b"8BPS" or version not in (1, 2) or not 1 <= channels <= 56 or not 0 < w*h <= MAX_PIXELS:
        raise ValueError("Photoshop 文件头或画布无效")
    try:
        doc = PSDImage.open(BytesIO(raw), max_alloc_bytes=512 * 1024 * 1024)
        list(walk(doc))
        return doc
    except (EOFError, OSError, struct.error, AssertionError, TypeError, ValueError, OverflowError,
            RuntimeError, RecursionError, IndexError) as error:
        raise ValueError("Photoshop 文档损坏或超过图层上限") from error


def walk(document):
    """Slot paths retain duplicate names and hidden children, including nested artboards."""
    count = pixels = 0

    def visit(group, parent, visible, depth):
        nonlocal count, pixels
        if depth > 24:
            raise ValueError("图层嵌套过深")
        for index, layer in enumerate(group, 1):
            count += 1
            if not layer.is_group():
                pixels += max(0, layer.width) * max(0, layer.height)
            if count > MAX_LAYERS or pixels > MAX_LAYER_PIXELS:
                raise ValueError("PSD 超过图层或像素预算")
            slot = f"{parent or 'layer'}-{index}"
            x, y, right, bottom = layer.bbox
            row = dict(id=slot, name=layer.name, parentId=parent, kind=layer.kind, zIndex=count,
                       bounds=dict(x=x, y=y, width=right-x, height=bottom-y), visible=visible and layer.visible)
            yield layer, row
            if layer.is_group():
                yield from visit(layer, slot, row["visible"], depth + 1)

    yield from visit(document, "", True, 0)


def pixels(layer):
    if layer.is_group() or not layer.has_pixels():
        return None
    image = layer.topil(apply_icc=False)
    return image.convert("RGBA") if image is not None else None


def inventory(raw, source_sha, member=None, material=None):
    """Bind patches to the entire document, even for effects that are not editable here."""
    if not isinstance(source_sha, str) or not re.fullmatch("[a-f0-9]{64}", source_sha):
        raise ValueError("需要原图 SHA-256")
    doc = open_document(raw)
    rows = []
    for layer, row in walk(doc):
        image = pixels(layer)
        rows.append(dict(row, opacity=int(layer.opacity), blendMode=layer.blend_mode.name,
                         pixelSha256=digest(image.tobytes()) if image is not None else None))
    data = dict(sourceSha256=source_sha, memberId=member, documentSha256=digest(raw),
                canvas=list(doc.size), layers=rows)
    if material:
        data["photoshopMaterialId"] = material
    return dict(data, layoutContentSha256=digest(canonical(data)))


def write(doc):
    stream = BytesIO()
    doc.save(stream)
    raw = stream.getvalue()
    if len(raw) > MAX_DOCUMENT:
        raise ValueError("PSD 超过 160 MB")
    return raw


def png(image):
    stream = BytesIO()
    image.save(stream, "PNG")
    return stream.getvalue()


def reference_image(raw):
    doc = open_document(raw)
    if len(doc) and not doc[0].visible and doc[0].name in ("原图", "原图参考") and doc[0].bbox == (0, 0, *doc.size):
        image = pixels(doc[0])
        if image is not None:
            return image
    merged = doc.topil()
    if merged is None or not merged.convert("RGBA").getchannel("A").getbbox():
        merged = doc.composite(ignore_preview=True)
    if merged is None:
        raise ValueError("无法读取 PSD 合成画面")
    return merged.convert("RGBA")


def reference(raw):
    return png(reference_image(raw))


def native_bytes(folder, item):
    name = item.get("nativePng")
    if not isinstance(name, str) or not name or "\\" in name or ":" in name:
        raise ValueError("请使用相对 PNG 路径")
    rel = PurePosixPath(name)
    if rel.is_absolute() or ".." in rel.parts or rel.suffix.lower() != ".png":
        raise ValueError("PNG 路径不安全")
    path = folder
    for part in rel.parts:
        path = path / part
        if path.is_symlink():
            raise ValueError("PNG 路径含链接")
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("PNG 不存在或过大")
    raw = path.read_bytes()
    if digest(raw) != item.get("nativeSha256"):
        raise ValueError("补图 SHA-256 不匹配")
    return raw


def native(folder, item):
    image, ext = original(native_bytes(folder, item))
    if ext != "png" or not image.getchannel("A").getbbox():
        raise ValueError("补图需要非空 PNG")
    return image


def patch_document(raw, source_sha, changes, member=None, material=None):
    """Edit isolated pixel layers only. A stale preimage or any sibling drift aborts delivery."""
    changes = Path(changes).resolve(strict=True)
    if changes.stat().st_size > 256 * 1024:
        raise ValueError("补图清单过大")
    spec = json.loads(changes.read_bytes())
    keys = {"sourceSha256", "layoutContentSha256", "memberId", "photoshopMaterialId"}
    before = inventory(raw, source_sha, member, material)
    if not isinstance(spec, dict) or set(spec) - (keys | {"targets"}) or any(
            before.get(k) != spec.get(k) for k in keys):
        raise ValueError("原图或 PSD 基线已改变，请重新检查")
    targets = spec.get("targets")
    if not isinstance(targets, list) or not 1 <= len(targets) <= 64:
        raise ValueError("请指定 1 至 64 个补图目标")
    doc = open_document(raw)
    if doc.depth != 8 or doc.color_mode.name != "RGB":
        raise ValueError("仅可修改 RGB 8 位像素层")
    layers = {row["id"]: layer for layer, row in walk(doc)}
    old = {row["id"]: row for row in before["layers"]}
    expected = {}
    used = sum(layer.width * layer.height for layer in layers.values() if not layer.is_group())
    for item in targets:
        if not isinstance(item, dict) or item.get("fit", "contain") != "contain":
            raise ValueError("仅支持完整 PNG 等比放置")
        action = item.get("operation")
        common = {"operation", "fit", "name", "nativePng", "nativeSha256"}
        if action == "replace" and set(item) <= common | {"layerId"}:
            slot = item.get("layerId")
            layer = layers.get(slot) if isinstance(slot, str) else None
            if layer is None or slot in expected or layer.kind != "pixel" or not layer.has_pixels() or (
                    layer.has_mask() or layer.has_vector_mask() or layer.has_effects()):
                raise ValueError("只能替换一个已存在且独立的像素层")
            x, y, w, h = layer.left, layer.top, layer.width, layer.height
        elif action == "add" and set(item) <= common | {"bounds"}:
            layer = None
            slot = f"layer-{len(doc)+1}"
            bounds = item.get("bounds")
            if not isinstance(bounds, list) or len(bounds) != 4 or any(type(n) is not int for n in bounds):
                raise ValueError("新增图层需要四个整数坐标")
            x, y, w, h = bounds
            used += w*h
        else:
            raise ValueError("补图操作或字段无效")
        if min(x, y) < 0 or min(w, h) < 1 or x+w > doc.width or y+h > doc.height or used > MAX_LAYER_PIXELS:
            raise ValueError("补图超出画布或像素预算")
        name = item.get("name", layer.name if layer is not None else "")
        if not isinstance(name, str) or not name.strip() or len(name) > 120 or any(ord(c) < 32 for c in name):
            raise ValueError("图层名称无效")
        image = native(changes.parent, item)
        ratio = min(w / image.width, h / image.height)
        fit = image.resize((max(1, round(ratio * image.width)), max(1, round(ratio * image.height))), Image.Resampling.LANCZOS)
        placed = Image.new("RGBA", (w, h))
        placed.paste(fit, ((w-fit.width)//2, (h-fit.height)//2))
        fingerprint = digest(placed.tobytes())
        if old.get(slot, {}).get("pixelSha256") == fingerprint:
            raise ValueError("补图内容与原图层相同")
        parent = layer.parent if layer is not None else doc
        new = PixelLayer.frompil(placed, parent, left=x, top=y, compression=Compression.ZIP)
        if layer is not None:
            # Keep the original slot, flags, opacity, blend mode and tagged blocks.
            layer._record.channel_info, layer._channels = new._record.channel_info, new._channels
            parent.remove(new)
        else:
            layer = new
        layer.name = name
        expected[slot] = (name, fingerprint, dict(x=x, y=y, width=w, height=h))
    updated = write(doc)
    after = inventory(updated, source_sha, member, material)
    actual = {row["id"]: row for row in after["layers"]}
    if set(actual) != set(old) | set(expected) or any(
            actual[k] != row for k, row in old.items() if k not in expected):
        raise ValueError("补图改变了未选中的图层")
    for slot, result in expected.items():
        row = actual[slot]
        if (row["name"], row["pixelSha256"], row["bounds"]) != result:
            raise ValueError("补图像素或坐标回读不一致")
    return updated, {"changed": list(expected), "unchanged": len(actual) - len(expected),
                     "layoutContentSha256": after["layoutContentSha256"]}
