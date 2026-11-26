"""将 Nunjucks 模板、脚本、样式和本地图片打包为可提交给 T2I 服务的 HTML。

模板使用 Nunjucks 专有语法，仍在出图服务的浏览器内执行。
本插件仅打包资源；数据预处理由调用方完成，不启动本地浏览器。
"""

import json
import base64
import mimetypes
import re
from urllib.parse import urlsplit
from urllib.request import url2pathname
from pathlib import Path
from typing import Optional

from .constants import template_path
from .render_helpers import _BA_EM, _SERVER_CN  # noqa: PLC2701  复用同一份真值表，避免两份漂移

# 外壳要引的两个本地资源（与 main-v6.js / echarts.js 同级放在 Template/ 下）
RENDER_ASSETS = ('nunjucks.min.js', 'hikari-render.js')

# 模板之间的引用方式。extends 也一起收，虽然 v6 目前没用，但漏掉会很难查。
_IMPORT_PATTERN = r"""{%-?\s*(?:from|import|include|extends)\s+['"]([^'"]+)['"]"""


class JsRenderError(Exception):
    """浏览器端渲染相关的组装错误（缺资源 / 缺模板）。"""


def _root(root: Optional[Path] = None) -> Path:
    return Path(root) if root else Path(template_path)


def assert_assets(root: Optional[Path] = None) -> None:
    """检查本地渲染资源是否齐备。缺了就直接报错，别让它悄悄退化成"白页"。"""
    base = _root(root)
    missing = [name for name in RENDER_ASSETS if not (base / name).exists()]
    if missing:
        raise JsRenderError(
            f'浏览器端渲染需要 {base} 下存在 {" / ".join(RENDER_ASSETS)}，缺少: {", ".join(missing)}'
        )


def collect_templates(entry: str, root: Optional[Path] = None) -> dict:
    """从入口模板出发，递归收集它引用到的全部模板源码。

    Args:
        entry: 入口模板文件名（相对 template_path，如 ``wws-clan-v6.html``）
        root: 模板根目录，缺省用 ``constants.template_path``

    Returns:
        {模板名: 源码}，键与模板里的引用写法一致（如 ``partials/clan-v6-macros.html``）
    """
    import re

    base = _root(root)
    entry_path = base / entry
    if not entry_path.exists():
        raise JsRenderError(f'找不到入口模板: {entry_path}')

    gathered: dict = {}
    pending = [entry]
    while pending:
        name = pending.pop()
        if name in gathered:
            continue
        path = base / name
        if not path.exists():
            raise JsRenderError(f'模板 {name} 被引用但不存在（来自 {entry} 的引用链）')
        source = path.read_text(encoding='utf-8')
        gathered[name] = source
        pending.extend(re.findall(_IMPORT_PATTERN, source, re.S))
    return gathered


def compat_tables() -> dict:
    """浏览器端兼容层需要的真值表。

    ▍**不要**在 JS 侧另抄一份：``ba_text_em`` 的字表是字体实测数据，
      近似实现会让 logo 宽度跑偏（文本全对、像素对不上）；``server_cn`` 的别名表
      同理。这里直接把 Python 侧的真值序列化过去，保证两边永远一致。
    """
    return {
        'baEm': dict(_BA_EM),
        'serverCn': dict(_SERVER_CN),
    }


