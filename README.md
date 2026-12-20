# Lovingcool_Controler

LOVINGCOOL MONITOR 串口屏的 **Python + FastAPI** 控制程序,界面为 **WinUI 3 风格网页**(原生 HTML / CSS / JS,免构建)。

替代原厂 Electron 软件(LOVINGCOOL MONITOR 2.3.50):不装驱动、不要管理员权限、不提权、不自启、不杀进程。

## 功能

| 页面 | 内容 |
|---|---|
| **设备** `/` | 列出在线的屏幕(COM 口、VID/PID、连接状态)、连接 / 断开、已连接时显示型号 / 固件 / 分辨率 / UID / 存储信息 |
| **设备控制** `/control` | 设备摘要、**实时屏幕画面**(镜像本程序正在推给屏幕的帧,启停 / 换源 / 重启后自动更新,停止推流后保留最后一帧)、背光 0–100 滑杆(500 ms 防抖,可从屏幕读回)、设备信息、**画面显示**(图片 / GIF / 多图轮播,适配方式、帧率、间隔、画质档位,测试动画)、**主题**(内置 + 自建,缩略图实时渲染,一键应用)、**高级**(重启屏幕、恢复设备,均带二次确认)、推流状态条(目标 / 实际 fps、KB/s、已发帧数)。连接 **Lovingcool_Controler 自定义固件**(`getDeviceInfo.i_path == "llk_usb"`)时额外显示 **默认主题设置**:可把某个主题快照或上传的图片 / GIF 转成 480×480 MJPEG 写入屏幕 Flash,作为未连接时循环显示的默认画面;官方固件不显示该卡片 |
| **设置** `/settings` | 外观(主题模式 浅色/深色/跟随系统、强调色)、设备(自动连接、断线自动重连、连接后背光)、画面与推流(默认档位、JPEG 质量、静态图帧率、轮播间隔、主题渲染帧率、适配方式)、传感器(采样间隔、NVIDIA 开关)、关于 |
| **关于** `/about` | 软件信息(名称 / 版本 / 作者 Minecraftmc22 / 许可证)、项目与固件仓库链接、API 文档入口与说明 |
| **主题编辑器** `/editor` | 左侧控件库(拖到画布)、中间 480×480 画布、右侧属性 + 图层。支持点选、拖动、8 向缩放、旋转、吸附对齐、方向键微调、撤销 / 重做(Ctrl+Z / Ctrl+Y)、Delete、Ctrl+D 复制、Ctrl+S 保存、另存为、导入 / 导出 JSON、PNG/GIF 上传、"应用到屏幕"。预览由服务端实时渲染 → 所见即所得;控件可在属性里设置「动画(可选)」:由文本传感器触发淡入 → 停留 → 淡出 |
| **插件** `/plugins` | 本地 Python 插件系统 + 在线插件市场。内置插件 `星空`(画面源)、`系统运行时间`(传感器)与 Counter-Strike 2 状态检测(进程检测 + Game State Integration);可启用 / 禁用 / 重载 / 卸载、安装本地 zip;配置插件市场索引后可在线浏览、安装、更新 |
| **主题社区** `/community` | 在线主题社区(可配置索引 URL,浏览缩略图 / 一键导入,主题可内嵌或通过 url 引用)+ 本地分享(生成含图片的主题包 / `LLK1:` 分享码、下载 `.llktheme.json` 文件、粘贴分享码或选文件导入) |

