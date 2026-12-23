# 拾流 StreamPick 1.7.1

**历史与切片** 支持从完整录播中定位舞蹈、预览画面、调整起止点，按需导出单段、多个独立视频或一个合集。所有分析和标记都在本机完成。详见[切片操作](#历史与切片)。

一款面向 Windows 的多平台直播自动录播工具。产品形态参考 BililiveRecorder：添加直播间后定时检查开播状态，开播自动录制、下播自动停止，支持分段、断流重连、代理、系统托盘与命令行。1.1 版本新增“仅跳舞时录制”，1.2 版本在原有虎牙支持之上整合了斗鱼、B站、抖音、TikTok、YouTube、快手、小红书和 PandaTV（检测 + 停服提示）；1.3 版本正式更名为“拾流 / StreamPick”，1.3.1 版本启用全新的“双色行书”应用图标；1.4 版本把用户配置迁移到 `%APPDATA%\StreamPick\`，更新程序时不再丢失直播间列表；1.4.2 版本加强仅跳舞模式的人体关键点校验，避免把连麦分屏与近景聊天误判为跳舞；1.4.3 版本修复手动开始/停止按钮卡在“正在开始…”/“正在停止…”的问题；1.4.4 版本会在录制会话结束时自动合并断流重连产生的碎片，避免一段舞蹈被拆成多个视频；1.4.5 版本为仅跳舞模式增加画面运动佐证，避免空椅、吃饭等静态或半静态画面上的姿态误检触发录制；1.4.6 版本把停舞后的继续录制时间默认延长到 3 分钟，期间恢复跳舞会继续写入同一文件。

[下载 Release](https://github.com/nianyumeng-carlos/StreamPick/releases) · [MIT License](LICENSE)

> 升级说明：配置格式兼容。从 1.4.0 起配置保存在 `%APPDATA%\StreamPick\config.json`；如果 `StreamPick.exe` 同目录仍有旧版 `config.json`，首次启动会自动复制迁移，并把相对录制目录固定到旧程序目录，已有录播文件不会改变位置。旧版 `HuyaRecorder` 的配置和开机自启项也会在首次启动时自动迁移；旧环境变量 `HUYA_RECORDER_CONFIG` 仍兼容，新名称是 `STREAM_PICK_CONFIG`。1.4.6 起旧配置中仍为 25 秒默认值的停舞确认时间会自动迁移为 180 秒，其他自定义值保持不变。

> 以下为 1.7.0 的实际界面截图，使用示例房间和合成视频演示。

![双栏直播工作台](docs/screenshots/workbench.png)

## 支持的平台

| 平台 | 输入示例 | 解析方式 | 当前状态 |
| --- | --- | --- | --- |
| 虎牙 | `998`、`huya:998`、`https://www.huya.com/998` | 原生页面 + WUP `wsSecret` 签名 | 完整支持，实测 34 秒连续录制、仅跳舞模式端到端通过 |
| 斗鱼 | `douyu:9999`、`https://www.douyu.com/9999` | Streamlink | 已实现并实测直播解析（`douyu:9999`） |
| B站 | `bilibili:6`、`https://live.bilibili.com/6` | Streamlink（请求会话 + UA） | 已实现并实测直播解析（`bilibili:6`，HLS） |
| 抖音 | `douyin:73596365817`、`https://live.douyin.com/...` | Streamlink | 已实现并实测直播解析（`douyin:73596365817`） |
| TikTok | `tiktok:用户名`、`tiktok:房间号`、`https://www.tiktok.com/@用户名/live` | 原生 Webcast 接口，FLV 优先 | 已实现并实测直播解析，代理下 FLV 录制成功 |
| YouTube | `youtube:@频道名`、`youtube:channel/频道ID`、直播链接 | yt-dlp | 已接入；因 YouTube 风控，需要 cookies 文件或浏览器 cookies |
| 小红书 | `xiaohongshu:房间号`、`https://www.xiaohongshu.com/livestream/...` | `xhshow` 签名 + H5 直播间接口 | 已实现并实测直播解析，FLV 5 秒录制成功 |
| 快手 | `kuaishou:主播ID`、`https://live.kuaishou.com/u/主播ID` | 公开主页解析；失败时回退首页/推荐列表 | 有限支持：主页/接口易限流，失败率较高 |
| PandaTV | `pandatv:10000` | 平台已停服 | 仅保留提示：panda.tv 已停止服务 |

> 输入不带平台前缀的纯数字/链接默认按虎牙处理，以兼容原有用法；也可以使用 `平台:房间号` 前缀明确指定平台，例如 `douyu:9999`。`小红书`/`B站`/`YouTube`/`快手` 的别名分别支持 `xhs`、`bili`、`yt`、`ks` 等。

## 功能特性

- **多平台自动监控与录制**：添加直播间后定时检查开播状态，开播自动录制，下播自动停止；可选录制轮播/重播。
- **仅跳舞时录制（1.1 新增，实验功能）**：每个直播间可选择“全程录制”或“仅跳舞时录制”。后者先拉取最低画质检测流（不写盘），根据音频节拍、MediaPipe 姿态周期/幅度以及身体动作综合判断；支持近景上半身直播，硬切镜头和循环重播画面会被排除，无声画面不会仅凭动作触发。没有可用音乐节拍时，只允许在画面本身有足够运动、且姿态确认为完整站立人体动作的情况下触发（1.4.5 起）。确认跳舞后才启动高画质录制；停舞后继续录制 3 分钟并持续检测，期间恢复跳舞会继续写入同一文件，超过 3 分钟仍未恢复才自动结束。灵敏度和开始确认/停舞后继续录制时间可在设置中调整。
- **画质与线路选择**：虎牙支持自动选择最高画质，也可以指定“蓝光50M / 蓝光20M / 超清”等画质以及 Alibaba、腾讯云、华为云等 CDN 线路；其他平台按提取器返回的画质/线路展示。
- **可靠的虎牙签名**：通过虎牙 WUP 接口获取 `getCdnTokenInfoEx` 令牌并本地重新生成 `wsSecret` 防盗链参数，失败时回退到页面参数；支持较长时间的连续录制。
- **无损转存**：调用 FFmpeg `-c copy`，不重新编码，CPU 占用低；输出格式支持 FLV、TS、MKV。
- **自动分段**：按单文件时长、单文件大小或直播标题变化自动切分，切换分段时录制不中断。
- **断流重连**：直播流断开后自动重连并轮换 CDN/协议，快速恢复录制；同一次连续录制中因断流产生的碎片会在会话结束时无损合并为一个视频（按已设置的时长/大小上限或标题变化主动切分的分段保持独立）。
- **直播封面**：开播时保存封面到直播间目录。
- **图形界面**：双栏工作台支持深浅色、搜索筛选和录制状态、系统托盘、单实例、桌面通知、开机自启。
- **命令行工具**：提供 `check / add / list / status / remove / run` 子命令，适合脚本化与无人值守。
- **用户级配置**：配置和日志保存在 `%APPDATA%\StreamPick\`，不随程序目录更新或移动而丢失；从旧版程序目录首次启动时自动迁移配置。
- **Cookie 支持**：YouTube（以及需要登录态的平台）可使用 Netscape 格式 cookies.txt 或从已安装浏览器读取 cookies。

## 快速开始

### 使用发布包

1. 解压 `StreamPick-1.7.1-win64.zip`，双击 `StreamPick.exe`。
2. 确保系统中有 FFmpeg：
   - 程序会自动在 `PATH`、程序目录、WinGet、Chocolatey、Scoop 等位置查找 `ffmpeg.exe`；
   - 也可以把 `ffmpeg.exe` 放在 `StreamPick.exe` 同目录，或下载 [FFmpeg](https://www.gyan.dev/ffmpeg/builds/) 后在“设置 → FFmpeg”里指定；
   - 推荐命令：`winget install --id Gyan.FFmpeg -e`。
3. 点击“添加直播间”，粘贴直播间链接或输入房间号/主播名，查询后添加到列表；需要只录跳舞时，把“录制模式”改为“仅跳舞时录制”。
4. 保持“自动监控并录制”开启，开播时自动录制。首次启动时录制文件默认保存在 `Videos\StreamPick\recordings\<房间号>-<主播名>\`（通常是 `C:\Users\<用户名>\Videos\StreamPick\recordings`），可在“设置 → 保存目录”中修改。
5. 如需访问 TikTok / YouTube，通常需要在“设置 → 访问代理”里填写代理（例如 `http://127.0.0.1:7890`）。
6. YouTube 出现“要求登录/校验”时，在“设置 → Cookie（YouTube 等）”填写 cookies.txt 路径，或填写浏览器名称（如 `edge` / `chrome` / `firefox`）。

发布包可在本仓库的 Releases 页面下载；如果暂时没有可用 Release，也可以按下方“构建与测试”章节自行生成。

### 从源码运行

需要 Python 3.10+（自带 Tkinter）、FFmpeg，以及 `requirements.txt` 中的依赖（普通录制仅需 Pillow/pystray，虎牙签名还需 requests；多平台解析需要 streamlink、yt-dlp、xhshow；仅跳舞录制还需要 numpy 和 MediaPipe）。

```powershell
python -m pip install -r requirements.txt

# 图形界面
python gui_entry.py

# 命令行
python -m stream_pick version
python -m stream_pick --config my.json check 660000
python -m stream_pick --config my.json check douyu:9999
python -m stream_pick --config my.json check tiktok:laras.sterni
```

## 图形界面

### 直播间

- 左栏显示房间状态、本次录制统计和磁盘可用空间。单击查看详情，双击编辑房间。右上角可切换[深色外观](docs/screenshots/workbench-dark.png)，下次启动沿用上次选择。
- Ctrl+1、Ctrl+2、Ctrl+3 分别打开直播间、设置和日志。Ctrl+4 打开录播库，Ctrl+5 返回切片工作区或打开视频。
- 支持按主播/房间号/标题搜索，并按全部、直播/轮播、录制中、未开播、异常筛选。
- 右侧显示平台封面、标题、画质、线路、检查时间、录制进度和大小，可开始或停止录制、打开目录、修改房间设置。封面是静态图片，获取失败时显示山景背景。蓝色曲线来自跳舞检测的近期综合分数。
- 「上次录制」可以直接进入本房间最近已完成录制的剪辑页。未找到原片时可从录播库选择其他文件。

### 历史与切片

![智能切片工作区](docs/screenshots/studio.png)

1. 打开顶部[录播库](docs/screenshots/library.png)。新录制结束后会进入本地索引。旧文件可点「扫描录制目录」或「打开本地视频」。搜索支持主播、房间号、文件名和日期。可按收藏、已有标记、今天或已反馈筛选。反馈只保存在本机。
2. 双击录制。自动跳舞录制会同步记录动作分数。手动录制、全程录制或旧文件可点「分析原片」，在本机按每秒 4 帧重新分析。长视频需要等待，可取消。分析复用已有 MediaPipe 和音频规则，不训练模型。
3. 青绿色柱状图表示动作分数，紫色区域表示候选舞段。点击紫色片段可选中并预览相应位置。默认保留片头 3 秒、片尾 4 秒，间隔 8 秒内合并，累计有效动作至少 4 秒。短暂停顿不计入有效动作时间，三分钟收尾不会自动算作舞段。点击左下方「划分参数」调整后点「重新划分」。检测流与原片可能有时间差，分屏、遮挡或切镜可能造成误判，建议导出前预览。
4. 拖动时间轴预览，左右键微调 0.1 秒。用「设为起点」「设为终点」或直接输入秒数或时分秒，然后点「新增」或「更新选段」。橙色指针在舞段内时可点「从此处分开」。移除只删除标记，编辑可在本次打开期间撤销 30 步。重叠标记会合并。
5. 用 Ctrl 或 Shift 多选，点击「导出选段」或「导出全部」。原片旁新建 `拾流切片` 文件夹，重名自动编号，不覆盖原片。导出任务在后台运行，支持取消。合成合集时会暂存独立片段，建议多留一份输出大小的空间。

| 导出方式 | 适用场景 |
| --- | --- |
| 精确剪辑 MP4 | 默认。H.264 + AAC 重新编码，按画面帧精细定位，耗时较长 |
| 快速复制 MKV | 直接复制音视频，实际开头可能提前到关键帧 |
| 合成一个合集 MP4 | 按时间顺序合成选定舞段，共用一条播放时间轴 |

录制需要 `ffmpeg.exe`。切片和自动合并还需要 `ffprobe.exe`，播放选段使用同目录的 `ffplay.exe`。建议使用包含这三个工具与 libx264 的完整 FFmpeg。没有 ffprobe 时保留重连分段。历史、时间轴和标记存放在配置旁的 `config.history.sqlite3`，与原片路径关联。移动原片后需重新导入分析。

### 同日合集（开发版）

在录播库中选中一条视频，点「同日合集」即可查看同一房间当天的全部已入库录播。程序按开录时间排序，自动排除单独的预录文件。旧视频可先扫描录制目录。默认文件名中的日期和时间优先，无法识别时使用本地文件修改时间。没有可识别房间号的文件需要手动选择。

1. 如需自己挑选，按住 Ctrl 或 Shift 多选后点「合成选中」，也可以通过「打开本地视频」一次选多个文件。
2. 查看各段预览和总时长。用「上移」「下移」「移除」调整列表，或点「添加视频」追加。移除只改变当前列表，原片保留。
3. 选择「完整录播」直接拼接，两个视频之间的直播间隔不会插入成片。若希望去掉每段录播中的聊天和收尾，选择「仅保留已标记舞段」。缺少舞段时，可点「编辑舞段」分析或手动标记，再点「返回合集」。返回录播库会关闭当前拼接列表。
4. 确认名称与目录，点「导出 MP4」。默认保存在首个来源旁的「拾流切片」目录，重名自动编号。可以取消任务，完成后可直接播放或定位成片。

编码参数兼容的完整录播优先无损拼接。只保留舞段、分辨率不同或音轨不齐时会逐段转码，按首个视频的尺寸等比适配画面并补齐缺失的声音。转码需要同时存放临时片段与最终成片。正在录制或自动合并的文件请等完成后再加入。

### 设置

![设置页面](docs/screenshots/preferences.png)

- 录制目录：支持绝对路径和相对路径（相对路径相对于配置文件所在目录）。
- 文件格式：FLV / TS / MKV（无损转存）。
- 分段：单文件最长时长（分钟，0 为不限制）、单文件大小上限（MB，0 为不限制）、标题变化时自动分段。
- 命名规则：文件夹模板和文件名模板，使用下方列出的变量。
- 录制参数：默认画质、默认线路、断流重连等待、无数据超时、HTTP/HTTPS 代理（如 `http://127.0.0.1:7890`）。
- Cookie（YouTube 等）：`cookies.txt` 文件路径，或浏览器名（`edge` / `chrome` / `firefox`）。读取浏览器 cookies 需要在同一台机器上已登录对应浏览器；部分 Chromium 版本受 DPAPI 加密限制，如读取失败请改用 `cookies.txt`。
- 仅跳舞检测：灵敏度、开始确认时间、停舞后继续录制（默认 180 秒，即 3 分钟）。
- 可选开场预录。默认关闭，启用后按房间在内存保留最近 1–30 秒低画质检测流，每间最多 32 MB。确认正式录到内容才另存 `-预录.ts`，实际长度受网络、码率、关键帧和检测流重连影响。直播间设置中可覆盖全局灵敏度、确认、收尾和预录时间。
- 磁盘预留默认 1024 MB，低于阈值会暂停写入并重试，不自动删除录播。0 关闭预留。
- 运行选项：最小化到系统托盘、桌面通知、开机自启。

### 仅跳舞时录制（1.1 新增，实验功能）

[跳舞检测设置示意（旧版）](docs/screenshots/dance-settings.png)

- 在“添加直播间”或直播间“设置”中选择录制方式：“全程录制”或“仅跳舞时录制”。
- 仅跳舞模式下，开播后先拉取该房间的最低画质检测流。检测流只输出分析用的低分辨率画面（224×126、4 fps）和音频（16 kHz 单声道），默认不写入磁盘；确认跳舞后才用当前选择的画质/线路打开正式录制，停止跳舞后自动结束本次录制。
- 检测器会结合音乐节拍、人体动作幅度、动作周期和画面变化评分。只看到头肩或只挥手时，即使节拍达到 100%，也可能不会开录。能看清髋部和腿部时，如果音频中没有稳定节拍，仍可凭持续的全身舞动触发。完全识别不到人体时，检测器会参考画面运动量。
- 单人画面只拍到大腿时，检测器会检查肩、髋是否清晰，髋部是否反复移动，躯干是否相对摆动，以及腰部画面是否确实在变化。这种构图需要音乐节拍佐证。房间详情会提示是否在等待髋部与躯干摆动。
- 灵敏度（开始阈值/停止阈值）：低 `0.64/0.48`、标准 `0.54/0.38`、高 `0.44/0.30`；默认需要连续 5 秒达到开始阈值才开始录制，停舞后继续录制 180 秒（3 分钟），期间恢复跳舞会继续写入同一文件，连续 180 秒低于停止阈值才结束录制。两个默认时间可在设置中调整（开始 2–60 秒，停舞后继续录制 5–300 秒）。
- 需要 numpy 和 MediaPipe（发布包已包含）。MediaPipe 在中文用户名路径下可能无法加载模型，程序会自动在 `C:\Users\Public\StreamPick\mediapipe-runtime` 或 `C:\ProgramData\StreamPick\mediapipe-runtime` 创建纯 ASCII 路径的目录联接，再导入 MediaPipe。
- 当前仅跳舞检测在虎牙直播间上做过完整实测；其他平台理论上也能使用，但尚未逐一验证。检测流是 FLV 还是 HLS 取决于平台/线路，Proxy 和 Cookie 沿用当前设置。
- 识别有一定延迟。程序先积累动作证据，综合分连续达标后才会开始录制。腰部被遮挡、只有头肩入镜或动作幅度很小时仍可能漏录。多人同框、切换镜头、手势和游戏画面也可能造成误判。检测与正式录制同时运行会增加网络和 CPU 占用。

### 日志

[日志页面示意（旧版）](docs/screenshots/logs.png)

实时显示运行日志，支持复制、清空显示、打开日志目录。日志同时按天滚动写入 `logs\stream-pick.log`。

### 命名变量

文件夹模板可用：`{room_id}`、`{streamer}`。

文件名模板可用：

| 变量 | 说明 | 示例 |
| --- | --- | --- |
| `{room_id}` | 房间号（多平台带平台前缀） | `660000`、`douyu:9999` |
| `{streamer}` | 主播名 | `某某主播` |
| `{title}` | 直播标题 | `今晚八点开播` |
| `{start_time}` | 分段开始时间 | `20261218-214831` |
| `{date}` | 日期 | `20261218` |
| `{time}` | 时间 | `214831` |
| `{part}` | 分段序号（三位） | `001` |

未识别的占位符会回退为默认命名；Windows 文件名中的非法字符会被安全替换，过长名称会自动截断。

## 平台说明与已知限制

- **虎牙**：沿用页面解析 + WUP 签名；房间号、`huya:房间号`、虎牙链接均可。
- **斗鱼 / B站 / 抖音**：通过 Streamlink 解析，已实现并验证了在播房间；部分房间可能需要登录 Cookie 或更高频率更新解析器。B站直播间有开播/轮播状态，轮播可通过“同时录制轮播/重播”开关控制。
- **TikTok**：使用 `webcast.tiktok.com` 的 `room/info_by_user` / `room/info` 接口（可能需要代理）；支持 `tiktok:@用户名/live` 链接以及 `tiktok:用户名`、`tiktok:房间号` 输入。优先使用 FLV，HLS 作为兜底。该接口不是公开稳定协议，可能被地区策略/限流影响；如果返回“要求登录/校验”，请配置代理和 Cookie。
- **YouTube**：通过 yt-dlp 解析直播/频道链接；由于 YouTube 的反爬校验，当前环境通常需要配置 `cookies.txt` 或浏览器 cookies。`youtube:@频道` 或完整的 `youtube.com/@频道/live` 链接均可。
- **小红书**：使用 `xhshow` 生成匿名签名后调用 H5 直播间接口，`xiaohongshu:房间号` 或完整 `/livestream/...` 链接均可，无需登录 Cookie。若遇到 HTTP 406，多为风控，稍后重试或更新 `xhshow`。
- **快手**：通过 `live.kuaishou.com/u/<主播ID>` 公开页面解析，部分情况下会回退到首页/推荐列表按主播匹配。快手的页面和推荐接口存在较强的频率限制（`请求过快` / `errorType`），且无登录 Cookie 时命中率有限，因此当前属于“尽力支持”；建议优先使用主播主页链接，失败时配置代理并降低检查频率。
- **PandaTV**：`panda.tv` 已停止服务，域名跳转出售页并返回 403；保留该平台的识别与明确提示，避免误认为程序出错。

## 命令行

全局选项 `--config` 必须放在子命令前面：

```powershell
stream-pick --config my.json check 660000
stream-pick --config my.json check douyu:9999
stream-pick --config my.json check "https://www.youtube.com/@SkyNews/live"
stream-pick --config my.json add 9999 --quality auto --cdn auto
stream-pick --config my.json add douyu:9999 --quality auto --cdn auto
stream-pick --config my.json add 880351 --mode dance --quality auto --cdn auto
stream-pick --config my.json add "https://www.tiktok.com/@username/live" --no-auto
stream-pick --config my.json list
stream-pick --config my.json status 660000
stream-pick --config my.json status douyu:9999
stream-pick --config my.json remove douyu:9999
stream-pick --config my.json run

# 查询时间轴，重新分析，或直接导出指定片段
stream-pick clips "D:\视频\录制.flv"
stream-pick clips "D:\视频\录制.flv" --analyze --export exact
stream-pick clips "D:\视频\录制.flv" --range 00:30 01:20 --range 100 180 --export collection
```

- `check <房间号/链接>`：查询直播间并打印信息，不写入配置；加 `--json` 输出 JSON。
- `add <房间号/链接>`：添加直播间并保存配置；不写平台前缀的纯数字按虎牙房间号处理，添加其他平台请加前缀（如 `douyu:9999`）。`--quality`、`--cdn` 指定画质/线路，`--mode always|dance` 选择全程录制或仅跳舞时录制，`--no-auto` 只监控不自动录制，`--record-replay` 轮播也录。自动录制会在执行 `run` 或打开图形界面后开始。代理和 Cookie 请在图形界面“设置”或 `config.json` 中配置。
- `list` / `status [房间号]`：查看已配置直播间或单个直播间状态；均支持 `--json`。
- `remove <房间号>`：删除直播间（多平台需使用带前缀的房间号）。
- `run`：前台运行监控与自动录制，按 Ctrl+C 退出并保存已录内容。
- `clips` 输出 JSON。支持 `--export exact|fast|collection`。手动指定区间仅用于当次操作，重新分析不会覆盖界面中保存的手工边界。
- `version`：显示版本。

`--json` 输出为 UTF-8 编码，便于被其他程序读取。

## 配置说明

默认配置文件为 `%APPDATA%\StreamPick\config.json`（源码运行时仍为项目根目录的 `config.json`）；可用环境变量 `STREAM_PICK_CONFIG`（兼容旧变量 `HUYA_RECORDER_CONFIG`）或命令行 `--config` 覆盖。升级/移动 exe 不会影响用户配置；如果新配置不存在而旧 exe 同目录有 `config.json`，首次以默认方式启动时会自动复制迁移。

```json
{
  "version": 2,
  "settings": {
    "record_root": "C:/Users/你的用户名/Videos/StreamPick/recordings",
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
    "proxy": "http://127.0.0.1:7890",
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
    {
      "room_id": "660000",
      "platform": "huya",
      "auto_record": true,
      "record_mode": "always"
    },
    {
      "room_id": "douyu:9999",
      "platform": "douyu",
      "auto_record": true,
      "record_mode": "always"
    }
  ]
}
```

房间 `platform` 可省略，程序会根据 `room_id` 前缀推断（无前缀视为虎牙）；`quality` 和 `cdn` 使用 `auto` 时跟随自动选择；`record_mode` 为 `always`（默认，全程录制）或 `dance`（仅跳舞时录制）。`record_root` 可写绝对路径、含环境变量的路径（如 `%USERPROFILE%/Videos/StreamPick/recordings`），或相对配置文件所在目录的路径；示例中的用户名请替换为实际值。`poll_interval` 会被限制在 3～3600 秒，`reconnect_delay` 为 1～300 秒，`stall_timeout` 为 10～600 秒；`dance_sensitivity` 为 `low`/`normal`/`high`，`dance_start_seconds` 为 2～60 秒，`dance_stop_seconds` 为 5～300 秒。`cookies_from_browser` 可填 `edge`/`chrome`/`firefox` 等；FFmpeg 的路径优先级大致为：设置中指定 → 环境变量 `FFMPEG_PATH` → 程序目录 → PATH → WinGet / Chocolatey / Scoop 等常见位置。

## 项目结构

```text
StreamPick/
├─ gui_entry.py                 图形界面入口
├─ cli_entry.py                 命令行入口
├─ stream_pick/
│  ├─ huya.py                   虎牙页面解析、画质/线路构建、房间与签名查询
│  ├─ huya_wup.py               虎牙 WUP 令牌请求/解析与 wsSecret 生成
│  ├─ platforms.py              多平台注册、链接归一化与各平台解析适配器
│  ├─ dance.py                  低画质检测流、音频节拍 + 姿态/运动评分与状态机
│  ├─ mediapipe_env.py          MediaPipe 中文路径兼容（ASCII 目录联接）
│  ├─ clips.py                  舞段划分、本地分析、导出与合集
│  ├─ library.py                SQLite 录制历史与标记
│  ├─ media.py                  媒体信息、时间码与空间校验
│  ├─ recorder.py               FFmpeg 录制会话、分段、重连
│  ├─ manager.py                多房间调度、状态快照、持久化
│  ├─ config.py / models.py     配置与数据模型
│  ├─ naming.py                 命名模板与路径安全
│  ├─ cli.py                    命令行实现
│  ├─ gui/                      Tkinter 双栏工作台、录播库、剪辑器、设置、日志和对话框
│  └─ ffmpeg_utils.py           FFmpeg 自动查找与版本探测
├─ tests/                       单元测试（144 项）
├─ assets/                      应用图标
├─ docs/screenshots/            README 截图
└─ scripts/build.ps1            PyInstaller 打包脚本
```

## 构建与测试

```powershell
python -m pip install -r requirements-build.txt
python -m unittest discover -s tests -v
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build.ps1

# 如需把本机 ffmpeg.exe 一起打进发布目录：
.\scripts\build.ps1 -BundleFfmpeg
```

打包脚本会生成 `release\StreamPick-1.7.1\`（含 `StreamPick.exe`、`stream-pick.exe`、README 和截图）以及 `release\StreamPick-1.7.1-win64.zip`。组装发布目录时只会覆盖程序文件、README、LICENSE 和 docs，会保留已有的 `recordings\`、`config.json` 与日志，避免重新打包误删用户数据。发布包打包了 MediaPipe、OpenCV、Streamlink、yt-dlp、xhshow，可执行文件和压缩包体积较大；程序运行时会先解压到 `C:\Users\Public\StreamPick\runtime`。默认不内嵌 FFmpeg，以控制体积；可用 `-BundleFfmpeg` 或手动将 `ffmpeg.exe` 放入发布目录。

> 注意：打包脚本保存为 UTF-8 with BOM，以确保 Windows PowerShell 5.1 正确解析中文提示；如果编辑后 BOM 丢失，脚本可能因编码问题启动失败。

## 相对 BililiveRecorder 的改动

- 从参考工具仅借鉴了产品形态（房间列表、自动录播、配置持久化、按标题分段、托盘与开机自启），实现完全重写为 Python + Tkinter + FFmpeg，不依赖 .NET 运行时。
- 录制管线针对虎牙的 FLV/CDN 与防盗链机制重新设计：通过 WUP 获取并生成签名参数，自动线路排序（HTTPS 优先），断流自动重连并轮换线路。
- 1.2 新增多平台适配器：斗鱼、B站、抖音、TikTok、YouTube、快手、小红书与 PandaTV 均可使用统一的房间列表、监控和录制管线；TikTok 使用原生 Webcast 接口，YouTube 通过 yt-dlp + cookies，小红书通过 `xhshow` 匿名签名，快手为有限支持。
- 内置 FFmpeg 自动检测，并把录制格式、分段大小/时长、代理、Cookie、画质/线路选择等集中到图形化设置中。
- 增加了实时状态面板、日志查看器、搜索筛选、在线查询直播间、轮播录制开关等常用功能。
- 增加了“仅跳舞时录制”模式：用低画质检测流做音频节拍 + 姿态幅度/周期 + 身体动作门控判断，检测过程中不写盘，确认后才启动高画质录制。
- 1.3.2 修复仅跳舞模式误录：增加硬切复位（镜头切换不算舞蹈动作）、循环重播画面指纹检测（发现轮播立即撤销录制许可）、无声画面的安全限制，以及检测流断流/陈旧读数超时后自动停止录制；修复用户反馈的循环重播连续录制数小时问题。
- 1.3.3 继续清理旧品牌残留：空房间页、添加房间预览和头像默认占位统一改用拾流图标或“拾”字，设置页的路径预览改用平台无关的“主播昵称”。
- 1.4.0 新增用户级配置：打包版默认配置与日志保存到 `%APPDATA%\StreamPick\`，升级或移动程序目录不再丢失直播间列表；首次启动自动迁移 exe 同目录的旧 `config.json` 并将相对录制目录固定为旧位置的绝对路径，新安装默认录制目录为 `Videos\StreamPick\recordings`。
- 1.4.1 移除直播间列表卡片、添加直播间预览和编辑直播间对话框里根据主播名生成的占位头像，避免把平台首字图标误当成真实主播头像；界面直接显示平台、房间号、画质和线路信息。
- 1.4.2 修复仅跳舞模式把连麦 PK / 分屏近景误判为跳舞：提高膝踝关键点置信度门槛，增加髋部—膝盖几何校验，过滤 MediaPipe 在无明显腿部画面中补出的“幻影腿”；目标位置或肩宽尺度突变、姿态数据长时间缺失时清空短时动作证据。脚踝被画面裁掉的真实大半身舞蹈仍可触发。
- 1.4.3 修复手动录制按钮卡死：直播间卡片错误地在非控件对象上调用定时器，改用外层 Frame 的 after，并在快照确认开始/停止后立即恢复按钮、超时后兜底恢复；补充了手动开始/停止的界面回归测试。
- 1.4.4 修复一段舞蹈被拆成多个视频：`RecorderSession` 在一次连续录制会话结束时，把仅由直播流中断/无数据超时产生的相邻分段用 FFmpeg concat demuxer 无损拼接，保留第一段文件名并删除已合并碎片；若合并失败则保留所有原始分段。用户设置的 2 小时等定时/大小分段和标题分段不会被合并。修正断流后的文件计数与“录制结束”统计。
- 1.4.5 修复仅跳舞模式在空椅、吃饭等场景下被 MediaPipe 轻量模型的“幻影姿态”误触发：有视频帧时，姿态分数必须得到真实画面运动（`motion_score >= 0.05`）佐证；取消节拍仅凭躯干/腿部动作的兜底分支增加了 `motion_score >= 0.25` 门控，避免完全静止画面凭姿态抖动触发，同时保留有真实画面运动的无节拍舞蹈触发能力。
- 1.4.6 优化仅跳舞模式的连续性：停舞后的继续录制默认时间由 25 秒延长到 180 秒（3 分钟），期间检测流继续识别；短暂休息或换歌后重新跳舞会继续写入同一个录制文件，不会在 25 秒后就结束并在再次跳舞时另起文件。旧配置中仍为 25 秒默认值的设置会在首次加载时自动迁移为 180 秒，自定义值保留；设置界面同步改为“停舞后继续录制”。
- 提供命令行子命令和 JSON 输出，便于自动化。

- 1.7.0 新增支持深浅色切换的双栏工作台、录播库和暗色智能切片工作区。支持时间轴选段、调整起止点、多选导出和合成合集。新增房间级参数、预录、磁盘保护和停舞倒计时。检测音视频复用一个直播输入。修复重名覆盖、短断流重置收尾、重连分段超限、读取文件导致合并校验误报、查询触发自动录制、无数据提前报开录和保存失败误报成功的问题。

- 1.7.1 修复仅跳舞模式在膝盖出画时，节拍很强但动作和综合分持续为零的一类漏录。保留原有的灵敏度、确认时长、停舞收尾和循环重播保护。

## 验证情况

- 1.7.1 的 144 项测试全部通过。新增测试覆盖只拍到大腿的舞动、房间自动开录流程、单次侧倾、挥手、镜头平移、明暗闪烁、重连和循环重播。用一段已知舞蹈模拟三种裁切幅度，低灵敏度、连续 5 秒确认时，三个版本的画面均通过开录判定。此前的三段空椅与吃饭回归片段均未触发。

- 1.7.0 单元测试：137 项全部通过（平台解析、虎牙 WUP 签名与回退、多平台适配器、TikTok Webcast 解析、配置、用户配置迁移、命名、录制器、管理器、跳舞检测评分与状态机、直播间卡片手动开始/停止按钮状态，以及断流分段分组、FFmpeg concat 命令、合并成功/失败统计）。合成检测测试验证了有节拍与周期性动作时的高分、有音乐但静止时的低分、无声画面不触发、12 秒循环重播被识别并压零、硬切后视觉运动清零，以及陈旧检测读数在超时后停止录制；还覆盖了低置信度腿部、分屏幻影腿与脚踝出画但仍在跳舞的场景，1.4.5 的静止画面幻影姿态抑制与无节拍但有真实画面运动时的姿态兜底触发，以及 1.4.6 的 3 分钟停舞收尾与旧配置迁移；真实直播画面无法用单元测试完全模拟。
- 多平台实测（有网环境）：
  - 斗鱼 `douyu:9999` 直播中，解析到 5 条流/5 种画质；
  - B站 `bilibili:6` 直播中，解析到 HLS；
  - 抖音 `douyin:73596365817` 直播中，解析到 2 条流；
  - 小红书 `xiaohongshu:570590564302381345` 直播中，FLV 录制 5 秒成功（约 7.6 MB）；
  - TikTok `tiktok:laras.sterni` 与房间号均解析为直播，代理下 FLV 录制 5 秒成功（约 1.29 MB）；HLS 在本环境返回 403，因此程序优先 FLV；
  - YouTube 在无 cookies 时返回明确的“需要登录/校验 + 配置 cookies”的错误提示；在有 cookies 的机器上可正常解析；
  - 快手在无登录状态下的公开主页/推荐解析易受快手限流，当前作为有限支持；PandaTV 返回停服提示。
- 图形界面：多平台房间查询/添加/编辑、Cookie 设置、跳舞检测设置与页面切换通过程序化检查；房间列表可同时展示多个平台的直播状态。
- 虎牙真实录制：房间 998 使用 WUP 签名连续录制 34 秒无断流，生成单个 FLV（2,186,386 字节，ffprobe 时长 39.8 秒，H.264 2560×1440 + AAC）。
- 仅跳舞检测实测（75 秒 × 7 个直播间，低画质检测流）：正样本 880351 检测为 dancing 102/107 行，评分均值 0.752、最高 0.924；用户提供的 154928、578542、673958、29102125 在最终门控下均未误触发（0 行）。端到端测试中，880351 约 5 秒确认后自动从低画质检测切换为蓝光8M/TX/https 正式录制，生成约 14 MB 的 FLV 文件，事件顺序为 `recording_started → segment_started → segment_recorded → recording_stopped`。
- 误录修复回归：用户反馈的两段非跳舞录播文件（47.5 秒与 173.25 秒）离线回放均不再进入自动录制状态；检测器识别出 13.50 秒循环重播周期，并将画面运动评分压到 0。仍需注意：循环重播检测需要约 17–20 秒建立指纹，极短或高变换的伪装轮播仍可能漏判。
- 1.4.2 误判修复回归：用户本次指出的 7 段 673958 录播（PK 连麦、分屏、近景聊天，最长 124.3 秒）离线回放最高分 0.430，均低于标准开始阈值 0.54，不再触发；真实全身舞蹈样本（237587 193816）前 45 秒得分均值 0.492、最高 1.0、最长连续超阈值 20.25 秒，检测能力保留；实时监听 673958 35 秒未生成录制文件。
- 1.4.3 手动按钮回归：4 项 Tkinter 界面测试模拟点击“开始录制”和“停止录制”，覆盖 1.5 秒超时恢复、快照确认录制开始/停止后的立即恢复；解决回调抛出 `RoomCard` 没有 `after` 方法导致按钮永久停留在“正在开始…”/“正在停止…”。
- 1.4.4 断流合并回归：真实 FFmpeg 对两段 FLV 实测拼接成功（29.94 秒、H.264 + AAC）；断流分段合并后文件数从 2 降为 1，合并失败时保留原分段。详细日志显示 673958 / 617370 等房间在直播过程中收到虎牙 FLV 连接中断（`直播流中断，已保存已录内容，准备重连`），随后重连并产生 `-002` 等碎片；新逻辑会在一次连续会话结束时将这类碎片拼回一个视频。
- 1.4.5 空椅/吃饭误录回归：用户提供的 237587 三段误录（空椅 203 秒与 380 秒、吃饭 43 秒）在旧逻辑下靠无节拍姿态兜底触发，峰值分数约 0.86。加入画面运动佐证后，离线回放前 60 秒/完整片段均不再触发（吃饭片段峰值 0.869 但最长连续仅 2.5 秒，低于默认 5 秒确认）；同一套代码在真实 PK 分屏跳舞样本 520825 前 100 秒仍于 80.25–90.5 秒触发，峰值 0.619，证明真实跳舞检测保留。
- 1.4.6 停舞收尾回归：`DanceGate` 状态机测试确认停舞 10 秒后重新跳舞始终保持 `dancing`，停舞 2 分钟内仍继续录制，连续 180 秒未恢复才结束；配置测试确认旧默认值 25 秒迁移为 180 秒、自定义值不会丢失。
- 仅跳舞检测/虎牙 WUP 的更多校准细节见 git 历史与前一版本发布说明。
- 已知限制汇总：YouTube 常需 cookies；TikTok 需代理且接口非公开稳定协议；快手支持有限；小红书受签名/风控影响；PandaTV 已停服；仅跳舞模式并非 100% 准确，纯近景舞蹈可能漏判。

## 注意事项

- 仅支持 Windows（使用 Tkinter、系统托盘和 Windows 注册表开机自启）。
- 录制依赖 FFmpeg；FFmpeg 需支持 FLV/TS/MKV 的流复制。
- 仅用于录制你有权录制的内容，请遵守各平台规则与相关法律法规。
- 平台接口、签名与风控可能变化；如遇无法解析/录制失败，请查看日志并在设置中调整代理、Cookie、线路或画质，或更新代码。
- 读取浏览器 cookies 可能受浏览器版本/DPAPI 影响；优先使用导出的 `cookies.txt`。

## 许可证

本项目采用 [MIT License](LICENSE) 开源。
