from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from contextvars import Token
from typing import Any, Callable

from nut.tailwind.PageDSL import Element, reset_current_page, set_current_page


@dataclass(frozen=True)
class BuildResult:
    html: Path
    css: Path
    js: Path


class PageFactory:
    def __init__(self, title: str = "nut page", websocket_url: str | None = None):
        self.title = title
        self.websocket_url = websocket_url
        self.body = Element("body", self)
        self._stack: list[Element] = [self.body]
        self.callbacks: dict[str, Callable[..., Any]] = {}
        self._callback_index = 0
        self._context_tokens: list[Token[Any]] = []
        self._auto_context_token: Token[Any] | None = set_current_page(self)

    def __enter__(self) -> "PageFactory":
        self._context_tokens.append(set_current_page(self))
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        reset_current_page(self._context_tokens.pop())

    def close(self) -> None:
        if self._auto_context_token is not None:
            reset_current_page(self._auto_context_token)
            self._auto_context_token = None

    def push(self, element: Element) -> None:
        self._stack.append(element)

    def pop(self, element: Element) -> None:
        if self._stack[-1] is not element:
            raise RuntimeError(f"Cannot close <{element.tag}> while <{self._stack[-1].tag}> is active.")
        self._stack.pop()

    @property
    def current(self) -> Element:
        return self._stack[-1]

    def element(self, tag: str, text: str | None = None, **attrs: Any) -> Element:
        self_closing = tag in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta"}
        normalized = {key.rstrip("_").replace("_", "-"): value for key, value in attrs.items()}
        child = Element(tag, self, text=text, attrs=normalized, self_closing=self_closing)
        return self.current.add(child)

    def div(self, text: str | None = None, **attrs: Any) -> Element:
        return self.element("div", text, **attrs)

    def span(self, text: str | None = None, **attrs: Any) -> Element:
        return self.element("span", text, **attrs)

    def button(self, text: str | None = None, **attrs: Any) -> Element:
        attrs.setdefault("type", "button")
        return self.element("button", text, **attrs)

    def section(self, text: str | None = None, **attrs: Any) -> Element:
        return self.element("section", text, **attrs)

    def p(self, text: str | None = None, **attrs: Any) -> Element:
        return self.element("p", text, **attrs)

    def h1(self, text: str | None = None, **attrs: Any) -> Element:
        return self.element("h1", text, **attrs)

    def h2(self, text: str | None = None, **attrs: Any) -> Element:
        return self.element("h2", text, **attrs)

    def a(self, text: str | None = None, **attrs: Any) -> Element:
        return self.element("a", text, **attrs)

    def label(self, text: str | None = None, **attrs: Any) -> Element:
        return self.element("label", text, **attrs)

    def input_(self, text: str | None = None, **attrs: Any) -> Element:
        return self.element("input", text, **attrs)

    def img(self, text: str | None = None, **attrs: Any) -> Element:
        return self.element("img", text, **attrs)

    def register_callback(self, callback: Callable[..., Any]) -> str:
        callback_id = f"cb_{self._callback_index}"
        self._callback_index += 1
        self.callbacks[callback_id] = callback
        return callback_id

    def render_body(self) -> str:
        return "\n".join(child.render(2) for child in self.body.children)

    def render_html(self) -> str:
        return "\n".join(
            [
                "<!doctype html>",
                '<html lang="en">',
                "  <head>",
                '    <meta charset="utf-8">',
                '    <meta name="viewport" content="width=device-width, initial-scale=1">',
                f"    <title>{self._escape_title()}</title>",
                '    <link rel="stylesheet" href="./nut.css">',
                "  </head>",
                "  <body>",
                self.render_body(),
                '    <script src="./nut.js"></script>',
                "  </body>",
                "</html>",
                "",
            ]
        )

    def render_inline_html(self) -> str:
        return "\n".join(
            [
                "<!doctype html>",
                '<html lang="en">',
                "  <head>",
                '    <meta charset="utf-8">',
                '    <meta name="viewport" content="width=device-width, initial-scale=1">',
                f"    <title>{self._escape_title()}</title>",
                "    <style>",
                self.render_css(),
                "    </style>",
                "  </head>",
                "  <body>",
                self.render_body(),
                "    <script>",
                self.render_js(),
                "    </script>",
                "  </body>",
                "</html>",
                "",
            ]
        )

    def render_css(self) -> str:
        classes = self._collect_classes(self.body)
        rules = [BASE_CSS]
        for class_name in sorted(classes):
            declaration = css_declaration_for(class_name)
            if declaration:
                rules.append(f".{escape_css_identifier(class_name)} {{ {declaration} }}")
        return "\n".join(rules) + "\n"

    def render_js(self) -> str:
        events = self._collect_events(self.body)
        return JS_TEMPLATE.replace("__EVENTS__", json.dumps(events)).replace(
            "__WEBSOCKET_URL__", json.dumps(self.websocket_url)
        )

    def build(self, output_file: str | Path) -> BuildResult:
        html_path = Path(output_file)
        html_path.parent.mkdir(parents=True, exist_ok=True)
        css_path = html_path.with_name("nut.css")
        js_path = html_path.with_name("nut.js")
        html_path.write_text(self.render_html(), encoding="utf-8")
        css_path.write_text(self.render_css(), encoding="utf-8")
        js_path.write_text(self.render_js(), encoding="utf-8")
        return BuildResult(html=html_path, css=css_path, js=js_path)

    def _escape_title(self) -> str:
        return self.title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def _collect_classes(self, element: Element) -> set[str]:
        classes = set(element.classes)
        for child in element.children:
            classes.update(self._collect_classes(child))
        return classes

    def _collect_events(self, element: Element) -> list[str]:
        events = set()
        for key in element.attrs:
            if key.startswith("data-nut-"):
                events.add(key.removeprefix("data-nut-"))
        for child in element.children:
            events.update(self._collect_events(child))
        return sorted(events)


