from __future__ import annotations

from pathlib import Path


TAGS = ["div", "span", "button", "section", "p", "h1", "h2", "a", "label", "input_", "img"]
SHADED_COLORS = ["slate", "red", "blue", "green"]
PLAIN_COLORS = ["white", "black"]
COLORS = [*SHADED_COLORS, *PLAIN_COLORS]
SHADES = ["50", "100", "200", "300", "400", "500", "600", "700", "800", "900", "950"]
SPACING_PREFIXES = ["p", "m", "gap", "px", "py", "pt", "pr", "pb", "pl", "mx", "my", "mt", "mr", "mb", "ml"]
SPACING_VALUES = [str(value) for value in range(13)]
STATIC_CLASSES = [
    "block",
    "inline_block",
    "flex",
    "inline_flex",
    "grid",
    "hidden",
    "items_center",
    "items_start",
    "items_end",
    "justify_center",
    "justify_between",
    "flex_col",
    "font_bold",
    "font_semibold",
    "text_sm",
    "text_lg",
    "text_xl",
    "shadow",
    "shadow_lg",
    "min_h_screen",
    "w_full",
    "h_full",
    "w_screen",
    "h_screen",
]
SHADED_CLASSES = [
    *[f"bg_{color}" for color in SHADED_COLORS],
    *[f"text_{color}" for color in SHADED_COLORS],
    *[f"border_{color}" for color in SHADED_COLORS],
]
PLAIN_COLOR_CLASSES = [
    *[f"bg_{color}" for color in PLAIN_COLORS],
    *[f"text_{color}" for color in PLAIN_COLORS],
    *[f"border_{color}" for color in PLAIN_COLORS],
]


def generate_stubs(output_dir: str | Path = "nut/tailwind") -> list[Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        out / "PageDSL.pyi": render_pagedsl_stub(),
        out / "PageFactory.pyi": render_pagefactory_stub(),
    }
    for path, content in files.items():
        path.write_text(content, encoding="utf-8")
    return list(files)


def render_pagedsl_stub() -> str:
    tag_defs = "\n".join(f"def {tag}(text: str | None = None, **attrs: Any) -> Element: ..." for tag in TAGS)
    tailwind_attrs = render_tailwind_attrs()
    shade_literal = ", ".join(SHADES)
    scale_literal = ", ".join(SPACING_VALUES)
    return f"""from __future__ import annotations

from contextvars import Token
from typing import Any, Callable, Literal

Shade = Literal[{shade_literal}]
Scale = Literal[{scale_literal}]

def set_current_page(page: Any) -> Token[Any]: ...
def reset_current_page(token: Token[Any]) -> None: ...
def get_current_page() -> Any: ...

class ClassAccessor:
    def __call__(self, *args: Any) -> Element: ...
    def __getattr__(self, name: str) -> Any: ...
    def __enter__(self) -> Element: ...
    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None: ...
{tailwind_attrs}

class StaticClassAccessor:
    def __call__(self) -> Element: ...
    def __getattr__(self, name: str) -> Any: ...
    def __enter__(self) -> Element: ...
    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None: ...
{tailwind_attrs}

class ShadeClassAccessor:
    def __call__(self, shade: Shade) -> Element: ...
    def __getattr__(self, name: str) -> Any: ...
    def __enter__(self) -> Element: ...
    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None: ...
{tailwind_attrs}

class ScaleClassAccessor:
    def __call__(self, value: Scale = ...) -> Element: ...
    def __getattr__(self, name: str) -> Any: ...
    def __enter__(self) -> Element: ...
    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None: ...
{tailwind_attrs}

class EventAccessor:
    def __call__(self, callback: Callable[..., Any]) -> Element: ...
    def __enter__(self) -> EventAccessor: ...
    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None: ...

class Element:
    tag: str
    text: str | None
    classes: list[str]
    children: list[Element]
    onClick: EventAccessor
    onInput: EventAccessor
    onChange: EventAccessor
{tailwind_attrs}
    def __init__(
        self,
        tag: str,
        page: Any,
        text: str | None = None,
        attrs: dict[str, Any] | None = None,
        self_closing: bool = False,
    ) -> None: ...
    def __enter__(self) -> Element: ...
    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None: ...
    def __getattr__(self, name: str) -> Any: ...
    def add_class(self, *classes: str) -> Element: ...
    def class_(self, *classes: str) -> Element: ...
    def attr(self, name: str, value: Any = True) -> Element: ...
    def id(self, value: str) -> Element: ...
    def text_(self, value: str) -> Element: ...
    def on(self, event: str, callback: Callable[..., Any]) -> Element: ...

{tag_defs}
def precompile(func: Callable[..., Any]) -> Callable[..., Any]: ...
"""


def render_tailwind_attrs() -> str:
    entries: dict[str, str] = {}
    for name in STATIC_CLASSES:
        entries[name] = "StaticClassAccessor"
    for name in PLAIN_COLOR_CLASSES:
        entries[name] = "StaticClassAccessor"
    for name in SHADED_CLASSES:
        entries[name] = "ShadeClassAccessor"
    entries["rounded"] = "ScaleClassAccessor"
    for prefix in SPACING_PREFIXES:
        for value in SPACING_VALUES:
            entries[f"{prefix}_{value}"] = "StaticClassAccessor"
    return "\n".join(f"    {name}: {type_name}" for name, type_name in sorted(entries.items()))


def render_pagefactory_stub() -> str:
    tag_methods = "\n".join(f"    def {tag}(self, text: str | None = None, **attrs: Any) -> Element: ..." for tag in TAGS)
    return f"""from __future__ import annotations

from pathlib import Path
from typing import Any, Callable
from nut.tailwind.PageDSL import Element

class BuildResult:
    html: Path
    css: Path
    js: Path

class PageFactory:
    callbacks: dict[str, Callable[..., Any]]
    def __init__(self, title: str = "nut page", websocket_url: str | None = None): ...
    def __enter__(self) -> PageFactory: ...
    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None: ...
    def close(self) -> None: ...
    def element(self, tag: str, text: str | None = None, **attrs: Any) -> Element: ...
{tag_methods}
    def register_callback(self, callback: Callable[..., Any]) -> str: ...
    def render_body(self) -> str: ...
    def render_html(self) -> str: ...
    def render_inline_html(self) -> str: ...
    def render_css(self) -> str: ...
    def render_js(self) -> str: ...
    def build(self, output_file: str | Path) -> BuildResult: ...
"""


if __name__ == "__main__":
    for generated in generate_stubs():
        print(generated)
