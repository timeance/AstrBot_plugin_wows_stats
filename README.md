# 战舰世界战绩查询

[![CI](https://github.com/timeance/AstrBot_plugin_wows_stats/actions/workflows/ci.yml/badge.svg)](https://github.com/timeance/AstrBot_plugin_wows_stats/actions/workflows/ci.yml)
![AstrBot](https://img.shields.io/badge/AstrBot-%3E%3D4.29.4%2C%3C5-blue)
![Python](https://img.shields.io/badge/Python-3.12%2B-blue)

基于 Yuyuko API 的 AstrBot 战舰世界战绩插件。支持账号、单船、近期战绩与军团查询，也可通过自然语言调用 LLM 工具获取战报。

本项目基于 [AstrByWowsYuyukoBot](https://github.com/JustOneSummer/AstrByWowsYuyukoBot) 维护，内置 Hikari-core-v2。已适配 HTTPX 0.28+，出图默认使用 AstrBot 的 `html_render` 服务；插件自身无需安装 Playwright 或 Chromium。

## 功能与效果

- 账号绑定、绑定列表、默认账号切换与解绑。
- 账号总览、单船、近期随机战、近期排位战、近期记录与舰船筛选。
- 军团信息、军团战记录、排行榜、随机抽船等原有功能。
- 无整页背景图片的战绩图：纯色数据区、清晰表格、紧凑顶部，保留头像、舰船缩略图及 PR 配色。
- 支持自然语言查询与 AI 点评，工具可以分别关闭。
- 默认跟随 AstrBot 当前会话的出图服务；插件配置中可一键切换已部署的自建服务。

![近期战绩示例](docs/images/recent-report.jpg)

> `wws last` 暂未提供。数据源的最新记录可能合并多场战斗，无法可靠还原“最近一场”。`wws recents` 展示服务端返回的记录，请结合场次数阅读。

## 运行要求

| 项目 | 要求 |
| --- | --- |
| Python | 3.12 或以上 |
| AstrBot | `>=4.29.4,<5` |
| 消息平台 | OneBot v11（`aiocqhttp`）、QQ 官方机器人（`qq_official`）、飞书（`lark`） |
| 战绩数据 | 可用的 Yuyuko API token，以及对数据服务的网络访问 |
| 图片渲染 | AstrBot 默认网络出图服务，或兼容的自建 T2I 服务 |

CI 回归测试矩阵包含 AstrBot **4.29.4** 和 **4.30.3**。数据服务、聊天平台及自建出图服务的可用性各自独立。

## 安装与升级

1. 在 AstrBot WebUI 的插件管理中选择通过仓库链接安装，填入：
   ```text
   https://github.com/timeance/AstrBot_plugin_wows_stats
   ```
2. 打开“战舰世界战绩查询”的插件配置。`wows_token` 默认使用上游提供的公共 API key，可直接保留；需要使用自己的 key 时，在同一个输入框中替换即可。自定义 key 可向 Yuyuko 服务方申请，上游提供的申请群为 `967546463`。
3. 保存配置并重载插件。首次启动会准备模板与舰船资源，待日志显示初始化完成后使用。
4. 在已接入的平台会话发送 `/wws help`，确认收到帮助图。

以下示例省略 AstrBot 的唤醒前缀；如果配置要求 `/`，请使用 `/wws ...`。是否需要 @ 机器人取决于 AstrBot 的消息唤醒设置。

后续在插件管理中更新本插件即可，**不要另行安装 PyPI 的 `hikari-core`**。

### 飞书与 QQ 官方机器人

先在 AstrBot 接入对应平台，群聊中 @ 机器人后发送命令。图片通过 AstrBot 消息组件发送，OneBot 与 QQ 官方账号绑定按平台用户 ID 分别保存。

飞书目前支持指定服务器与游戏昵称的查询，例如 `wws asia 游戏昵称`、`wws asia 游戏昵称 recent 7`。上游账号绑定接口暂不支持飞书，`bind`、`bind_list`、`change_bind`、`delete_bind` 及省略昵称的个人查询会提示补充服务器与游戏昵称。自然语言查询时也需提供这两项信息。

QQ 官方机器人可使用当前平台身份绑定账号，OneBot、QQ 官方与飞书之间分别识别用户。

### 从原插件迁移

- 先停用原来的 `astrbot_plugin_wows_yuyuko`，避免两份插件同时处理 `wws` 指令或注册同名工具。
- 本项目标识为 `astrbot_plugin_wows_stats`；如需沿用自定义 token、代理和工具开关，请在新插件配置中填写，旧配置不会按新标识自动迁移。不设置自定义 token 时使用上游公共 key。
- 缓存目录继续使用 `data/plugin_data/wows-yuyuko/`。游戏账号绑定由数据服务处理，安装后用 `wws bind_list me` 确认绑定状态。
- 旧的 `use_broswer`、`render_error_fallback` 配置不再使用。

## 常用命令

先绑定，再查询自己的账号：

```text
wws bind asia 你的游戏昵称
wws me
wws recent 7
wws ship 大和
```

服务器代码：`asia` 亚服、`eu` 欧服、`na` 美服、`ru` 俄服、`cn` 国服。各区服的数据覆盖和更新速度以 Yuyuko API 为准。

| 命令 | 用途 |
| --- | --- |
| `wws help` | 完整帮助 |
| `wws <服务器> <昵称>` | 查询指定玩家总表 |
| `wws me` | 查询当前绑定账号 |
| `wws bind <服务器> <昵称>` | 绑定账号 |
| `wws bind_list me` | 查看绑定列表 |
| `wws change_bind [序号]` | 切换绑定账号，省略序号时显示列表 |
| `wws delete_bind <序号>` | 删除绑定 |
| `wws update` | 请求更新账号缓存 |
| `wws ship <船名>` | 单船战绩 |
| `wws recent [天数或日期]` | 近期汇总 |
| `wws recent_random [天数或日期]` | 近期随机战 |
| `wws recent_rank [天数或日期]` | 近期排位战 |
| `wws ship <船名> recent [天数或日期]` | 单船近期战绩 |
| `wws recents` | 近期记录，单条可能包含多场 |
| `wws ships bb 10 japan min 6` | 筛选日系十级战列舰，至少 6 场 |
| `wws clan <服务器> <公会TAG>` | 军团信息 |
| `wws cw.recent <服务器> <公会TAG> <赛季> [队伍编号]` | 军团战记录，赛季必填 |
| `wws ship.rank <服务器> <船名>` | 单船排行榜 |
| `wws cw.rank [服务器] [赛季]` | 军团战排行榜 |
| `wws roll [国家] [舰种] [等级]` | 随机抽船 |

出现候选列表时，回复纯数字序号。更多中文别名及娱乐命令见 `wws help`。

## 配置说明

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `wows_token` | 上游公共 API key | 可直接替换成自定义 key；留空或仅有空格时恢复默认 |
| `use_custom_t2i` | `false` | 开启后仅本插件使用下方自建出图地址 |
| `t2i_endpoint` | `http://127.0.0.1:8999/text2img` | 自建出图服务基础地址 |
| `image_type` | `jpeg` | 输出格式，可选 `jpeg`、`png`、`webp` |
| `wows_proxy_status` | `false` | 启用 Hikari 中支持代理的请求路径，不代理 AstrBot 出图请求 |
| `wows_proxy` | `http://127.0.0.1:7890` | 代理地址 |
| `http2_status` | `true` | 启用 HTTP/2 |
| `user_image_cache_ttl_minutes` | `10080` | 用户图片缓存保留分钟数，非正数表示不自动过期 |
| `llm_tool_enable` | `true` | LLM 工具总开关 |
| `llm_tool_evaluate` | `true` | 是否让 AI 点评查询结果 |
| `llm_tool_rate_limit` | `10` | 每会话每分钟工具调用次数，非正数表示不限制 |
| `llm_tool_enable_*` | `true` | 各工具独立开关 |
| `local_test` | `false` | 开发调试模式，正常使用保持关闭 |
| `save_template_html` | `false` | 保存含战绩数据的调试 HTML，排错时临时开启 |

### 自定义 API key

在 AstrBot 插件配置页找到“Yuyuko API token（支持自定义）”，直接编辑 `wows_token` 输入框，保存并重载插件。默认值已经填入上游公共 key；自定义值优先使用。清空输入框可恢复上游默认 key，兼容此前保存过空值的配置。启动日志不输出 API key 或 Authorization。

### 自建出图服务

默认无需额外配置，沿用 AstrBot 当前会话的 `html_render` 服务，方式与 BA_stats 相同。

已有同机服务时，只需在插件配置中开启“使用自建出图服务”，保存并重载。默认地址为 `http://127.0.0.1:8999/text2img`；其他部署填写 AstrBot 能访问的地址。关闭开关可恢复框架默认服务。此操作只切换地址，**不会自动安装或启动出图服务**。

尚未部署时可参考 [AstrBot 官方自建 T2I 文档](https://docs.astrbot.app/others/self-host-t2i.html)，例如：

```sh
docker run -d --name astrbot-t2i -p 127.0.0.1:8999:8999 soulter/astrbot-t2i-service:latest
```

上述端口绑定适合 AstrBot 直接运行在宿主机上的情况。AstrBot 运行在 Docker 时，`127.0.0.1` 指向 AstrBot 容器自身：应将两个容器加入同一 Docker 网络，并填写 `http://astrbot-t2i:8999/text2img`。其他网络部署按实际可达地址配置。

服务必须兼容 AstrBot 的 `/text2img/generate` API，支持 JavaScript、中文字体以及页面加载后截图；图表 CDN 和外部图片也需可访问。无需在配置地址末尾添加 `/generate`。当前没有单独的 T2I 鉴权请求头配置。

启用自建服务后，地址无效或服务不可达会报错，不会自动转发到公共服务。浏览器渲染由出图服务承担，插件本身不安装浏览器。

## AI 查询

在 AstrBot 中配置支持工具调用的模型，并保持 `llm_tool_enable` 开启后，可以询问“我的近期战绩怎么样”“查一下我的大和战绩”。下列 12 个工具可分别开关。

| 工具 | 用途 |
| --- | --- |
| `wws_account` | 账号总表 |
| `wws_ship` | 单船战绩 |
| `wws_recent` | 近期汇总 |
| `wws_recent_random` | 近期随机战 |
| `wws_recent_rank` | 近期排位战 |
| `wws_ship_recent` | 单船近期 |
| `wws_recent_battles` | API 提供的近期记录，可能按多场聚合 |
| `wws_ships` | 舰船筛选 |
| `wws_roll_ship` | 随机抽船 |
| `wws_bind` | 绑定账号 |
| `wws_bind_list` | 查看绑定列表 |
| `wws_bind_change` | 切换绑定账号 |

模型得到经过提取的结构化数据。AI 点评不改变服务端 PR 或胜率计算口径；“近期记录”不保证一条对应一场，不能据此推断最近一场的胜负。

## 数据与排错

查询会向 Yuyuko API 发送所需的账号、平台身份和查询参数；绑定由该数据服务处理。图片渲染会将模板、战绩数据和使用到的图片资源发送到所选 T2I 服务。启用 AI 查询时，提取后的战绩还会交给 AstrBot 配置的模型。

调试日志、缓存图片和调试 HTML 可能含账号昵称、ID 与战绩。提交 Issue 前请删除 token、鉴权头和不希望公开的个人信息。

在 AstrBot 日志中按插件筛选，可查看外部查询、图片缓存、渲染、保存与发送的故障阶段和耗时。将插件日志级别设为 `DEBUG` 可查看正常阶段与缓存命中统计。阶段摘要只记录类型、计数、状态码和耗时，国家列表查询失败时只记录阶段与错误类型。LLM 工具出图或发送失败时，会将已查到的战绩交给模型生成文字回复。发送阶段完成表示发送调用正常返回。

| 现象 | 排查方向 |
| --- | --- |
| 提示正在准备资源 | 首次下载可能需要时间；查看初始化日志和资源下载网络 |
| 鉴权失败、无权限 | 检查 `wows_token` 是否有效以及服务端授权 |
| 能查数据但出图失败 | 检查当前 T2I 地址、网络、中文字体、JS 执行和 CDN 访问 |
| 自建服务连接拒绝 | 确认端口、容器网络和地址；容器内的 localhost 不是宿主机 |
| 更新样式提示缺少资源 | 旧清单不兼容 v6 时会保留内置模板；更新插件获取配套模板 |
| 指令没有响应 | 检查唤醒前缀、平台支持、插件启用状态及是否同时装了原插件 |
| 找不到 `wws last` | 本版本未提供，原因见“功能与效果” |

插件问题请提交 [GitHub Issue](https://github.com/timeance/AstrBot_plugin_wows_stats/issues)，附 AstrBot/Python/插件版本、脱敏指令和日志。API 账号授权问题请联系数据服务方。

## 开发与 CI

`hikari_core/` 随插件分发，不依赖停止维护的 PyPI 包。渲染入口位于 `hikari_core/Html_Render/data_source.py`，AstrBot 适配在 `main.py`，共用战绩样式在 `hikari_core/Template/report-v6.css`。

在 Python 3.12+ 的独立虚拟环境中运行检查。

```sh
python -m pip install "astrbot==4.30.3" -r requirements.txt
python -m unittest discover -s tests -p test_compatibility.py -v
python -m unittest discover -s tests -p test_rendering.py -v
python tests/test_coverage.py
python tests/test_llm_extract.py --case account --fixture tests/fixtures/account_info.json
python -m pip check
```

GitHub Actions 在主分支推送、PR 和手动触发时检查元数据、兼容性、渲染与提取字段，测试矩阵包含 AstrBot 4.29.4 和 4.30.3。自动测试使用模拟 API 和本机回环 T2I 服务。

`metadata.yaml` 包含插件标识、展示名称、描述、版本、作者、仓库、支持平台和 AstrBot 版本范围。

## 来源与致谢

- [AstrByWowsYuyukoBot](https://github.com/JustOneSummer/AstrByWowsYuyukoBot)：原作者西行寺雨季，提供插件基础、LLM 工具和内置 Hikari-core-v2。
- [astrbot_plugin_BA_stats](https://github.com/timeance/astrbot_plugin_BA_stats)：参考其 AstrBot 出图方式与清晰的数据层级。
- [astrbot_plugin_qq_group_daily_analysis](https://github.com/SXP-Simon/astrbot_plugin_qq_group_daily_analysis)：参考自建出图地址配置方式。
- [AstrBot](https://github.com/AstrBotDevs/AstrBot)、Yuyuko 数据服务及 Nunjucks。

仓库保留现有 [Apache-2.0 LICENSE](LICENSE)。上游来源、第三方素材及各组件声明见 [NOTICE](NOTICE)；本项目不改变它们原有的权利归属。
