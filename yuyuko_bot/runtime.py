"""hikari-core 的启动、就绪判断与收尾。

`set_hikari_config` 不是协程，内部还要同步拉模板清单 + 战舰资源（HikariBot-Official
的 `start.py` 同样是模块级同步调用），所以放线程里跑，别堵 AstrBot 的事件循环。
"""

import asyncio
import shutil

from astrbot.api import logger

from ..hikari_core import get_cache_file, set_hikari_config

from .config import build_hikari_config

# 启动配置的上限：超时就不再干等，转由 `is_ready()` 按「未就绪」提示用户
STARTUP_TIMEOUT = 300.0

# hikari-core 的缓存目录下，本插件放渲染产物与临时文件的子目录
TEMP_DIR_NAME = "file_img_temp"


class CoreRuntime:
    """持有 hikari-core 的启动任务，并负责它的就绪状态与资源回收。"""

    def __init__(self, config):
        self._config = config
        self._startup_task: asyncio.Task | None = None
        # 指令与 LLM 工具串行访问共享的 Hikari HTTP 客户端和配置。
        # 惰性绑定事件循环：AstrBot 会在不同阶段创建本对象，导入期可能还没有运行中的 loop。
        self._render_lock: asyncio.Semaphore | None = None
        self._render_lock_loop: asyncio.AbstractEventLoop | None = None

    @property
    def render_lock(self) -> asyncio.Semaphore:
        """返回当前事件循环上的渲染信号量（同一循环内复用同一个）。"""
        loop = asyncio.get_running_loop()
        if self._render_lock is None or self._render_lock_loop is not loop:
            self._render_lock = asyncio.Semaphore(1)
            self._render_lock_loop = loop
        return self._render_lock

    async def start(self) -> None:
        """下发配置并启动 hikari-core（同步重活都在线程里，超时不阻塞事件循环）。"""
        logger.info("开始初始化wows-yuyuko插件")
        try:
            self._startup_task = asyncio.create_task(asyncio.to_thread(self._setup))
            await asyncio.wait_for(
                asyncio.shield(self._startup_task), timeout=STARTUP_TIMEOUT
            )
        except asyncio.TimeoutError:
            # shield 保证首次下载不会因为超时而半途被取消，后台继续跑完
            logger.warning(
                f"wows-yuyuko插件初始化超过 {STARTUP_TIMEOUT:.0f}s 仍未完成"
                "（首次使用需下载模板与战舰资源），将在后台继续，就绪前会提示用户稍后再试"
            )
        except Exception as e:
            logger.exception(f"wows-yuyuko插件初始化失败: {e}")

    def _setup(self) -> None:
        """在线程里执行 hikari-core 的同步启动配置。"""
        set_hikari_config(**build_hikari_config(self._config))
        # set_hikari_config 内部已 initial_cache_file()，此时缓存目录才是配置后的那个
        get_temp_dir().mkdir(parents=True, exist_ok=True)

    def is_ready(self) -> bool:
        """hikari-core 是否已经就绪（配置下发完成且没抛异常）。"""
        task = self._startup_task
        if task is None or not task.done():
            return False
        return task.exception() is None

    @staticmethod
    async def shutdown() -> None:
        """停调度器并清理插件生成的图片文件。"""
        _shutdown_scheduler()
        await clean_temp_dir()


def get_cache_dir():
    """hikari-core 当前的缓存目录（必须在 `set_hikari_config` 之后读取才有意义）。"""
    return get_cache_file()


def get_temp_dir():
    """渲染产物与临时文件的落盘目录。"""
    return get_cache_dir() / TEMP_DIR_NAME


async def clean_temp_dir() -> None:
    """删除本插件的截图落盘目录（不存在则跳过）；不动 browsers / ship_cache。"""
    temp_dir = get_temp_dir()
    if temp_dir.is_dir():
        await asyncio.to_thread(shutil.rmtree, temp_dir)


def _shutdown_scheduler() -> None:
    """停掉 hikari-core 的 APScheduler 定时任务。"""
    from ..hikari_core.core.config import _scheduler

    # local_test=True 时不会启动定时任务，此时 shutdown 会抛 SchedulerNotRunningError
    if _scheduler.running:
        _scheduler.shutdown()
        logger.info("hikari-core 定时任务已停止")
