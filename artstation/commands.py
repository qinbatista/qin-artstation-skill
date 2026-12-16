"""Portable style CLI. Hosts select a library and the engines they support."""
from pathlib import Path

from .library import MAX_BYTES


ACTIONS = ("gallery", "list", "style", "show", "create", "update", "add", "upload",
           "style-inputs", "style-prompt", "generate", "recipe", "results", "job",
           "step", "retry", "finish", "promote", "file", "cancel")


def register(sub, engines=("agent",)):
    for action in ACTIONS:
        command = sub.add_parser(action)
        if action not in ("gallery", "list", "create"):
            command.add_argument("id")
        if action == "create":
            command.add_argument("name")
            command.add_argument("--notes", default="")
        if action in ("style-prompt", "update"):
            command.add_argument("--revision", required=True, type=int)
        if action == "style-prompt":
            command.add_argument("--basis", required=True)
            command.add_argument("--text", required=True)
        if action == "update":
            for field in ("name", "notes", "comment"):
                command.add_argument("--" + field)
            for field in ("enable", "disable"):
                command.add_argument("--" + field, action="append")
        if action == "add":
            command.add_argument("files", type=Path, nargs="+")
        if action == "generate":
            command.add_argument("prompt")
            command.add_argument("--engine", choices=engines, default="agent")
            command.add_argument("--reference", "--ref", action="append", dest="selected",
                                 help="Select an active original by ID. Repeat to choose the order.")
            command.add_argument("--request", help="Original user request before refinement")
            target = command.add_mutually_exclusive_group()
            target.add_argument("--edit", help="Active reference image ID to revise")
            target.add_argument("--source", type=Path, help="Edit original for this job only")
        if action == "step":
            command.add_argument("name")
            command.add_argument("--detail", default="")
            command.add_argument("--prompt", default="")
        if action in ("upload", "retry", "finish"):
            command.add_argument("file", type=Path)
        if action in ("retry", "finish"):
            sent = command.add_mutually_exclusive_group(required=True)
            sent.add_argument("--used-prepared", action="store_true", help="Confirm the current handoff was used verbatim")
            sent.add_argument("--sent-prompt", help="Exact prompt sent if different from the handoff")
            command.add_argument("--round", dest="number", type=int, required=action == "retry")
            command.add_argument("--check", required=True, help="Observed visual checks")
            command.add_argument("--check-prompt", default="", help="Exact validation prompt, if used")
            if action == "retry":
                command.add_argument("--next-prompt", required=True, help="Complete revised prompt to use next")
        if action == "promote":
            command.add_argument("--replace", action="store_true", help="Deactivate the edited reference after approval")


def _read(path):
    with path.expanduser().open("rb") as source:
        data = source.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("图片超过 32 MB")
    return data


def run(library, action, arguments):
    """Resolve local paths only here. The library and HTTP routes take bytes."""
    body = {k: v for k, v in arguments.items() if v is not None}
    key = body.pop("id", None)
    if action == "add":
        return [library.execute("upload", key, dict(data=_read(path), name=path.name)) for path in body["files"]]
    if "file" in body:
        path = body.pop("file")
        body.update(name=path.name, data=_read(path))
    if "source" in body:
        path = body["source"]
        body["source"] = (path.name, _read(path))
    result = library.execute(action, key, body)
    if action == "finish":
        record = library.execute("job", key)
        return dict(result, path=str(library.path(result)), job=key, state=record["state"],
                    result=record["result"], steps=record["steps"], rounds=record["rounds"])
    return result
