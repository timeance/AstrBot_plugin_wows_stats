import asyncio
import importlib
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
plugin = importlib.import_module(f"{ROOT.name}.main")
from hikari_core.Html_Render import BrowserRenderError, html_to_pic, render_scope
from hikari_core.core import js_render


class ServiceRendering(unittest.IsolatedAsyncioTestCase):
    async def test_scoped_local_endpoints_and_image_formats(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "result.png"
            Image.new("RGB", (40, 30), "red").save(path)
            endpoints = {"group-a": "http://127.0.0.1:8080", "group-b": "http://renderer:8080"}
            service = AsyncMock(return_value=str(path))
            context = SimpleNamespace(
                get_config=lambda umo: {"t2i_endpoint": endpoints[umo]},
                html_renderer=SimpleNamespace(render_custom_template=service),
            )
            instance = plugin.WowsYuyuko(context, {})
            async def render(umo, kind):
                with render_scope(instance._render_image, umo):
                    return await html_to_pic("<p>fixture</p>", type=kind, viewport={"width": 800})
            outputs = await asyncio.gather(render("group-a", "png"), render("group-b", "webp"))
            self.assertEqual({c.kwargs["endpoint"] for c in service.call_args_list}, set(endpoints.values()))
            for call in service.call_args_list:
                self.assertEqual(call.kwargs["options"]["viewport_width"], 800)
                self.assertFalse(call.kwargs["return_url"])
                self.assertEqual(call.args, ("{{ html | safe }}", {"html": "<p>fixture</p>"}))
            for output, kind in zip(outputs, ("PNG", "WEBP")):
                with Image.open(io.BytesIO(output)) as image:
                    self.assertEqual(image.format, kind)
            with self.assertRaises(BrowserRenderError):
                await html_to_pic("outside request")

    async def test_service_failure_is_actionable(self):
        with render_scope(AsyncMock(side_effect=OSError("unavailable")), "group"):
            with self.assertRaisesRegex(BrowserRenderError, "t2i_endpoint"):
                await html_to_pic("<p>fixture</p>")

    async def test_plugin_override_and_invalid_endpoint(self):
        service = AsyncMock(return_value="image.png")
        context = SimpleNamespace(
            get_config=lambda _: {"t2i_endpoint": "https://global.example/text2img"},
            html_renderer=SimpleNamespace(render_custom_template=service),
        )
        config = {"use_custom_t2i": True, "t2i_endpoint": " http://127.0.0.1:8999/text2img/generate/ "}
        instance = plugin.WowsYuyuko(context, config)
        await instance._render_image("template", {}, umo="group")
        self.assertEqual(service.call_args.kwargs["endpoint"], "http://127.0.0.1:8999/text2img")
        for invalid in ("", "file:///tmp/service", "http://"):
            config["t2i_endpoint"] = invalid
            with self.assertRaises(ValueError):
                await instance._render_image("template", {}, umo="group")
        self.assertEqual(service.await_count, 1)

    async def test_real_framework_with_loopback_t2i_service(self):
        from aiohttp import web
        from astrbot.core.utils.t2i.renderer import HtmlRenderer

        image_bytes = io.BytesIO()
        Image.new("RGB", (40, 30), "green").save(image_bytes, format="PNG")
        requests = []
        async def generate(request):
            requests.append(await request.json())
            return web.Response(body=image_bytes.getvalue(), content_type="image/png")
        app = web.Application(client_max_size=10 * 1024 * 1024)
        app.router.add_post("/text2img/generate", generate)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        context = SimpleNamespace(html_renderer=HtmlRenderer())
        instance = plugin.WowsYuyuko(context, {
            "use_custom_t2i": True, "t2i_endpoint": f"http://127.0.0.1:{port}/text2img",
        })
        with render_scope(instance._render_image, "group"):
            output = await html_to_pic("<p>local service</p>", type="png")
        with Image.open(io.BytesIO(output)) as picture:
            self.assertEqual(picture.size, (40, 30))
        self.assertEqual(len(requests), 1)
        self.assertFalse(requests[0]["json"])
        self.assertEqual(requests[0]["tmpldata"]["html"], "<p>local service</p>")


class PortableResources(unittest.TestCase):
    def test_templates_and_local_images_are_embedded(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = root / "ship.png"
            Image.new("RGB", (2, 2), "blue").save(image)
            data = {"shipInfo": {"imgSmall": image.as_uri()}}
            with patch("hikari_core.core.cache_utils.get_cache_file", return_value=root):
                payload = js_render.build_payload("wws-info-v6.html", data)
                shell = js_render.render_shell("help-zh.html", {})
            self.assertTrue(payload["data"]["shipInfo"]["imgSmall"].startswith("data:image/png;base64,"))
            self.assertEqual(data["shipInfo"]["imgSmall"], image.as_uri())
            template = payload["templates"]["wws-info-v6.html"]
            self.assertIn("data:text/css;base64,", template)
            self.assertNotIn('src="file:', shell)
            self.assertNotIn("{{ template_path.as_uri() }}/main-v6", template)
            bitmap = root / "avatar.bmp"
            Image.new("RGB", (2, 2), "red").save(bitmap)
            embedded = js_render._portable_data(bitmap.as_uri(), (root.resolve(),))
            self.assertEqual(embedded.partition(";")[0], "data:" + "image/bmp")

    def test_arbitrary_local_files_are_not_uploaded(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            secret = root / "secret.png"
            secret.write_bytes(b"private")
            with self.assertRaises(js_render.JsRenderError):
                js_render._portable_data(secret.as_uri(), (root / "allowed",))


if __name__ == "__main__":
    unittest.main()