**主题控件**:文本、时间(时钟)、传感器数值、进度条、环形仪表、折线图、多核占用、图片 / GIF、形状(矩形 / 圆角矩形 / 圆形 / 线条)。背景:纯色 / 渐变 / 图片 / GIF。
**内置主题**:`硬件监控`(时钟 + CPU/GPU 环形仪表 + 频率/下载速度 + 各核心占用 + 内存条)、`极简时钟`、`CS2 对局`(CS2 实时比分板:地图名、回合剩余时间、炸弹状态与倒计时、玩家名、当前武器、装备/道具、CT/T 比分、回合、生命、护甲、K/D、生命条、金钱,右上角动态胜方;CS2 未启动 / 未连接时画面中央显示「CS2 未启动」「等待CS2连接」状态卡片,收到对局数据后自动隐藏;**每回合结束**画面中央自动渐显「回合 MVP」弹窗(玩家名 / 阵营 / 回合 / 累计 MVP 次数);对局结束时画面中央自动渐显整场 MVP 卡片(玩家名 / 次数 / 原因 / 音乐盒)再渐出;使用 `cs2_status` 插件传感器,未启用插件或未收到 GSI 时显示 `--`)。

**传感器**:CPU / 内存 / 系统盘 / 网速 / 电池(psutil);NVIDIA 显卡占用 / 温度 / 显存 / 风扇 / 功耗 / 频率(NVML,检测不到时自动跳过)。
CPU 温度与风扇转速在 Windows 上需要内核级传感器驱动(LibreHardwareMonitor,需管理员),本版本**不提供**,画面上显示 `--`。

## 打包与 GitHub Actions

工作流 `.github/workflows/build.yml` 会在 push 到 `main`、提交 PR、手动触发(`workflow_dispatch`)以及推送 `v*` 标签时构建:

| 产物 | 平台 | 说明 |
|---|---|---|
| `Lovingcool_Controler-Setup-<version>-windows-x64.exe` | Windows | Inno Setup 安装程序(PyInstaller onedir 打包) |
| `Lovingcool_Controler-<version>-windows-x64-portable.zip` | Windows | 免安装便携压缩包,解压后运行 `Lovingcool_Controler.exe` |
| `Lovingcool_Controler-<version>-linux-amd64.deb` | Ubuntu 22.04+ | Debian/Ubuntu 安装包,提供 `lovingcool-controler` 命令与桌面启动项 |
| `Lovingcool_Controler-<version>-linux-x64-portable.tar.gz` | Linux x64 | 免安装便携压缩包,解压后运行 `Lovingcool_Controler/Lovingcool_Controler` |

- 所有构建产物都会上传为 GitHub Actions Artifacts。
- 推送 `v*` 标签(例如 `v0.1.0`)时,工作流会把 4 个安装包自动附加到对应 GitHub Release。
- 本地构建:`pip install -e . pyinstaller` → `python packaging/build_app.py` → Windows 用 `packaging/windows/installer.iss`(Inno Setup),Linux 用 `bash packaging/linux/build_linux.sh`。
- **注意**:当前串口层(`app/core/serial_port.py`)与设备发现(`app/core/discovery.py`)只实现了 Windows Win32 版本;Linux 安装包可以启动 Web 界面,但连接/控制实体屏幕仍需在 Windows 上运行。

## 运行

需要 **Windows**、**Python ≥ 3.11**(本机 3.13.3)。串口层用 Win32 重叠 I/O(ctypes),不依赖 pyserial。

```bat
cd E:\User Files\Study_Files\Github\Lovingcool_Controler
py -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m app
```

启动后自动打开浏览器:<http://127.0.0.1:8000>。常用参数:

```bat
.venv\Scripts\python -m app --port 8000 --no-browser --log-level info
```

> **先退出托盘里的官方 LOVINGCOOL MONITOR 程序。** COM 口是独占的,官方程序在跑时打开会报"拒绝访问"。
> 服务监听 `127.0.0.1`(只有本机能访问),默认端口 8000。

## 硬件事实(从逆向文档与真机实测得到,改代码前先看)

协议与参考实现来自 `E:\Program Files\LOVINGCOOL MONITOR\_reverse`(你自己的 MIT 仓库 `Lovingcool_Driver`):

