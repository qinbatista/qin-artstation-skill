"""Transport-independent actions for one style library."""
from . import generation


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
