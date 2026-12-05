"""Render through AstrBot's configured T2I service, without a local browser."""

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import io
from pathlib import Path

from PIL import Image
from ..core.diagnostics import diagnostic_stage

_renderer = ContextVar("yuyuko_renderer", default=None)


class BrowserRenderError(RuntimeError):
    """The configured image service could not produce a usable image."""


@contextmanager
def render_scope(render, umo):
    token = _renderer.set((render, umo))
    try:
        yield
    finally:
        _renderer.reset(token)


def _read_image(path, image_type):
    source = Path(path)
    if not source.is_file():
        raise BrowserRenderError("渲染服务未返回可用的本地图片")
    with Image.open(source) as image:
        output = io.BytesIO()
        if image_type == "jpeg":
            image = image.convert("RGB")
        image.save(output, format=image_type.upper())
        return output.getvalue()


async def html_to_pic(html: str, type=None, **kwargs) -> bytes:
    width = kwargs.get("viewport", {}).get("width", 1200)
    try:
        with diagnostic_stage('render_service'):
            renderer = _renderer.get()
            if renderer is None:
                raise BrowserRenderError("请通过 AstrBot 调用图片渲染")
            render, umo = renderer
            source = await asyncio.wait_for(render(
                "{{ html | safe }}", {"html": html}, return_url=False,
                options={"full_page": True, "type": "png", "viewport_width": width,
                         "device_scale_factor_level": "normal"},
                umo=umo,
            ), timeout=60)
        with diagnostic_stage('image_decode', format=type or 'jpeg') as summary:
            data = await asyncio.to_thread(_read_image, source, type or "jpeg")
            summary['bytes'] = len(data)
            return data
    except BrowserRenderError:
        raise
    except Exception as exc:
        raise BrowserRenderError("图片生成失败，请检查 AstrBot 的 t2i_endpoint 配置与渲染服务") from exc
