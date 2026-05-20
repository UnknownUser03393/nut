from __future__ import annotations

import asyncio
import contextlib
import importlib
import importlib.util
import inspect
import json
import mimetypes
from pathlib import Path
from threading import RLock
from typing import Any, Callable
from urllib.parse import unquote

from nut.ntlink.Router import ASGIWebSocketHandler, Message, Receive, Router, Scope, Send, UserHandler


class NutASGIApp:
    def __init__(
        self,
        page: Any | None = None,
        callbacks: dict[str, Callable[..., Any]] | None = None,
        static_dir: str | Path = "dist",
        router: Router | None = None,
        hotswap_factory: Callable[[], Any] | None = None,
        hotswap_output_file: str | Path = "dist/index.html",
        hotswap_interval: float = 1.0,
    ):
        self._lock = RLock()
        self.static_dir = Path(static_dir).resolve()
        self.callbacks = callbacks if callbacks is not None else getattr(page, "callbacks", {})
        self.router = router or Router()
        self._install_runtime_routes(self.router)
        self._hotswap_factory = hotswap_factory
        self._hotswap_output_file = Path(hotswap_output_file)
        self._hotswap_interval = hotswap_interval
        self._hotswap_source_mtime = source_mtime(hotswap_factory)
        self._hotswap_task: asyncio.Task[None] | None = None

    def _install_runtime_routes(self, router: Router) -> None:
        router.add_websocket("/nut/ws", self.handle_callback_websocket)
        router.add_http_fallback(self.handle_static_http)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope.get("type")
        if scope_type in {"http", "websocket"}:
            with self._lock:
                router = self.router
            handled = await router.dispatch(scope, receive, send)
            if not handled:
                await self.handle_not_found(scope, send)
            return
        if scope_type == "lifespan":
            await self.handle_lifespan(receive, send)
            return
        raise RuntimeError(f"Unsupported ASGI scope type: {scope_type}")

    async def handle_static_http(self, scope: Scope, receive: Receive, send: Send) -> None:
        method = scope.get("method", "GET")
        if method not in {"GET", "HEAD"}:
            await self.send_response(send, 405, b"Method Not Allowed", content_type="text/plain; charset=utf-8")
            return

        file_path = self.resolve_static_path(scope.get("path", "/"))
        if file_path is None or not file_path.is_file():
            await self.send_response(send, 404, b"Not Found", content_type="text/plain; charset=utf-8")
            return

        body = b"" if method == "HEAD" else file_path.read_bytes()
        content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        await self.send_response(send, 200, body, content_type=content_type)

    async def handle_callback_websocket(self, scope: Scope, receive: Receive, send: Send) -> None:
        connected = False
        while True:
            message = await receive()
            message_type = message.get("type")
            if message_type == "websocket.connect":
                connected = True
                await send({"type": "websocket.accept"})
                continue
            if message_type == "websocket.disconnect":
                return
            if message_type != "websocket.receive":
                continue
            if not connected:
                await send({"type": "websocket.close", "code": 1002})
                return
            await self.dispatch_websocket_message(message, send)

    async def handle_not_found(self, scope: Scope, send: Send) -> None:
        if scope.get("type") == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await self.send_response(send, 404, b"Not Found", content_type="text/plain; charset=utf-8")

    async def dispatch_websocket_message(self, message: Message, send: Send) -> None:
        try:
            payload = decode_websocket_json(message)
        except ValueError as exc:
            await self.send_websocket_json(send, {"ok": False, "error": str(exc)})
            return

        callback_id = payload.get("callback")
        if not isinstance(callback_id, str):
            await self.send_websocket_json(send, {"ok": False, "error": "Expected string callback id."})
            return
        with self._lock:
            callback = self.callbacks.get(callback_id)
        if callback is None:
            await self.send_websocket_json(send, {"ok": False, "error": f"Unknown callback: {callback_id}"})
            return

        await invoke_callback(callback, payload.get("event", {}))
        await self.send_websocket_json(send, {"ok": True, "callback": callback_id})

    async def handle_lifespan(self, receive: Receive, send: Send) -> None:
        while True:
            message = await receive()
            message_type = message.get("type")
            if message_type == "lifespan.startup":
                if self._hotswap_factory is not None and self._hotswap_task is None:
                    self._hotswap_task = asyncio.create_task(self.watch_hotswap())
                await send({"type": "lifespan.startup.complete"})
            elif message_type == "lifespan.shutdown":
                if self._hotswap_task is not None:
                    self._hotswap_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await self._hotswap_task
                    self._hotswap_task = None
                await send({"type": "lifespan.shutdown.complete"})
                return

    def resolve_static_path(self, request_path: str) -> Path | None:
        path = unquote(request_path.split("?", 1)[0])
        if path == "/":
            path = "/index.html"
        relative = path.lstrip("/")
        with self._lock:
            static_dir = self.static_dir
        candidate = (static_dir / relative).resolve()
        try:
            candidate.relative_to(static_dir)
        except ValueError:
            return None
        return candidate

    @staticmethod
    async def send_response(send: Send, status: int, body: bytes, content_type: str) -> None:
        headers = [
            (b"content-type", content_type.encode("ascii")),
            (b"content-length", str(len(body)).encode("ascii")),
        ]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    async def send_websocket_json(send: Send, payload: dict[str, Any]) -> None:
        await send({"type": "websocket.send", "text": json.dumps(payload)})

    def route(self, method: str, path: str, handler: UserHandler | None = None) -> Any:
        return self.router.route(method, path, handler)

    def get(self, path: str, handler: UserHandler | None = None) -> Any:
        return self.router.get(path, handler)

    def head(self, path: str, handler: UserHandler | None = None) -> Any:
        return self.router.head(path, handler)

    def post(self, path: str, handler: UserHandler | None = None) -> Any:
        return self.router.post(path, handler)

    def put(self, path: str, handler: UserHandler | None = None) -> Any:
        return self.router.put(path, handler)

    def patch(self, path: str, handler: UserHandler | None = None) -> Any:
        return self.router.patch(path, handler)

    def delete(self, path: str, handler: UserHandler | None = None) -> Any:
        return self.router.delete(path, handler)

    def websocket(self, path: str, handler: ASGIWebSocketHandler | None = None) -> Any:
        return self.router.websocket(path, handler)

    def prefix(self, path: str) -> Any:
        return self.router.prefix(path)

    def hotswap(
        self,
        page: Any | None = None,
        callbacks: dict[str, Callable[..., Any]] | None = None,
        static_dir: str | Path | None = None,
        router: Router | None = None,
        output_file: str | Path | None = None,
    ) -> None:
        if page is not None and output_file is not None:
            build = page.build(output_file)
            static_dir = build.html.parent

        next_callbacks = callbacks if callbacks is not None else getattr(page, "callbacks", None)
        with self._lock:
            if static_dir is not None:
                self.static_dir = Path(static_dir).resolve()
            if next_callbacks is not None:
                self.callbacks = next_callbacks
            if router is not None:
                self.router = router
                self._install_runtime_routes(self.router)
        if page is not None and output_file is not None and hasattr(page, "close"):
            page.close()

    async def watch_hotswap(self) -> None:
        if self._hotswap_factory is None:
            return
        while True:
            await asyncio.sleep(self._hotswap_interval)
            next_mtime = source_mtime(self._hotswap_factory)
            if next_mtime == self._hotswap_source_mtime:
                continue
            factory = reload_factory(self._hotswap_factory)
            page = factory()
            self._hotswap_factory = factory
            self._hotswap_source_mtime = source_mtime(factory)
            self.hotswap(page=page, output_file=self._hotswap_output_file)

    def run(
        self,
        host: str = "127.0.0.1",
        port: int = 8000,
        reload: bool = False,
        log_level: str = "info",
    ) -> None:
        import uvicorn

        uvicorn.run(self, host=host, port=port, reload=reload, log_level=log_level)


