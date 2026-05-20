from __future__ import annotations

import ast
import inspect
import textwrap
from contextvars import ContextVar
from contextvars import Token
from html import escape
from typing import Any, Callable, Iterable


_current_page: ContextVar[Any | None] = ContextVar("nut_current_page", default=None)
EVENT_ACCESSORS = {"onClick", "onInput", "onChange"}


def set_current_page(page: Any) -> Token[Any]:
    return _current_page.set(page)


def reset_current_page(token: Token[Any]) -> None:
    _current_page.reset(token)


def get_current_page() -> Any:
    page = _current_page.get()
    if page is None:
        raise RuntimeError("No active PageFactory. Use `with PageFactory() as page:` or call `page.div()`.")
    return page


def precompile(func: Callable[..., Any]) -> Callable[..., Any]:
    try:
        source = textwrap.dedent(inspect.getsource(func))
    except (OSError, TypeError):
        return func

    module = ast.parse(source)
    if not module.body or not isinstance(module.body[0], ast.FunctionDef):
        return func

    function = module.body[0]
    function.decorator_list = []
    EventBlockTransformer().visit(function)
    ast.fix_missing_locations(module)
    namespace = dict(func.__globals__) # type: ignore
    exec(compile(module, inspect.getsourcefile(func) or "<nut-precompile>", "exec"), namespace)
    compiled = namespace[func.__name__]
    compiled.__defaults__ = func.__defaults__ # type: ignore
    compiled.__kwdefaults__ = func.__kwdefaults__ # type: ignore
    compiled.__annotations__ = func.__annotations__ # type: ignore
    return compiled


class EventBlockTransformer(ast.NodeTransformer):
    def __init__(self) -> None:
        self._index = 0

    def visit_With(self, node: ast.With) -> Any:
        visited = self.generic_visit(node)
        if not isinstance(visited, ast.With):
            return visited
        node = visited
        if len(node.items) != 1:
            return node
        item = node.items[0]
        if item.optional_vars is not None or not self._is_event_accessor(item.context_expr):
            return node

        callback_name = f"__nut_event_{self._index}"
        self._index += 1
        callback_def = ast.FunctionDef(
            name=callback_name,
            args=ast.arguments(
                posonlyargs=[],
                args=[],
                kwonlyargs=[],
                kw_defaults=[],
                defaults=[],
            ),
            body=node.body or [ast.Pass()],
            decorator_list=[],
            returns=None,
            type_comment=None,
        )
        bind_call = ast.Expr(
            value=ast.Call(
                func=item.context_expr,
                args=[ast.Name(id=callback_name, ctx=ast.Load())],
                keywords=[],
            )
        )
        return [callback_def, bind_call]

    @staticmethod
    def _is_event_accessor(node: ast.AST) -> bool:
        return isinstance(node, ast.Attribute) and node.attr in EVENT_ACCESSORS


def _token_to_class(name: str, args: tuple[Any, ...]) -> str:
    base = name.strip("_").replace("_", "-")
    if args:
        suffix = "-".join(str(arg).replace("_", "-") for arg in args)
        return f"{base}-{suffix}"
    return base


class ClassAccessor:
    """Lazy style token used so `.p_4.rounded(2)` can work without `.p_4()`."""

    def __init__(self, element: "Element", name: str):
        self._element = element
        self._name = name
        self._class_name = _token_to_class(name, ())
        self._index = self._element.add_class(self._class_name).classes.index(self._class_name)

    def _apply(self, *args: Any) -> "Element":
        if args:
            class_name = _token_to_class(self._name, args)
            self._element.classes[self._index] = class_name
            self._class_name = class_name
        return self._element

    def __call__(self, *args: Any) -> "Element":
        return self._apply(*args)

    def __getattr__(self, name: str) -> Any:
        element = self._apply()
        return getattr(element, name)

    def __enter__(self) -> "Element":
        return self._apply().__enter__()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return self._element.__exit__(exc_type, exc, tb)


class EventAccessor:
    def __init__(self, element: "Element", event: str):
        self._element = element
        self._event = event

    def __call__(self, callback: Callable[..., Any]) -> "Element":
        return self._element.on(self._event, callback) # type: ignore

    def __enter__(self) -> "EventAccessor":
        raise RuntimeError(
            "`with element.onClick:` requires @precompile so the block can be bound as a callback. "
            "Use `element.onClick(lambda: ...)` when not using @precompile."
        )

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


