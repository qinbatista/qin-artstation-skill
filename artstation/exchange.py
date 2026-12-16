"""Local interchange for single panels and ordered sets. No project-specific URLs or paths."""
from collections import defaultdict
import json
from zipfile import BadZipFile, ZipFile

from . import layers, panels, photoshop as ps, toolkit
from .library import uid


def rect(item):
    return dict(x=item["x"], y=item["y"], width=item["w"], height=item["h"])


def composition(panel, prefix="Images", shared=False):
    """Project image instances and live text separately. All coordinates are absolute canvas pixels."""
    parts = {part["id"]: part for part in panel["parts"]}
    canvas = dict(width=panel["width"], height=panel["height"])
    pending, nodes = [], []
    base = ""
    for order, row in enumerate(panel["tree"], 1):
        # The runtime consumer paints every node it receives, even hidden references.
        if not row["visible"] or (not row.get("partId") and row["kind"] not in ("group", "artboard")):
            continue
        part = parts.get(row.get("partId"))
        node = dict(id=row["id"], parentId=row["parentId"], label=row["name"], zIndex=order,
                    visible=row["visible"], opacity=row["opacity"], blendMode=row["blendMode"])
        if part is None:
            node.update(kind="group", role=row["kind"], bounds=dict(x=0, y=0, **canvas))
        else:
            node.update(partId=part["id"], controlId=part["controlId"], role=part["role"], bounds=rect(part))
            if part["role"] == "label":
                node.update(kind="runtime_text", sampleText=part["text"],
                            style=dict(fontSize=part["fontSize"], color=part["color"]))
            else:
                node.update(kind="provider_image", sourcePixelBounds=rect(part),
                            frame=rect(part.get("frame", part)))
                if part["role"] == "background" and part["visible"] and not base:
                    base = node["id"]
                if part.get("available"):
                    address = part["sha"] if shared else part["id"]
                    node.update(sha256=part["sha"], url=f"{prefix}/{address}.png",
                                fileName=part["filename"], sourceWidth=part["native"][0],
                                sourceHeight=part["native"][1], sourceAlphaBounds=part["alpha"] or [])
                    if part.get("addition"):
                        node["addition"] = True
                    elif not panel["document"] and part.get("alpha"):
                        node["pixelFitMode"] = "map_visible_alpha_to_source_pixel_bounds"
                    if part.get("reuseOf"):
                        node["reuseOf"] = panel["parts"][part["reuseOf"]-1]["layerId"]
                else:
                    pending.append(node)
                    continue
        nodes.append(node)
    # Bound groups by their placed children, including pending slots.
    children = defaultdict(list)
    for node in [*nodes, *pending]:
        children[node["parentId"]].append(node)
    for node in reversed(nodes):
        boxes = [c["bounds"] for c in children[node["id"]]]
        if node["kind"] == "group" and boxes:
            x, y = min(b["x"] for b in boxes), min(b["y"] for b in boxes)
            node["bounds"] = dict(x=x, y=y, width=max(b["x"]+b["width"] for b in boxes)-x,
                                  height=max(b["y"]+b["height"] for b in boxes)-y)
    done = sum(n["kind"] == "provider_image" for n in nodes)
    partial = bool(pending or panel["compositeOnly"] or panel["state"] not in ("ready", "document") or
                   panel["document"] and sum(n["kind"] == "provider_image" and n["visible"] for n in nodes) <= 1)
    result = dict(schemaVersion=1, uiId=panel["id"], sourceSha256=panel["sha"], revision=panel["revision"],
                  canvas=canvas, baseId=base, status="ready" if nodes else "source_only", partial=partial,
                  offsets=layers.control_offsets(panel), compositeOnly=panel["compositeOnly"],
                  fullScreenAccepted=False, completedCount=done, effectiveCompletedCount=done,
                  expectedCount=done+len(pending), components=nodes, pendingProviderComponents=pending)
    result["layoutSha256"] = ps.digest(ps.canonical(result))
    result["screenLayoutBaseSha256"] = result["layoutSha256"]
    return result


