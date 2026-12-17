"""Loopback-only HTTP interface. Requests operate on IDs and uploaded bytes."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import mimetypes
import re
import sqlite3
from threading import Semaphore
from urllib.parse import parse_qs, urlsplit

from PIL import Image

from . import atlases, gallery, generation, layers, panels, photoshop, reviews, splitting, toolkit
from .codex_panel import Codex
from .library import MAX_BYTES, ROOT, original

STATIC = {
    "/": "index.html", "/panels": "index.html", "/mark.svg": "mark.svg",
    "/common.js": "common.js", "/app.js": "app.js", "/gallery.js": "gallery.js", "/panels.js": "panels.js",
    "/app.css": "app.css", "/panels.css": "panels.css",
}


class Server(ThreadingHTTPServer):
    # A grid can open many loopback connections before the accept loop runs.
    # Queue the burst while image_slots continues to limit concurrent decoding.
    request_queue_size = 128

    def __init__(self, library, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.library = library
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.renderer = Codex(library.cache, library=library)
        self.panel_worker = ThreadPoolExecutor(max_workers=1)
        self.image_slots = Semaphore(2)
        self.export_slot = Semaphore(1)

    def server_close(self):
        super().server_close()
        self.worker.shutdown(wait=True)
        self.panel_worker.shutdown(wait=True)


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, format, *args):
        # Queries can contain private filenames.
        return

    def send_bytes(self, content, media_type, status=200, filename=None):
        self.send_response(status)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Content-Type", media_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(content)

    def json(self, value, status=200):
        self.send_bytes(json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8", status)

    def dispatch(self):
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        if host not in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}") or (
                origin and origin != f"http://{host}") or (self.command == "POST" and self.headers.get("X-Studio") != "1"):
            return self.json({"error": "仅允许本机同源操作"}, 403)
        self.library = self.server.library
        url = urlsplit(self.path)
        try:
            if self.command == "GET" and url.path in STATIC:
                path = ROOT / "web" / STATIC[url.path]
                return self.send_bytes(path.read_bytes(), mimetypes.guess_type(path)[0] or "application/octet-stream")
            route = re.fullmatch(r"/api/([a-z]+)(?:/([0-9a-f]{12}))?", url.path)
            if not route:
                return self.json({"error": "地址无效"}, 404)
            action, key = route.groups()
            if self.command == "GET":
                if action == "input":
                    image = parse_qs(url.query, max_num_fields=1)["image"][0]
                    with self.server.image_slots:
                        return self.thumbnail(self.library.execute(action, key, {"image": image}, web=True))
                return self.get_resource(action, key)
            length = int(self.headers.get("Content-Length", "-1"))
            maximum = photoshop.MAX_DOCUMENT if action == "panel" else MAX_BYTES if action in ("upload", "finish", "layer") else 128 * 1024
            if not 0 <= length <= maximum:
                return self.json({"error": "请求过大或缺少长度"}, 413)
            data = self.rfile.read(length)
            if len(data) != length:
                raise ValueError("未收到完整数据")
            if action == "layer":
                query = parse_qs(url.query, max_num_fields=5)
                request = dict(sourceSha256=query["source"][0], revision=int(query["revision"][0]))
                center = (int(query["x"][0]), int(query["y"][0])) if "x" in query or "y" in query else None
                with self.server.image_slots:
                    panel = panels.get(self.library, key)
                    panels.source_bytes(self.library, panel)
                    return self.json(layers.add_png(self.library, panel, request, query["name"][0], data, center=center))
            if action == "panel":
                name = parse_qs(url.query, max_num_fields=4).get("name", ["UI"])[0]
                with self.server.image_slots:
                    return self.json(panels.add(self.library, data, name))
            if action in ("upload", "finish"):
                name = parse_qs(url.query, max_num_fields=4).get("name", ["image"])[0]
                with self.server.image_slots:
                    return self.json(self.library.execute(action, key, dict(data=data, name=name), web=True))
            body = json.loads(data)
            if not isinstance(body, dict):
                raise ValueError("无效参数")
            return self.json(self.change(action, key, body))
        except FileNotFoundError:
            self.json({"error": "文件不存在，可能已清理"}, 404)
        except (LookupError, ValueError, TypeError, sqlite3.ProgrammingError) as error:
            self.json({"error": str(error) if type(error) in (LookupError, ValueError) else "请检查请求参数"}, 400)
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except (OSError, sqlite3.Error):
            self.json({"error": "读写失败，请检查存储空间、权限和文件状态"}, 500)

    do_GET = do_POST = dispatch

    def thumbnail(self, data, edge=420, *, document=False):
        image = photoshop.reference_image(data) if document else original(data)[0]
        image.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        stream = BytesIO()
        image.save(stream, "PNG")
        return self.send_bytes(stream.getvalue(), "image/png")

    def get_resource(self, action, key):
        library = self.library
        match action:
            case "panels":
                return self.json(dict(panels=panels.listing(library), codex=bool(self.server.renderer.executable)))
            case "atlas":
                return self.json(atlases.describe(library, key))
            case "panelhistory":
                return self.json(reviews.history(library, key))
            case "panel":
                panel = panels.get(library, key)
                return self.json(dict(panel, assemblyOrder=layers.assembly_order(panel)))
            case "source" | "panelthumb":
                panel = panels.source_record(library, key)
                if action == "panelthumb":
                    with self.server.image_slots:
                        return self.thumbnail(panels.source_bytes(library, panel), edge=144, document=layers.is_document(panel))
                if layers.is_document(panel):
                    with self.server.image_slots:
                        return self.send_bytes(photoshop.reference(panels.source_bytes(library, panel)), "image/png")
                content_type = "image/" + ("jpeg" if panel["ext"] == "jpg" else panel["ext"])
                return self.send_bytes(panels.source_bytes(library, panel), content_type)
            case "part":
                return self.send_bytes(panels.asset_bytes(library, key), "image/png")
            case "partthumb":
                with self.server.image_slots:
                    return self.thumbnail(panels.asset_bytes(library, key), edge=256)
            case "previewlayer":
                with self.server.image_slots:
                    return self.send_bytes(toolkit.preview_layer(library, key), "image/png")
            case "psd":
                with self.server.export_slot:
                    raw = toolkit.photoshop(library, key)
                    ext = "psb" if raw[4:6] == b"\x00\x02" else "psd"
                    return self.send_bytes(raw, "image/vnd.adobe.photoshop", filename=f"UI-{key}.{ext}")
            case "toolkit":
                with self.server.export_slot:
                    return self.send_bytes(toolkit.bundle(library, key), "application/zip", filename=f"UI-{key}.zip")
            case "styles" | "gallery":
                paths = {k: str(v) for k, v in library.roots.items()}
                data = library.execute(action, web=True) if action == "gallery" else dict(styles=library.listing(), agentLimit=generation.AGENT_LIMIT)
                return self.json(dict(data, local=bool(library.sd_port), paths=paths, cacheOverride=library.cache_override))
            case "style" | "results" | "job":
                return self.json(library.execute(action, key, web=True))
            case "file" | "thumb":
                with self.server.image_slots:
                    item = library.image(key)
                    data = library.read(item)
                    if action == "file":
                        return self.send_bytes(data, "image/" + ("jpeg" if item["ext"] == "jpg" else item["ext"]))
                    return self.thumbnail(data)
            case "zip":
                path = splitting.archive_path(library, key)
                return self.send_bytes(path.read_bytes(), "application/zip", filename=path.name)
            case _:
                return self.json({"error": "地址无效"}, 404)

    def change(self, action, key, body):
        if action == "layout":
            panel = panels.get(self.library, key)
            panels.source_bytes(self.library, panel)
            return layers.save(self.library, panel, body)
        library = self.library
        match action:
            case "handoff":
                with self.server.export_slot:
                    return toolkit.handoff(library, key)
            case "fromimage":
                return panels.from_image(library, key)
            case "startpanel":
                if body.get("sendToCodex") is not True:
                    raise ValueError("请明确选择使用 Codex 拆图")
                token = panels.claim(library, key, resume=body.get("resume") is True)
                task = self.server.panel_worker.submit(panels.process, library, key, token, self.server.renderer)
                task.add_done_callback(lambda done: done.exception())
                return {"id": key}
            case "atlas":
                return atlases.change(library, key, body)
            case "pausepanel":
                return panels.pause(library, key)
            case "deletepanel":
                from .panel_cleanup import delete_panel
                with self.server.export_slot:
                    return delete_panel(library, key, body)
            case _:
                result = gallery.change(library, action, key, body)
                if action == "generate" and body.get("engine", "agent") != "agent":
                    task = self.server.worker.submit(generation.run, library, result["id"])
                    task.add_done_callback(lambda done: done.exception())
                return result


def serve(library, port):
    with Server(library, port) as server:
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