BASE_CSS = """/*noinspection CssNoGenericFontName,CssUnknownProperty,SpellCheckingInspection*/
*, *::before, *::after { box-sizing: border-box; }
body { margin: 0; font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: #f8fafc; color: #0f172a; }
button, input { font: inherit; }
button { cursor: pointer; border: 0; }
"""


COLOR_MAP = {
    "slate": {
        "50": "#f8fafc",
        "100": "#f1f5f9",
        "200": "#e2e8f0",
        "300": "#cbd5e1",
        "400": "#94a3b8",
        "500": "#64748b",
        "600": "#475569",
        "700": "#334155",
        "800": "#1e293b",
        "900": "#0f172a",
        "950": "#020617",
    },
    "red": {
        "50": "#fef2f2",
        "100": "#fee2e2",
        "200": "#fecaca",
        "300": "#fca5a5",
        "400": "#f87171",
        "500": "#ef4444",
        "600": "#dc2626",
        "700": "#b91c1c",
        "800": "#991b1b",
        "900": "#7f1d1d",
        "950": "#450a0a",
    },
    "blue": {
        "50": "#eff6ff",
        "100": "#dbeafe",
        "200": "#bfdbfe",
        "300": "#93c5fd",
        "400": "#60a5fa",
        "500": "#3b82f6",
        "600": "#2563eb",
        "700": "#1d4ed8",
        "800": "#1e40af",
        "900": "#1e3a8a",
        "950": "#172554",
    },
    "green": {
        "50": "#f0fdf4",
        "100": "#dcfce7",
        "200": "#bbf7d0",
        "300": "#86efac",
        "400": "#4ade80",
        "500": "#22c55e",
        "600": "#16a34a",
        "700": "#15803d",
        "800": "#166534",
        "900": "#14532d",
        "950": "#052e16",
    },
    "white": {"": "#ffffff"},
    "black": {"": "#000000"},
}


def css_declaration_for(class_name: str) -> str | None:
    parts = class_name.split("-")
    if class_name in STATIC_RULES:
        return STATIC_RULES[class_name]
    if parts[0] in {"p", "m", "gap"} and len(parts) == 2 and parts[1].isdigit():
        prop = {"p": "padding", "m": "margin", "gap": "gap"}[parts[0]]
        return f"{prop}: {scale(parts[1])};"
    if parts[0] in {"px", "py", "pt", "pr", "pb", "pl", "mx", "my", "mt", "mr", "mb", "ml"} and len(parts) == 2:
        return directional_spacing(parts[0], parts[1])
    if parts[0] == "rounded":
        value = parts[1] if len(parts) > 1 else "2"
        return f"border-radius: {scale(value, base=0.125)};"
    if parts[0] in {"bg", "text", "border"} and len(parts) >= 2:
        return color_rule(parts)
    if parts[0] in {"w", "h", "min", "max"}:
        return size_rule(parts)
    return None


