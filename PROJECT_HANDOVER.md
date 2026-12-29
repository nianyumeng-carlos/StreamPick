# StreamPick 项目交接与长期会话记忆

> 最后更新：2026-12-24 13:22（Asia/Shanghai）
> 维护对象：后续接手本项目的任意 AI / Agent / 开发者
> 项目目录：`D:\AISL\StreamPick`
> GitHub：<https://github.com/nianyumeng-carlos/StreamPick>
> 用户可见说明：[README.md](README.md)；协作规则：[AGENTS.md](AGENTS.md)

本文档是给后续模型使用的**长期记忆**。它同时记录项目技术结构、关键决策、真实环境中的验证结果、版本历史、用户偏好，以及按时间追加的会话纪要。迁移到其他 Agent 或模型时，至少把本文件、`AGENTS.md`、`README.md` 和整个代码仓库交给对方。

**更新约定：后续每次对话结束前都在第 10 节“会话日志”末尾追加一条记录，并更新顶部时间、第 1 节当前状态。旧记录只追加、不要删除或重写。**

---

## 1. 当前状态快照

- 当前版本 **1.8.0**，分支 `main`，发布提交 `728da1f`，标签 `v1.8.0`，合集功能提交 `60c405a`。已快进合并 `feature/daily-compilation` 并推送。本机程序与 GitHub 发布包一致。
- 最新正式发布 [v1.8.0](https://github.com/nianyumeng-carlos/StreamPick/releases/tag/v1.8.0) 于 2026-12-24 13:22（Asia/Shanghai）上线。GitHub 已核验 `isDraft=false`、`isPrerelease=false`、附件 `state=uploaded`，匿名下载链接返回 HTTP 206 和 ZIP 文件头。
- [StreamPick-1.8.0-win64.zip](https://github.com/nianyumeng-carlos/StreamPick/releases/download/v1.8.0/StreamPick-1.8.0-win64.zip) 共 328,590,076 字节，本地与 GitHub SHA-256 均为 `9d56d08abff2c0cafbb16f81b5a8a6822ed3691f7b8a0b5bb6ba4b0d9ef9740f`。后续可用整日长录播验证实际转码耗时与磁盘占用。
- 1.8.0 发布前运行 `python -m unittest discover -s tests -v`，**154 项全部通过，无跳过**。实测无标记的 8、9、7 秒示例直接无损拼接为 24.023 秒，带声音、全片可解码、源文件哈希不变。演示在 `D:\AISL\拾流合集演示\`。
- 配置：打包版为 `%APPDATA%\StreamPick\config.json`（格式版本 2）；日志在 `%APPDATA%\StreamPick\logs\stream-pick.log`
- 2026-12-24 本机运行目录 `release\StreamPick\` 已更新到 **1.8.0**，与 `release\StreamPick-1.8.0\` 的 13 个程序及文档文件逐项校验一致。原用户配置、录播、日志保留。上一正式版仍在 `release\StreamPick-1.7.1\`，旧 ZIP 已核对发布时的 SHA-256。
- 项目迁移（2026-12-22 20:22）：主项目、图标概念目录和训练计划已从 `D:\AIJM\AITRA` 迁移到 `D:\AISL`；`D:\AISL\StreamPick\` 是当前项目目录。用户配置 `record_root` 已更新为 `D:\AISL\StreamPick\release\StreamPick\recordings`，原配置备份为 `%APPDATA%\StreamPick\config.before-move-20261222.json`。`D:\AIJM\AITRA` 只保留无关文件（`work`、pelican、考勤表），未迁移。
- 本地 1.7.0 已处理第 7 节列出的评审问题。用户明确目前没有训练计划，未进行训练或采集。
- 双栏工作台与专业剪辑界面随 1.7.0 发布。旧版 1.7.0 本机程序和同名 ZIP 保存在 `release\backup-pre-workbench-1.7.0\`。后续可用真实平台直播长录验证封面、预录和舞段识别边界。

### 本机关键路径

- 虎牙参考工具：`%LOCALAPPDATA%\BililiveRecorder`
- 项目：`D:\AISL\StreamPick`
- 训练计划（尚未开始）：`D:\AISL\dance-model-training-plan.md`
- 系统 FFmpeg：`%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-9.0.2-full_build\bin\ffmpeg.exe`
- 打包运行时解压目录：`C:\Users\Public\StreamPick\runtime`
- MediaPipe ASCII 兼容联接：`C:\Users\Public\StreamPick\mediapipe-runtime`（必要时回退到 `C:\ProgramData\StreamPick\mediapipe-runtime`）

---

## 2. 用户与协作偏好

- 用户使用中文交流，期望**直接可用的修复和发布包**，而不只是方案、建议或解释；遇到问题时通常会贴出真实录播文件和日志，要求定位并修复。
- 重视**数据安全**：配置、直播间列表和已有录播不能被更新/重新打包删除。不要在用户未明确同意时清理 `release\StreamPick\recordings`、`%APPDATA%\StreamPick\config.json` 或正在运行的程序目录。
- 用户在开发期间经常让 `release\StreamPick\StreamPick.exe` 保持运行。构建时如果该目录被占用，优先构建到版本化目录（例如 `release\StreamPick-1.4.6`），不要直接结束用户进程。
- 对界面要求高：不喜欢生成式占位头像和旧“虎”字图标；项目已更名为**拾流 / StreamPick**，图标为“**双色行书**”：
  - 奶油白与深海军蓝对角分割，中间蓝紫粉流线；
  - 行楷“拾流”（左侧“拾”为深色，右侧“流”为暖象牙白），低饱和流线和暖色；
  - 满尺寸资源为 `assets/icon.png` / `assets/icon.ico`。
- 仅跳舞模式是用户长期重点：
  - 平时不要占大量磁盘/带宽，只有确认在跳舞才录制高画质；
  - 不能把空椅、吃饭、PK 分屏近景聊天、循环录播等误判为跳舞；
  - **PK/连麦分屏里其他主播在认真跳舞也算跳舞**，不要只因为主画面主播在聊天就完全不录（用户明确喜欢 `520825` 中其他主播很投入跳舞的片段）；
  - 停舞后不要 25 秒就断，要留 2–3 分钟收尾并继续检测；短暂休息后重新跳舞应当继续录同一个文件（1.4.6 已实现默认 180 秒）。
- 用户要求过用户级配置：不能每次更新程序都重新添加直播间（1.4.0 已实现并迁移）。
- 用户要求把技术细节和历史对话汇总到本文档，并要求**之后每次对话都写进去**。
- 训练本地跳舞识别模型是一个已确认需求但尚未开工的项目；用户要求等他说开始再执行（见第 9 节）。

---

## 3. 项目目标与需求演进

### 3.1 初始目标

用户最初要求以 BililiveRecorder（B 站直播录屏工具）为参考，制作一个**虎牙直播录屏工具**，允许自行改进参考工具的不足。实现为 Python + Tkinter + FFmpeg 的 Windows 应用，命名 `HuyaRecorder`，后更名为 `StreamPick`。

### 3.2 需求时间线

1. **虎牙录制原型（1.0.0）**：房间监控、开播自动录、下播停、分段、断流重连、代理、托盘、CLI、开机自启、封面保存、命名模板。
2. **仅跳舞模式（1.1.0）**：低画质检测流 + 音频节拍 + MediaPipe 单人姿态 + 状态机；确认跳舞才启动高画质录制。
   - 用户给过校准直播间：`154928`、`578542`、`673958`、`29102125`；另外内部用 `880351`、`237587`、`149245`、`156935`、`520825` 等验证。
   - 核心难点一直是误报（PK 分屏、大头近景、空椅、吃饭）与漏报（真正跳舞被收紧的阈值挡住）之间的平衡。
3. **多平台整合（1.2.0）**：用户要求“尽你所能把抖音、TikTok、Youtube、快手、斗鱼、B站、小红书、pandatv这些平台的录播功能也开发整合进来”。实现了统一 `MultiPlatformClient` 和各平台适配器；PandaTV 已停服仅保留提示；YouTube 需要 cookies；快手的公开解析容易限流。
4. **品牌与界面**：更名为**拾流 / StreamPick**（用户选了命名方案中的第五个），重新设计应用图标，清理旧“虎”字占位和生成式首字头像。
5. **用户级配置**：打包版配置、日志移至 `%APPDATA%\StreamPick\`，首次启动迁移旧 exe 目录配置；用户列表不再因更新丢失。
6. **稳定性修复**：循环重播误录、手动开始/停止按钮卡死、断流产生碎片分段、连续视觉误检等，形成 1.3.2 与 1.4.2–1.4.6。
7. **连续性需求**：用户提出“跳舞结束后可以多录两三分钟，中间接着识别是不是要跳舞”，实现为 `dance_stop_seconds` 默认 180 秒。

### 3.3 用户真实反馈与样本（重要）

- `237587 热阿姐姐OvO`：
  - `193816` 等录播包含真实全身舞蹈（用于正样本验证）；
  - `180723`、`181606`：画面是空椅子/“做饭去了马上回来”，旧版误触发；`184936`：主播在吃饭，旧版因 MediaPipe 幻影腿误触发（1.4.5 修复）。
- `673958 【Miu】苏晓`：多段 PK/分屏近景聊天被误录（1.4.2 修复）；用户另外反馈过一段 `136829 桃老师Tyii`（或相关房间）的循环重播被连录数小时，促进 1.3.2 的循环指纹检测。
- `520825 书香、程宝【亚妹】`：PK 分屏中其他主播跳舞；旧/新检测在真实跳舞段（离线前 100 秒约 80.25–90.5 秒）仍能触发，用户明确喜欢这类片段。
- 用户测试过直播间 `998`（狂鸟丶楚河-90327）、`880351`（虎牙精舞门）、`9999`（斗鱼 yyfyyf）、B站 `6`、抖音 `73596365817`、TikTok `@laras.sterni`、小红书 `570590564302381345` 等。
- 用户强调“下播/断流/短休”不要导致同一段舞蹈被切成多个文件（1.4.4 已合并断流碎片，1.4.6 延长停舞尾窗）。

---

## 4. 版本历史

| 版本 | 提交 | 日期 | 主要变化 |
| --- | --- | --- | --- |
| 1.0.0 | `c6a9772` | 2026-12-17 | 初始 HuyaRecorder；虎牙/WUP 签名/FFmpeg 录制、Tkinter GUI、CLI、测试、PyInstaller 构建 |
| 1.1.0 | `64bad51` | 2026-12-18 | 新增暂定“仅跳舞时录制”：低画质检测流、节拍 + 姿态评分、DanceGate 状态机、校准 |
| 1.2.0 | `88a2b53` | 2026-12-18 | 多平台整合：斗鱼、B站、抖音、TikTok、YouTube、快手、小红书、PandaTV（停服提示）；Cookie/代理支持；项目改名前的 77 项测试 |
| 1.3.0 | `ce82331` | 2026-12-19 | 更名 `StreamPick 拾流`，包名 `stream_pick`、exe `StreamPick.exe`/`stream-pick.exe`、数据目录改名 |
| 1.3.1 | `1b12cd7` | 2026-12-19 | 启用用户选定的“双色行书”图标（J2 柔和版） |
| 1.3.2 | `22c46b3` | 2026-12-20 | 修复仅跳舞循环重播误录：硬切复位、循环指纹检测、断流超时/陈旧读数停止 |
| 1.3.3 | `1924f47` | 2026-12-20 | 清理旧“虎”字占位：空房间页用拾流图标，默认头像回退“拾”，路径预览“主播昵称” |
| 1.4.0 | `93d4461` | 2026-12-20 | 打包版用户级配置 `%APPDATA%\StreamPick`，首次启动迁移旧 exe 配置；旧 `HuyaRecorder` 兼容 |
| 1.4.1 | `22c329e` | 2026-12-21 | 移除直播间卡片/添加/编辑对话框中的生成式首字占位头像 |
| 1.4.2 | `3220f32` | 2026-12-21 | 收紧姿态腿部置信度、髋膝几何校验、目标点/尺度跳变清空、防幻影腿；保留真实大半身舞 |
| 1.4.3 | `713ec67` | 2026-12-22 | 修复手动开始/停止按钮卡在“正在开始…/正在停止…” |
| 1.4.4 | `baa72f2` | 2026-12-22 | 同一会话断流碎片用 FFmpeg concat 无损合并；定时/大小上限和标题变化仍保持分段 |
| 1.4.5 | `b332e21` | 2026-12-22 | 仅跳舞增加画面运动佐证，消除空椅/吃饭等静态幻影姿态误触发 |
| 1.4.6 | `3073df0` | 2026-12-22 | 停舞后继续录制默认 180 秒；期间恢复跳舞继续同一文件；旧配置 25 秒默认值自动迁移为 180 秒 |
| 1.7.0 | `c8c1c08` | 2026-12-23 | 双栏工作台、深浅主题、录播库、智能切片、预录、房间参数、磁盘保护和重连修复 |

GitHub 仓库：<https://github.com/nianyumeng-carlos/StreamPick>（前身名为 `HuyaRecorder`，已公开；2026-12-29 起当前源码采用 MITNC-1.1，历史 MIT 发行版与第三方许可证不变，详见根目录 [LICENSE](LICENSE) 及 [README](README.md)）。

---

## 5. 技术架构与细节

### 1.7.0 更新（以下旧版架构细节有冲突时以此处及代码为准）

- `library.py` 在配置旁建立按文件路径、大小和修改时间识别的 SQLite 历史索引。新录制完成后入库。扫描原录制目录或打开单个旧文件可补录历史，活跃会话文件和切片目录会从扫描结果中排除。标记、收藏、误判反馈留在本机，移动或替换源文件后需重新分析。
- `recorder.py` 依据 FFmpeg 的 out_time_us 记录检测分数。重连合并使用 ffprobe 获取各片实际时长以平移时间轴，先检查重复路径、文件身份、音视频参数、磁盘和输出时长，失败保留碎片。独占文件名、按组累计分段额度、确认落盘后通知。默认预留 1024 MB。查询命令不启动录制，配置更新成功写盘后才切换内存状态。
- `dance.py` 使用一个检测输入、两个二进制输出管道。可选 0–30 秒低清预录，默认关闭，经 MPEG-TS 透传至每间最多 32 MB 的内存缓冲。开录后单独保存预录 TS 文件。短断流冻结收尾，恢复动作清零；长断流仍受保护。房间可覆盖灵敏度、开始/停止时间及预录秒数。
- `clips.py`、`media.py`、`gui/studio.py` 提供时间轴、按分数划分舞段、本机旧片分析、定位预览、增删改、分开、撤销、选段或全部导出、精确 MP4、关键帧 MKV 和 MP4 合集。CLI 子命令 `clips` 支持 `--analyze`、重复 `--range` 和 `--export`。工作流依赖 ffmpeg 和 ffprobe，播放选段使用同目录 ffplay。实时预估可能与原片有时差。
- 版本号取自 `stream_pick/__init__.py`。构建脚本检查 Tk 初始化，只向版本化目录写入；保持 UTF-8 BOM。沙箱缺少可用 Tcl/Tk，可能跳过 GUI 测试或打包遗漏 tkinter。应使用完整本机 Tk 环境。开发分支当前有 137 项测试，源码入口与配置格式仍兼容旧版。


### 5.1 运行入口与目录

```text
StreamPick/
├─ gui_entry.py                 图形界面入口（import stream_pick.gui.main）
├─ cli_entry.py                 命令行入口
├─ stream_pick/
│  ├─ __init__.py               版本、APP_NAME 等
│  ├─ app_paths.py              源码/冻结路径、%APPDATA% 配置、旧路径迁移
│  ├─ config.py                 GlobalSettings/RoomConfig/AppConfig、load/save、迁移
│  ├─ models.py                 RoomInfo/QualityOption/StreamLine/SegmentResult
│  ├─ huya.py                   虎牙房间解析、画质/线路、候选 URL、HuyaClient
│  ├─ huya_wup.py               WUP Tars 请求/响应与 build_anticode
│  ├─ platforms.py              多平台注册、身份识别、统一客户端与解析器
│  ├─ recorder.py               FFmpeg 录制会话、断流重连、碎片合并、SegmentResult
│  ├─ manager.py                房间 Worker 线程、跳舞 Watcher、调度/状态/持久化
│  ├─ dance.py                  低画质检测、DanceDetector、DanceGate、DanceWatcher
│  ├─ mediapipe_env.py          中文路径下 MediaPipe 的 ASCII junction 兼容
│  ├─ naming.py                 模板/路径安全
│  ├─ ffmpeg_utils.py           FFmpeg 自动查找
│  ├─ logging_setup.py          日志与按天滚动
│  ├─ winstartup.py             开机自启注册表
│  ├─ cli.py                    CLI
│  ├─ gui/                      app.py、rooms_page.py、settings_page.py、logs_page.py、dialogs.py、theme.py、widgets.py
│  └─ errors.py                 HuyaError 等异常
├─ tests/                       110 项单元测试
├─ assets/                      icon.png / icon.ico（双色行书）
├─ docs/screenshots/            README 截图
└─ scripts/build.ps1            PyInstaller 一键构建脚本（UTF-8 with BOM）
```

`.gitignore` 忽略 `release/`、`build/`、`dist/`、`.smoke/`、`.inspect/`、`config.json`、`logs/`、`recordings/`、`*.spec` 等；用户发布包不随仓库提交。

### 5.2 配置与路径

#### 默认路径

- 源码运行：配置为项目根目录 `config.json`；默认录制目录为项目下 `recordings\`。
- 打包版（`is_frozen()` 为 True）：
  - 配置：`%APPDATA%\StreamPick\config.json`，可由 `--config` 或 `STREAM_PICK_CONFIG`（旧名 `HUYA_RECORDER_CONFIG` 仍兼容）覆盖；
  - 日志：配置文件同目录 `logs\stream-pick.log`；
  - 新安装默认录制目录：`%USERPROFILE%\Videos\StreamPick\recordings`（无 Videos 时用用户主目录）。
- 旧配置迁移：`prepare_default_config` 在冻结版且无显式覆盖时，如新配置不存在、exe 同目录存在旧 `config.json`，自动复制并将相对 `record_root` 固定为旧 exe 目录下的绝对路径。
- 旧版 `HuyaRecorder` 的开机自启项在首次启动时迁移/清理，注册表值名为 `StreamPick`；旧值名 `HuyaRecorder` 兼容处理。

#### 配置结构（当前格式版本 2）

```json
{
  "version": 2,
  "settings": {
    "record_root": "...",
    "poll_interval": 10,
    "segment_minutes": 120,
    "segment_size_mb": 0,
    "split_on_title_change": true,
    "save_cover": true,
    "default_quality": "auto",
    "prefer_cdn": "auto",
    "reconnect_delay": 3,
    "stall_timeout": 30,
    "ffmpeg_path": "",
    "proxy": "",
    "cookies_file": "",
    "cookies_from_browser": "",
    "file_format": "flv",
    "folder_template": "{room_id}-{streamer}",
    "filename_template": "录制-{room_id}-{start_time}-{part}-{title}",
    "minimize_to_tray": true,
    "notify": true,
    "launch_at_startup": false,
    "dance_sensitivity": "normal",
    "dance_start_seconds": 5,
    "dance_stop_seconds": 180
  },
  "rooms": [
    {"room_id": "660000", "platform": "huya", "auto_record": true, "record_mode": "always"}
  ]
}
```

约束：`poll_interval` 3–3600 秒；`dance_start_seconds` 2–60 秒；`dance_stop_seconds` 5–300 秒；`dance_sensitivity` 为 `low/normal/high`；`record_mode` 为 `always/dance`；`file_format` 为 `flv/ts/mkv`。相对 `record_root` 相对配置文件目录解析。`CONFIG_VERSION = 2`；1.4.6 在 `AppConfig.from_dict` 中对旧版本 `raw_version < 2` 且 `dance_stop_seconds == 25` 的配置自动迁移为 180，自定义值保留（测试覆盖）。

### 5.3 多平台层（`platforms.py`）

- 房间键规范：虎牙为纯数字（或 `huya:数字` 归一化为纯数字）；其他平台为 `<platform>:<native_id>`（如 `douyu:9999`、`bilibili:6`、`tiktok:laras.sterni`、`xiaohongshu:570590564302381345`）。
- `normalize_platform` / `platform_info` / `split_room_key` / `canonical_room_id` 完成别名和 URL 归一化；`MultiPlatformClient.fetch_room(ref)` 分发到相应平台，输出统一的 `RoomInfo`/`StreamLine`。
- 支持的平台：
  - **虎牙**：原生 `HuyaClient`，见 5.4；
  - **斗鱼 / B站 / 抖音**：`streamlink` 解析（`Streamlink` Python API）；B站用请求会话+UA；抖音公开直播解析可用但不稳定；
  - **TikTok**：原生 Webcast API（`webcast.tiktok.com` 的 `room/info_by_user`、`room/info` 等）；支持用户名/房间号/`@用户名/live` 链接；优先 FLV、HLS 兜底；在需要代理的环境下要配置 HTTP/HTTPS 代理；
  - **YouTube**：`yt-dlp` 解析；受反爬/登录校验影响，通常需要 `cookies.txt` 或 `cookies_from_browser`；`youtube:@频道`/频道 URL/直播链接都支持；
  - **小红书**：`xhshow` 生成匿名签名后调用 H5 直播间接口；`xiaohongshu:房间号` 或完整 `/livestream/...` 链接；遇到 406 多为风控；
  - **快手**：`live.kuaishou.com/u/<id>` 公开主页解析，必要时回退首页/推荐匹配；容易限流，属于有限支持；
  - **PandaTV**：`panda.tv` 已停服，只保留识别与明确提示，不真正录制。
- 各平台适配器在 `PlatformInfo.note` 和 README 平台表中有状态说明。`http`/`headers` 集中由平台适配器输出，`build_ffmpeg_command` 接受 `headers` 字典。
- 实测：斗鱼 `9999` 解析 5 条流；B站 `6` HLS；抖音 `73596365817` 2 条流；小红书 `570590564302381345` 5 秒 FLV 成功；TikTok `laras.sterni`（代理下）5 秒 FLV 成功；YouTube 无 cookies 返回明确提示；快手/PandaTV 为限制状态。

### 5.4 虎牙解析与 WUP 签名（`huya.py` / `huya_wup.py`）

- 页面解析 `parse_room_html` 获取 `streamer`、`title`、房间状态、画质列表、`sFlvUrl`/`sFlvUrlSuffix`（及 HLS 字段）、`lPresenterUid`、`iScreenType`、`liveSourceType`、`sAntiCode`、`liveId` 等；输出 `RoomInfo`，`StreamLine` 带平台特定字段与 `signed_anti_code`。
- 画质 `QualityOption(name, bitrate, codec_type, ratio)`；`pick_quality(info, requested)` 支持 `auto`、比例/名称匹配；`build_candidates` 排序为：**所有线路的 HTTPS 候选在前、HTTP 在后**，线路按 `prefer_cdn` 和页面优先级排序。
- WUP：
  - 端点为 `https://wup.huya.com`、`https://snmhuya.yst.aisee.tv/liveui/getCdnTokenInfoEx`（随机/失败切换）；
  - `encode_get_cdn_token_ex(stream_name, huya_ua)` 用 Tars 编码请求，`decode_get_cdn_token_ex` 解析响应（含原始字节兜底）；
  - `build_anticode(stream_name, token, presenter_uid, now)` 生成 `wsSecret`/`wsTime`/`seqid`/`ctype`/`ver`/`fs`/`fm`/`t`/`u`/`uid`/`uuid` 等防盗链参数；`fm` 先 base64 解码再取前缀，`wsSecret = md5(prefix_uid_stream_secretHash_wsTime)`，`wsTime` 过期会自动刷新到 `now+86400`；
  - `HuyaClient.fetch_wup_token` 和 `_sign_room_lines` 为每条唯一 `stream_name` 获取令牌并替换页面 `anti_code`；WUP 失败时回退页面参数（非 WUP 回退还使用新版 yt-dlp 的 gating 规则：`screenType==0` 且 `liveSourceType in (0,8,13)` 时才重签，其余直接沿用页面 `anti_code`）；
  - `HuyaClient` 的请求带 `DEFAULT_UA`（Chrome 131 桌面 UA）和虎牙 Referer；FFmpeg 录制带 `Origin: https://www.huya.com`、`Referer` 等头部。
- 重要发现：虎牙 FLV 连接经常在 2 分钟左右被 CDN 断开；页面 `anti_code`/签名单次连接有效；重连必须刷新信息与签名；每个 `stream_name` 可能需要单独的 WUP 令牌；`https` 优先级高于 `http`。这也是 1.4.4 要合并碎片的背景。
- 选中的实测案例：`998` 连续 34 秒 FLV 成功；`880351` 仅跳舞模式曾端到端自动录制成功（蓝光8M/TX/https）；房间 `673958`、`237587` 等用于误报复盘。

### 5.5 录制管线（`recorder.py` / `manager.py`）

- `build_ffmpeg_command`：`-hide_banner -nostats -loglevel warning -y`，可选 `-http_proxy`，HTTP 头（UA/Referer/Origin/extra），`-rw_timeout`（秒×1e6），`-i url -map 0:v? -map 0:a? -c copy -sn -dn -f <flv|mpegts|matroska> output`。不需要重新编码，CPU 低。
- 文件格式：FLV（默认）、TS、MKV；FLV 最常用，虎牙 TS/MKV 也可。
- `RecorderSession`（线程）：
  - 由 `RoomWorker` 启动；`initial_info` 从查询结果来；会话中收到的新 `info` 通过 `on_info` 更新；
  - 与 manager 协作，写文件、分段、重连；通过 `request_stop(reason)` 请求停止；
  - 分段原因/结果（`STOP_REASON_LABELS`）：`manual` 手动停止、`live_ended` 直播结束、`replay` 轮播、`auto_disabled` 关闭自动、`room_removed` 删除房间、`app_exit` 退出程序、`dance_stopped` 跳舞结束、`stopped` 通用停止；
  - 到用户设置的时长/大小上限、标题变化会切新文件；断流/无数据超时会重连同一会话并续写新的 part；
  - 正常短连接（有数据后结束）会把失败计数清零；无数据/启动失败会退避并轮换候选线路。
- 断流碎片合并（1.4.4）：
  - `MERGEABLE_SEGMENT_REASONS = ("end", "stalled")`；只在 **同一会话结束** 时对相邻且标题、画质一致的断流碎片执行合并；定时/大小上限、标题变化、手动停止产生的分段不合并。
  - `group_reconnect_segments` 分组；`build_concat_command` 用 FFmpeg concat demuxer + `-c copy`；成功后替换第一段、删除后续碎片并修正统计/日志，失败则保留所有原分段；合并输出过小（< 原总大小 90%）也视为失败。
  - 注意：这一机制解决“断流造成的文件碎片”，不是“停舞 25 秒后开始新会话”的问题；后者由 1.4.6 的 180 秒收尾窗口解决。
- `manager.py`：
  - `RoomWorker` 是一个房间的监控线程：轮询 `client.fetch_room`、更新 `RoomInfo`/配置元数据、管理自动录制、启动 `RecorderSession`；仅跳舞模式下启动/停止 `DanceWatcher` 并与录制会话协调；
  - `RecorderManager` 线程安全地管理 worker、配置、客户端、录制设置、事件回调和状态快照；`client()` 按代理/Cookie 选项重新创建客户端；
  - 事件类型包括 `recording_started`、`segment_started`、`segment_recorded`、`recording_stopped` 等，GUI 日志/托盘通知使用；
  - 状态快照包含房间 `status`、`live_status`、`is_live`、`is_recording`、`recording`（活动会话的时长/大小/路径/画质/CDN/分段/标题）、`dance`（检测状态/分数/节拍/姿态分数/BPM/循环标志/原因等）、`qualities`、`cdns`、`folder`、异常信息等；GUI 通过快照刷新，不直接访问线程内部状态。
  - 手动控制：`start_recording`/`stop_recording` 发送命令给 worker；1.4.3 修复按钮卡死时改为通过外层 Frame 的 `after` 定时器，并在快照确认开始/停止后立即恢复按钮。`manual_force`/`manual_paused` 标志防止自动逻辑覆盖用户操作。
  - 仅跳舞模式协调（细节见 5.6）：检测稳定 `dancing` 后才允许自动开录；停舞时发送 `dance_stopped`；同一次录制会话持续期间检测继续运行，重新进入跳舞不会新建会话/文件。
  - 启动/停止/设置更新会持久化配置并通知 worker `wake()`；退出调用 `shutdown()` 优雅结束线程和 FFmpeg。
- 配置安全：构建/打包脚本不删除发布目录已有 `recordings/`、`config.json` 和日志。绝对不要在用户未确认时手工删除。

### 5.6 仅跳舞模式（`dance.py`，重点）

**数据流**：房间 `record_mode=dance` 时，worker 在开播后启动 `DanceWatcher`。从 1.7.0 起，Watcher 复用同一路最低可用画质直播输入。启用预录时可以先用 FFmpeg 将低码率包转为 MPEG-TS 留在内存中，再交给解码进程。解码进程分别输出以下两路数据。
- 视频：`224x126`、4 fps、RGB24 管道；
- 音频：16 kHz、单声道、s16le 管道。

`DanceDetector` 融合音频、姿态和画面运动得到 0–1 分数；`DanceGate` 做滞回状态机；Watcher 约每 250ms 发布状态；manager 根据 `dancing` 状态决定自动开始/继续/停止正式录制。

**检测参数和信号（1.7.1）**：

- 灵敏度阈值（开始/停止）：`low 0.64/0.48`、`normal 0.54/0.38`、`high 0.44/0.30`；
- 默认开始确认 5 秒，默认停舞尾窗 180 秒（设置可调 2–60 / 5–300 秒）；
- 音频节拍：频谱通量自相关估算 60–200 BPM；`audio_ema` 低于 0.18 时没有有效节拍，不凭它单独触发；
- 姿态：MediaPipe Pose（默认轻量模型 `model_complexity=0`），输入肩部、手臂、腕、髋、膝、踝等关键点，按肩宽/躯干归一化；计算关节速度、幅度、周期性、手臂/躯干/腿部幅度；支持不完整上半身，但 `body_visible` 需髋/腿（膝踝阈值、几何校验）；
- 1.7.1 新增 `_CroppedTorso`。当肩、髋可信且双膝落在画面下边缘或更低时，保留同一人最近 5 秒的肩髋轨迹和腰区亮度差。剔除孤立跳点及单次侧倾，要求连续的髋部移动和肩髋相对摆动，窗口前后半段都要有局部运动。膝盖进出画面可延续轨迹，换人、硬切和重连会清空轨迹。画外膝盖不参与动作计算。需要原始节拍至少 0.18、画面运动至少 0.20，循环重播不通过。`cropped_torso_score` 仅补充当前缺少有效膝盖的 `pose_score`，不更改 `pose_body_visible` 或无节拍兜底。直播和本地重新分析共用此逻辑。
- 防幻影姿态（1.4.2）：膝/踝可见性门槛（`LEG_MIN_VISIBILITY=0.5`）、髋—膝—踝纵向几何 `MIN_TORSO_DROP/MIN_KNEE_DROP/MIN_ANKLE_DROP`、目标点/尺度跳变清空短时姿态证据、姿态数据间隔过大清空；
- 1.4.5 运动佐证：有视频帧数据时 `motion_corroborated` 要求 `motion_score >= 0.05`，否则姿态分归零；没有节拍时的“仅凭躯干/腿部动作”兜底分支要求 `motion_score >= 0.25` 且 `body_visible`、`pose_body_ema >= 0.28`；音频+视觉分支走正常乘积；
- 画面运动：整帧/小图平均差异（`CUT_FRAME_DIFF=0.16` 硬切清空姿态运动证据）；
- 循环重播：32×18 特征，滞后 5–120 秒、窗口 4 秒、每秒检查、帧差阈值 0.04、匹配比例 0.85、连续 2 次确认、确认后保持 20 秒；发现循环立即 `DanceGate.reset()`；播放/轮播检测约需 17–20 秒建立指纹；
- 断流/陈旧：检测流断开时，如果正处于 `dancing`，最多保持 10–30 秒（按 min(max(10, stop_seconds),30)）后强制重置；manager 侧用 `DANCE_SNAPSHOT_STALE_SECONDS=10` 防止陈旧状态继续录制；
- `DanceGate`：达到或超过开始阈值持续 `start_seconds` 才进入 `dancing`；进入后只有连续低于停止阈值 `stop_seconds` 才回到 `watching`，中途恢复则清空 `below_since`，状态保持 `dancing`；因此 1.4.6 的 180 秒通过“同一状态机延长尾窗”实现，而非延迟`request_stop`；录制会话不中断，文件不拆分。

**MediaPipe 中文路径兼容**：Windows 用户名含中文时，MediaPipe 的 `pose_landmark_cpu.binarypb` 原生加载会报“路径不存在”；`mediapipe_env.prepare_mediapipe_import()` 在导入前用 `_winapi.CreateJunction` 把实际 MediaPipe 包目录连接到 `C:\Users\Public\StreamPick\mediapipe-runtime`（必要时 ProgramData），并把该根目录前置到 `sys.path`，清除已导入的旧媒体Pipe模块；`build_detection_command` 和检测线程使用该准备步骤。注意 PyInstaller 打包路径不同，仍按实测行为处理。

**已做过的实测/校准（见 README 验证情况）**：

- 7 个直播间 75 秒低画质检测（早期 1.1 阶段）：正样本 880351 识别 102/107 行，均值 0.752、最高 0.924；负样本 154928/578542/673958/29102125 在最终门控下未触发。
- 1.4.2：7 段 673958 误录（PK/分屏/近景，最长 124.3 秒）离线最高分 0.430 < 0.54，均不触发；真实全身舞 237587 193816 前 45 秒仍然触发（均值 0.492、最高 1.0、最长连续 20.25 秒）。
- 1.4.5：237587 空椅/吃饭片段（180723 前 60 秒、181606 前 60 秒、184936 全 42 秒）均 0 触发；184936 峰值 0.869 但最长连续 2.5 秒，低于 5 秒确认；520825 跳舞在前 100 秒仍于 80.25–90.5 秒触发（峰值 0.619）。
- 1.4.6：DanceGate 测试验证停舞 10 秒/2 分钟后重新触发仍保持 `dancing`，连续 180 秒才结束；配置迁移测试通过。
- **无法用单元测试完全模拟真实直播**：每次改动后最好用真实房间/录播片段离线回放验证；检测器实际运行依赖 FFmpeg 与 MediaPipe/numpy，首帧会收到 MediaPipe/absl 的英文警告，属正常现象。
- 单人 MediaPipe 对 PK 分屏中“非主画面”的全身体跳舞不可靠；用户明确希望这类片段能录制。1.4.5 的 520825 样本在离线中仍能触发，但工程上不能保证所有 PK 多画面。长期方案是第 9 节的多人检测模型训练计划。

### 5.7 其他平台/工具注意

- 代理：`normalize_proxy` 规范化；HTTP/HTTPS 代理传给 requests/Streamlink/yt-dlp 和 FFmpeg `-http_proxy`；本机常用 `http://127.0.0.1:7890`，另一个曾出现的代理端口 `7892` 曾不可用。
- Cookie：`cookies_file`（Netscape）或 `cookies_from_browser`（edge/chrome/firefox）。Edge 读取可能报无法复制 Chrome Cookie 数据库，Chrome DPAPI 解密也可能失败，此时导出的 `cookies.txt` 更可靠。
- 抖音/斗鱼/B站：Streamlink API `Streamlink()`、`session.set_option("http-timeout", ...)`、`session.streams(url)`；B站 HLS/FLV 需要合适的请求头和 Cookie 以稳定解析。
- 小红书：`xhshow` 签名；解析 2026-12-18 前后实测成功；接口/签名可能变动。
- 快手：`live.kuaishou.com` 页面包含 `window.__INITIAL_STATE__`，首页推荐内含 `homeLiveStream`，但频繁请求容易返回 `errorType`/“请求过快”；解析器支持主页/回退首页/推荐，需配置代理并降低检查频率；目前不能保证稳定。
- TikTok：Webcast 接口解析在代理下成功；FLV 成功录制，HLS 可能 403；`@用户名/live` 的页面/yt-dlp 提取会误判，因此用原生 API 解析用户/房间号；接口可能被地区限制或要求 cookies。
- YouTube：`yt-dlp` 的 `error: Sign in to confirm you're not a bot` 在无 cookies 时常见；即使代理也可能出现；代码会把需要登录/校验的提示返回给用户。不要把“解析失败”误认为录制故障。

### 5.8 图形界面 / CLI / 通知

- GUI 延续 Tkinter。工作台左栏检索房间，右侧显示平台封面、状态、分数与最近录制。无封面时用山景装饰背景。通过 SQLite 按房间查找已完成的录制，排除缺失与占用路径。封面、磁盘、索引查询在后台执行，刷新时核对所属房间与封面地址。
- 深浅色由 `settings.dark_mode` 保存，默认浅色。仅修改外观不会唤醒录制工作线程。设置、日志、对话框和录播库跟随外观。剪辑页固定深色，按可见区域串行生成片段缩略图，主预览上限 960×540。点击紫色片段关联列表和时间轴，青绿色柱状图显示动作分数。Ctrl+1/2/3 保留，Ctrl+4 打开录播库，Ctrl+5 打开智能切片。
- 品牌沿用拾流 StreamPick 与 `assets/icon.png` 双色行书图标。
- 单实例：Mutex `Local\StreamPick.GUI.v1`；系统托盘用 `pystray`（可选，构建/无托盘环境降级）；开机自启写 HKCU Run 值 `StreamPick`。
- CLI：`python cli_entry.py ...` 或打包 `stream-pick.exe`；全局 `--config` 必须在子命令前；子命令 `check/add/list/status/remove/run/version`；`check`、`add`、`list`、`status` 的 `--json` 输出 UTF-8（冻结版也强制控制台 UTF-8，避免中文管道乱码）。`add` 在写入后调用 `manager.add_room(..., start_worker=False)`，不会在添加时意外开始录制；`run` 是阻塞式监控，Ctrl+C 优雅停止。`add --mode always|dance` 选项；`--no-auto` 只监控不自动录；`--record-replay` 允许录制轮播。
- `docs/screenshots/` 下的 workbench、workbench-dark、library、studio 和 preferences 为开发分支的原生窗口截图，使用模拟房间和本地合成视频。未使用用户录播或真实配置。Windows 截取移出屏幕的窗口可能得到纯白图片，需逐张检查。

#### 5.8.1 多文件舞蹈合集（1.8.0）

- 录播库单选按房间号和开录当天匹配已入库视频，排除预录，Ctrl / Shift 多选时只采用选择的文件。默认录播文件名可恢复时间和旧文件的房间号，否则使用索引信息与文件修改时间。缺少房间号时不按相同昵称猜测。列表支持追加、移除、排序和进入智能切片修改后返回。返回录播库会关闭当前列表。
- `compilation.py` 统一准备视频并导出，沿用 `clips.py` 的运行、取消和防覆盖逻辑。完整录播优先对比 H.264 / AAC 编码参数、头信息摘要和时间基再无损拼接。只取舞段或不兼容时，按首段尺寸等比补边、30 fps、H.264 逐段转换，音频统一 AAC 48 kHz 双声道，无音轨的视频在混合时补静音。AAC 编码延迟可能让边界时间戳重叠，拼接阶段允许封装器校正时间戳，最终验证时长和音视频轨。转码需临时空间。导出前及写入成片前检查文件状态和占用路径，成功才发布到新文件。不改断流合并或自动录制逻辑。

### 5.9 构建与发布流程

```powershell
python -m pip install -r requirements-build.txt
python -m unittest discover -s tests -v
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build.ps1
```

- 构建依赖：`requirements.txt`（Pillow、pystray、numpy、mediapipe、requests、streamlink、yt-dlp、xhshow 等）；`requirements-build.txt`（PyInstaller 等）。
- `scripts/build.ps1` 保持 **UTF-8 with BOM**，从 `stream_pick/__init__.py` 读取版本号，写入 `release\StreamPick-<version>\`，单独暂存干净的 `release\StreamPick-<version>-win64.zip`。同版本重新构建前先备份旧包。验证后单独更新 `release\StreamPick\` 中的程序和文档，保留配置、日志和录播。
- PyInstaller：onefile、windowed/console 双产物，`--runtime-tmpdir C:\Users\Public\StreamPick\runtime`，打包 `streamlink`、`yt_dlp`、`xhshow`、MediaPipe 数据/二进制/子模块、OpenCV，排除 jax/jaxlib/scipy/pandas/tensorflow/torch/sklearn 以控制体积；产物约 164–165MB，zip 约 325–326MB。
- 发布包不内嵌 FFmpeg（可用 `-BundleFfmpeg` 或手动放置）；程序自动查找 PATH/WinGet/Chocolatey/Scoop/程序目录等。
- 发布流程（历史惯例）：
  1. 确认 `stream_pick/__init__.py` 的版本号，更新 README 包名、测试数和变更记录；
  2. `python -m unittest discover -s tests` 全部通过；
  3. 构建 zip，校验大小/SHA-256、`stream-pick.exe version` 输出新版本；
  4. 提交发布文件，创建 `vX.Y.Z` 标签，核对远端分支和标签无冲突，再用 `git push --atomic origin main refs/tags/vX.Y.Z` 推送。先测试当前系统网络，避免固定使用历史代理端口。
  5. `gh release create`（或 draft + upload），用 `gh release view ... --json url,isDraft,assets` 确认资产已上传且 `isDraft=false`。网络不稳时上传可能 15 分钟超时；可重试或先发本地 zip。可用 `gh` 路径 `C:\Program Files\GitHub CLI\gh.exe`。**只创建 tag 或草稿不算发布完成，要验证资产 size/state 和下载 URL。**
- 若运行目录被占用，保留进程和录播，使用版本化构建目录。用户未同意前不要停止运行中的程序。
- 本机 Python 3.10.11；`pyinstaller` 6.x；环境里曾通过 pip 安装 yt-dlp 2026.10.21、streamlink 8.6.3、mediapipe 0.10.21、numpy 1.26.4、cv2 4.11.0.86 等（以实际 `pip list` 为准）。
- 测试文件覆盖：`test_huya.py`、`test_huya_wup.py`、`test_platforms.py`、`test_manager.py`、`test_recorder.py`、`test_dance.py`、`test_config.py`、`test_app_paths.py`、`test_naming.py`、`test_gui_rooms.py`。测试用固定 HTML fixtures、FakeClient/FakeSession/FakeWatcher 等；仅跳舞测试覆盖节拍/姿态、循环/硬切、幻影腿、运动佐证、3 分钟尾窗、配置迁移；多平台使用 mock/离线 fixture，真实解析另见手动实测。

---

## 6. 关键设计决策与原因

1. **纯 Python + Tkinter + FFmpeg**：参考工具只借产品形态（房间列表、自动录播、持久化、托盘、开机自启、命名模板），不依赖 .NET；FFmpeg `-c copy` 保证低 CPU。
2. **虎牙必须用 WUP 重签**：页面 anti_code/签名只适用一次连接；FLV CDN 2 分钟断流常见；重连必须取新信息并刷新签名。WUP 作为首选，旧 yt-dlp 规则作为回退。
3. **检测流不写盘**：仅跳舞模式先拉最低画质（检测到跳舞再切高画质），避免一直高码率占用磁盘；代价是同时两条连接、检测流延迟 2–5 秒，且单个人体模型不能可靠检测 PK 分屏的其他人。
4. **精度优先于召回（误报是用户最痛点）**：从 1.3.2 到 1.4.5 逐步加入硬切/循环/无音频/腿部可见性/几何/画面运动门控；用户很在意“不要空椅吃饭也录一堆”，但他们也重视 PK 中其他主播的跳舞，所以后续应靠**多人识别模型**而不是继续盲目降低阈值。
5. **停舞尾窗而非手动定时器**：1.4.6 通过把 `DanceGate.stop_seconds` 默认 180 秒来保持录制会话，真正恢复跳舞会继续写入同一个文件；不要改成“停止后再新开文件/重新检测再起录”，否则会破坏用户要的连续性。
6. **配置持久化**：1.4.0 把配置迁出安装目录，避免用户每次更新重新添加；旧路径迁移要保留相对录制目录到旧目录的绝对路径，不能悄悄改位置。1.4.6 迁移 `version < 2` 且 `dance_stop_seconds == 25`，仅迁默认值。
7. **品牌与 UI**：拾流 / StreamPick 与“双色行书”图标是用户亲自选定的；不要随意恢复旧 Huya 配色/图标/生成式头像。
8. **断流分段校验**　FFmpeg 读文件可改变访问时间，直接比较完整 stat 结果可能误报。覆盖首段与删除成功合并的后续分段前均调用 `_same_segment`，核对文件身份、大小、纳秒修改时间、ctime 与权限等，不比较访问时间。
9. **发布保护**：任何构建/发布操作都不得删除用户录播和配置；1.4.2 前后曾因重建发布目录误删用户数据的教训已经写入构建脚本保护逻辑。不要在运行时目录上做破坏性清理。

---

## 7. 已知限制与风险

- 节拍很强、综合和动作均为 0 时，先区分循环重播、缺少可信腿部、无视频或姿态丢失。界面的动作百分比来自 `pose_score`，和原始画面运动量 `motion_score` 含义不同。旧版在检测到人但没有有效膝盖时会将身体动作系数置零。1.7.1 支持肩髋稳定入镜的大腿裁切。若髋部也出画、遮挡过久或频繁切镜，仍会漏录。保持原有开录确认时长和停舞尾窗。

2026-12-23 对 1.4.6 的离线评审发现，已在本机 1.7.0 处理。以下保留原故障描述便于回归：

- **自定义文件名冲突可能丢失成片**。`{title}` 等模板可让重连前后指向同一路径。录制命令带 `-y`，合并又会在替换首段后删除后续同路径的文件。建议录制时独占新路径，合并前检查文件是否重复，清理时保护输出文件。
- **短断流会重置停舞计时**。`DanceWatcher` 重连时调用 `DanceGate.interrupt()` 清空 `below_since`，反复短断可能持续延长录制。建议保留已确认的低分时长，断流时暂停累计，恢复舞蹈时清零，保留现有长断流保护及同一文件续录行为。
- **分段上限仅按单次连接检查**。同标题同画质的重连碎片合并时没有累计时长和大小限制。建议录制和合并使用一致的累计预算。
- **状态与副作用**。`list/status` 构造管理器会为已有房间启动监控并可能自动录制。FFmpeg 无输出时也会发开始事件。`_persist()` 返回失败后 `update_settings()` 仍报告成功。建议拆开查询与录制，等实际写入再通知，并向调用方返回持久化失败。

- **平台接口易变**：TikTok 原生接口非公开稳定协议；小红书依赖 `xhshow` 签名；YouTube 常需 cookies；快手容易限流；虎牙 WUP 签名可能随时变动；PandaTV 停服。
- **仅跳舞检测不是模型**：规则 + MediaPipe Pose（轻量）容易受遮挡、镜头切换、分屏、低画质、多人或大幅手势影响；纯近景舞蹈、PK 小画面跳舞可能漏判/误判。当前 1.4.5/1.4.6 已通过大量离线回放与参数门控降低误报，但不应宣称 100%。
- **延迟与资源**：开始确认 5 秒 + 检测流初始化 2–5 秒，舞蹈开头可能被切掉；检测流 + 正式录制同时运行都要网络和少量 CPU。停舞后继续 180 秒会额外占用约 3 分钟录制文件空间（按用户当前设置为准）。
- **循环检测延迟**：需要约 17–20 秒建立重复指纹；高变化伪装轮播或极短循环可能漏判；`DANCE_DISCONNECT_GRACE` 与 `DANCE_SNAPSHOT_STALE_SECONDS` 是安全阀，会早于 180 秒结束已断开检测流的录制。
- **网络/代理**　发布 1.7.0 时旧的 7890 端口已停用。当前系统网络下 Git 和 gh 均成功，Git 使用 OpenSSL。下次以实际网络为准。
- **GUI 验证**：远程/锁屏桌面下 `ImageGrab` 可能只能截到壁纸；Tk 截图不是核心测试，真实功能用程序化检查/单元测试/真实 CLI 录制验证。
- **录制/合并边界**：1.4.4 合并仅适用于同一会话内 `end/stalled` 的连续碎片，且标题/画质一致；跨会话（手动停止、舞停）不会合并。合并依赖 FFmpeg concat + stream copy，异常/参数不一致时保留原文件（保守策略）。
- **数据路径**：用户发布目录可能正在使用；当前本地构建产物在 `release\StreamPick-1.4.6`，用户运行的可能是旧版 `release\StreamPick`；不要在未确认时覆盖或删除。

---

## 8. 常用验证与排查命令

```powershell
# 单元测试
cd D:\AISL\StreamPick
python -m unittest discover -s tests -v

# 源码运行 CLI / 查看版本
python cli_entry.py version
python cli_entry.py --config .inspect\my.json check huya:998
python cli_entry.py --config .inspect\my.json check douyu:9999
python -m stream_pick.gui      # 或运行打包 exe

# 构建
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build.ps1

# 校验正式版和 ZIP 资产
gh release view v1.7.0 --repo nianyumeng-carlos/StreamPick --json url,isDraft,isPrerelease,assets
```

- 检查真实配置迁移（不要修改原文件）：读取 `%APPDATA%\StreamPick\config.json` 的副本并用 `load_config` 验证；当前用户配置实测为 8 个直播间，旧 version 1 stop=25 加载后 effective=180。
- 读取真实录制日志：`%APPDATA%\StreamPick\logs\stream-pick.log`（打包版），或源码运行时的 `config.json` 同目录 `logs/`。
- 播放/抽帧排查用 `ffprobe`/`ffmpeg`；`.inspect/` 是临时分析产物，已被 git 忽略，不应作为交付物。

---

## 9. 待办与未开始事项

- **本地跳舞识别模型训练（已确认需求，暂缓）**：
  - 计划文件：`D:\AISL\dance-model-training-plan.md`。
  - 用户已确认：PK/连麦分屏中其他主播跳舞也算；允许使用现有录播和从关注的直播间采集低画质训练片段；电脑有 NVIDIA 独立显卡（计划中记录为 RTX 4060 Ti 8GB、i5-12600KF、32GB 内存）；希望本地训练/运行、token 成本低。
  - 用户明确要求**先不要开工，开始训练时再通知**。在没有用户明确指令前不要开始数据采集、安装训练依赖或训练模型。
- 1.7.0 后续可用实际多平台长录检验重连、预录质量和舞段边界。用户 2026-12-23 明确暂时没有训练识别模型计划，旧计划仅作存档。

---

## 10. 会话日志（只追加）

> 每次会话结束后追加；保留历史，不要改写已有条目。格式建议：
> `### YYYY-MM-DD HH:MM（Asia/Shanghai）— 简短标题`
> - 用户请求：
> - 处理/改动：
> - 文件：
> - 验证：
> - 发布/提交：
> - 待办/备注：

### 2026-12-17 初始建项（HuyaRecorder 1.0.0）

- 用户请求：参考 `%LOCALAPPDATA%\BililiveRecorder` 制作虎牙直播录屏工具，允许自行改进参考工具不足。
- 处理/改动：建立 Python + Tkinter + FFmpeg 的 HuyaRecorder；实现房间监控、自动/手动录制、WUP 签名、断流重连、分段、命名模板、封面、代理、托盘、开机自启、CLI、单元测试；创建 `release\StreamPick` 前身的 PyInstaller 构建。
- 文件：初始仓库 `HuyaRecorder/`（后来更名/迁移为 `StreamPick/`）、`stream_pick` 包（原名 `huya_recorder`）、`tests/`、`README.md`、`scripts/build.ps1` 等。
- 验证：虎牙真实录制成功；后续将项目上传到 GitHub `nianyumeng-carlos/HuyaRecorder`，创建 v1.0.0 Release。
- 发布/提交：初始提交 `c6a9772`（1.0.0）。
- 备注：参考工具只借鉴产品形态，没有复制其实现。

### 2026-12-17～18 仅跳舞模式（1.1.0）与第一轮校准

- 用户请求：希望能够“平时不跳的时候少监控/占资源，检测到跳舞再高画质录制”；随后同意第一版“低画质轻量检测 + 节拍/姿态判断 + 条件触发高画质录制”的方案，并提供四个测试直播间：`https://www.huya.com/673958`、`29102125`、`154928`、`578542`。
- 处理/改动：新增 `dance.py`（检测流/姿态/音频/状态机）、manager Worker 跳舞协调、GUI 录制模式与灵敏度/确认时间设置；加入合成测试和真实 7 个直播间校准；解决 MediaPipe 中文路径（ASCII junction）、切断/循环重播/运行中误触发、退避与重连等问题。
- 文件：`stream_pick/dance.py`、`stream_pick/mediapipe_env.py`、`stream_pick/manager.py`、`stream_pick/recorder.py`、`stream_pick/gui/*`、`tests/test_dance.py` 等。
- 验证：正样本 `880351` 早先实测能触发自动录制；负样本最终门控未触发；详见 README“验证情况”。
- 发布/提交：`64bad51`（1.1.0），后续修补 1.3.2 等。
- 备注：仅跳舞模式为实验功能，准确率与遮挡/多人场景有天然限制；用户提供的四个房间长期用于回归。

### 2026-12-18 多平台整合（1.2.0）

- 用户请求：“尽你所能把抖音、TikTok、Youtube、快手、斗鱼、B站、小红书、pandatv这些平台的录播功能也开发整合进来。”
- 处理/改动：新增平台注册/统一客户端 `platforms.py`；接入 Streamlink（斗鱼、B站、抖音）、yt-dlp（YouTube）、TikTok Webcast 原生 API、小红书 `xhshow` H5 接口、快手公开页解析、PandaTV 停服提示；GUI/CLI/配置/README 支持平台前缀与代理/Cookie；多平台测试扩充。
- 文件：`stream_pick/platforms.py`、`stream_pick/config.py`、`stream_pick/cli.py`、`stream_pick/gui/*`、`tests/test_platforms.py`、`README.md` 等。
- 验证：`douyu:9999`、`bilibili:6`、`douyin:73596365817` 直播解析成功；小红书 5 秒 FLV 录制；TikTok（代理）5 秒 FLV；YouTube 无 cookies 提示明确；快手限流/有限支持；PandaTV 提示停服。
- 发布/提交：`88a2b53`（1.2.0）。
- 备注：用户要求“尽你所能”，实际受平台接口/风控/登录限制；README 平台表逐项注明状态。

### 2026-12-18～20 品牌更名、图标、用户级配置与界面清理（1.3.x / 1.4.0 / 1.4.1）

- 用户请求：觉得 `HuyaRecorder` 不好听，选择命名方案中的第五个：**拾流 / StreamPick**；随后要求图标重做并指定使用“拾流”元素；批准“双色行书”融合版（H 的构图 + I 的行楷、柔和颜色）；提出用户本地配置文件避免更新丢失列表；指出空房间页/预览仍出现“虎”图标和生成式首字头像，要求清理。
- 处理/改动：
  - 1.3.0：包/入口/标题/配置/日志/自启名迁移为 StreamPick（`stream_pick`、`StreamPick.exe`、`stream-pick.exe`）；
  - 1.3.1：使用 “双色行书” J2 图标（`assets/icon.png`/`.ico`）；
  - 1.3.2：循环重播误录修复（硬切、循环指纹、陈旧读数等）；
  - 1.3.3：空房间图标/默认“拾”/路径预览清理；
  - 1.4.0：打包版配置/日志迁到 `%APPDATA%\StreamPick\`，首次启动迁移旧 exe 配置；旧 HuyaRecorder 自启/环境变量兼容；
  - 1.4.1：移除列表卡片、添加/编辑对话框中的生成式首字头像，保留真实应用图标。
- 文件：`stream_pick/__init__.py`、`stream_pick/app_paths.py`、`stream_pick/config.py`、`stream_pick/winstartup.py`、GUI 文件、`assets/`、`README.md` 等。
- 验证：配置迁移、旧版图标回归、界面程序化检查、单元测试随版本递增；GitHub Release 多次发布（1.3.0–1.4.1）。
- 发布/提交：`ce82331`、`1b12cd7`、`22c46b3`、`1924f47`、`93d4461`、`22c329e`。
- 备注：图标文件和品牌颜色不要随意改回旧版；用户对占位头像明确反感。

### 2026-12-21 误判修复、按钮修复、断流合并与训练计划讨论（1.4.2～1.4.4）

- 用户请求/反馈：
  - 673958 多段明显不是跳舞的录播（PK/分屏/近景）被录下，最高约 2 分钟一段；
  - 手动点击开始/停止后按钮卡在“正在开始…”/“正在停止…”；
  - 同一段舞蹈因断流出现多个 `-001/-002` 文件，问原因并要求修复；
  - 讨论本地训练跳舞识别模型，问需要准备什么、多久、是否消耗 token、本地小模型是否可行、能否用本地代码模型训练、是否需要额外部署；确认需求/授权但要求**先不要开工**；要求把计划保存到文档。
- 处理/改动：
  - 1.4.2：腿部可见性/髋膝几何/锚点跳变/姿态缺失清空等，压掉幻影腿；7 段 673958 误录离线均不触发，真实舞样本仍触发；
  - 1.4.3：`RoomCard` 调用外层 Frame 的 `after` 恢复按钮，快照确认/超时兜底；
  - 1.4.4：同一会话断流碎片（end/stalled）自动 FFmpeg concat 合并，保留原分段作为失败回退；真实两段 FLV 合并验证；
  - 产出并保存 `D:\AISL\dance-model-training-plan.md`，推荐多人检测（RTMDet/YOLOX + RTMPose + TCN 等）与本地小模型/本地 LLM 方案，明确不在本阶段执行。
- 文件：`stream_pick/dance.py`、`stream_pick/recorder.py`、`stream_pick/gui/rooms_page.py`、`tests/test_recorder.py`、`tests/test_dance.py`、`tests/test_gui_rooms.py`、训练计划文档（仓库外）。
- 验证：对应版本单元测试全通过（当时 ~104–105 项）；真实 FFmpeg 拼接测试；配置/录制日志证据定位断流原因。
- 发布/提交：`3220f32`（1.4.2）、`713ec67`（1.4.3）、`baa72f2`（1.4.4）。
- 备注：训练计划处于“已收录、未开工”，必须等用户明确指令。

### 2026-12-22 空椅/吃饭误录修复与停舞收尾窗口（1.4.5 / 1.4.6）

- 用户反馈：
  - 237587 的 `180723`、`181606`（空椅）与 `184936`（吃饭）被当作跳舞录下（实时截图/录播文件为证）；
  - 520825 是 PK 分屏中其他主播跳得很投入的片段，用户喜欢这种，担心收紧后误杀；
  - 要求“跳舞结束后可以多录两三分钟，中间接着识别是不是要跳舞”，避免休息十来秒就结束录制，重新跳时文件不连续。
- 处理/改动：
  - 1.4.5：诊断出旧逻辑在音频无有效节拍时走纯姿态兜底，MediaPipe 轻量模型在空椅/桌沿上产生全身幻影；加入 `DANCE_POSE_MIN_MOTION=0.05`（姿态分需画面运动佐证）和 `DANCE_POSE_ONLY_MIN_MOTION=0.25`（无节拍兜底门控）。离线回放：180723 前 60 秒 0 触发、181606 前 60 秒 0 触发、184936 全片 0 触发（峰值仍 0.869 但最长连续 2.5 秒 < 5 秒确认）；520825 前 100 秒仍在 80.25–90.5 秒触发（峰值 0.619）。
  - 1.4.6：`dance_stop_seconds` 默认从 25 改为 180，`DanceGate` 在 3 分钟窗口内继续检测，重新跳舞即时清空 below 计时、继续同一会话/文件；超过 180 秒未恢复才停止。设置项改名“停舞后继续录制”，范围 5–300 秒；`CONFIG_VERSION=2`，旧 version<2 且 stop=25 自动迁 180（自定义值保留）。实测用户配置副本 8 个房间保留、旧 25 秒生效为 180。README、测试（110项）、版本号同步；1.4.5/1.4.6 均提交/推送/发布（1.4.5 GitHub 上传曾超时，最终 1.4.6 成功发布）。
- 文件：`stream_pick/dance.py`、`stream_pick/config.py`、`stream_pick/gui/settings_page.py`、`stream_pick/__init__.py`、`scripts/build.ps1`、`tests/test_dance.py`、`tests/test_config.py`、`README.md`。
- 验证：110 项测试通过；本地冻结 CLI `stream-pick.exe version` → `StreamPick 1.4.6`；构建 zip 325,864,618 字节，SHA-256 `4ead4b287709ffa52defb0ac7bdad6d60229a32b3c9e4a2480af84139e606691`；GitHub Release v1.4.6 资产状态 `uploaded`、发布完成。
- 发布/提交：`b332e21`（1.4.5）、`3073df0`（1.4.6）。
- 备注：1.4.4/1.4.6 解决了“断流碎片合并”和“停舞会话连续”两个不同问题，前者只在会话内合并 `end/stalled` 片段，后者延长 `DanceGate` 尾窗。

### 2026-12-22 20:15 新增项目交接文档与会话追加规则

- 用户请求：“再帮我写一个文档，将我们这个项目技术细节和会话内容汇总，用于后续我迁移会话到别的agent和别的AI模型使用，且后续每次对话都写进去。”
- 处理/改动：新增本文件 `PROJECT_HANDOVER.md`（技术架构、决策、版本历史、验证、限制、待办与长期日志）；新增 `AGENTS.md` 作为所有后续 AI 的协作入口，要求每次对话结束前追加本文件第 10 节日志并更新第 1 节状态；修正 README 配置示例的 `"version"` 为 2。
- 文件：`PROJECT_HANDOVER.md`、`AGENTS.md`、`README.md`。
- 验证：文档条目核对当前代码/标签/发布资产；README 测试数 110、版本 1.4.6；未改运行逻辑，无需重新打包。
- 发布/提交：`ad8c0a6`（docs 提交，已推送 `main`）；未新增版本/Release。
- 待办/备注：无新增待办；训练模型计划仍保持暂缓，等用户明确通知。

### 2026-12-22 20:20 安装 StreamPick 1.4.6 到当前运行目录

- 用户请求：“ok 帮我安装1.4.6版本”。
- 处理/改动：检查 `Get-Process StreamPick` 无运行进程；将 `release\StreamPick-1.4.6\` 中的 `StreamPick.exe`、`stream-pick.exe`、`README.md`、`LICENSE` 和 `docs\` 覆盖到 `release\StreamPick\`；保留该目录原有 `config.json`、`recordings\`、`logs\` 不动。未发现 StreamPick 的桌面/开始菜单快捷方式，因此无需更新快捷方式。运行的是用户级配置 `%APPDATA%\StreamPick\config.json`，未改动。
- 文件：`release\StreamPick\StreamPick.exe`、`release\StreamPick\stream-pick.exe`、`release\StreamPick\README.md`、`release\StreamPick\LICENSE`、`release\StreamPick\docs\`。
- 验证：`release\StreamPick\stream-pick.exe version` → `StreamPick 1.4.6`；两个 exe 的 SHA-256 与 `release\StreamPick-1.4.6` 中对应文件一致（StreamPick.exe `BA629D4E43646B0740B1AE32DDEA981ACAF366EF49238841816895B362FC559C`；stream-pick.exe `0D43A54F49ACC2B653BB19228458A7BB1D902DDEC049BFAF9560D8563E2589A8`）。
- 发布/提交：仅本地安装操作并追加文档日志，见 docs 提交；未新增 Release。
- 待办/备注：用户下次可运行 `release\StreamPick\StreamPick.exe`；如需快捷方式可另行创建。1.4.6 的配置迁移会在首次加载时把旧 25 秒默认停舞收尾迁为 180 秒。

### 2026-12-22 20:22 项目迁移到 D:\AISL

- 用户请求：“帮我把项目迁移到D:\AISL 不是这个项目的不要迁移”。
- 处理/改动：
  - 确认没有 StreamPick 进程占用后，移动 `D:\AIJM\AITRA\StreamPick` → `D:\AISL\StreamPick`。
  - 同时迁移明确属于本项目的 `StreamPick-icon-concepts` → `D:\AISL\StreamPick-icon-concepts`、`dance-model-training-plan.md` → `D:\AISL\dance-model-training-plan.md`。
  - 无关的 `D:\AIJM\AITRA\work`、pelican 文件、考勤表保留原处，未迁移、未修改。
  - 备份并更新 `%APPDATA%\StreamPick\config.json`：`settings.record_root` 从 `D:\AIJM\AITRA\StreamPick\release\StreamPick\recordings` 改为 `D:\AISL\StreamPick\release\StreamPick\recordings`；8 个直播间配置保持不变。备份文件：`%APPDATA%\StreamPick\config.before-move-20261222.json`。
  - 全局更新 `PROJECT_HANDOVER.md` 和 `AGENTS.md` 中的旧项目路径/训练计划路径，并在本文件追加迁移记录。
- 文件/目录：`D:\AISL\StreamPick\`、`D:\AISL\StreamPick-icon-concepts\`、`D:\AISL\dance-model-training-plan.md`、`%APPDATA%\StreamPick\config.json`、`PROJECT_HANDOVER.md`、`AGENTS.md`。
- 验证：`D:\AISL\StreamPick\release\StreamPick\stream-pick.exe version` → `StreamPick 1.4.6`；用户配置读取为 8 个直播间且录制目录指向新路径；源目录仅剩无关文件；文档中的可执行路径、训练计划路径和命令示例已更新为新路径（迁移记录中的旧路径仅作为历史说明）。
- 发布/提交：`7915533`（docs: migrate project directory to D:\AISL）；未新增 Release、未升级版本。
- 待办/备注：后续所有命令和文档使用 `D:\AISL\StreamPick`；`work` 内混有与本项目无关的数据，不要迁移或删除。

### 2026-12-23 13:48 拾流 1.4.6 项目评审

- 用户询问项目有哪些值得改进的点，未要求实施或发布。
- 阅读录制、命名、跳舞检测、管理器、GUI、CLI 和测试。在临时目录用 FFmpeg 生成两段各 2 秒的合成 FLV，使用 `{title}` 模板使路径重复，调用实际合并流程后目录为空。模拟四段各 40 分钟的重连记录，分组结果为一组 160 分钟。模拟停舞后持续低分，正常 180 秒退出，每 120 秒短断一次则 600 秒后仍为 dancing。
- 验证命令为 `python -m unittest discover -s tests -v`。沙箱中 106 项通过且 Tk 类跳过，本机环境复跑 110 项全部通过。另用临时 Python 脚本验证上述情况及模拟直播间的 list/status 各启动一次测试会话、无效本地输入 0 字节仍发开录事件、模拟拒写后轮询间隔内存 91 秒而磁盘仍为 10 秒。未连接真实直播。
- 仅修改 `PROJECT_HANDOVER.md`，未改程序、用户配置或录播。未提交、未推送、未新增 tag 或 Release。评审发现见第 7 节，建议优先保护录播文件并修正停舞计时，未确定实施计划。训练保持暂缓。

### 2026-12-23 14:24 拾流 1.7.0 智能切片和录制升级

- 用户要求按评审建议更新至 1.7.0，着重优化智能切片并优化项目，暂时没有训练模型计划。
- 改动涉及 stream_pick 的 clips、media、library、gui/studio、app、设置、房间卡片、房间对话框、CLI、配置、管理器、录制、命名、模型数据结构、跳舞检测及版本号，另更新测试、构建脚本、README、AGENTS、忽略项和交接文档。实现与限制见第 5 节 1.7.0 更新。
- 验证：本机 `python -m unittest discover -s tests -v` 共 131 项全部通过。临时合成视频验证单输入双管道、内存预录、真实 FFmpeg 合并及标记偏移、分析、预览、精确和快速导出、合集、取消及重名保护。最小窗口和单房间设置保存测试通过。未连接真实直播、未采集训练数据、未训练模型。
- 构建：沙箱 PyInstaller 排除了 Tk，构建脚本补充启动检查，改用完整本机环境运行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build.ps1`。实测打包主窗口启动与正常退出，命令行版本 1.7.0。打包版 clips 对 6 秒合成片实际运行 MediaPipe，导出指定的两个区间为 2.543 秒音视频合集，原片哈希未变。
- 本地包 `release\StreamPick-1.7.0-win64.zip` 共 326025094 字节，SHA-256 `b57d97984df62c132f0806f7ffb186ff25d4c105e5701f162f994793f49c8974`。校验 ZIP 内容与产物一致。确认旧程序未运行且原文件与保留的 1.4.6 版本一致后，将 GUI、CLI、README、LICENSE 更新至 `release\StreamPick\` 并校验哈希。未改动原配置、录播与日志。
- 提交和发布：本地 1.7.0 变更，未推送、未打 tag 或发布线上 Release。后续可做多平台长录实测。
- 本地代码提交 `0dab972`，本次没有向 GitHub 发送任何文件。

### 2026-12-23 16:28 拾流界面设计方案

- 用户希望了解新的 UI 设计方向，尚未要求实施。参考现有截图与 1.7.0 交互，保留双色行书图标，在会话内制作三种方案，共用录播库与剪辑预览。推荐左侧房间列表、右侧选中房间详情，切片时突出原片预览和时间轴。
- 验证使用可视化工具的 render.py 和 Chrome 无头渲染检查首屏，并模拟三个方案的切换页面、房间、片段及导出预览。均为示例数据，无真实录制或导出操作。
- 仓库仅更新 PROJECT_HANDOVER.md，未改源码、配置或录播，未重跑应用测试。无新增提交、tag、打包或发布。界面方案待用户选择，训练继续暂缓。

### 2026-12-23 16:41 三种桌面风格预览

- 用户要求把上次提到的三种风格各做一版看看。在会话内展示苹果极简、Windows 11 Fluent、专业暗色剪辑，沿用同一组示意封面、房间、片段和现有图标，支持切换页面、调整模拟起止点与预览导出。
- 使用 render.py、Chrome 无头渲染检查布局，脚本模拟三个版本的房间、录播库、剪辑与边界操作。测试使用示例数据，不读取真实录播。未重跑 1.7.0 的应用测试。
- 仓库仅更新 PROJECT_HANDOVER.md，未改程序、配置或发布包，未提交、推送、打 tag 或发布。尚未选定最终风格或实施技术方案。

### 2026-12-23 20:46 双栏工作台与专业剪辑工作区（仅本地开发）

- 用户选定第一套苹果极简工作台和第三套专业暗色剪辑组合，要求先开发，等明确通知再上线。
- 在独立本地分支实现双栏直播监控、切换外观、房间封面与状态、收尾倒计时、磁盘信息、最近录制直达剪辑。录播库独立入口，剪辑页用舞段列表、原片预览、片段属性、双轨时间轴和按需加载缩略图，保留原有分析、微调、撤销、导出和取消。未改识别算法、180 秒收尾和恢复同一文件规则。
- 涉及 `stream_pick/gui/`、`config.py`、`manager.py`、`library.py`、`clips.py`、`recorder.py`、`tests/test_workbench.py`、`tests/test_gui_studio.py`、`tests/test_recorder.py`、README、截图与本交接文档。
- 回归中复现 FFmpeg 读取导致访问时间改变、合并校验偶发误报。修复后合成视频合并测试连续 12 次通过，补充文件变更保护测试。完整本机环境 `python -m unittest discover -s tests -v` 共 137 项通过，无跳过。`python -m compileall -q stream_pick`、`git diff --check` 通过。临时配置和合成录播验证实际窗口 1180×760、1060×680 及模拟 150% 缩放，修复圆角按钮文字遮挡和紧凑模式操作区裁切。
- 未读取用户录播做测试，未改用户配置或已安装程序，未训练模型或采集训练数据。未打包、安装、推送、打 tag 或发布。线上资产未重新查询。后续仍需等待用户指令，真实直播长录和各平台封面表现尚待验证。
- 本地功能提交 `577776c`，随后仅追加交接记录。主分支仍在 `bc5815a`，未推送。

### 2026-12-23 21:09 拾流 1.7.0 正式上线

- 用户明确要求上线此前选定的双栏工作台和暗色智能切片工作区。核对 GitHub，原最新发布为 v1.4.6，远端 main 在 `540bc8b`，无同名标签。将开发分支快进合并到 main，保留用户指定的 1.7.0 版本号。
- 更新 README、AGENTS.md 和交接记录，发布包沿用现有构建脚本，未改应用逻辑。备份并核验旧的本地同版本 ZIP 与程序目录。使用 `python -m unittest discover -s tests -v` 复跑 137 项全部通过。运行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build.ps1`，核对 ZIP 内 13 个文件与构建产物逐一相符，无用户配置、日志、索引或录播。
- 本机用临时空配置测试打包版，GUI 正常打开、响应、退出，无错误日志。CLI 版本 1.7.0，实际分析 6 秒合成视频并把两段导出为 2.543 秒音视频合集，原片哈希不变。确认没有正在运行的拾流实例后，只更新运行目录中的程序、文档并逐个验证哈希，未修改用户配置和录播。未进行模型训练、数据采集或真实直播长录。
- 待上传与核验的发布包为 `StreamPick-1.7.0-win64.zip`，326,458,731 字节，SHA-256 `33134e843d1d03af80c6b1ad46021909b08088e8b49ba457e2aa90ac3680f7af`。
- 21:27 已公开发布 [v1.7.0](https://github.com/nianyumeng-carlos/StreamPick/releases/tag/v1.7.0)。`main` 和标签原子推送成功，标签对应 `c8c1c08`。先上传草稿并比对大小及 SHA-256，再设为最新正式版。用 `gh release view v1.7.0 --json url,tagName,isDraft,isPrerelease,assets,publishedAt` 和无标签的最新版查询确认 `isDraft=false`、`isPrerelease=false`、附件 `state=uploaded`，摘要与上方构建结果一致。
- 21:29 使用公开链接匿名请求 ZIP 前 4 字节。直连返回空响应，按 Windows 当前代理配置重试返回 HTTP 206，文件头为 `50 4B 03 04`。交接记录在发布后单独提交，标签与二进制文件保持不变。后续可验证真实直播长录。

### 2026-12-24 02:56 仅跳舞模式在膝盖出画时漏录，完成独立测试版

- 用户反馈发布后出现有人跳舞、节拍 100% 但综合与动作 0%、一直未开录。用户补充是单人、画面到大腿，并要求继续处理。上次上线指令对应 1.7.0，本次未收到新版本上线或覆盖安装的明确指令。
- 排查 12 月 23 日该时段的本机日志，目标房间无循环重播拦截记录。随后用只读检测在该房间复现近似读数，节拍 99%、画面运动 96%，动作和综合仍为 0%。肩髋清晰，膝盖估算位置在下边界外。核对旧代码发现有效腿部要求在 1.7.0 前就已存在。后续现场构图或信号变化，未实测这次漏录原片的修复结果。未保存直播内容，未采集训练数据或训练模型。
- 修改 `stream_pick/dance.py`、`tests/test_dance.py`、`stream_pick/__init__.py`、`README.md`、`PROJECT_HANDOVER.md`。补充肩髋重复摆动和腰部像素运动判断、用户提示及 7 项测试，含模拟房间的开录集成验证。原有阈值、5 秒默认确认、180 秒默认收尾、用户自定义收尾和同文件续录逻辑不变。
- `python -m unittest discover -s tests -v` 144 项全通过，无跳过。`python -m compileall -q stream_pick tests` 与 `git diff --check` 通过。合成的无声、挥手、单次侧倾、平移、闪光、坐姿、腰部静止和低可信髋部没有通过开录判定。覆盖硬切、切人、断流、循环重播。
- 用 FFmpeg 和现有 MediaPipe 只读回放，旧版和修复版共享相同帧与关键点，未写出媒体。低灵敏度、5 秒确认时，目标房间 5 个历史原片各取至多 90 秒，两版均有 2 个通过。对其中 2 段各在内存保留上方 85% 与 75% 画面，旧版 0/4，修复版 3/4（8.5、31、28.25 秒）。另 1 次腰髋有效时间较短，仍未通过。另一段已知舞蹈原画两版均于 30.75 秒通过，模拟保留上方 80%、70%、65% 时从 0/3 变为 3/3。三个空椅和吃饭回归片段未触发，分屏回归房间的 7 个历史片段各取至多 45 秒，标准灵敏度下也均未触发。这些是检测判定，不代表直播实际生成了录制文件。
- 12 月 23 日执行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build.ps1`，12 月 24 日按用户“继续执行”完成验证。`StreamPick-1.7.1-win64.zip` 大小 326,465,585 字节，SHA-256 `e750a359946dfbee573e3e534e5e2712c7435636bf3a1dc1e35cf3cdf39961ee`。压缩包 13 个文件与源目录逐个核验，无用户文件。临时空配置的 GUI 能响应并正常退出。CLI 版本 1.7.1，实际分析 6 秒合成片，合并导出 2.543 秒音视频，原片哈希不变。
- 本机安装目录仍为 1.7.0，核对 13 个程序和文档文件哈希一致。保留配置、日志和录播。未推送本次改动，无新标签，当前正式发布 [v1.7.0](https://github.com/nianyumeng-carlos/StreamPick/releases/tag/v1.7.0) 上次核验 `isDraft=false`、资产 `state=uploaded`。后续待同构图直播实测和用户确认是否安装或发布。
- 02:57 本机修复提交 `43df68c`，分支 `fix/dance-zero-signal`。随后单独补记提交号，未推送。

### 2026-12-24 04:56 拾流 1.7.1 上线

- 用户明确要求将已验证的 1.7.1 修复版上线。核对远端主分支 `97d6373` 和原最新 [v1.7.0](https://github.com/nianyumeng-carlos/StreamPick/releases/tag/v1.7.0)，未发现同名标签或发布。将 `fix/dance-zero-signal` 快进合并至 `main`，包含修复 `43df68c` 和交接记录 `10d09c7`。本次只更新 `AGENTS.md` 的测试基线和 `PROJECT_HANDOVER.md`，沿用已验证的构建。
- 发布前再次执行 `python -m unittest discover -s tests -v`，144 项全部通过，无跳过。执行 `git diff --check` 并比对压缩包内全部 13 个文件与构建产物，未发现配置、日志或录播。确认未运行拾流后，仅复制程序和文档至 `release\StreamPick\`，逐项校验哈希，并核对用户配置与同目录旧配置保持原样。未启动真实监控，未进行训练或采集。
- 待核验 GitHub 发布包 `StreamPick-1.7.1-win64.zip`，326,465,585 字节，SHA-256 `e750a359946dfbee573e3e534e5e2712c7435636bf3a1dc1e35cf3cdf39961ee`。保留历史录播回放与直播实测的区别。
- 04:58 已公开发布 [v1.7.1](https://github.com/nianyumeng-carlos/StreamPick/releases/tag/v1.7.1)。`git push --atomic` 推送主分支和标签，核对两者均为 `9b18001`。草稿上传后核对文件大小和 SHA-256，再公开为最新版。`gh release view v1.7.1 --json url,tagName,isDraft,isPrerelease,assets,publishedAt` 确认 `isDraft=false`、`isPrerelease=false`、附件 `state=uploaded`，大小及哈希与上方本地包一致。无标签查询也返回 v1.7.1。匿名请求公开 ZIP 前四字节，HTTP 206，签名 `50 4B 03 04`。发布后单独提交交接结果，标签不动。后续可用原构图实测直播开录。

### 2026-12-24 05:36 录播库同日合集与多选合成演示

- 用户希望把同一主播一天内间隔数十分钟的舞蹈录播拼成一个视频，内嵌软件，先演示、不要上线。以 `fe8c412` 为基线创建本地 `feature/daily-compilation`。按房间和日期分组，支持手选文件、调整顺序、移除聊天、预览和修改各自的舞段。完整录播或仅保留标记均可生成 MP4，支持取消、自动重名编号和定位成片。
- 修改 `stream_pick/gui/app.py`、`gui/studio.py`、`gui/compilation.py`、`gui/studio_ui.py`、`compilation.py`、`clips.py`、`library.py`、`media.py`、`tests/test_compilation.py`、`tests/test_workbench.py`、`README.md` 与本交接文档。
- `python -m unittest discover -s tests -v` 154 项全部通过，无跳过。覆盖 FLV 转 MP4、不同尺寸、静音、调整顺序、多舞段、重复路径、占用、文件变化、取消、重名、回到合集保留顺序和界面多选。`python -m compileall -q stream_pick tests` 与 `git diff --check` 通过。
- 使用独立配置和合成示例，在原生窗口测试浅色、深色及 1060×680 小窗口。6 条示例录播跨两天、两个主播，选出同日 4 条，移除聊天后由 24 秒完整录播导出约 18.021 秒带音轨的三段合集。FFmpeg 完整解码通过，第 2、8、15 秒画面依次匹配原第 1、3、4 条素材。操作演示取自测试窗口的真实步骤截图，附操作标注与 3 倍速成片预览。文件在 `D:\AISL\拾流合集演示\`，未包含用户素材。
- 未用真实长录播做整日压力测试。正式发布仍为 [v1.7.1](https://github.com/nianyumeng-carlos/StreamPick/releases/tag/v1.7.1)，上次核验 `isDraft=false`，ZIP `state=uploaded`。本次仅本地开发，未上线，未改已安装程序、配置、录播或发布资产。
- 05:37 功能本地提交 `60c405a`，随后单独补记提交号，未推送。

### 2026-12-24 12:44 确认不用剪辑也能拼接

- 用户询问是否能直接拼接整段视频。核对 `stream_pick/gui/compilation.py` 与 `stream_pick/compilation.py`，默认使用「完整录播」，无需分析或标记。本次仅更新交接记录，未改程序。
- 使用临时空索引调用 `compilation.prepare` 和 `compilation.export`，将上次的 8、9、7 秒三条合成示例直接无损拼接，输出「三段完整拼接-未剪辑.mp4」。ffprobe 时长 24.023 秒，含音视频，FFmpeg 全片解码与三份原片 SHA-256 校验通过。未重跑上一轮 154 项测试。
- 本地分支 `feature/daily-compilation`，功能提交 `60c405a`。未推送或部署，未创建新标签，正式版仍为 [v1.7.1](https://github.com/nianyumeng-carlos/StreamPick/releases/tag/v1.7.1)，上次核验附件 `uploaded`。等待用户明确上线指令。

### 2026-12-24 12:52 同日合集和完整录播直接拼接上线

- 用户确认上线此前演示的同日合集功能。跨文件拼接为新功能，版本定为 1.8.0。用户问过是否必须剪辑，继续以「完整录播」为默认模式。发布前检查远端 `main` 为 `fe8c412`，此前最新发布为 [v1.7.1](https://github.com/nianyumeng-carlos/StreamPick/releases/tag/v1.7.1)，未发现同名标签或发布。
- 本次沿用 `feature/daily-compilation` 已验证的功能提交 `60c405a`，更新了 `stream_pick/__init__.py`、`README.md`、`AGENTS.md` 和 `PROJECT_HANDOVER.md`。未调整自动录制、检测逻辑或用户配置。
- 发布前执行 `python -m unittest discover -s tests -v`，154 项全部通过，无跳过。`python -m compileall -q stream_pick tests` 与 `git diff --check` 通过。使用临时索引按同日归组并从中选择三条无标记示例，默认无损拼接得到 24.023 秒带音轨的 MP4。FFmpeg 全片解码无报错，源文件哈希不变。
- 确认运行目录中的 13 个文件与 1.7.1 对应，上一版 ZIP 的 SHA-256 也与发布时相同。执行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build.ps1` 构建独立版本，待核验包和发布结果。
- `StreamPick-1.8.0-win64.zip` 为 328,590,076 字节，SHA-256 `9d56d08abff2c0cafbb16f81b5a8a6822ed3691f7b8a0b5bb6ba4b0d9ef9740f`。核对 ZIP 所有 13 个文件与构建产物一致，无用户配置、日志或录播，确认打包版包含合集模块。临时空配置下主窗口响应并正常退出，日志无报错。CLI 显示 1.8.0，分析 6 秒合成示例与导出两段 2.543 秒合集成功，原片未改。安装前检查无拾流进程，只更新程序及文档，复核 13 个文件和配置。
- `main` 和 `v1.8.0` 原子推送成功，发布提交 `728da1f`。首次上传返回 EOF，确认草稿无附件后，使用 `gh release upload` 补传同一份 ZIP。核对大小及 SHA-256 后公开为最新版。2026-12-24 13:22（Asia/Shanghai）正式发布 [v1.8.0](https://github.com/nianyumeng-carlos/StreamPick/releases/tag/v1.8.0)，`gh release view v1.8.0 --json url,tagName,isDraft,isPrerelease,assets,publishedAt` 显示 `isDraft=false`、`isPrerelease=false`、附件 `state=uploaded`。无标签查询也返回 v1.8.0。公开下载的匿名范围请求返回 HTTP 206，文件头 `50 4B 03 04`。未开展真实全天大文件压力测试。发布结果另行提交，不改标签。