- 屏是标准 USB CDC-ACM 设备(本机 `VID_33C3&PID_7791` → COM10),Windows 自带 `usbser.sys`,2,000,000 波特率 8N1,**打开时必须拉高 DTR**,否则屏不应答。
- 命令帧:`55 AA | u16le(len = payload+7) | cmd | payload | u16le(sum16)`;实时图像帧:`u32le(长度) | JPEG | u16le(sum16)`(固件 > 2.8)。
- 图像必须是设备分辨率(480×480)的**基线 JPEG**;单帧体积上限按档位:高性能 30 KB / 均衡 60 KB / 高画质 80 KB。
- **`restart`(0x01)只有用户点"重启"才发**。程序退出时只做 `stop`(`FF D9 FF D9`)再关串口,绝不发 0x01。收到 0x01 应答后必须立刻关串口,等 COM 口消失再出现(约 12 秒)再重连 —— 重启期间占着串口会让屏长时间不应答。
- 连接带重试(12 秒内反复握手);刚关过端口立刻重连或设备刚插回时第一次常失败,等几秒即好。
- 推流在服务端后台线程进行,**关掉浏览器标签页画面也会继续**;停止推流或退出程序时屏幕停在最后一帧,不会重启。
- 固件 OTA、写序列号在生产上危险,**未实现**。复位/恢复设备用 `pnputil /Restart-device`(需要管理员),失败请拔插 USB。

## 插件

> 完整的插件使用说明(内置插件用法、CS2 GSI 配置步骤、编写自己的插件、市场索引格式、排错)见 **[docs/插件使用说明.md](docs/插件使用说明.md)**。
> 每个插件的 `plugin.json` 可以带一个可选的 `usage` 字段,内容会显示在插件页对应卡片的「使用说明」折叠区里。

插件是放在插件目录里的 Python 小模块:`plugin.json` 清单 + `plugin.py` 入口(定义 `setup(api)`),可注册:

- **传感器** `api.add_sensor(key, label, sample, unit=…, group="plugin", minimum=…, maximum=…, percent=…, decimals=…)` —— 出现在主题编辑器的传感器列表里,由采样线程定期调用 `sample()`(返回数值或 `None`)。
- **画面源** `api.add_scene(id, name, render, description=…, fps=…)` —— `render(ctx)` 拿到 `ctx.size`(屏幕分辨率)、`ctx.now`、`ctx.sample`(传感器快照),返回 `PIL.Image` 或 JPEG `bytes`;启用后出现在「设备控制 → 插件画面」里,点「显示」即可推到屏幕上。
- **卸载回调** `api.on_unload(fn)`。

目录:

