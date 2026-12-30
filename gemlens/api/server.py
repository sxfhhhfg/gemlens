"""Web 取证分析台后端（只依赖 Python 标准库）。

为什么不用 FastAPI/Flask：这套工具要能在产线 EAP 机器上离线跑，装不了三方包。
``http.server`` 足够服务一个单页应用，而且部署成本为零——``python -m gemlens serve``
之后就能给设备工程师看了。
"""

from __future__ import annotations

import json
import mimetypes
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from .. import __version__
from ..forensics import Capture, analyze, render_markdown
from ..gem.scenario import SCENARIOS, list_scenarios, run_scenario

__all__ = ["AnalysisCache", "serve"]

WEB_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")


class AnalysisCache:
    """剧本 → 分析结果。首次访问时现场采集（约 5~10s），之后走内存缓存。"""

    def __init__(self) -> None:
        self._data: dict[str, dict[str, Any]] = {}
        self._captures: dict[str, str] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def _lock_for(self, key: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def get(self, key: str) -> dict[str, Any]:
        if key not in SCENARIOS:
            raise KeyError(key)
        with self._lock_for(key):
            if key in self._data:
                return self._data[key]
            recorder = run_scenario(key)
            capture = Capture.from_recorder(recorder)
            analysis = analyze(capture)
            self._data[key] = analysis
            self._captures[key] = capture.to_jsonl()
            return analysis

    def capture_jsonl(self, key: str) -> str:
        self.get(key)
        return self._captures[key]

    def report(self, key: str) -> str:
        return render_markdown(self.get(key))


class Handler(BaseHTTPRequestHandler):
    server_version = f"GemLens/{__version__}"
    cache: AnalysisCache

    # ------------------------------------------------------------------ 路由
    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        try:
            if path == "/":
                self._serve_file(os.path.join(WEB_ROOT, "index.html"), "text/html; charset=utf-8")
            elif path.startswith("/assets/"):
                name = os.path.basename(path)
                content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
                if content_type.startswith("text/") or content_type == "application/javascript":
                    content_type += "; charset=utf-8"
                self._serve_file(os.path.join(WEB_ROOT, name), content_type)
            elif path == "/api/scenarios":
                self._json({"version": __version__, "scenarios": list_scenarios()})
            elif path == "/api/analysis":
                key = (query.get("scenario") or ["baseline"])[0]
                self._json(self.cache.get(key))
            elif path == "/api/report":
                key = (query.get("scenario") or ["baseline"])[0]
                body = self.cache.report(key).encode("utf-8")
                self._send(200, body, "text/markdown; charset=utf-8", filename=f"gemlens-{key}.md")
            elif path == "/api/capture":
                key = (query.get("scenario") or ["baseline"])[0]
                body = self.cache.capture_jsonl(key).encode("utf-8")
                self._send(200, body, "application/x-ndjson; charset=utf-8", filename=f"gemlens-{key}.jsonl")
            elif path == "/api/health":
                self._json({"status": "ok", "version": __version__})
            else:
                self._send(404, b'{"error":"not found"}', "application/json")
        except KeyError as exc:
            self._json({"error": f"未知剧本 {exc.args[0]}"}, status=404)
        except BrokenPipeError:
            pass
        except Exception as exc:  # noqa: BLE001 - 单次请求失败不应拖垮服务
            self._json({"error": f"{type(exc).__name__}: {exc}"}, status=500)

    # ------------------------------------------------------------------ 响应
    def _json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _serve_file(self, path: str, content_type: str) -> None:
        if not os.path.isfile(path):
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        with open(path, "rb") as handle:
            self._send(200, handle.read(), content_type)

    def _send(self, status: int, body: bytes, content_type: str, filename: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args: Any) -> None:  # 默认日志太吵
        if os.environ.get("GEMLENS_HTTP_LOG"):
            super().log_message(fmt, *args)


def serve(host: str = "127.0.0.1", port: int = 8770, preload: str | None = None) -> None:
    Handler.cache = AnalysisCache()
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    url = f"http://{host}:{httpd.server_address[1]}/"
    print(f"GemLens {__version__} 取证分析台已启动：{url}")
    print(f"剧本：{', '.join(SCENARIOS)}")
    print("Ctrl+C 停止")
    if preload:
        for key in [item.strip() for item in preload.split(",") if item.strip()]:
            print(f"预生成 {key} ...", flush=True)
            try:
                Handler.cache.get(key)
                print(f"  {key} 就绪", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"  {key} 失败：{exc}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        httpd.server_close()
