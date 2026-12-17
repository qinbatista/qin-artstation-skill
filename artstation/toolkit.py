"""A reference-size UI Toolkit layout and full-resolution component originals."""
from hashlib import sha256
from io import BytesIO
import json
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from PIL import Image, ImageChops, ImageDraw, ImageFont
from psd_tools import PSDImage
from psd_tools.api.layers import Group, PixelLayer
from psd_tools.constants import Compression

from . import layers, panels, photoshop as ps
from .library import one, original


def layout(panel):
    tree = ET.Element("ui:UXML", {"xmlns:ui": "UnityEngine.UIElements"})
    ET.SubElement(tree, "Style", src="Panel.uss")
    root = ET.SubElement(tree, "ui:VisualElement", name="ui-panel")
    styles = [f"#ui-panel {{ width: {panel['width']}px; height: {panel['height']}px; position: relative; flex-shrink: 0; overflow: hidden; }}"]
    parents = {"": root}
    parts = {p["id"]: p for p in panel["parts"]}
    for row in panel["tree"]:
        parent = parents[row["parentId"]]
        if row["kind"] in ("group", "artboard"):
            group = "group-" + row["id"]
            parents[row["id"]] = ET.SubElement(parent, "ui:VisualElement", name=group, **{"picking-mode": "Ignore"})
            styles.append(f"#{group} {{ position: absolute; left: 0; top: 0; width: 100%; height: 100%; overflow: visible; }}")
            continue
        if not row.get("partId"):
            continue
        part = parts[row["partId"]]
        role = part["role"]
        tag = {"label": "Label", "button": "Button"}.get(role, "VisualElement")
        name = "part-" + part["id"]
        fields = {"name": name}
        if role != "button":
            fields["picking-mode"] = "Ignore"
        if role == "label":
            fields["text"] = part["text"]
        ET.SubElement(parent, "ui:" + tag, fields)
        frame = part.get("frame", part)
        styles.append(f"#{name} {{ position: absolute; left: {frame['x']}px; top: {frame['y']}px; "
                      f"width: {frame['w']}px; height: {frame['h']}px; margin: 0; padding: 0; "
                      "border-width: 0; background-color: rgba(0, 0, 0, 0);")
        if not part["visible"]:
            styles.append("  display: none;")
        if part["opacity"] != 255:
            styles.append(f"  opacity: {part['opacity']/255:.6f};")
        if role == "label":
            styles.append(f"  color: {part['color']}; -unity-text-align: middle-center; font-size: {part['fontSize']}px;")
        else:
            styles.append(f'  background-image: url("Images/{part["sha"]}.png"); -unity-background-scale-mode: stretch-to-fill;')
        styles.append("}")
    ET.indent(tree)
    return ET.tostring(tree, encoding="utf-8"), "\n".join(styles)


def _add_layer(document, image, frame, name, visible=True):
    layer = PixelLayer.frompil(image, document, left=frame["x"], top=frame["y"], compression=Compression.ZIP)
    layer.name = name
    layer.visible = visible
    return name, frame["x"], frame["y"], image.width, image.height, visible


def _save_psd(document, expected):
    raw = ps.write(document)
    check = ps.open_document(raw)
    leaves = [layer for layer in check.descendants() if not layer.is_group()]
    if check.size != document.size or len(leaves) != len(expected):
        raise ValueError("PSD 画布校验失败")
    for layer, record in zip(leaves, expected, strict=True):
        if (layer.name, layer.left, layer.top, layer.width, layer.height, layer.visible) != record:
            raise ValueError("PSD 图层校验失败")
    return raw


def _placed_png(data, frame):
    with Image.open(BytesIO(data)) as image:
        return image.convert("RGBA").resize((frame["w"], frame["h"]), Image.Resampling.LANCZOS)


