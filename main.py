from nut.ntlink import Response, create_app
from nut.tailwind import PageFactory, button, div, h1, p, precompile, span


@precompile
def create_page() -> PageFactory:
    page = PageFactory("nut demo")
    with div().min_h_screen.flex.items_center.justify_center.bg_slate(100).p_4:
        with div().bg_red(400).p_4.rounded(2).shadow:
            span("Hello from nut").text_white.font_bold.text_lg()
            with button("Click me").bg_white.text_red(700).p_2.ml_4.rounded(2).onClick:
                print("123")
    return page


def create_runtime_app():
    page = create_page()
    build = page.build("dist/index.html")
    page.close()
    app = create_app(
        page=page,
        static_dir=build.html.parent,
        hotswap_factory=create_page,
        hotswap_output_file="dist/index.html",
    )

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/echo")
    async def echo(request):
        return {"body": await request.json()}

    @app.post("/hey")
    async def hey(request):
        await request.json()
        with request.page("hey"):
            with div().min_h_screen.bg_slate(100).p_4:
                with div().bg_white.p_4.rounded(2).shadow:
                    h1("Hey").text_red(500).font_bold.text_lg()
                    p("Built inside a route handler with the nut DSL.").text_slate(700).mt_2()

    with app.prefix("/api"):
        @app.get("/version")
        def version():
            return Response.text("v1")

    return app


if __name__ == "__main__":
    create_runtime_app().run()