class Element:
    def __init__(
        self,
        tag: str,
        page: Any,
        text: str | None = None,
        attrs: dict[str, Any] | None = None,
        self_closing: bool = False,
    ):
        self.tag = tag
        self.page = page
        self.text = text
        self.attrs: dict[str, Any] = attrs or {}
        self.classes: list[str] = []
        self.children: list[Element] = []
        self.parent: Element | None = None
        self.self_closing = self_closing

    def __enter__(self) -> "Element":
        self.page.push(self)
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.page.pop(self)

    def __getattr__(self, name: str) -> ClassAccessor:
        if name.startswith("__"):
            raise AttributeError(name)
        return ClassAccessor(self, name)

    def add(self, child: "Element") -> "Element":
        child.parent = self
        self.children.append(child)
        return child

    def add_class(self, *classes: str | Iterable[str]) -> "Element":
        for value in classes:
            values = value if not isinstance(value, str) else value.split()
            for class_name in values:
                if class_name and class_name not in self.classes:
                    self.classes.append(class_name)
        return self

    def class_(self, *classes: str) -> "Element":
        return self.add_class(*classes)

    def attr(self, name: str, value: Any = True) -> "Element":
        html_name = name.rstrip("_").replace("_", "-")
        self.attrs[html_name] = value
        return self

    def id(self, value: str) -> "Element":
        return self.attr("id", value)

    def text_(self, value: str) -> "Element":
        self.text = value
        return self

    def on(self, event: str, callback: Callable[..., Any]) -> "Element":
        callback_id = self.page.register_callback(callback)
        self.attr(f"data_nut_{event.lower()}", callback_id)
        return self

    @property
    def onClick(self) -> EventAccessor:
        return EventAccessor(self, "click")

    @property
    def onInput(self) -> EventAccessor:
        return EventAccessor(self, "input")

    @property
    def onChange(self) -> EventAccessor:
        return EventAccessor(self, "change")

    def render(self, indent: int = 0) -> str:
        pad = "  " * indent
        attrs = dict(self.attrs)
        if self.classes:
            attrs["class"] = " ".join(self.classes)
        attr_text = "".join(f" {escape(key)}{self._render_attr_value(value)}" for key, value in attrs.items())
        if self.self_closing:
            return f"{pad}<{self.tag}{attr_text}>"

        inner: list[str] = []
        if self.text is not None:
            inner.append(escape(str(self.text)))
        inner.extend(child.render(indent + 1) for child in self.children)
        if not inner:
            return f"{pad}<{self.tag}{attr_text}></{self.tag}>"
        if len(inner) == 1 and not inner[0].startswith("  "):
            return f"{pad}<{self.tag}{attr_text}>{inner[0]}</{self.tag}>"
        body = "\n".join(inner)
        return f"{pad}<{self.tag}{attr_text}>\n{body}\n{pad}</{self.tag}>"

    @staticmethod
    def _render_attr_value(value: Any) -> str:
        if value is True:
            return ""
        if value is False or value is None:
            return '="false"'
        return f'="{escape(str(value), quote=True)}"'


def element(tag: str, text: str | None = None, **attrs: Any) -> Element:
    return get_current_page().element(tag, text, **attrs)


def div(text: str | None = None, **attrs: Any) -> Element:
    return element("div", text, **attrs)


def span(text: str | None = None, **attrs: Any) -> Element:
    return element("span", text, **attrs)


def button(text: str | None = None, **attrs: Any) -> Element:
    return element("button", text, type=attrs.pop("type", "button"), **attrs)


def section(text: str | None = None, **attrs: Any) -> Element:
    return element("section", text, **attrs)


def p(text: str | None = None, **attrs: Any) -> Element:
    return element("p", text, **attrs)


def h1(text: str | None = None, **attrs: Any) -> Element:
    return element("h1", text, **attrs)


def h2(text: str | None = None, **attrs: Any) -> Element:
    return element("h2", text, **attrs)


def a(text: str | None = None, **attrs: Any) -> Element:
    return element("a", text, **attrs)


def label(text: str | None = None, **attrs: Any) -> Element:
    return element("label", text, **attrs)


def input_(text: str | None = None, **attrs: Any) -> Element:
    return element("input", text, **attrs)


def img(text: str | None = None, **attrs: Any) -> Element:
    return element("img", text, **attrs)
