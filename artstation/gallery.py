"""Transport-independent actions for one style library."""
from . import generation


def access(db, action, key, body):
    """Classify operations for hosts with an external collection store."""
    if action in ("results", "job", "input", "recipe", "step", "retry", "finish", "cancel", "deleteresult"):
        return "local"
    if action == "file" and db.execute(
            "SELECT 1 FROM images WHERE id=? AND kind='generated'", (key,)).fetchone():
        return "local"
    if action == "update" and not any(field in body for field in ("name", "notes", "enable", "disable")):
        return "read"
    if action in ("sync", "create", "update", "style-prompt", "promote", "upload", "delete"):
        return "write"
    return "read"


def query(library, action, key=None):
    if action == "gallery":
        return {"styles": library.gallery(), "agentLimit": generation.AGENT_LIMIT,
                "jobHistory": True, "deleteResult": True}
    if action == "style":
        return library.show(key)
    if action == "results":
        return library.results(key)
    if action == "job":
        record = generation.history(library, key)
        snapshot = record["snapshot"]
        target = snapshot.get("source") or snapshot.get("edit")
        if target and record.get("output", {}).get("active"):
            digest = next((ref["sha"] for ref in snapshot["references"] if ref["id"] == target), None)
            if digest:
                record["versions"] = library.versions(record["style"], digest)
        return record
    raise LookupError("地址无效")


def change(library, action, key, body):
    if not isinstance(body, dict):
        raise ValueError("无效参数")
    if action == "create":
        return library.create(body["name"], body.get("notes", ""))
    if action == "update":
        return library.update(key, **body)
    if action == "delete":
        return library.delete(key, body["revision"])
    if action == "promote":
        return library.promote(key, replace=body.get("replace") is True)
    if action == "deleteresult":
        if body.get("confirm") is not True:
            raise ValueError("请先确认删除生成文件")
        return library.delete_result(key, body["job"])
    if action == "generate":
        engine = body.get("engine", "agent")
        job = generation.prepare(library, key, body["prompt"], engine,
                                 body.get("edit"), body.get("selected"), require_style=engine == "agent")
        return {"id": job}
    if action == "cancel":
        return generation.cancel(library, key)
    raise LookupError("地址无效")


def upload(library, action, key, data, name):
    if action not in ("upload", "finish"):
        raise LookupError("地址无效")
    if action == "finish":
        return generation.finish(library, key, data, name)
    return library.add(key, data, name)


def execute(library, action, key, body, *, web=False):
    """Common actions after the host has checked access and selected the library."""
    if action in ("gallery", "style", "results", "job"):
        return query(library, action, key)
    if action == "input":
        return generation.preview_input(library, key, body["image"])
    if action == "upload" or (web and action == "finish"):
        return upload(library, action, key, body["data"], body["name"])
    if web:
        return change(library, action, key, body)
    if action == "list":
        return library.listing()
    if action == "show":
        return library.show(key, paths=True)
    if action == "file":
        item = library.image(key)
        library.read(item)
        return library.path(item)
    if action == "style-inputs":
        return generation.style_inputs(library, key)
    if action == "style-prompt":
        return library.set_style_prompt(key, body["revision"], body["basis"], body["text"])
    if action == "recipe":
        return generation.recipe(library, key)
    if action == "step":
        return generation.step(library, key, **body)
    if action == "generate":
        engine = body.get("engine", "agent")
        options = {k: body.get(k) for k in ("edit", "selected", "source", "request")}
        if engine == "agent":
            return generation.agent_job(library, key, body["prompt"], **options)
        job = generation.prepare(library, key, body["prompt"], engine, **options)
        generation.run(library, job)
        return generation.recipe(library, job)
    if action in ("retry", "finish"):
        details = dict(used_prepared=body.get("used_prepared", False), sent_prompt=body.get("sent_prompt"),
                       check=body.get("check", ""), check_prompt=body.get("check_prompt", ""),
                       number=body.get("number"))
        if action == "retry":
            return generation.retry(library, key, body["data"], next_prompt=body["next_prompt"], **details)
        return generation.finish(library, key, body["data"], body["name"], **details)
    return change(library, action, key, body)
