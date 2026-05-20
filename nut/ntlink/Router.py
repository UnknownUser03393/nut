from __future__ import annotations

import inspect
import json
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Iterator
from urllib.parse import parse_qs


Scope = dict[str, Any]
Message = dict[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIHTTPHandler = Callable[[Scope, Receive, Send], Awaitable[None]]
ASGIWebSocketHandler = Callable[[Scope, Receive, Send], Awaitable[None]]
UserHandler = Callable[..., Any]


@dataclass(frozen=True)
class HTTPRoute:
    method: str
    path: str
    handler: ASGIHTTPHandler


@dataclass(frozen=True)
class WebSocketRoute:
    path: str
    handler: ASGIWebSocketHandler


class Request:
    def __init__(self, scope: Scope, receive: Receive):
        self.scope = scope
        self._receive = receive
        self._body: bytes | None = None
        self._page: Any | None = None

    @property
    def method(self) -> str:
        return str(self.scope.get("method", "GET")).upper()

    @property
    def path(self) -> str:
        return str(self.scope.get("path", "/"))

    @property
    def headers(self) -> dict[str, str]:
        pairs = self.scope.get("headers", [])
        return {
            raw_key.decode("latin-1").lower(): raw_value.decode("latin-1")
            for raw_key, raw_value in pairs
        }

    @property
    def query(self) -> dict[str, list[str]]:
        raw = self.scope.get("query_string", b"")
        text = raw.decode("latin-1") if isinstance(raw, bytes) else str(raw)
        return parse_qs(text, keep_blank_values=True)

    async def body(self) -> bytes:
        if self._body is not None:
            return self._body

        chunks: list[bytes] = []
        while True:
            message = await self._receive()
            if message.get("type") != "http.request":
                continue
            chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                break
        self._body = b"".join(chunks)
        return self._body

    async def text(self, encoding: str = "utf-8") -> str:
        return (await self.body()).decode(encoding)

    async def json(self) -> Any:
        try:
            return json.loads(await self.text())
        except json.JSONDecodeError as exc:
            raise HTTPError(400, f"Invalid JSON: {exc.msg}") from exc

    def begin_page(self, title: str = "nut route") -> Any:
        from nut.tailwind import PageFactory

        self.close_page()
        self._page = PageFactory(title)
        return self._page

    def page(self, title: str = "nut route") -> Any:
        return self.begin_page(title)

    @property
    def built_page(self) -> Any | None:
        return self._page

    def close_page(self) -> None:
        if self._page is not None and hasattr(self._page, "close"):
            self._page.close()


class HTTPError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class Response:
    def __init__(
        self,
        body: bytes | str = b"",
        status: int = 200,
        content_type: str = "text/plain; charset=utf-8",
        headers: dict[str, str] | None = None,
    ):
        self.status = status
        self.body = body.encode("utf-8") if isinstance(body, str) else body
        self.headers = headers or {}
        self.headers.setdefault("content-type", content_type)
        self.headers["content-length"] = str(len(self.body))

    @classmethod
    def text(cls, body: str, status: int = 200) -> "Response":
        return cls(body, status=status, content_type="text/plain; charset=utf-8")

    @classmethod
    def html(cls, body: str, status: int = 200) -> "Response":
        return cls(body, status=status, content_type="text/html; charset=utf-8")

    @classmethod
    def json(cls, body: Any, status: int = 200) -> "Response":
        return cls(
            json.dumps(body).encode("utf-8"),
            status=status,
            content_type="application/json; charset=utf-8",
        )

    async def send(self, scope: Scope, send: Send) -> None:
        headers = [
            (key.lower().encode("latin-1"), value.encode("latin-1"))
            for key, value in self.headers.items()
        ]
        await send({"type": "http.response.start", "status": self.status, "headers": headers})
        body = b"" if scope.get("method") == "HEAD" else self.body
        await send({"type": "http.response.body", "body": body})


class Router:
    def __init__(self) -> None:
        self._http_routes: dict[tuple[str, str], ASGIHTTPHandler] = {}
        self._websocket_routes: dict[str, ASGIWebSocketHandler] = {}
        self._http_fallback: ASGIHTTPHandler | None = None
        self._prefix_stack: list[str] = []

    def add_http(self, method: str, path: str, handler: ASGIHTTPHandler) -> None:
        self._http_routes[(method.upper(), self._route_path(path))] = handler

    def add_http_fallback(self, handler: ASGIHTTPHandler) -> None:
        self._http_fallback = handler

    def add_websocket(self, path: str, handler: ASGIWebSocketHandler) -> None:
        self._websocket_routes[self._route_path(path)] = handler

    def route(self, method: str, path: str, handler: UserHandler | None = None) -> Any:
        def decorator(func: UserHandler) -> UserHandler:
            self.add_http(method, path, wrap_http_handler(func))
            return func

        return decorator(handler) if handler is not None else decorator

    def get(self, path: str, handler: UserHandler | None = None) -> Any:
        return self.route("GET", path, handler)

    def head(self, path: str, handler: UserHandler | None = None) -> Any:
        return self.route("HEAD", path, handler)

    def post(self, path: str, handler: UserHandler | None = None) -> Any:
        return self.route("POST", path, handler)

    def put(self, path: str, handler: UserHandler | None = None) -> Any:
        return self.route("PUT", path, handler)

    def patch(self, path: str, handler: UserHandler | None = None) -> Any:
        return self.route("PATCH", path, handler)

    def delete(self, path: str, handler: UserHandler | None = None) -> Any:
        return self.route("DELETE", path, handler)

    def websocket(self, path: str, handler: ASGIWebSocketHandler | None = None) -> Any:
        def decorator(func: ASGIWebSocketHandler) -> ASGIWebSocketHandler:
            self.add_websocket(path, func)
            return func

        return decorator(handler) if handler is not None else decorator

    @contextmanager
    def prefix(self, path: str) -> Iterator["Router"]:
        self._prefix_stack.append(normalize_path(path))
        try:
            yield self
        finally:
            self._prefix_stack.pop()

    async def dispatch(self, scope: Scope, receive: Receive, send: Send) -> bool:
        scope_type = scope.get("type")
        if scope_type == "http":
            return await self.dispatch_http(scope, receive, send)
        if scope_type == "websocket":
            return await self.dispatch_websocket(scope, receive, send)
        return False

    async def dispatch_http(self, scope: Scope, receive: Receive, send: Send) -> bool:
        method = str(scope.get("method", "GET")).upper()
        path = normalize_path(str(scope.get("path", "/")))
        handler = self._http_routes.get((method, path))
        if handler is None and method == "HEAD":
            handler = self._http_routes.get(("GET", path))
        if handler is None:
            handler = self._http_fallback
        if handler is None:
            return False
        await handler(scope, receive, send)
        return True

    async def dispatch_websocket(self, scope: Scope, receive: Receive, send: Send) -> bool:
        path = normalize_path(str(scope.get("path", "/")))
        handler = self._websocket_routes.get(path)
        if handler is None:
            return False
        await handler(scope, receive, send)
        return True

    @property
    def http_routes(self) -> list[HTTPRoute]:
        return [
            HTTPRoute(method=method, path=path, handler=handler)
            for (method, path), handler in sorted(self._http_routes.items())
        ]

    @property
    def websocket_routes(self) -> list[WebSocketRoute]:
        return [
            WebSocketRoute(path=path, handler=handler)
            for path, handler in sorted(self._websocket_routes.items())
        ]

    def _route_path(self, path: str) -> str:
        parts = [*self._prefix_stack, normalize_path(path)]
        return join_paths(*parts)


def wrap_http_handler(handler: UserHandler) -> ASGIHTTPHandler:
    async def asgi_handler(scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope, receive)
        try:
            result = handler(request) if accepts_request(handler) else handler()
            if inspect.isawaitable(result):
                result = await result
            if result is None and request.built_page is not None and page_has_children(request.built_page):
                result = request.built_page
            response = coerce_response(result)
        except HTTPError as exc:
            response = Response.json({"error": exc.message}, status=exc.status)
        finally:
            request.close_page()
        await response.send(scope, send)

    return asgi_handler


def accepts_request(handler: UserHandler) -> bool:
    return bool(inspect.signature(handler).parameters)


def coerce_response(value: Any) -> Response:
    if isinstance(value, Response):
        return value
    if is_page_factory(value):
        return Response.html(value.render_inline_html())
    if is_element(value):
        return Response.html(value.render())
    if value is None:
        return Response(b"", status=204)
    if isinstance(value, bytes):
        return Response(value, content_type="application/octet-stream")
    if isinstance(value, str):
        return Response.text(value)
    if isinstance(value, dict | list):
        return Response.json(value)
    return Response.text(str(value))


def is_page_factory(value: Any) -> bool:
    return all(hasattr(value, name) for name in ("render_inline_html", "render_html", "render_body"))


def page_has_children(value: Any) -> bool:
    body = getattr(value, "body", None)
    children = getattr(body, "children", None)
    return bool(children)


def is_element(value: Any) -> bool:
    return callable(getattr(value, "render", None)) and hasattr(value, "tag")


def join_paths(*paths: str) -> str:
    pieces: list[str] = []
    for path in paths:
        normalized = normalize_path(path)
        if normalized != "/":
            pieces.extend(piece for piece in normalized.split("/") if piece)
    return "/" + "/".join(pieces) if pieces else "/"


def normalize_path(path: str) -> str:
    if not path:
        return "/"
    normalized = path if path.startswith("/") else f"/{path}"
    if len(normalized) > 1:
        normalized = normalized.rstrip("/")
    return normalized
