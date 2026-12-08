"""战舰世界-Yuyuko 插件的实现包。

`main.py` 只保留 AstrBot 接入层（指令注册 + Star 子类），具体实现拆在这里：

- `config.py`         AstrBot 配置 -> hikari-core 配置的映射
- `runtime.py`        hikari-core 的启动 / 就绪判断 / 收尾
- `selection.py`      「等用户回复序号」的选择流程
- `sender.py`         渲染结果的落盘与发送
- `logging_bridge.py` 把 hikari-core 的 loguru 日志接进 AstrBot 的日志系统

内置 Hikari 使用插件包内相对导入，日志桥接在加载业务模块前安装。
"""

# 装日志桥接，必须在导入 hikari_core 之前（详见 logging_bridge）
from .logging_bridge import install as install_logging_bridge  # noqa: E402

install_logging_bridge()

from .runtime import CoreRuntime  # noqa: E402,F401
from .selection import SelectionManager  # noqa: E402,F401
from .sender import OutputSender, reply_text  # noqa: E402,F401
