"""A reference-size UI Toolkit layout and full-resolution component originals."""
from io import BytesIO
import json
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from PIL import Image
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer

from . import panels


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


def layered_preview(size, layers):
    document = PSDImage.frompil(Image.new("RGBA", size))
    for part, data in layers:
        frame = part["frame"]
        with Image.open(BytesIO(data)) as image:
            display = image.convert("RGBA").resize((frame["w"], frame["h"]), Image.Resampling.LANCZOS)
        layer = PixelLayer.frompil(display, document, left=frame["x"], top=frame["y"])
        layer.name = part["name"]
    stream = BytesIO()
    document.save(stream)
    stream.seek(0)
    check = PSDImage.open(stream)
    if check.size != size or len(check) != len(layers):
        raise ValueError("PSD 画布校验失败")
    for layer, (part, data) in zip(check, layers, strict=True):
        f = part["frame"]
        if (layer.name, layer.left, layer.top, layer.width, layer.height) != (part["name"], f["x"], f["y"], f["w"], f["h"]):
            raise ValueError("PSD 图层校验失败")
    return stream.getvalue()


def bundle(library, key):
    panel = panels.get(library, key)
    if panel["state"] != "ready":
        raise ValueError("所有组件生成后才能导出")
    panels.source_bytes(library, panel)
    size = (panel["width"], panel["height"])
    metadata = {k: panel[k] for k in ("id", "width", "height", "sha")}
    manifest = {"schema": 1, "source": metadata, "coordinates": "top-left pixels, back to front", "parts": []}
    stream = BytesIO()
    layers = []
    uxml, uss = layout(panel)
    with ZipFile(stream, "w") as archive:
        archive.writestr("Panel.uxml", uxml)
        archive.writestr("Panel.uss", uss)
        for part in panel["parts"]:
            record = {k: value for k, value in part.items() if k != "available"}
            record["element"] = "part-" + part["id"]
            if part["role"] != "label":
                data = panels.asset_bytes(library, part["id"])
                record["file"] = "Images/" + part["id"] + ".png"
                archive.writestr(record["file"], data)
                layers.append((part, data))
            manifest["parts"].append(record)
        archive.writestr("Panel.psd", layered_preview(size, layers))
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return stream.getvalue()