STATIC_RULES = {
    "block": "display: block;",
    "inline-block": "display: inline-block;",
    "flex": "display: flex;",
    "inline-flex": "display: inline-flex;",
    "grid": "display: grid;",
    "hidden": "display: none;",
    "items-center": "align-items: center;",
    "items-start": "align-items: flex-start;",
    "items-end": "align-items: flex-end;",
    "justify-center": "justify-content: center;",
    "justify-between": "justify-content: space-between;",
    "flex-col": "flex-direction: column;",
    "font-bold": "font-weight: 700;",
    "font-semibold": "font-weight: 600;",
    "text-sm": "font-size: 0.875rem; line-height: 1.25rem;",
    "text-lg": "font-size: 1.125rem; line-height: 1.75rem;",
    "text-xl": "font-size: 1.25rem; line-height: 1.75rem;",
    "shadow": "box-shadow: 0 1px 3px rgba(15, 23, 42, 0.14), 0 1px 2px rgba(15, 23, 42, 0.08);",
    "shadow-lg": "box-shadow: 0 10px 15px rgba(15, 23, 42, 0.12), 0 4px 6px rgba(15, 23, 42, 0.08);",
}


def scale(value: str, base: float = 0.25) -> str:
    try:
        return f"{int(value) * base:g}rem"
    except ValueError:
        return value


def directional_spacing(prefix: str, value: str) -> str:
    amount = scale(value)
    mode = prefix[0]
    prop = "padding" if mode == "p" else "margin"
    axis = prefix[1]
    if axis == "x":
        return f"{prop}-left: {amount}; {prop}-right: {amount};"
    if axis == "y":
        return f"{prop}-top: {amount}; {prop}-bottom: {amount};"
    side = {"t": "top", "r": "right", "b": "bottom", "l": "left"}[axis]
    return f"{prop}-{side}: {amount};"


def color_rule(parts: list[str]) -> str | None:
    kind, color = parts[0], parts[1]
    shade = parts[2] if len(parts) > 2 else ""
    value = COLOR_MAP.get(color, {}).get(shade)
    if not value:
        return None
    prop = {"bg": "background-color", "text": "color", "border": "border-color"}[kind]
    if kind == "border":
        return f"border: 1px solid {value};"
    return f"{prop}: {value};"


def size_rule(parts: list[str]) -> str | None:
    if parts[:2] == ["min", "h"] and len(parts) == 3 and parts[2] == "screen":
        return "min-height: 100vh;"
    if len(parts) != 2:
        return None
    prop = {"w": "width", "h": "height"}.get(parts[0])
    if prop is None:
        return None
    value = parts[1]
    if value == "full":
        return f"{prop}: 100%;"
    if value == "screen":
        return f"{prop}: 100vh;" if prop == "height" else f"{prop}: 100vw;"
    return f"{prop}: {scale(value)};"


def escape_css_identifier(class_name: str) -> str:
    return class_name.replace(":", "\\:").replace("/", "\\/").replace(".", "\\.")


JS_TEMPLATE = """(() => {
  const configuredUrl = __WEBSOCKET_URL__;
  const eventNames = __EVENTS__;
  let socket = null;
  let connecting = false;

  function defaultSocketUrl() {
    if (location.protocol === "file:") {
      return "ws://127.0.0.1:8000/nut/ws";
    }
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    return `${protocol}//${location.host}/nut/ws`;
  }

  function connect() {
    if (socket || connecting) return;
    connecting = true;
    socket = new WebSocket(configuredUrl || defaultSocketUrl());
    socket.addEventListener("open", () => { connecting = false; });
    socket.addEventListener("close", () => {
      socket = null;
      connecting = false;
      setTimeout(connect, 500);
    });
  }

  function payloadFor(event) {
    return {
      type: event.type,
      targetId: event.currentTarget.id || null,
      value: "value" in event.currentTarget ? event.currentTarget.value : null,
      text: event.currentTarget.textContent || null
    };
  }

  function send(callbackId, event) {
    connect();
    const deliver = () => socket && socket.readyState === WebSocket.OPEN
      ? socket.send(JSON.stringify({ callback: callbackId, event: payloadFor(event) }))
      : setTimeout(deliver, 50);
    deliver();
  }

  window.addEventListener("DOMContentLoaded", () => {
    connect();
    for (const eventName of eventNames) {
      document.querySelectorAll(`[data-nut-${eventName}]`).forEach((element) => {
        element.addEventListener(eventName, (event) => send(element.dataset[`nut${eventName[0].toUpperCase()}${eventName.slice(1)}`], event));
      });
    }
  });
})();
"""
