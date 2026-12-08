"""Offline regression checks against an installed, real AstrBot package."""

import asyncio
from base64 import b64decode
import gzip
import importlib
import json
import logging
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
plugin = importlib.import_module(f"{ROOT.name}.main")

import httpx
from astrbot.core.log import LogManager
from astrbot.core.provider.register import llm_tools
from astrbot.core.star.filter.command import CommandFilter, GreedyStr
from astrbot.core.star.star_handler import star_handlers_registry
http_client = importlib.import_module(f"{ROOT.name}.hikari_core.core.http_client")
utils = importlib.import_module(f"{ROOT.name}.hikari_core.core.utils")
api = importlib.import_module(f"{ROOT.name}.hikari_core.features.api")
system = importlib.import_module(f"{ROOT.name}.hikari_core.features.system")


class ApiKeyConfiguration(unittest.TestCase):
    def test_foreign_or_stale_hikari_modules_cannot_break_plugin_reload(self):
        import subprocess
        import textwrap

        code = textwrap.dedent(f"""
            import importlib, sys, types
            sys.path.insert(0, {str(ROOT.parent)!r})
            foreign = types.ModuleType('hikari_core')
            foreign.__path__ = []
            render = types.ModuleType('hikari_core.Html_Render')
            sys.modules['hikari_core'] = foreign
            sys.modules['hikari_core.Html_Render'] = render
            first = importlib.import_module({ROOT.name + '.main'!r})
            assert first.Hikari_Model.__module__.startswith({ROOT.name + '.hikari_core.'!r})
            for name in list(sys.modules):
                if name == {ROOT.name!r} or name.startswith({ROOT.name + '.'!r}):
                    del sys.modules[name]
            second = importlib.import_module({ROOT.name + '.main'!r})
            assert second.Hikari_Model is not first.Hikari_Model
            assert sys.modules['hikari_core'] is foreign
            assert sys.modules['hikari_core.Html_Render'] is render
            assert not hasattr(render, 'BrowserRenderError')
        """)
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_supported_platform_mapping_preserves_upstream_identity_types(self):
        for platform, expected in (("aiocqhttp", "QQ"), ("qq_official", "QQ_OFFICIAL"), ("lark", "LARK")):
            event = SimpleNamespace(get_platform_name=lambda: platform)
            self.assertEqual(plugin._platform_of(event), expected)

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
        core_config = importlib.import_module(f"{ROOT.name}.hikari_core.core.config")

        with (
            patch.object(core_config, "hikari_config", core_config.Config_Model()),
            patch.object(core_config.logger, "info") as info,
            patch(f"{ROOT.name}.hikari_core.core.cache_utils.initial_cache_file"),
            patch(f"{ROOT.name}.hikari_core.core.admin.load_admin_cache"),
            patch(f"{ROOT.name}.hikari_core.core.admin.generate_check_admin", return_value=None),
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
    async def test_lark_explicit_account_reaches_the_query_handler(self):
        hikari_core = importlib.import_module(f"{ROOT.name}.hikari_core")

        analyze = hikari_core.analyze_command
        handler = AsyncMock(side_effect=lambda model: model.success('synthetic result'))

        async def parse(model):
            model = await analyze(model)
            self.assertEqual(model.Status, 'init')
            self.assertEqual(model.Input.Search_Type, 3)
            self.assertEqual(model.Input.Server, 'asia')
            self.assertEqual(model.Input.AccountName, 'synthetic-name')
            model.Function = handler
            return model

        with patch.object(hikari_core, 'analyze_command', side_effect=parse):
            result = await hikari_core.init_hikari_no_output(
                platform='LARK', PlatformId='ou_user', BotId='ou_bot',
                command_text='asia synthetic-name recent 7',
            )
        self.assertEqual(result.Status, 'success')
        handler.assert_awaited_once()

    async def test_lark_self_queries_and_bindings_explain_the_upstream_limit(self):
        hikari_core = importlib.import_module(f"{ROOT.name}.hikari_core")
        QueryRunner = importlib.import_module(f"{ROOT.name}.yuyuko_llm.query").QueryRunner

        with patch.object(httpx.AsyncClient, 'send', new=AsyncMock(
            side_effect=AssertionError('Unexpected network request'),
        )) as network, patch.object(http_client, 'get_client_yuyuko', new=AsyncMock()) as client:
            for command in ('me', 'recent 7', 'bind asia synthetic-name', 'bind_list', 'change_bind', 'delete_bind'):
                with self.subTest(command=command):
                    result = await hikari_core.init_hikari_no_output(
                        platform='LARK', PlatformId='ou_user', BotId='ou_bot', command_text=command,
                    )
                    self.assertEqual(result.Status, 'failed')
                    self.assertIn('服务器和游戏昵称', str(result.Output.Data))
            result = await QueryRunner('LARK', 'ou_user', 'ou_bot').run('me', 'account', inject_identity=True)
            self.assertFalse(result.ok)
            self.assertIn('服务器和游戏昵称', result.message)
            client.assert_not_awaited()
            network.assert_not_awaited()

    async def test_official_bind_resolution_uses_the_binding_platform(self):
        query = importlib.import_module(f"{ROOT.name}.yuyuko_llm.query")
        client = SimpleNamespace(get=AsyncMock(return_value=httpx.Response(200, json={
            "code": 200, "data": [{"accountId": 123, "userName": "Synthetic", "server": "asia", "defaultId": True}],
        })))
        with patch.object(query, '_IDENTITY_CACHE', {}), patch.object(
            http_client, 'get_client_yuyuko', new=AsyncMock(return_value=client),
        ):
            identity = await query.resolve_identity('QQ_OFFICIAL', 'synthetic-official-user')
        self.assertEqual(identity['account_id'], '123')
        self.assertEqual(client.get.await_args.kwargs['params'], {
            'platformType': 'QQ_OFFICIAL', 'platformId': 'synthetic-official-user',
        })

    async def test_cache_refresh_keeps_result_without_logging_upstream_payload(self):
        client = SimpleNamespace(post=AsyncMock(side_effect=[
            httpx.Response(200, json={'code': 201, 'data': {'DEV': 'fixture'}}),
            httpx.Response(200, json={'code': 200, 'message': 'private-cache-response'}),
        ]))

        async def fetch(cache_data, key, url):
            cache_data[key] = '舰船战绩'

        with patch.object(api, 'get_client_yuyuko', new=AsyncMock(return_value=client)), \
             patch.object(api, 'get_wg_info', side_effect=fetch), \
             patch.object(api.logger, 'success') as log:
            self.assertTrue(await api.check_yuyuko_cache(plugin.Hikari_Model(), 'asia', 1))
        self.assertEqual(client.post.await_count, 2)
        payload = client.post.await_args.kwargs['json']['data']
        self.assertEqual(json.loads(gzip.decompress(b64decode(payload))), {'DEV': '舰船战绩'})
        self.assertNotIn('private-cache-response', str(log.call_args_list))

    async def test_nation_list_failure_logs_only_stage_and_error_type(self):
        for get, error_type in (
            (AsyncMock(side_effect=httpx.ConnectError('https://private-url.invalid/?token=private-token')), 'ConnectError'),
            (AsyncMock(return_value=httpx.Response(200, content=b'private-response-body')), 'JSONDecodeError'),
        ):
            with self.subTest(error_type=error_type), \
                 patch.object(api, 'get_client_yuyuko', new=AsyncMock(return_value=SimpleNamespace(get=get))), \
                 patch.object(api.logger, 'error') as log:
                self.assertIsNone(await api.get_nation_list(plugin.Hikari_Model()))
            logs = str(log.call_args_list)
            self.assertIn('stage=nation_list status=error', logs)
            self.assertIn(error_type, logs)
            for private in ('private-url', 'private-token', 'private-response-body'):
                self.assertNotIn(private, logs)

    async def test_yuyuko_diagnostics_cover_http_failures_without_private_data(self):
        diagnostic_stage = importlib.import_module(f"{ROOT.name}.hikari_core.core.diagnostics").diagnostic_stage
        logger = importlib.import_module(f"{ROOT.name}.hikari_core.core.diagnostics").logger

        broker = SimpleNamespace(publish=Mock())

        def respond(request):
            if request.method == 'POST':
                raise httpx.ConnectTimeout('private-transport-detail', request=request)
            return httpx.Response(503, json={'message': 'private-response-body'})

        self.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.DEBUG)
        with patch.object(LogManager, '_log_broker', None), patch.object(
            logger, 'handlers', list(logger.handlers),
        ):
            LogManager.set_queue_handler(logger, broker)
            async with http_client.YuyukoClient(transport=httpx.MockTransport(respond)) as client:
                response = await client.get(
                    'https://private-host.invalid/private-path?token=private-query',
                    headers={'Authorization': 'private-authorization'},
                )
                self.assertEqual(response.status_code, 503)
                with self.assertRaises(httpx.ConnectTimeout):
                    await client.post('https://example.invalid/')
            with self.assertRaises(asyncio.CancelledError):
                with diagnostic_stage('cancel_fixture'):
                    raise asyncio.CancelledError()
            logger.setLevel(logging.WARNING)
            with diagnostic_stage('suppressed_fixture'):
                pass

        logs = str(broker.publish.call_args_list)
        for secret in ('private-host', 'private-path', 'private-query',
                       'private-authorization', 'private-response-body', 'private-transport-detail'):
            self.assertNotIn(secret, logs)
        for field in ('stage=yuyuko_http', 'status=error', 'http_status=503',
                      'elapsed_ms=', 'error_type=ConnectTimeout', 'status=cancelled'):
            self.assertIn(field, logs)
        self.assertNotIn('suppressed_fixture', logs)
        for call in broker.publish.call_args_list:
            entry = call.args[0]
            self.assertEqual(entry['source'], 'plugin')
            self.assertEqual(entry['plugin_name'], 'astrbot_plugin_wows_stats')

    async def test_query_business_failure_is_not_reported_as_completed(self):
        handle_yuyuko_errors = importlib.import_module(f"{ROOT.name}.hikari_core.core.http_error_handler").handle_yuyuko_errors
        logger = importlib.import_module(f"{ROOT.name}.hikari_core.core.diagnostics").logger
        Hikari_Model = importlib.import_module(f"{ROOT.name}.hikari_core.core.model").Hikari_Model

        @handle_yuyuko_errors()
        async def query(hikari):
            hikari.Output.Yuyuko_Code = 403
            return hikari.failed('private-query-response')

        with patch.object(logger, 'log') as info:
            result = await query(Hikari_Model())
        self.assertEqual(result.Status, 'failed')
        logs = str(info.call_args_list)
        self.assertIn('status=failed', logs)
        self.assertIn('api_code=403', logs)
        self.assertNotIn('private-query-response', logs)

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