def snapshot(panel, raw):
    return {"layers.json": ps.canonical(ps.inventory(raw, panel["sha"])),
            "layout.json": ps.canonical(composition(panel))}


def collection(library, ids):
    """Write one PSD per member and one exact native file per SHA, never collapse equal-source instances."""
    if not 1 <= len(ids) <= 64 or len(ids) != len(set(ids)):
        raise ValueError("请选择 1 至 64 个不同面板")
    root = library.roots["splits"]
    root.mkdir(parents=True, exist_ok=True)
    path = root / ("Panels-" + uid() + ".zip")
    members, materials, seen = [], {}, {}
    try:
        with ZipFile(path, "x") as archive:
            for index, key in enumerate(ids, 1):
                panel = panels.get(library, key)
                if panel["state"] in panels.ACTIVE:
                    raise ValueError("请等待本步结束后再打包")
                source = panels.source_bytes(library, panel)
                raw = toolkit.document_bytes(library, panel)
                suffix = ".psb" if panel["ext"] == "psb" else ".psd"
                filename = f"{index:03}-{key}{suffix}"
                baseline = ps.inventory(raw, panel["sha"], key)
                layout = composition(panel, "materials", shared=True)
                part_map = {part["id"]: part for part in panel["parts"]}
                instances = []
                for row in layout["components"]:
                    if row["kind"] != "provider_image":
                        continue
                    sha = row["sha256"]
                    part = part_map[row["partId"]]
                    data = panels.asset_bytes(library, part["id"])
                    if sha != ps.digest(data):
                        raise ValueError("组件已改变")
                    if sha not in materials:
                        materials[sha] = dict(file=row["url"], sha256=sha, size=part["native"])
                        archive.writestr(row["url"], data)
                    instances.append(row)
                if panel["sha"] not in seen:
                    seen[panel["sha"]] = "sources/" + panel["sha"] + "." + panel["ext"]
                    archive.writestr(seen[panel["sha"]], source)
                archive.writestr(filename, raw)
                archive.writestr(key+"/layers.json", ps.canonical(baseline))
                archive.writestr(key+"/layout.json", ps.canonical(layout))
                pending = [p["id"] for p in layout["pendingProviderComponents"]]
                status = "partial" if layout["partial"] else "saved_document_only" if panel["document"] else "complete"
                if not instances:
                    status = "source_only"
                members.append(dict(memberId=key, sourceSha256=panel["sha"], source=seen[panel["sha"]],
                                    file=filename, psdSha256=baseline["documentSha256"], canvas=baseline["canvas"],
                                    layoutSha256=layout["layoutSha256"], layout=key+"/layout.json", layers=key+"/layers.json",
                                    splitStatus=status, expectedComponents=layout["expectedCount"],
                                    completedComponents=layout["completedCount"], pendingComponents=pending, instances=instances))
                if panels.get(library, key)["revision"] != panel["revision"]:
                    raise ValueError("打包时布局已改变")
            manifest = dict(schemaVersion=1, splitMode="collection" if len(ids)>1 else "ordinary",
                            memberCount=len(members), uniqueOriginalCount=len(seen), members=members,
                            materialCount=len(materials), materials=list(materials.values()),
                            instanceCount=sum(len(m["instances"]) for m in members))
            archive.writestr("collection.json", ps.canonical(manifest))
        report = verify(path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return dict(path=str(path), **report)


def verify(path):
    """Read back content by member ID. Reject stale manifests, altered natives and shifted layer slots."""
    try:
        return _verify(path)
    except (BadZipFile, KeyError, IndexError, AttributeError, TypeError, RuntimeError, NotImplementedError) as error:
        raise ValueError("布局包无效或文件已损坏") from error


def _verify(path):
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names) or len(names)>66000 or any(
                f.file_size>ps.MAX_DOCUMENT or f.compress_size and f.file_size>f.compress_size*200
                for f in archive.infolist()):
            raise ValueError("文件清单或大小无效")
        def read(name):
            if not isinstance(name, str) or name not in names:
                raise ValueError("缺少交接文件")
            return archive.read(name)
        manifest = json.loads(read("collection.json"))
        members = manifest["members"]
        materials = {m["sha256"]: m for m in manifest["materials"]}
        if (manifest["schemaVersion"] != 1 or not 0 < len(members) <= 64 or len(members) != manifest["memberCount"]
                or len({m["memberId"] for m in members}) != len(members) or len(materials) != manifest["materialCount"]):
            raise ValueError("集合清单无效")
        for sha, material in materials.items():
            if material["file"] != "materials/"+sha+".png" or ps.digest(read(material["file"])) != sha:
                raise ValueError("素材 SHA-256 不一致")
        counts = defaultdict(int)
        used = set()
        total = 0
        for member in members:
            key = member["memberId"]
            sha = member["sourceSha256"]
            raw = read(member["file"])
            baseline = json.loads(read(member["layers"]))
            layout = json.loads(read(member["layout"]))
            actual_hash = ps.digest(ps.canonical({k:v for k,v in layout.items() if k not in ("layoutSha256","screenLayoutBaseSha256")}))
            if (ps.digest(read(member["source"])) != sha or layout["sourceSha256"] != sha or
                    layout["uiId"] != key or actual_hash != member["layoutSha256"] or layout["layoutSha256"] != actual_hash or
                    layout["screenLayoutBaseSha256"] != actual_hash or ps.digest(raw) != member["psdSha256"] or
                    baseline != ps.inventory(raw, sha, key) or baseline["canvas"] != member["canvas"] or
                    baseline["canvas"] != [layout["canvas"]["width"], layout["canvas"]["height"]]):
                raise ValueError("原图、布局或 PSD 基线不一致")
            slots = {row["id"]:row for row in baseline["layers"]}
            for node in [*layout["components"], *layout["pendingProviderComponents"]]:
                slot = slots.get(node["id"])
                if slot is None or slot["parentId"] != node["parentId"] or (
                        node["kind"] != "group" and slot["bounds"] != node.get("frame",node["bounds"])):
                    raise ValueError("图层坐标或父级不一致")
                if node["kind"] == "provider_image" and node in layout["components"]:
                    asset = materials.get(node["sha256"])
                    if (not asset or asset["file"] != node["url"] or
                            asset["size"] != [node["sourceWidth"], node["sourceHeight"]]):
                        raise ValueError("组件原件缺失")
                    used.add(node["sha256"])
            instances = [n for n in layout["components"] if n["kind"] == "provider_image"]
            if member["instances"] != instances or member["pendingComponents"] != [n["id"] for n in layout["pendingProviderComponents"]]:
                raise ValueError("实例或待生成清单已改变")
            completed = len(instances)
            expected = completed + len(member["pendingComponents"])
            status = ("source_only" if not completed else "partial" if layout["partial"] else
                      "saved_document_only" if member["source"] == "sources/"+sha+".psd" or
                      member["source"] == "sources/"+sha+".psb" else "complete")
            if (member["splitStatus"] != status or member["completedComponents"] != completed or
                    layout["completedCount"] != completed or layout["effectiveCompletedCount"] != completed or
                    member["expectedComponents"] != expected or layout["expectedCount"] != expected or
                    layout["fullScreenAccepted"] is not False):
                raise ValueError("拆图完成状态不一致")
            total += completed
            counts[status] += 1
        if (total != manifest["instanceCount"] or used != materials.keys() or
                len(materials) != len(manifest["materials"]) or
                len({m["sourceSha256"] for m in members}) != manifest["uniqueOriginalCount"] or
                manifest["splitMode"] != ("ordinary" if len(members)==1 else "collection")):
            raise ValueError("集合素材数量或实例数量不正确")
        return dict(members=len(members), materials=len(materials), instances=manifest["instanceCount"], coverage=dict(counts))
