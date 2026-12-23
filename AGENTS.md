# StreamPick AI/Agent 协作说明

本仓库的长期项目记忆是 [`PROJECT_HANDOVER.md`](PROJECT_HANDOVER.md)。任何 AI / Agent 在开始工作前应先阅读该文件的第 1、2、5、9 节及最近几条会话日志；真实代码和 `git status` 为准。

## 强制更新规则（每次对话）

无论本次是否修改代码，只要用户和你在本项目上有一次对话，都要在任务结束前（或任务阶段性完成时）更新 `PROJECT_HANDOVER.md`：

1. 在“10. 会话日志（只追加）”末尾追加一条新记录，**不要删除或改写旧记录**。至少包含：
   - 日期时间（Asia/Shanghai，精确到分钟）和简短标题；
   - 用户请求摘要（不要把未确认的内容写成用户已决定）；
   - 实际处理/改动、理由和关键结论；
   - 修改的文件/模块；
   - 测试/验证命令及结果；
   - 提交号、tag、发布链接/资产状态（如有）；
   - 待办、未完成事项、需要用户确认的事项。
2. 更新文件顶部的“最后更新”和第 1 节“当前状态快照”：当前版本、最新提交、测试通过数、最新 Release 及资产状态、未完成事项。
3. 如果新增了重要技术决策或踩坑，写入第 5/6/7 节对应位置，不要只留在聊天里。
4. 日志和文档中绝不写 API key、GitHub token、cookie 内容、密码、私密代理凭据；可以写路径和本地代理端口。
5. 文档变更随代码改动一起提交；如果当时无法推送，在日志中说明本地提交号及未推送状态。

**若用户把会话迁移给其他模型/Agent，把本文件和 `PROJECT_HANDOVER.md` 一起交给对方，并提醒对方遵守上述更新规则。**

## 项目特定硬约束

- 使用中文与用户交流，优先给出可直接运行/发布的修复，不只给设计建议。
- 保护用户数据：不删除 `%APPDATA%\StreamPick\config.json`、用户录播文件、`release\StreamPick\recordings`。不要为了构建直接清空发布目录；不要在用户未同意时结束正在运行的 `StreamPick.exe`。可用版本化目录构建。
- `scripts/build.ps1` 必须保持 **UTF-8 with BOM**，否则 Windows PowerShell 5.1 可能启动失败。
- 仅跳舞模式用户非常重视：避免空椅、吃饭、PK 近景聊天、轮播等误录；同时不要误杀真正跳舞（包括 PK 分屏里其他主播）。停舞后默认继续录 180 秒，恢复跳舞必须继续同一文件，不要改成会拆段的实现。
- 品牌名是“拾流 / StreamPick”，图标是“双色行书”；不要恢复旧 HuyaRecorder 名称、旧“虎”字占位或生成式首字头像。
- 旧配置迁移只对 `version < 2` 且 `dance_stop_seconds == 25` 的默认值迁移到 180；不要改动用户自定义值。
- 发布要验证 GitHub Release 资产：只有 `gh release view ... --json isDraft,assets` 显示 `isDraft=false` 且资产 `state=uploaded` 才能说发布完成。
- 本地跳舞识别模型训练计划在 `D:\AISL\dance-model-training-plan.md`，用户明确表示**先不要开工**；未得到用户新的明确指令前不要开始训练、采集数据或安装训练依赖。
- 测试命令：`python -m unittest discover -s tests -v`。1.7.0 基线为 131 项全部通过（完整测试需 Tk、FFmpeg 和 ffprobe）；改代码后要重新运行并在日志记录结果。
