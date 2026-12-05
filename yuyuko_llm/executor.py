"""LLM 工具的共享执行流程。

每个工具在 ``main.py`` 里只是一个薄壳（因为 ``@llm_tool`` 必须定义在那里），
真正的流程在这里，避免 12 份重复代码：

    限流检查 -> 查询（不渲染） -> 渲染发图给用户 -> 返回精简数据给 LLM

▍关于「发图给用户 + 给 LLM 文字」
图片对模型没有价值，但用户喜欢现有的排版。所以两边各拿各的：
用户收到和 ``wws`` 指令一模一样的渲染图，模型收到提取后的字段用来点评。

▍关于故障话术
返回给模型的是**行动指引**而非原始报错：网络波动让它提示重试，
程序异常让它引导用户加群反馈（见 ``guide.classify_error``）。
原因是这两类对用户的意义完全不同 —— 程序异常重试多少次都没用，
笼统回一句「稍后重试」只会让用户白试，问题也永远暴露不出来。
"""

from __future__ import annotations

import json
from typing import Any, Literal

from astrbot.api import logger

from .guide import (
    ERROR_EXCEPTION,
    ERROR_NETWORK,
    ToolGuard,
    classify_error,
    config_get_bool,
    humanize_error,
)
from .query import QueryResult, QueryRunner
from .tool_spec import IMAGE_FAILED_GUIDE, SERVER_CODE_HINT

__all__ = ["ToolExecutor"]


# 模型侧文本的上限：数据本身不大，但异常情况下兜一下，避免把 prompt 撑爆
MAX_PAYLOAD_CHARS = 6000
ImageStatus = Literal["skipped", "failed", "sent"]