- 内置插件:`app/plugins/builtin/<id>/`(只读,可禁用)。示例 `starfield`(星空画面)、`uptime`(系统运行时间传感器)、`cs2_status`(Counter-Strike 2 状态检测)。
- 用户插件:`%APPDATA%\Lovingcool_Controler\plugins\<id>/`(从市场安装或手动放入;点「插件 → 全部重新加载」拾取)。插件可写自己的数据到 `%APPDATA%\Lovingcool_Controler\plugin_data\<id>\`。
- 禁用状态记在设置 `disabled_plugins` 里。

**在线插件市场索引格式**(在插件页填 URL,支持 http(s) 与本地路径;相对地址按索引所在位置解析):

```json
{
  "plugins": [
    {
      "id": "starfield", "name": "星空", "version": "1.0.0",
      "description": "…", "author": "…", "homepage": "https://…",
      "download": "https://…/starfield-1.0.0.zip"
    }
  ]
}
```

zip 里是 `plugin.json` + `plugin.py`(根目录或单个顶层目录均可),安装时会校验路径穿越、符号链接和体积(压缩包 ≤ 8 MB,解压后 ≤ 20 MB)。

### 内置插件:Counter-Strike 2 状态(`cs2_status`)

- **进程检测**:自动轮询 `cs2.exe` 是否在运行(无需配置);传感器 `plugin.cs2.running`(1/0)。
- **Game State Integration(可选)**:插件在本机 `127.0.0.1:31990` 接收 CS2 推送的状态 JSON。把插件目录里的
  `gamestate_integration_llk_usb.cfg` 复制到 CS2 的
  `...\Steam\steamapps\common\Counter-Strike Global Offensive\game\csgo\cfg\` 后重启游戏即可生效;端口可用环境变量
  `LLK_CS2_GSI_PORT` 覆盖(同时改 cfg 里的 `uri`)。
- **传感器**:`plugin.cs2.running`、`hp`(生命)、`armor`(护甲)、`money`(金钱)、`round`(回合)、`round_time`(回合剩余秒数,来自 `phase_countdowns.phase_ends_in`)、`bomb_planted`(炸弹已下包 0/1)、`bomb_time`(炸弹倒计时秒数,来自 `bomb.countdown`)、`score_ct` / `score_t`(CT / T 比分)、`kills`、`deaths`、`mvps`(本机 MVP 次数)、`match_over`(对局结束 0/1)、`winner`(0 未结束 / 1 CT / 2 T / 3 平局);没有收到 GSI 数据或数据超过 30 秒未更新时返回空(画面显示 `--`)。
- **文本传感器**:`plugin.cs2.winner_text`(对局进行中 / CT 获胜 / T 获胜 / 平局)、`mvp_name`(MVP 玩家)、`mvp_reason`(获选原因)、`music_kit`(音乐盒)、`map_name`(地图名)、`player_name`(玩家名)、`round_time_text`(`1:52` 回合剩余)、`bomb_status`(未下包 / 已下包 / 正在拆包 / 已拆除 / 已爆炸等)、`bomb_time_text`(`0:35` 炸弹倒计时)、`bomb_summary`(如 `已下包 · 0:35`)、`weapon_active`(当前手持枪/刀/道具)、`grenades`(携带道具)、`weapons`(全部武器装备)、`status_title` / `status_hint`(未启动 / 等待连接的提示文本,主题里用「显示条件」控制遮罩显隐)、`round_mvp_name` / `round_mvp_info` / `round_mvp_key`(每回合 MVP 及动画触发键);另有数值 `mvp_mvps`。可在主题编辑器的「传感器数值」控件里使用(文本传感器标有「文本」);内置主题「CS2 对局」已用它们加入地图、计时、炸弹、玩家、武器与居中的 MVP 弹窗。
- **插件画面「CS2 状态」**(设备控制 → 插件画面 → 显示):未运行 / 运行中但未配 GSI / 实时对局数据 / **对局结束** 四态卡片。实时对局显示地图名、回合剩余时间(每秒走动)、炸弹状态与爆炸倒计时、玩家名、阶段、CT–T 比分、回合、生命、护甲、K/D、当前武器与全部武器装备/道具。地图/计时/炸弹/武器/玩家名需要**新版 cfg**:`player_weapons`、`phase_countdowns`、`bomb`(旧版 cfg 请从插件目录重新复制并重启 CS2)。对局结束(`map.phase=gameover`)时先在画面正中**自动渐显 MVP 弹窗**(约 0.7 秒淡入、3.6 秒停留、0.8 秒淡出),之后显示 **战报**(胜方与最终比分、MVP 玩家(按 `allplayers` 里 `match_stats.mvps` 最多者)、MVP 次数、获选原因(最后一回合结果:拆除炸弹 / 引爆炸弹 / 歼灭对手 / 耗尽时间等))。音乐盒在 GSI 中没有字段,payload 带 `music_kit` 时显示,否则显示 `—`。详见 [docs/插件使用说明.md](docs/插件使用说明.md)。

## 主题社区

- **在线索引**(在主题社区页填 URL):`{"themes": [...]}` 或数组;每项含 `id`、`name`、`author`、`description`、`tags`、`width`、`height`、可选 `thumb`(缩略图 URL),以及内嵌的 `theme` **或** 指向主题文件 / 主题包的 `url`(相对地址按索引解析)。没有 `thumb` 时缩略图由服务端按主题实时渲染。
- **主题包**(`.llktheme.json` 或分享码):`{"format": "llk-theme-bundle", "version": 1, "theme": {…}, "media": [{"id", "name", "data"(base64)}]}`。分享码 = `LLK1:` + `base64url(zlib(JSON))`,把一个主题连同它用到的图片打包在一起;导入时总是另存为新主题并重新映射素材 id。
- 也可直接导入「主题 → 导出」的裸主题 JSON。

## 项目结构

```
Lovingcool_Controler/
├─ pyproject.toml  README.md  LICENSE(MIT)  .gitignore
├─ app/
│  ├─ __main__.py             python -m app
│  ├─ main.py                 create_app(): 组装单例、路由、静态文件、lifespan
│  ├─ config.py               Settings 模型、档位、强调色、数据目录(%APPDATA%\Lovingcool_Controler)
│  ├─ deps.py                 FastAPI 依赖
│  ├─ fetch_url.py            读取在线索引 / 下载文件(http(s) / file:// / 本地路径)
│  ├─ community.py            主题包 / 分享码 / 在线主题社区服务
│  ├─ core/
│  │  ├─ protocol.py          55AA 帧编解码、FrameParser、固件门槛
│  │  ├─ serial_port.py       Win32 重叠 I/O 串口(自带超时)
│  │  ├─ discovery.py         注册表枚举 VID/PID、wait_reboot
│  │  ├─ device.py            连接序列、命令、保活、推流、重启
│  │  ├─ device_manager.py    状态机、重启 / 恢复后台任务、热插拔轮询、推流起停
│  │  └─ event_bus.py         线程安全事件总线(SSE 后端)
│  ├─ streaming/
│  │  ├─ media.py             解码、适配、JPEG 体积限制、测试动画
│  │  ├─ sources.py           FrameSource:StillFrames / ThemeSource / PluginSceneSource
│  │  └─ streamer.py          推流线程(单帧在途、不追帧、可随时停)
│  ├─ plugins/
│  │  ├─ api.py               插件 API v1(PluginAPI / SceneContext / SceneDef)
│  │  ├─ manager.py           发现、加载 / 卸载、启停、zip 安装、在线市场
│  │  └─ builtin/             内置插件:starfield(星空画面)、uptime(系统运行时间)、cs2_status(CS2 状态)
│  ├─ render/
│  │  ├─ theme.py             pydantic 主题模型(9 种控件)
│  │  ├─ renderer.py          Pillow 渲染器(编辑器预览 / 缩略图 / 推流共用)
│  │  └─ fonts.py             系统字体扫描与缓存
│  ├─ sensors/
│  │  ├─ base.py              传感器定义、Sample、格式化
│  │  ├─ psutil_provider.py   CPU / 内存 / 磁盘 / 网速 / 电池
│  │  ├─ nvml_provider.py     NVIDIA(可选)
│  │  └─ collector.py         采样线程 + 每传感器历史(折线图)
│  ├─ storage/
│  │  ├─ settings_store.py    settings.json(原子写、逐字段容错)
│  │  ├─ theme_store.py       内置预设(app/presets,只读)+ 用户主题
│  │  └─ media_store.py       主题图片 / GIF 库
│  ├─ presets/                hardware_monitor.json、clock.json、cs2.json
│  ├─ routes/                 pages / devices / stream / themes / plugins / community / settings / events(SSE)
│  ├─ templates/              base / devices / control / settings / editor / plugins / community
│  └─ static/                 css(tokens / winui / app)、js(winui / api / events / pages/*)、img
└─ tests/                     116 项:协议抓包帧、媒体、主题、渲染器、传感器、设备管理器、插件(含 CS2)、社区、API
```

数据目录:`%APPDATA%\Lovingcool_Controler\`(可用环境变量 `LOVINGCOOL_CONTROLER_HOME` 覆盖;首次启动若存在旧目录 `%APPDATA%\llk_usb\`,会自动复制迁移旧数据):
`settings.json`、`themes\<id>.json`、`media\<id>.<ext>`、`plugins\<id>\`、`plugin_data\<id>\`、`fonts-cache.json`。

## API 一览

`GET /api/docs` 有交互文档。主要端点:

- 设备:`GET /api/devices`、`POST /api/devices/{port}/connect`、`POST /api/devices/disconnect`、`GET /api/device`、`POST /api/device/light`、`POST /api/device/info`、`POST /api/device/restart`、`POST /api/device/recover`、`POST /api/device/default-theme/theme` / `default-theme/file`(仅自定义固件)
- 推流:`POST /api/stream/images`(multipart)、`POST /api/stream/demo`、`POST /api/stream/theme`、`POST /api/stream/plugin`、`POST /api/stream/stop`、`GET /api/stream`
- 实时屏幕画面:`GET /api/screen/frame`(返回最近一次推给屏幕的 JPEG,带 `X-Frame-Seq` / `X-Frame-At`;`?seq=N` 在序号未变时返回 204;还没有推流时返回 404)
- 主题:`GET/POST /api/themes`、`GET/PUT/DELETE /api/themes/{id}`、`POST /api/themes/{id}/duplicate`、`POST /api/themes/render`、`POST /api/themes/import`、`GET /api/themes/{id}/export|thumb`、`GET /api/widgets/{type}/default`
- 媒体:`POST /api/media`、`GET /api/media`、`GET /api/media/{id}`、`GET /api/media/{id}/info|thumb`、`DELETE /api/media/{id}`
- 插件:`GET /api/plugins`、`POST /api/plugins/reload`、`POST /api/plugins/{id}/enable|disable|reload`、`DELETE /api/plugins/{id}`、`POST /api/plugins/install`(zip)、`GET /api/plugins/marketplace`、`POST /api/plugins/marketplace/install`
- 主题社区:`GET /api/community`、`GET /api/community/thumb`、`POST /api/community/import`、`POST /api/community/share`、`POST /api/community/import-share`、`POST /api/community/import-file`
- 其它:`GET /api/sensors`、`GET /api/fonts`、`GET/PUT /api/settings`、`GET /api/events`(SSE:`devices` / `device` / `stream` / `log` / `plugins`)

## 开发与测试

```bat
.venv\Scripts\python -m pytest          :: 116 passed
.venv\Scripts\python -m ruff check app tests
```

- 协议测试用真机抓包帧(`tests/data/*.hex`,来自 `_reverse\reference\captured`)验证解码、分片、粘包、校验。
- 设备管理器 / 推流线程 / API 测试使用假 Device 与假串口,不需要接屏幕。
- 插件测试覆盖内置插件加载、传感器 / 画面源、启停、zip 安装(含路径穿越 / 非法清单 / 加载失败)、在线市场;社区测试覆盖分享码 / 主题包往返、素材重映射、在线索引 / 缩略图 / 导入。
- 界面回归:启动后用浏览器核对七个页面;`window.__llkErrors` 收集页面未捕获异常。

## 已知限制

- 仅 Windows;界面中文。
- 不做固件 OTA、不写序列号、不做开机自启 / 提权 / 驱动重绑 / 杀进程。
- 首版不做视频背景、录屏、多屏拼接、歌词。
- 主题社区与插件市场只读取你配置的 JSON 索引(不内置任何中心服务器,也没有上传接口);插件是任意 Python 代码,装之前请确认来源可信。
- 主题只支持本程序自己的 JSON 格式,不导入原厂 `.ht` 主题包。
- CPU 温度 / 风扇转速不提供(见上)。

## 许可

MIT,见 [LICENSE](LICENSE)。协议层与 `demo_frames` 移植自你自己的 `Lovingcool_Driver`(MIT),文件头保留 SPDX 声明。