def create_app(
    page: Any | None = None,
    callbacks: dict[str, Callable[..., Any]] | None = None,
    static_dir: str | Path = "dist",
    router: Router | None = None,
    hotswap_factory: Callable[[], Any] | None = None,
    hotswap_output_file: str | Path = "dist/index.html",
    hotswap_interval: float = 1.0,
) -> NutASGIApp:
    return NutASGIApp(
        page=page,
        callbacks=callbacks,
        static_dir=static_dir,
        router=router,
        hotswap_factory=hotswap_factory,
        hotswap_output_file=hotswap_output_file,
        hotswap_interval=hotswap_interval,
    )


def decode_websocket_json(message: Message) -> dict[str, Any]:
    raw = message.get("text")
    if raw is None and message.get("bytes") is not None:
        raw = message["bytes"].decode("utf-8")
    if not isinstance(raw, str):
        raise ValueError("Expected WebSocket text JSON payload.")
    decoded = json.loads(raw)
    if not isinstance(decoded, dict):
        raise ValueError("Expected WebSocket JSON object.")
    return decoded


async def invoke_callback(callback: Callable[..., Any], event: dict[str, Any]) -> Any:
    signature = inspect.signature(callback)
    result = callback(event) if signature.parameters else callback()
    if inspect.isawaitable(result):
        return await result
    return result


def reload_factory(factory: Callable[[], Any]) -> Callable[[], Any]:
    module_name = getattr(factory, "__module__", None)
    function_name = getattr(factory, "__name__", None)
    if not module_name or not function_name:
        return factory
    if module_name == "__main__":
        return reload_script_factory(factory, function_name)
    module = importlib.import_module(module_name)
    importlib.invalidate_caches()
    module = importlib.reload(module)
    reloaded = getattr(module, function_name, factory)
    return reloaded if callable(reloaded) else factory


def reload_script_factory(factory: Callable[[], Any], function_name: str) -> Callable[[], Any]:
    source_file = inspect.getsourcefile(factory)
    if source_file is None:
        return factory
    spec = importlib.util.spec_from_file_location("_nut_hotswap_user_module", source_file)
    if spec is None or spec.loader is None:
        return factory
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    reloaded = getattr(module, function_name, factory)
    return reloaded if callable(reloaded) else factory


def source_mtime(factory: Callable[[], Any] | None) -> float | None:
    if factory is None:
        return None
    source_file = inspect.getsourcefile(factory)
    if source_file is None:
        return None
    try:
        return Path(source_file).stat().st_mtime
    except OSError:
        return None
