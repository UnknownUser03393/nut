from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, cast

from nut.ntlink.WebSocketServer import create_app


def run(
    page: Any | Callable[[], Any],
    output_file: str | Path = "dist/index.html",
    host: str = "127.0.0.1",
    port: int = 8000,
    reload: bool = False,
    hot: bool = False,
    hotswap_interval: float = 1.0,
) -> None:
    page_factory = cast(Callable[[], Any], page) if callable(page) else None
    page_obj: Any = page_factory() if page_factory is not None else page
    build = page_obj.build(output_file)
    if hasattr(page_obj, "close"):
        page_obj.close()
    app = create_app(
        page=page_obj,
        static_dir=build.html.parent,
        hotswap_factory=page_factory if hot else None,
        hotswap_output_file=output_file,
        hotswap_interval=hotswap_interval,
    )
    app.run(host=host, port=port, reload=reload)