def _label(part):
    """Render a text preview on a separate pixel layer. Toolkit keeps the editable string."""
    image = Image.new("RGBA", (part["w"], part["h"]))
    size = min(part["fontSize"], 512)
    for filename in ("Hiragino Sans GB.ttc", "msyh.ttc", "NotoSansCJK-Regular.ttc", "DejaVuSans.ttf"):
        try:
            font = ImageFont.truetype(filename, size)
            break
        except OSError:
            continue
    else:
        font = ImageFont.load_default(size=size)
    draw = ImageDraw.Draw(image)
    text = part["text"]
    left, top, right, bottom = draw.multiline_textbbox((0, 0), text, font=font, align="center")
    scale = min(image.width / max(1, right-left), image.height / max(1, bottom-top), 1)
    if scale < 1:
        font = font.font_variant(size=max(1, int(scale * size)))
        left, top, right, bottom = draw.multiline_textbbox((0, 0), text, font=font, align="center")
    origin = ((image.width - right - left) // 2, (image.height - bottom - top) // 2)
    draw.multiline_text(origin, text, font=font, align="center", fill=part["color"])
    return image


def _layer_pixels(library, part):
    if part["role"] == "label":
        return _label(part)
    return _placed_png(panels.asset_bytes(library, part["id"]), part["frame"])


def fixed_background(library, panel, selection):
    """Consolidate reviewed static layers at PSD coordinates. Never sample the reference."""
    parts = panel["parts"]
    if not 2 <= len(selection) <= len(parts) or not all(isinstance(i, str) for i in selection):
        raise ValueError("请选择底图和需要合并的固定组件 ID")
    keys = set(selection)
    base = parts[0]
    chosen = [p for p in parts if p["id"] in keys]
    bounds = (base["x"], base["y"], base["w"], base["h"])
    if (len(chosen) != len(selection) or chosen[0] is not base or base["role"] != "background"
            or base.get("composedFrom") or bounds != (0, 0, panel["width"], panel["height"])):
        raise ValueError("需要一张未合并的全屏底图和不重复的组件 ID")
    reused = {p["reuseOf"] for p in parts if p.get("reuseOf")}
    for part in chosen:
        if part is not base and (part.get("anchor") != "scene" or part["role"] not in ("panel", "illustration")):
            raise ValueError("只可合并明确固定在场景上的装饰。界面底板、图标和适配控件必须独立保留")
        if (part["role"] in ("label", "button", "icon") or part.get("addition") or part.get("offset")
                or part.get("reuseOf") or part["order"] + 1 in reused or not part.get("available")):
            raise ValueError("不能合并文字、按钮、复用、移动、新增或缺失的组件")

    # Reject crossings of painted silhouettes. Resizing transparent margins
    # can leave a near-invisible fringe with just one unit of 8-bit alpha.
    canvas = Image.new("RGBA", (panel["width"], panel["height"]))
    intervening = Image.new("L", canvas.size)
    for part in parts[:chosen[-1]["order"] + 1]:
        frame = part.get("frame", part)
        at = frame["x"], frame["y"]
        image = _layer_pixels(library, part)
        alpha = Image.new("L", canvas.size)
        alpha.paste(image.getchannel("A"), at)
        if part["id"] in keys:
            if ImageChops.darker(intervening, alpha).getextrema()[1] > 1:
                raise ValueError("合并会改变前景遮挡，请保留独立图层")
            canvas.alpha_composite(image, dest=at)
        else:
            intervening = ImageChops.lighter(intervening, alpha)
    raw = ps.png(canvas)
    frame = dict(x=0, y=0, w=canvas.width, h=canvas.height)
    spec = dict(name="固定场景", role="background", anchor="scene", text="", composedFrom=[p["id"] for p in chosen],
                description="、".join(p["name"] for p in chosen), **frame)
    info = panels.art_info(raw, spec, panel)
    if info["frame"] != frame:
        raise ValueError("合并后的底图未覆盖画布")
    return spec, info, raw


def preview_layer(library, key):
    """Render the same pixels as the PSD. Layout offsets affect placement only."""
    with library.connect() as db:
        row = one(db, "SELECT spec, art FROM ui_parts WHERE id=?", (key,))
    part = dict(json.loads(row["spec"]), id=key)
    if row["art"]:
        part.update(json.loads(row["art"]))
    elif part["role"] != "label":
        raise ValueError("图层尚未生成")
    frame = part.get("frame", part)
    if frame["w"] * frame["h"] > ps.MAX_PIXELS or max(frame["w"], frame["h"]) > 30000:
        raise ValueError("组件尺寸超过预览上限")
    return ps.png(_layer_pixels(library, part))


def photoshop(library, key):
    """Export one panel on its original canvas, including work in progress."""
    panel = panels.get(library, key)
    return document_bytes(library, panel)


def document_bytes(library, panel):
    raw = panels.source_bytes(library, panel)
    if panel["document"]:
        return layers.edited_document(raw, panel, lambda p: _placed_png(panels.asset_bytes(library, p["id"]), p["frame"]))
    source, _ = original(raw)
    document = PSDImage.frompil(Image.new("RGBA", source.size))
    complete = panel["state"] == "ready" and all(
        p["role"] == "label" or p.get("available") for p in panel["parts"])
    expected = [_add_layer(document, source, {"x": 0, "y": 0}, "原图", not complete)]
    parents = {"": document}
    parts = {p["id"]: p for p in panel["parts"]}
    total = source.width * source.height
    for row in panel["tree"]:
        parent = parents[row["parentId"]]
        if row["kind"] == "group":
            group = Group.new(parent)
            group.name = row["name"]
            parents[row["id"]] = group
            continue
        part = parts[row["partId"]]
        frame = part.get("frame", part)
        total += frame["w"] * frame["h"]
        if total > ps.MAX_LAYER_PIXELS or max(frame["w"], frame["h"]) > 30000:
            raise ValueError("组件尺寸超过 PSD 导出上限")
        if part["role"] == "label" or part.get("available"):
            image = _layer_pixels(library, part)
            name = part.get("filename", part["name"])
        else:
            # Keep planned bounds without extracting any pixels from the reference.
            image = Image.new("RGBA", (frame["w"], frame["h"]))
            name = ("[文件缺失] " if part.get("native") else "[待生成] ") + part["filename"]
        expected.append(_add_layer(parent, image, frame, name, complete))
    return _save_psd(document, expected)


def resources(library, key):
    panel = panels.get(library, key)
    if panel["compositeOnly"] or panel["state"] not in ("ready", "document"):
        raise ValueError("所有组件生成后才能导出")
    panels.source_bytes(library, panel)
    metadata = {k: panel[k] for k in ("id", "width", "height", "sha")}
    manifest = {"schema": 1, "source": metadata, "coordinates": "top-left pixels, back to front",
                "revision": panel["revision"], "tree": panel["tree"], "parts": []}
    uxml, uss = layout(panel)
    files = {"Panel.uxml": uxml, "Panel.uss": uss.encode()}
    for part in panel["parts"]:
        record = {k: value for k, value in part.items() if k not in ("available", "filename")}
        record["element"] = "part-" + part["id"]
        if part["role"] != "label":
            if not part.get("available"):
                raise ValueError("缺少组件原件，无法导出完整布局")
            record["file"] = "Images/" + part["sha"] + ".png"
            if record["file"] not in files:
                files[record["file"]] = panels.asset_bytes(library, part["id"])
        manifest["parts"].append(record)
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
    from .exchange import snapshot
    raw = document_bytes(library, panel)
    files.update(snapshot(panel, raw))
    files["Panel.psb" if panel["ext"] == "psb" else "Panel.psd"] = raw
    return manifest, files


def handoff(library, key):
    """Make an immutable, unpacked handoff for an agent working in another directory."""
    manifest, files = resources(library, key)
    fingerprint = sha256(files["manifest.json"] + files["Panel.uxml"] + files["Panel.uss"] + files["layers.json"]).hexdigest()[:12]
    root = library.roots["splits"]
    folder = root / key / f"Unity-{fingerprint}"
    with layers.writing_panel_files(library, key):
        for name, data in files.items():
            path = folder / name
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                raise ValueError("交接路径无效")
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                with path.open("xb") as stream:
                    stream.write(data)
            if path.read_bytes() != data:
                raise ValueError("本地交接目录已被修改，请先移走该目录，已保留现有文件")
    source = panels.get(library, key, paths=True)["path"]
    return {"id": manifest["source"]["id"], "path": str(folder), "source": source}


def bundle(library, key):
    _, files = resources(library, key)
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return stream.getvalue()
