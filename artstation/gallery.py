"""Transport-independent actions for one style library."""
from . import generation


def query(library, action, key=None):
    if action == "gallery":
        return {"styles": library.gallery(), "agentLimit": generation.AGENT_LIMIT}
    if action == "style":
        return library.show(key)
    raise LookupError("地址无效")


def change(library, action, key, body):
    if not isinstance(body, dict):
        raise ValueError("无效参数")
    if action == "create":
        return library.create(body["name"], body.get("notes", ""))
    if action == "update":
        return library.update(key, **body)
    if action == "promote":
        return library.promote(key, replace=body.get("replace") is True)
    if action == "generate":
        job = generation.prepare(library, key, body["prompt"], body.get("engine", "agent"),
                                 body.get("edit"), body.get("selected"))
        return {"id": job}
    if action == "cancel":
        return generation.cancel(library, key)
    raise LookupError("地址无效")


def upload(library, action, key, data, name):
    if action not in ("upload", "finish"):
        raise LookupError("地址无效")
    job = key if action == "finish" else None
    style = generation.recipe(library, key)["style"] if job else key
    return library.add(style, data, name, job=job)