def _asset_url(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    return f'data:{mime};base64,' + base64.b64encode(path.read_bytes()).decode('ascii')


def _portable_data(value, roots):
    if isinstance(value, dict):
        return {key: _portable_data(item, roots) for key, item in value.items()}
    if isinstance(value, list):
        return [_portable_data(item, roots) for item in value]
    if isinstance(value, str) and value.startswith('file:'):
        uri = urlsplit(value)
        path = Path(url2pathname(uri.path)).resolve()
        if uri.netloc not in ('', 'localhost') or not any(path.is_relative_to(root) for root in roots):
            raise JsRenderError('图片引用超出插件资源目录')
        if path.suffix.lower() not in {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.bmp'}:
            raise JsRenderError('不支持的本地图片格式')
        return _asset_url(path)
    return value


def _portable_templates(templates, root):
    # Expand only the fixed asset references used by the bundled templates.
    pattern = r'{{\s*template_path\.as_uri\(\)\s*}}/([\w.-]+)'
    cache = {}
    def replace(match):
        name = match[1]
        if name not in cache:
            path = root / name
            if not path.is_file():
                return match[0]
            cache[name] = _asset_url(path)
        return cache[name]
    return {name: re.sub(pattern, replace, source) for name, source in templates.items()}


def build_payload(
    entry: str,
    data,
    *,
    root: Optional[Path] = None,
    asset_base: Optional[str] = None,
    frozen_time: Optional[float] = None,
) -> dict:
    """打包成浏览器端需要的载荷。

    Args:
        entry: 入口模板文件名
        data: 渲染数据（已完成 enrich 等预处理）
        root: 模板根目录
        asset_base: 资源前缀，缺省 about:blank；内置模板的实际资源均已内嵌
        frozen_time: 冻结 ``time.time()``（仅回归比对用；不传则用浏览器当前时间）

    ▍``assets`` 是模板目录的**顶层文件名清单**（只给文件名，不含路径）。浏览器侧拿它实现
    ``asset_exists('echarts.js')`` —— 只有一个进程能看文件系统，就是这里；模板里要判断
    「某个本地资源在不在」时必须走它，别用 pathlib 运算（JS 侧没有，条件会静默恒假）。
    """
    base = _root(root)
    from .cache_utils import get_cache_file
    payload = {
        'entry': entry,
        'templates': _portable_templates(collect_templates(entry, base), base),
        'data': _portable_data(data, (base.resolve(), get_cache_file().resolve())),
        'assetBase': asset_base or 'about:blank',
        # 顶层文件（echarts.js / main-v6.js / 各 css 都在这一层）。目录本身不在清单里。
        'assets': sorted(item.name for item in base.iterdir() if item.is_file()),
        'frozenTime': frozen_time,
    }
    payload.update(compat_tables())
    return payload


def _escape_for_script(value) -> str:
    """把 JSON 放进 <script> 里必须转义 '<'。

    模板源码本身含 ``</script>``（页面要引 echarts 之类），不转义会提前闭合脚本块、
    整页直接崩。``\\u003c`` 是合法 JSON 转义，解析结果不变。
    """
    return json.dumps(value, ensure_ascii=False).replace('<', '\\u003c')


def render_shell(
    entry: str,
    data,
    *,
    root: Optional[Path] = None,
    template_path_uri: Optional[str] = None,
    frozen_time: Optional[float] = None,
) -> str:
    """组装「浏览器端渲染」用的外壳 HTML（可直接交给 ``html_to_pic``）。

    外壳包含内嵌的 nunjucks、模板载荷、渲染器和一次 boot 调用。
    浏览器打开后 hikari-render.js 会用内联的模板与数据渲染出真正的整页，
    并置 ``window.__hikari_render_done``，兼容服务可读取此标记。

    Args:
        entry: 入口模板文件名
        data: 渲染数据（已完成预处理）
        root: 模板根目录，缺省 ``constants.template_path``
        template_path_uri: 可选资源前缀，默认使用内嵌资源
        frozen_time: 冻结 ``time.time()``（仅回归比对用）
    """
    base = _root(root)
    assert_assets(base)
    payload = build_payload(entry, data, root=base, asset_base=template_path_uri, frozen_time=frozen_time)
    return (
        '<!DOCTYPE html>\n'
        '<html lang="zh-cn">\n'
        '<head>\n'
        '<meta charset="utf-8">\n'
        f'<script src="{_asset_url(base / "nunjucks.min.js")}"></script>\n'
        f'<script id="hikari-payload" type="application/json">{_escape_for_script(payload)}</script>\n'
        f'<script src="{_asset_url(base / "hikari-render.js")}"></script>\n'
        '<script>window.HikariRender.boot();</script>\n'
        '</head>\n'
        '<body></body>\n'
        '</html>\n'
    )
