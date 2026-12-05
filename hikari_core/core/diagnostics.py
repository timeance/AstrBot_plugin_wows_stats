"""阶段诊断复用现有日志通道，只记录状态、耗时和调用方提供的脱敏摘要。"""

import asyncio
from contextlib import contextmanager
import logging
import time

logger = logging.getLogger('astrbot.plugin.astrbot_plugin_wows_stats')


@contextmanager
def diagnostic_stage(stage, **summary):
    started = time.monotonic()
    status = 'completed'
    try:
        yield summary
        status = summary.pop('status', status)
    except asyncio.CancelledError:
        status = 'cancelled'
        raise
    except Exception as exc:
        status = 'error'
        summary['error_type'] = type(exc).__name__
        raise
    finally:
        summary.pop('status', None)
        elapsed_ms = (time.monotonic() - started) * 1000
        # 调用方只传固定名称、类型和计数，禁止传入正文、URL、用户标识或异常文本。
        details = ' '.join(f'{key}={value}' for key, value in summary.items())
        level = {'error': logging.ERROR, 'failed': logging.WARNING,
                 'degraded': logging.WARNING}.get(status, logging.DEBUG)
        logger.log(level, f'[阶段诊断] stage={stage} status={status} '
                          f'elapsed_ms={elapsed_ms:.1f} {details}'.rstrip())
