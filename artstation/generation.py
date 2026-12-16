"""Prepare reference-bound jobs, then collect an agent file or run a local renderer."""
from base64 import b64decode, b64encode
from hashlib import sha256
from http.client import HTTPConnection
from io import BytesIO
import json
import time

from PIL import Image, ImageOps

from .library import MAX_BYTES, clean, one, original, uid


AGENT_LIMIT = 5


def agent_references(snapshot, selected=None):
    refs = snapshot["references"]
    active = {ref["id"]: ref for ref in refs}
    edit = snapshot.get("edit")
    if selected is None:
        selected = ([edit] if edit else []) + [key for key in active if key != edit]
        selected = selected[:AGENT_LIMIT]
    if (not isinstance(selected, list) or len(selected) > AGENT_LIMIT or (refs and not selected)
            or any(not isinstance(key, str) or key not in active for key in selected)
            or len(set(selected)) != len(selected) or (edit and edit not in selected)):
        raise ValueError("请选择最多 5 张本画风已启用的参考图，修订时须包含原图")
    if edit:
        selected = [edit] + [key for key in selected if key != edit]
    if len(selected) < len(active):
        snapshot["activeReferences"] = refs
    snapshot["references"] = [active[key] for key in selected]


def prepare(library, style, prompt, engine="agent", edit=None, selected=None):
    if engine not in ("agent", "pattern", "local"):
        raise ValueError("未知生成方式")
    if engine == "local" and not library.sd_port:
        raise ValueError("请在本机配置 sd_port 后重启")
    prompt = clean(prompt, 3000, True)
    job = uid()
    with library.connect(True) as db:
        snapshot = one(db, "SELECT * FROM styles WHERE id=?", (style,))
        refs = db.execute("""SELECT id,sha FROM images WHERE style=? AND kind='reference' AND active=1 ORDER BY rowid""", (style,))
        snapshot["references"] = [dict(row) for row in refs]
        if edit is not None:
            if engine == "pattern" or not any(ref["id"] == edit for ref in snapshot["references"]):
                raise ValueError("请选中本集合已启用的参考图进行修订")
            snapshot["edit"] = edit
        if engine == "agent":
            agent_references(snapshot, selected)
        elif selected is not None:
            raise ValueError("本次选图仅用于 Codex 任务")
        if engine == "pattern" and not snapshot["references"]:
            raise ValueError("请先添加至少一张参考图")
        db.execute("INSERT INTO jobs(id,style,engine,prompt,snapshot,state,created) VALUES(?,?,?,?,?,?,?)",
                   (job, style, engine, prompt, json.dumps(snapshot, ensure_ascii=False),
                    "pending" if engine == "agent" else "running", int(time.time())))
    return job


def recipe(library, job):
    with library.connect() as db:
        record = one(db, "SELECT * FROM jobs WHERE id=?", (job,))
        record["snapshot"] = json.loads(record["snapshot"])
        for ref in record["snapshot"]["references"]:
            item = one(db, "SELECT * FROM images WHERE id=? AND style=? AND sha=?", (ref["id"], record["style"], ref["sha"]))
            library.read(item)
            ref["path"] = str(library.path(item))
    return record


def cancel(library, job):
    with library.connect(True) as db:
        changed = db.execute("UPDATE jobs SET state='cancelled' WHERE id=? AND state IN ('pending','failed','running')", (job,))
        if not changed.rowcount:
            raise ValueError("任务已结束")
    return {"id": job, "state": "cancelled"}


def reference_sheet(library, snapshot):
    import numpy as np
    refs = snapshot["references"]
    if snapshot.get("edit"):
        source, extension = original(library.read(library.image(snapshot["edit"])))
        source.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        return source
    side = int(np.ceil(np.sqrt(len(refs))))
    cell = max(1, 1024 // side)
    sheet = Image.new("RGB", (cell * side, cell * side), "#ededed")
    for index, ref in enumerate(refs):
        item = library.image(ref["id"])
        source, extension = original(library.read(item))
        thumb = ImageOps.fit(source, (cell, cell), method=Image.Resampling.LANCZOS)
        sheet.paste(thumb, (index % side * cell, index // side * cell), thumb)
    return sheet


def pattern(sheet, seed):
    import numpy as np
    """Fold sampled reference pixels into a mirrored rosette."""
    digest = sha256(seed.encode()).digest()
    y, x = np.mgrid[-512:512, -512:512].astype("float32") / 512
    radius = np.hypot(x, y)
    phase = np.arctan2(y, x) * (4 + digest[0] % 7)
    angle = np.arccos(np.cos(phase)) / np.pi
    wave = np.cos(np.pi * radius * (1 + digest[1] % 4) + angle * 1.3)
    u = (angle + digest[2] / 256 + radius * 0.35) % 1
    v = (wave * 0.5 + 0.5) * (sheet.height - 1)
    pixels = np.asarray(sheet)[v.astype(int), (u * (sheet.width - 1)).astype(int)]
    return Image.fromarray(pixels)


def diffuse(port, snapshot, prompt, sheet):
    body = {"prompt": "\n".join(filter(None, (prompt, snapshot["notes"]))),
            "width": 768, "height": 768, "batch_size": 1, "save_images": False}
    action = "txt2img"
    if sheet:
        stream = BytesIO()
        sheet.save(stream, "PNG")
        if snapshot.get("edit"):
            body.update(width=max(8, sheet.width // 8 * 8), height=max(8, sheet.height // 8 * 8))
        body.update(init_images=[b64encode(stream.getvalue()).decode()], denoising_strength=0.45 if snapshot.get("edit") else 0.78)
        action = "img2img"
    connection = HTTPConnection("127.0.0.1", port, timeout=300)
    try:
        connection.request("POST", "/sdapi/v1/" + action, json.dumps(body), {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"本地模型返回 HTTP {response.status}")
        payload = response.read(MAX_BYTES * 2)
        return b64decode(json.loads(payload)["images"][0].split(",")[-1], validate=True)
    finally:
        connection.close()


def run(library, job):
    try:
        record = recipe(library, job)
        if record["state"] != "running":
            return record
        snapshot = record["snapshot"]
        sheet = reference_sheet(library, snapshot) if snapshot["references"] else None
        if record["engine"] == "pattern":
            result = BytesIO()
            pattern(sheet, record["prompt"] + snapshot["notes"]).save(result, "PNG")
            data = result.getvalue()
        else:
            data = diffuse(library.sd_port, snapshot, record["prompt"], sheet)
        return library.add(record["style"], data, job, job=job)
    except Exception as exc:
        message = str(exc) if type(exc) is ValueError else "生成失败，请检查参考图或本机模型。重试前先确认是否已有结果。"
        with library.connect(True) as db:
            db.execute("UPDATE jobs SET state='failed',error=? WHERE id=? AND state='running'", (message, job))
        raise ValueError(message) from exc
