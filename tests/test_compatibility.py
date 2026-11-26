"""Offline regression checks against an installed, real AstrBot package."""

import importlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
plugin = importlib.import_module(f"{ROOT.name}.main")

import httpx
from astrbot.core.provider.register import llm_tools
from astrbot.core.star.filter.command import CommandFilter, GreedyStr
from astrbot.core.star.star_handler import star_handlers_registry
from hikari_core.core import http_client, utils
from hikari_core.features import system


class ApiKeyConfiguration(unittest.TestCase):
    def test_default_custom_and_empty_api_keys(self):
        mapping = importlib.import_module(f"{ROOT.name}.yuyuko_bot.config")
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["wows_token"]["default"], mapping.DEFAULT_WOWS_TOKEN)
        with patch.object(mapping.StarTools, "get_data_dir", return_value=Path("unused-cache")):
            self.assertEqual(mapping.build_hikari_config({})["token"], mapping.DEFAULT_WOWS_TOKEN)
            for value in (None, "", "   "):
                with self.subTest(value=value):
                    self.assertEqual(
                        mapping.build_hikari_config({"wows_token": value})["token"],
                        mapping.DEFAULT_WOWS_TOKEN,
                    )
            self.assertEqual(
                mapping.build_hikari_config({"wows_token": "  test-custom-api-key  "})["token"],
                "test-custom-api-key",
            )

    def test_startup_logs_do_not_expose_credentials(self):
        from hikari_core.core import config as core_config

        with (
            patch.object(core_config, "hikari_config", core_config.Config_Model()),
            patch.object(core_config.logger, "info") as info,
            patch("hikari_core.core.cache_utils.initial_cache_file"),
            patch("hikari_core.core.admin.load_admin_cache"),
            patch("hikari_core.core.admin.generate_check_admin", return_value=None),
        ):
            core_config.set_hikari_config(
                token="test-private-api-key", Authorization="test-private-authorization",
                local_test=True, game_path="unused-cache",
            )
            self.assertEqual(core_config.hikari_config.token, "test-private-api-key")
            self.assertEqual(core_config.hikari_config.Authorization, "test-private-authorization")
            logs = str(info.call_args_list)
            self.assertNotIn("test-private-api-key", logs)
            self.assertNotIn("test-private-authorization", logs)
            self.assertTrue(info.called)


class AstrBotCompatibility(unittest.TestCase):
    def test_command_and_tools_registered(self):
        handlers = star_handlers_registry.star_handlers_map.values()
        command = next(h for h in handlers if h.handler is plugin.WowsYuyuko.wws)
        command_filter = next(f for f in command.event_filters if isinstance(f, CommandFilter))
        self.assertEqual(command_filter.validate_and_convert_params([], {"args": GreedyStr}), {"args": ""})
        self.assertEqual(
            command_filter.validate_and_convert_params(["ship", "me", "Yamato"], {"args": GreedyStr}),
            {"args": "ship me Yamato"},
        )
        names = {tool.name for tool in llm_tools.func_list if tool.name.startswith("wws_")}
        self.assertEqual(names, {
            "wws_account", "wws_ship", "wws_recent", "wws_recent_random",
            "wws_recent_rank", "wws_ship_recent", "wws_recent_battles",
            "wws_ships", "wws_roll_ship", "wws_bind", "wws_bind_list", "wws_bind_change",
        })


class HttpxCompatibility(unittest.IsolatedAsyncioTestCase):
    async def test_wg_client_with_and_without_proxy(self):
        for proxy in (None, "http://127.0.0.1:7890"):
            with self.subTest(proxy=proxy), patch.object(http_client.hikari_config, "proxy", proxy):
                client = await http_client.create_client_wg()
                try:
                    self.assertIsInstance(client, httpx.AsyncClient)
                    request = client.build_request("GET", "https://example.invalid/")
                    self.assertEqual(request.url.host, "example.invalid")
                finally:
                    await client.aclose()
                    http_client._client_wg = None

    async def test_download_accepts_current_httpx_proxy_parameter(self):
        real_client = httpx.AsyncClient
        transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"fixture"))
        def client_factory(**kwargs):
            return real_client(transport=transport, **kwargs)
        with tempfile.TemporaryDirectory() as folder, patch.object(utils.httpx, "AsyncClient", side_effect=client_factory):
            target = Path(folder) / "download.txt"
            await utils.download("https://example.invalid/test", target)
            self.assertEqual(target.read_bytes(), b"fixture")


class TemplateCompatibility(unittest.TestCase):
    def run_update(self, responder):
        real_client = httpx.Client
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "help-zh.html"
            target.write_text("bundled v6", encoding="utf-8")
            with patch.object(system, "template_path", root), patch.object(
                system.httpx, "Client", side_effect=lambda: real_client(transport=httpx.MockTransport(responder))
            ):
                result = system.update_template()
            return result, target.read_text(encoding="utf-8"), sorted(p.name for p in root.iterdir())

    def test_legacy_manifest_does_not_replace_bundled_help(self):
        requests = []
        def respond(request):
            requests.append(str(request.url))
            return httpx.Response(200, json=[{"help-zh.html": "https://example.invalid/old"}])
        result, text, files = self.run_update(respond)
        self.assertFalse(result)
        self.assertEqual(text, "bundled v6")
        self.assertEqual(files, ["help-zh.html"])
        self.assertEqual(len(requests), 1)

    def test_http_error_cannot_overwrite_template(self):
        manifest = {name: f"https://example.invalid/{name}" for name in (*system.RENDER_ASSETS, "help-zh.html")}
        def respond(request):
            if str(request.url) == system.TEMPLATE_MANIFEST_URL:
                return httpx.Response(200, json=manifest)
            return httpx.Response(404, content=b"not a template")
        result, text, files = self.run_update(respond)
        self.assertFalse(result)
        self.assertEqual(text, "bundled v6")
        self.assertEqual(files, ["help-zh.html"])

    def test_compatible_manifest_still_updates(self):
        manifest = {name: f"https://example.invalid/{name}" for name in (*system.RENDER_ASSETS, "help-zh.html")}
        def respond(request):
            if str(request.url) == system.TEMPLATE_MANIFEST_URL:
                return httpx.Response(200, json=manifest)
            return httpx.Response(200, content=b"updated")
        result, text, files = self.run_update(respond)
        self.assertTrue(result)
        self.assertEqual(text, "updated")
        self.assertEqual(len(files), 3)




if __name__ == "__main__":
    unittest.main()
