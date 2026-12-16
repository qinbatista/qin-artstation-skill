"""A reference-size UI Toolkit layout and full-resolution component originals."""
from hashlib import sha256
from io import BytesIO
import json
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageFont
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer

from . import panels
from .library import original


def layout(panel):
    tree = ET.Element("ui:UXML", {"xmlns:ui": "UnityEngine.UIElements"})
    ET.SubElement(tree, "Style", src="Panel.uss")
    root = ET.SubElement(tree, "ui:VisualElement", name="ui-panel")
    styles = [f"#ui-panel {{ width: {panel['width']}px; height: {panel['height']}px; position: relative; flex-shrink: 0; overflow: hidden; }}"]
    for part in panel["parts"]:
        role = part["role"]
        tag = {"label": "Label", "button": "Button"}.get(role, "VisualElement")
        name = "part-" + part["id"]
        fields = {"name": name}
        if role != "button":
            fields["picking-mode"] = "Ignore"
        if role == "label":
            fields["text"] = part["text"]
        ET.SubElement(root, "ui:" + tag, fields)
        frame = part.get("frame", part)
        styles.append(f"#{name} {{ position: absolute; left: {frame['x']}px; top: {frame['y']}px; "
                      f"width: {frame['w']}px; height: {frame['h']}px; margin: 0; padding: 0; "
                      "border-width: 0; background-color: rgba(0, 0, 0, 0);")
        if role == "label":
            styles.append(f"  color: {part['color']}; -unity-text-align: middle-center; font-size: {part['fontSize']}px;")
        else:
            styles.append(f'  background-image: url("Images/{part["id"]}.png"); -unity-background-scale-mode: stretch-to-fill;')
        styles.append("}")
    ET.indent(tree)
    return ET.tostring(tree, encoding="utf-8"), "\n".join(styles)


def _add_layer(document, image, frame, name, visible=True):
    layer = PixelLayer.frompil(image, document, left=frame["x"], top=frame["y"])
    layer.name = name
    layer.visible = visible
    return name, frame["x"], frame["y"], image.width, image.height, visible


def _save_psd(document, expected):
    stream = BytesIO()
    document.save(stream)
    stream.seek(0)
    check = PSDImage.open(stream)
    if check.size != document.size or len(check) != len(expected):
        raise ValueError("PSD 画布校验失败")
    for layer, record in zip(check, expected, strict=True):
        if (layer.name, layer.left, layer.top, layer.width, layer.height, layer.visible) != record:
            raise ValueError("PSD 图层校验失败")
    return stream.getvalue()


def _placed_png(data, frame):
    with Image.open(BytesIO(data)) as image:
        return image.convert("RGBA").resize((frame["w"], frame["h"]), Image.Resampling.LANCZOS)


def layered_preview(size, layers):
    document = PSDImage.frompil(Image.new("RGBA", size))
    expected = []
    for part, data in layers:
        frame = part["frame"]
        expected.append(_add_layer(document, _placed_png(data, frame), frame, part["name"]))
    return _save_psd(document, expected)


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


def photoshop(library, key):
    """Export one panel on its original canvas, including work in progress."""
    panel = panels.get(library, key)
    source, _ = original(panels.source_bytes(library, panel))
    document = PSDImage.frompil(Image.new("RGBA", source.size))
    complete = panel["state"] == "ready" and all(
        p["role"] == "label" or p.get("available") for p in panel["parts"])
    expected = [_add_layer(document, source, {"x": 0, "y": 0}, "原图", not complete)]
    for part in panel["parts"]:
        frame = part.get("frame", part)
        if part["role"] == "label":
            image, name = _label(part), part["name"]
        elif part.get("available"):
            image = _placed_png(panels.asset_bytes(library, part["id"]), frame)
            name = part["filename"]
        else:
            # Keep planned bounds without extracting any pixels from the reference.
            image = Image.new("RGBA", (frame["w"], frame["h"]))
            name = ("[文件缺失] " if part.get("native") else "[待生成] ") + part["filename"]
        expected.append(_add_layer(document, image, frame, name, complete))
    return _save_psd(document, expected)


def resources(library, key):
    panel = panels.get(library, key)
    if panel["state"] != "ready":
        raise ValueError("所有组件生成后才能导出")
    panels.source_bytes(library, panel)
    metadata = {k: panel[k] for k in ("id", "width", "height", "sha")}
    manifest = {"schema": 1, "source": metadata, "coordinates": "top-left pixels, back to front", "parts": []}
    uxml, uss = layout(panel)
    files = {"Panel.uxml": uxml, "Panel.uss": uss.encode()}
    for part in panel["parts"]:
        record = {k: value for k, value in part.items() if k not in ("available", "filename")}
        record["element"] = "part-" + part["id"]
        if part["role"] != "label":
            record["file"] = "Images/" + part["id"] + ".png"
            files[record["file"]] = panels.asset_bytes(library, part["id"])
        manifest["parts"].append(record)
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
    return manifest, files


def handoff(library, key):
    """Make an immutable, unpacked handoff for an agent working in another directory."""
    manifest, files = resources(library, key)
    fingerprint = sha256(files["manifest.json"] + files["Panel.uxml"] + files["Panel.uss"]).hexdigest()[:12]
    root = library.roots["splits"]
    folder = root / key / f"Unity-{fingerprint}"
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
    manifest, files = resources(library, key)
    size = (manifest["source"]["width"], manifest["source"]["height"])
    layers = [(part, files[part["file"]]) for part in manifest["parts"] if "file" in part]
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        archive.writestr("Panel.psd", layered_preview(size, layers))
    return stream.getvalue()
