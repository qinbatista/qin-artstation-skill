"""Rebuild a reviewed split from full originals and native textures, offline."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from . import exchange, panels, photoshop as ps, toolkit
from .library import Library


def _plan(layout, shared):
    """Convert portable layer slots to plan references. Keep absolute, already moved positions."""
    groups, names, parts = {"": []}, {}, []
    for node in layout["components"]:
        group = groups[node["parentId"]]
        if node["kind"] == "group":
            groups[node["id"]] = [*group, node["label"]]
            continue
        if node.get("addition"):
            raise ValueError("手工追加的 PNG 请在原面板中核对")
        bounds = node["bounds"]
        name = node["label"]
        if node["kind"] == "provider_image":
            name = name.removesuffix(".png")
        part = dict(name=name, description=name, role=node["role"], groupPath=group,
                    x=bounds["x"], y=bounds["y"], w=bounds["width"], h=bounds["height"])
        if "anchor" in node:
            part["anchor"] = node["anchor"]
        if node["kind"] == "runtime_text":
            part.update(text=node["sampleText"], color=node["style"]["color"])
        elif node.get("reuseOf"):
            part["reuseOf"] = names[node["reuseOf"]]
        else:
            sha = node["sha256"]
            # Only an exact digest and compatible role can share a previously verified file.
            owner = shared.get((sha, part["role"]))
            if owner is not None:
                part.update(assetId=owner, assetSha256=sha)
            else:
                part.update(nativePng=sha + ".png", nativeSha256=sha)
        names[node["id"]] = name
        parts.append(part)
    return dict(sourceSha256=layout["sourceSha256"], revision=0, parts=parts)


def _components(layout):
    # A clean library allocates fresh database IDs. Layer and control slots must still match.
    return [{k: v for k, v in node.items() if k != "partId"} for node in layout["components"]]


def _member(library, folder, archive, member, shared):
    key = member["memberId"]
    layout = json.loads(archive.read(member["layout"]))
    source = archive.read(member["source"])
    if source.startswith(b"8BPS") or member["splitStatus"] != "complete":
        raise ValueError("只能复验完整的生成拆图，不能使用待生成面板或导入的 Photoshop 文档")
    fresh = panels.add(library, source, "source")["id"]
    panels.rebuild(library, fresh, _plan(layout, shared), folder=folder)
    panel = panels.get(library, fresh)
    actual = exchange.composition(panel, "materials")
    if _components(actual) != _components(layout):
        raise ValueError(f"{key} 复验的图层顺序、位置、复用关系或文字不一致")
    raw = toolkit.document_bytes(library, panel)
    expected = json.loads(archive.read(member["layers"]))
    if ps.inventory(raw, panel["sha"])["layers"] != expected["layers"]:
        raise ValueError(f"{key} 复验的 PSD 图层或像素不一致")
    # reference() can return the hidden original. Compare the rendered composites instead.
    merged = ps.open_document(raw).topil()
    approved = ps.open_document(archive.read(member["file"])).topil()
    if merged is None or approved is None or merged.size != approved.size:
        raise ValueError(f"{key} 缺少可比较的 PSD 合成画面")
    pixels = merged.convert("RGBA").tobytes()
    if pixels != approved.convert("RGBA").tobytes():
        raise ValueError(f"{key} 复验的 PSD 合成像素不一致")
    for part in panel["parts"]:
        if part["role"] != "label":
            shared.setdefault((part["sha"], part["role"]), part["id"])
    return dict(memberId=key, sourceSha256=panel["sha"], layers=len(panel["parts"]),
                labels=sum(p["role"] == "label" for p in panel["parts"]),
                compositeSha256=ps.digest(pixels), psdBytesIdentical=ps.digest(raw) == member["psdSha256"])


def check(library, path):
    """Never import a replay into the active catalog, and never extract archive paths."""
    with path.open("rb") as stream:
        report = exchange.verify(stream)
        with ZipFile(stream) as archive, TemporaryDirectory(dir=library.cache, prefix="temp-replay-") as tmp:
            catalog = json.loads(archive.read("collection.json"))
            folder = Path(tmp)
            isolated = Library(folder)
            shared = {}
            total = 0
            for material in catalog["materials"]:
                data = archive.read(material["file"])
                digest = ps.digest(data)
                if digest != material["sha256"]:
                    raise ValueError("素材摘要已改变")
                (folder / (digest + ".png")).write_bytes(data)
                total += len(data)
            results = [_member(isolated, folder, archive, m, shared) for m in catalog["members"]]
            return dict(report, byteSize=total, replay=results)
