import asyncio
import importlib
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
plugin = importlib.import_module(f"{ROOT.name}.main")
BrowserRenderError = importlib.import_module(f"{ROOT.name}.hikari_core.Html_Render").BrowserRenderError
html_to_pic = importlib.import_module(f"{ROOT.name}.hikari_core.Html_Render").html_to_pic
render_scope = importlib.import_module(f"{ROOT.name}.hikari_core.Html_Render").render_scope
js_render = importlib.import_module(f"{ROOT.name}.hikari_core.core.js_render")
user_image_cache = importlib.import_module(f"{ROOT.name}.hikari_core.core.user_image_cache")
Hikari_Model = importlib.import_module(f"{ROOT.name}.hikari_core").Hikari_Model

sender_module = importlib.import_module(f"{ROOT.name}.yuyuko_bot.sender")
executor_module = importlib.import_module(f"{ROOT.name}.yuyuko_llm.executor")
query_module = importlib.import_module(f"{ROOT.name}.yuyuko_llm.query")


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
            with patch(f"{ROOT.name}.hikari_core.core.cache_utils.get_cache_file", return_value=root):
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


class SendingDiagnostics(unittest.IsolatedAsyncioTestCase):
    def event(self):
        return SimpleNamespace(
            send=AsyncMock(), get_sender_name=lambda: 'private-name',
            get_sender_id=lambda: 'private-id',
        )

    async def test_send_failure_reaches_tool_fallback_after_successful_save(self):
        logger = importlib.import_module(f"{ROOT.name}.hikari_core.core.diagnostics").logger

        event = self.event()
        event.send.side_effect = OSError('private-send-error')
        sender = sender_module.OutputSender()
        executor = executor_module.ToolExecutor(
            SimpleNamespace(render_lock=asyncio.Semaphore(1)), sender, None, None,
        )
        hikari = Hikari_Model().success('fixture')
        hikari.Output.Data_Type = 'png'
        result = query_module.QueryResult(
            ok=True, hikari=hikari, data={'account': 'private-account' * 50, 'wins': 23},
        )
        runner = SimpleNamespace(render=AsyncMock(return_value=b'fixture-image'))
        with tempfile.TemporaryDirectory() as folder, patch.object(
            sender_module, 'get_temp_dir', return_value=Path(folder),
        ), patch.object(logger, 'log') as info:
            status = await executor._send_rendered(runner, result, event)
            self.assertEqual(status, 'failed')
            self.assertEqual(next(Path(folder).iterdir()).read_bytes(), b'fixture-image')
            logs = str(info.call_args_list)
        self.assertIn('stage=image_save status=completed', logs)
        self.assertIn('stage=platform_send status=error', logs)
        for secret in ('private-id', 'private-name', 'private-send-error'):
            self.assertNotIn(secret, logs)
        text = executor._format_payload('account', result, image_status=status)
        self.assertIn('图片没能发给用户', text)
        self.assertIn('"wins":23', text)
        self.assertNotIn('图片已经发给用户', text)

    async def test_save_failure_does_not_attempt_platform_send(self):
        logger = importlib.import_module(f"{ROOT.name}.hikari_core.core.diagnostics").logger

        event = self.event()
        with patch.object(sender_module, 'render_output_path', side_effect=OSError('private-path')), patch.object(
            logger, 'log',
        ) as info:
            with self.assertRaises(OSError):
                await sender_module.OutputSender().send_bytes(event, Hikari_Model(), b'fixture')
        event.send.assert_not_awaited()
        logs = str(info.call_args_list)
        self.assertIn('stage=image_save status=error', logs)
        self.assertNotIn('stage=platform_send', logs)
        self.assertNotIn('private-path', logs)

    async def test_cancel_pending_records_platform_cancellation(self):
        logger = importlib.import_module(f"{ROOT.name}.hikari_core.core.diagnostics").logger

        event = self.event()
        started = asyncio.Event()
        async def pending_send(_):
            started.set()
            await asyncio.Event().wait()
        event.send.side_effect = pending_send
        sender = sender_module.OutputSender()
        hikari = Hikari_Model().success(b'fixture')
        with tempfile.TemporaryDirectory() as folder, patch.object(
            sender_module, 'get_temp_dir', return_value=Path(folder),
        ), patch.object(logger, 'log') as info:
            await sender.send(event, hikari)
            await asyncio.wait_for(started.wait(), timeout=3)
            await sender.cancel_pending()
        self.assertFalse(sender._bg_tasks)
        self.assertIn('stage=platform_send status=cancelled', str(info.call_args_list))

    async def test_render_error_result_triggers_existing_fallback(self):
        executor = executor_module.ToolExecutor(
            SimpleNamespace(render_lock=asyncio.Semaphore(1)), None, None, None,
        )
        result = query_module.QueryResult(ok=True, hikari=Hikari_Model().error('render failed'))
        runner = SimpleNamespace(render=AsyncMock(return_value=None))
        self.assertEqual(await executor._send_rendered(runner, result, self.event()), 'failed')
        runner.render.side_effect = OSError('private-render-error')
        result.hikari = Hikari_Model().success({})
        self.assertEqual(await executor._send_rendered(runner, result, self.event()), 'failed')

    async def test_text_only_result_does_not_claim_an_image_was_sent(self):
        sender = SimpleNamespace(send_bytes=AsyncMock())
        executor = executor_module.ToolExecutor(
            SimpleNamespace(render_lock=asyncio.Semaphore(1)), sender, None, None,
        )
        result = query_module.QueryResult(ok=True, hikari=Hikari_Model().success({}), data={'wins': 23})
        runner = SimpleNamespace(render=AsyncMock(return_value=None))
        status = await executor._send_rendered(runner, result, self.event())
        self.assertEqual(status, 'skipped')
        sender.send_bytes.assert_not_awaited()
        text = executor._format_payload('account', result, image_status=status)
        self.assertNotIn('图片', text)
        self.assertIn('"wins":23', text)

        runner.render.return_value = b'fixture-image'
        status = await executor._send_rendered(runner, result, self.event())
        self.assertEqual(status, 'sent')
        text = executor._format_payload('account', result, image_status=status)
        self.assertIn('图片已经发给用户', text)

    def test_extraction_logs_contain_only_shape_summary(self):
        with patch.object(executor_module.logger, 'debug') as info:
            executor_module.ToolExecutor._log_extracted('account', {'private-key': 'private-player'})
        logs = str(info.call_args_list)
        self.assertIn('dict, 1 个键', logs)
        self.assertNotIn('private-key', logs)
        self.assertNotIn('private-player', logs)


class ImageCacheDiagnostics(unittest.IsolatedAsyncioTestCase):
    async def test_download_errors_are_summarized_per_report(self):
        logger = importlib.import_module(f"{ROOT.name}.hikari_core.core.diagnostics").logger

        def unavailable(request):
            return httpx.Response(503, text='private-response')

        data = [{'dogTag': f'https://private-host.invalid/{i}?token=private-token'} for i in range(12)]
        client = httpx.AsyncClient(transport=httpx.MockTransport(unavailable))
        with tempfile.TemporaryDirectory() as folder, patch.object(
            user_image_cache.httpx, 'AsyncClient', return_value=client,
        ), patch.object(logger, 'log') as log:
            self.assertIs(await user_image_cache.localize_user_images(data, cache_dir=Path(folder)), data)
        log.assert_called_once()
        line = log.call_args.args[1]
        self.assertIn('stage=image_cache status=degraded', line)
        self.assertIn('http_error=12', line)
        self.assertIn('unresolved=12', line)
        self.assertNotIn('private-', line)
        self.assertTrue(all(item['dogTag'].startswith('https://') for item in data))


if __name__ == "__main__":
    unittest.main()