class ToolExecutor:
    """把「一次工具调用」跑完：查数据、发图、组织给模型的返回值。"""

    def __init__(self, runtime, sender, guard: ToolGuard, platform_for, config=None):
        """
        Args:
            runtime: ``yuyuko_bot.runtime.CoreRuntime``，用来判断就绪与串行化渲染
            sender: ``yuyuko_bot.sender.OutputSender``
            guard: 限流与开关
            platform_for: 可调用对象，入参事件，返回 hikari 的 platform 值或 None
            config: AstrBot 配置（评价开关等）
        """
        self._runtime = runtime
        self._sender = sender
        self._guard = guard
        self._platform_for = platform_for
        self._config = config

    async def execute(
        self,
        event,
        command_text: str,
        extractor: str,
        tool_name: str = "",
        *,
        send_image: bool = True,
        select_index: int | None = None,
        battle_mode: str | None = None,
        inject_identity: bool = False,
        **extract_kwargs: Any,
    ) -> str:
        """执行一次工具调用，返回给模型的文本。

        Args:
            tool_name: 工具名，用于查它自己的开关（见 ``guide.TOOL_SWITCH_FIELDS``）。
            inject_identity: 是否需要「查自己」的账号上下文。
                为 True 时由插件解析绑定账号并注入，绕开 hikari me 模式的
                「平台 ID 当 accountId」问题（见 ``query.resolve_identity``）。
                查询类工具都要开；``roll`` 不需要账号，绑定类工具本身就是绑定操作，
                二者传 False 即可。
        """
        # 1) 总开关：关掉时给出明确说明，免得模型以为自己用错了参数
        if not self._guard.enabled():
            return "战绩查询工具当前已被机器人管理员关闭，请告知用户暂时无法查询。"

        # 2) 单个工具的开关
        if tool_name and not self._guard.tool_enabled(tool_name):
            return f"工具 {tool_name} 已被机器人管理员单独关闭，请告知用户该功能暂不可用。"

        # 3) 就绪门控：首次启动要下模板与战舰资源
        if not self._runtime.is_ready():
            return "战绩查询功能正在初始化（首次使用需下载资源），请让用户稍等一会儿再试。"

        # 4) 平台校验
        platform = self._platform_for(event)
        if platform is None:
            return "当前消息平台不支持战绩查询。"

        # 5) 限流
        session = event.unified_msg_origin
        limited = self._guard.check(session)
        if limited:
            return limited

        runner = QueryRunner(
            platform=platform,
            platform_id=event.get_sender_id(),
            bot_id=event.get_self_id(),
            group_id=event.get_group_id(),
        )

        result = await runner.run(
            command_text,
            extractor,
            select_index=select_index,
            battle_mode=battle_mode,
            inject_identity=inject_identity,
            **extract_kwargs,
        )

        # 6) 需要用户二次选择：把候选列表交给模型转述，不发图
        if result.need_select:
            return result.message

        if not result.ok:
            return self._format_error(result)

        # 7) 渲染发图：和 wws 指令走同一套渲染与发送逻辑
        image_status = await self._send_rendered(runner, result, event) if send_image else "skipped"
        return self._format_payload(extractor, result, image_status=image_status)

    async def _send_rendered(self, runner: QueryRunner, result: QueryResult, event) -> ImageStatus:
        """返回本轮图片的处理结果。"""
        try:
            async with self._runtime.render_lock:
                data = await runner.render(result)
        except Exception as e:
            self._log_failure("渲染", e)
            return "failed"

        if not data:
            if result.hikari is not None and result.hikari.Status == 'error':
                return "failed"
            return "skipped"

        try:
            await self._sender.send_bytes(event, result.hikari, data)
        except Exception:
            # 保存和发送阶段已记录对应异常。
            return "failed"
        return "sent"

    @staticmethod
    def _log_failure(stage: str, exc: BaseException) -> None:
        """按故障类型记不同级别，便于线上快速区分「我们的 bug」和「网络抖动」。"""
        if classify_error(exc) == ERROR_EXCEPTION:
            logger.error(f"LLM 工具{stage}图片失败（程序异常，需要排查） error_type={type(exc).__name__}")
        else:
            logger.warning(f"LLM 工具{stage}图片失败（网络类，可重试） error_type={type(exc).__name__}")

    @staticmethod
    def _format_error(result: QueryResult) -> str:
        """失败信息交给话术层换成行动指引。

        ``network`` / ``exception`` 两类**不把原始报错交给模型** ——
        那些是给开发者看的堆栈与英文异常，转述给用户毫无意义还容易吓人。
        """
        if result.error_kind in (ERROR_NETWORK, ERROR_EXCEPTION):
            return humanize_error("", result.error_kind)
        return humanize_error(result.message, result.error_kind)

    @staticmethod
    def _log_extracted(extractor: str, payload: Any) -> None:
        """记录数据形状和数量，避免将账号与战绩正文写入日志。"""
        try:
            if isinstance(payload, str):
                summary = f"str({len(payload)}字)"
            elif isinstance(payload, dict):
                summary = f"dict, {len(payload)} 个键"
            elif isinstance(payload, list):
                summary = f"list, {len(payload)} 项"
            else:
                summary = type(payload).__name__

            # 判断「有没有真的提到东西」：空 dict/空列表/空串都算没提到
            empty = payload is None or payload == {} or payload == [] or payload == ""
            logger.debug(
                f"[战绩提取] 类型={extractor} 结果={'EMPTY' if empty else summary}"
            )
        except Exception as e:  # noqa: BLE001
            logger.debug(f"[战绩提取] 日志输出失败 error_type={type(e).__name__}")

    def _format_payload(
        self,
        extractor: str,
        result: QueryResult,
        *,
        image_status: ImageStatus = "skipped",
    ) -> str:
        """把提取结果压成给模型的文本。"""
        payload = result.data
        self._log_extracted(extractor, payload)
        guidance = f"{IMAGE_FAILED_GUIDE}\n" if image_status == "failed" else ""

        # 字符串结果（如「绑定成功」「切换绑定成功，当前绑定账号…」）：直接转达即可，
        # 不必包成 JSON，否则模型容易把简单消息读成结构化数据再啰嗦一遍
        if isinstance(payload, str):
            text = payload.strip()
            if not text:
                return guidance + "操作已完成，但没有返回可读信息，请如实告知用户。"
            head = f"操作已成功，以下是系统返回的原话，请自然地向用户转述。{SERVER_CODE_HINT}\n"
            return guidance + head + self._clip(text, MAX_PAYLOAD_CHARS)

        if not payload:
            return guidance + "查询成功，但没有提取到可读数据（可能是该账号在该条件下没有记录），请如实告知用户。"

        try:
            text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            text = str(payload)

        if len(text) > MAX_PAYLOAD_CHARS:
            text = text[:MAX_PAYLOAD_CHARS] + "…（数据过长已截断）"

        head = "以下是用户要查询的战绩数据（JSON），请据此作答"
        if self._evaluate_enabled():
            head += "，并用自然的语气点评一下玩家的表现（水平、风格、亮点或不足）"
        head += "。"
        if image_status == "sent":
            head += "图片已经发给用户了，不需要再把数据罗列一遍。"
        return guidance + head + "\n\n" + text

    @staticmethod
    def _clip(text: str, limit: int) -> str:
        return text if len(text) <= limit else text[:limit] + "…（已截断）"

    def _evaluate_enabled(self) -> bool:
        """评价开关；关掉时只让模型转述数据，不引导点评。"""
        return config_get_bool(self._config, "llm_tool_evaluate", True)
