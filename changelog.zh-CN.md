# 更新日志

[English](changelog.md) | [简体中文](changelog.zh-CN.md)

## v1.5.0 — 公共资源、自定义端点与紧凑音频（2026-12-18）

### 公共 Resource

- 新增顶层 **Resource** 页面，用于浏览官方公开的 Recipe 和 Demo Deck。它优先显示本地缓存；打开页面不会联网，只有点击 Refresh 才会请求官方目录。
- Refresh 先解析官方仓库提交，再读取目录；选择的提示词、预览和 Deck package 均绑定该提交。使用前校验路径、字节数和 SHA-256。
- Recipe 只向对应 Easy 或 Advanced 提示词列表增量添加一个条目，不覆盖本地内容。Demo Deck 必须确认后才下载，并交由 Anki 原生 package importer 导入。

### Custom Text Endpoint

- 新增独立的 **Custom Endpoint…** 管理窗口，可保存不限数量的端点；每项保存名称、协议、Base URL、可选 API Key、已选模型、Temperature 和适用的 Reasoning 设置。
- 仅支持 OpenAI-compatible Chat Completions 与原生 Anthropic-compatible Messages 两种固定协议。Anthropic-compatible 使用 x-api-key 和 anthropic-version，禁用 Reasoning override，并对 OpenAI JSON Schema 失败关闭。
- 模型必须由用户主动 Refresh Models 后选择。端点请求不跟随重定向；明文 HTTP 仅允许 localhost、loopback、私网和 link-local IP，远端或域名必须使用 HTTPS。
- Custom Endpoint 及凭据只留在本地，不进入 Library、GitHub 同步、公共 Resource 或 Audio Profile。删除或发现畸形活动端点时只回退到内置 OpenAI。

### Library 与 Audio

- GitHub Library **Save** 改为把当前完整本地快照写入远端文件。**Load** 默认取消；确认后原子替换本地 Library。旧快照通过 GitHub Commit History 恢复。本地 JSON Import 与公共 Recipe Import 仍分别保持增量合并/添加语义。
- UtterFolio Lite 与 Studio Audio Profile 新增 **Compact** 开关，默认开启并请求本地服务的 48 kbps compact MP3；关闭后使用标准输出。

### 升级说明

- 安装前备份 `user_files`。Library wire format 仍为 v2，但 GitHub Save/Load 的语义已变更；没有 Compact 字段的旧配置保持默认开启 Compact。
- 真实 Anki、远端服务和 Profile 的验收记录与离线测试分开；GitHub 发布与 AnkiWeb 上传仍是独立操作。

# 更新日志

[English](changelog.md) | [简体中文](changelog.zh-CN.md)

## v1.4.0 — 本地 TTS 与批处理性能（2026-12-10）

### Audio
- 新增 [UtterFolio Studio](https://github.com/ernestyu/utterfolio-studio) 的 Breeze TTS 接入：发现已保存音色、选择、试听及使用 Audio Profile 生成语音。模型运行和音色管理仍在 Studio 完成。
- [UtterFolio Lite](https://github.com/ernestyu/utterfolio-lite)（Kokoro MLX）从英语扩展至英语、中文、日语、西班牙语、法语、印地语、意大利语及葡萄牙语八种语言分类。实际音色和 G2P 可用性取决于本地服务。
- 两种本地适配器共用 loopback HTTP 传输，仅下载、验证第一项 MP3，不自动切换 Provider 或并行合成。
- 简化 Replace existing audio：确认后替换全部旧声音引用（含真人录音），保留其他文字、HTML 和空白，不主动删除旧媒体文件；退役音频来源索引。
- 内置 edge-tts 从 7.3.1 升级至 7.4.2；仅在实际 Edge 请求之间保留至少 500ms 冷却，跳过项和末尾收尾不增加该等待。

### Text
- 减少重复配置读取、Advanced Prompt 编译及 SSE/NDJSON 解析开销。同一批次内仅对相同请求形态记忆已成功的非流式兼容回退。
- Refresh Models 和 Check 后台执行；Debug Logging 按批次或操作读取一次。OCR 按需读取和编码当前图片，不预载所有图片。
- 保留 Schema 验证、取消、Collection 安全及 Undo 行为。不承诺不同模型、平台具有固定加速比例。

### 升级及 Library 兼容性
- 安装前备份 `user_files`。保留现有 Audio Profile；配置确需迁移时创建 `user_config.json.pre-studio-audio.bak`。备份可能含凭据，应私下保存。
- Library 导入读取 v1/v2；新导出和 GitHub Save 一律写 v2，旧客户端无法读取。共用 Library 的设备应先全部升级，再从 v1.4.0 保存。
- 下载 [v1.4.0 安装包](https://github.com/ernestyu/AINotePro/releases/tag/v1.4.0)，重启 Anki 并按[发布检查表](docs/RELEASE_CHECKLIST.zh-CN.md)核对。本地语音引擎需独立启动。

GitHub 发行版已于 2026-12-10 发布。已记录测试与未验证范围见 [Studio 接入记录](docs/specs/2026-12-08-utterfolio-studio-audio-integration-SPEC.md) 和 [Issue #7 实施记录](docs/reports/2026-12-09-issue-7-implementation-record.md)。发布不代表独立全平台或桌面实机验收已完成；AnkiWeb 上传是独立步骤。

## v1.3.0 — Text 流式生成、结构化输出与取消安全（2026-12-03）

- Text 默认通过 SSE 或原生 Ollama NDJSON 流式接收；连接超时 15 秒、流式读取无数据超时 300 秒，明确拒绝 Streaming 时允许一次非流式重发（读取超时 900 秒）。
- Cancel 停止后续请求并保留在途合法结果。Easy/OCR 后台生成、主线程逐张写入；Advanced 保留合法结果及整批 Undo，仍受 Collection 写入安全检查约束。
- 可选 JSON Schema，按 Provider、Endpoint、Model 进行能力验证；Advanced 严格验证记录，仅重试缺失记录，明确输出截断时可恢复完整合法记录。
- Anki 附加组件 Config 新增默认关闭的本地 Debug Logging，记录实际请求体、推理、答案、错误、请求 ID、耗时和可用 Usage；简化为单片段完整凭据替换及图片数据隐藏。
- 移除 Text 和 Remove 的弃用 checkpoint 调用；保留原生逐张撤销及 Advanced/Audio 已有撤销分组。
- 默认 Temperature 0.5、Reasoning Model Default、JSON Schema 关闭、Advanced Batch Size 1；升级不重置已保存偏好。
- 用户已确认最终架构把关及用户验收完成。证据及核验边界见 [Issue #4 实现记录](docs/reports/2026-12-03-issue-4-implementation-record.md)。已授权版本升级及分发准备，尚未执行 AnkiWeb 上传。

## v1.2.1 — Advanced 字段选择与 Easy OCR 修复（历史源码版本）

- 修复 **Advanced 多字段选择**：复选框、多选操作及已选字段摘要恢复一致。
- 将 GitHub 设置齿轮改为标准 **Settings** 文字按钮。
- **Easy OCR** 不再根据 Provider 名称白名单禁用 Image Recognition。
- 模型或接口明确不支持图像输入时，**弹窗提示并停止剩余 OCR 请求**。

## v1.2.0 — Advanced 多笔记打包生成（源码版本 1.2.0，AnkiWeb 尚未发布）

- 仅 Advanced 新增紧凑、可输入的 **Batch Size** 下拉框（预设 1–10，默认 1，允许手动填写 1–99）；Easy 及其 Image Recognition 不变。
- 移除灰色 Resolve 独立控件，失效字段可从来源/目标字段下拉直接取消勾选。
- Batch Size 1 保留现有单笔记 JSON 协议；大于 1 时按 Note ID 返回 JSONL，逐条验证、接收有效结果，仅重试未完成笔记。连续三次零新结果停止整项任务，服务端明确报告上下文限制时直接停止。
- 生成阶段累计有效结果，最终经一次 Anki CollectionOp 复查字段并写入、保留 Undo；提交前取消不写入，窗口关闭不丢失已启动提交的结算。
- 增加安全的 Provider 错误分类、JSONL 大小保护、针对性单元测试及四平台自动化检查。
- 窗口标题统一从 `manifest.json` 读取版本，解决此前写死 `v1.0.0` 的问题；上方 Model 指模型，下方 Mode 指 Easy / Advanced 模式。**真实 Anki/Qt 与 Undo 验收仍由用户负责；合并源码不代表已发布 AnkiWeb。**

## v1.1.1 — Library 同步与 Audio 更新（2026-11-05）

### Text Library

- **统一导入/导出：** Text Import/Export 现使用单个 `AINotePro.library` v1 JSON 文件，同时保存 Easy Prompt、Advanced Prompt 与完整 Audio Profiles（包括 Edge/Kokoro 的四个 Voice 区块）。升级不会删除 `user_files` 中已有的提示词和 Profile。新版 Import 只接受统一 Library 格式，不接受旧的仅含 Prompt 的导出 JSON。
- **新增 GitHub 手动同步：** 增加 Save to GitHub、Load from GitHub 和仓库、分支、JSON 路径设置；支持仓库子目录。通过 HTTPS Contents API 工作，不需要本地安装 Git、gh 或配置 SSH。导入和同步均采用非覆盖式合并，同名不同内容追加数字后缀，重复导入避免产生新的编号副本。
- **系统凭据存储：** GitHub Fine-grained Token 按仓库保存在 macOS Keychain、Windows Credential Manager 或 Linux Secret Service 中。界面明确显示已保存状态但不显示 Token；首次保存、替换、删除均需确认；设置写入失败时尝试恢复并提示可能的部分完成。Token 不写入 Library JSON 或普通配置文件。
- **稳定性与安全性：** 增加仓库与分支预检、GitHub 文件 SHA 冲突处理、异步网络操作、限量诊断日志、三域数据校验与本地原子写入、Audio 导出字段白名单，以及 Unicode 名称一致性检查。

### Audio 与笔记写入安全

- **第四个 Voice Slot：** Edge TTS 与 Kokoro 的独立 Voice 区块由三个增至四个，已有三槽 Profile 可以迁移。
- **Note Type 整批预检：** Text Easy 和 Audio 在生成前检查所有选中笔记属于同一 Note Type，并验证 Source/Destination 字段存在；混合笔记类型时整批停止。同一 Note Type 的不同 Card Template 仍可一起处理。

### 兼容性与升级

- GitHub Library 使用 `AINotePro.library` v1 统一格式，属于**手动同步**，并非后台自动同步。不同名称、相同内容允许保留为别名；设备之间冲突名称映射可以不同，但已有内容不会因导入被覆盖。
- 升级时保留插件的 `user_files` 目录，安装新的 `.ankiaddon` 后重启 Anki。
- 相比 v1.1.0，本次未升级内置依赖，也未增加 Text Provider 数量（仍为 13 个）。
- **升级前注意：** 建议备份 `user_files`。新版 Import 只接受统一 Library JSON，不直接导入此前导出的单条 Prompt JSON。跨电脑迁移时，应使用 v1.1.1 导出完整 Library。
- **仓库可见性：** Save to GitHub 会上传提示词文本和 Audio Profile 设置。公开仓库中的这些内容可被他人读取；涉及私人内容时应使用私有仓库。Text Provider API Key 与 GitHub Token 不会随 Library 上传。

## v1.1.0 — Text 与 Audio 功能升级（2026-11-03）

### Text

- **更新 LLM Provider：** 调整内置模型服务商和 API 地址配置，支持 13 个云端与本地 Provider。
- **新增推理强度控制：** 可按模型设置 Off、Low、Medium、High、Model Default；其中 Model Default 使用模型服务端自身的默认设置。
- **支持多输入、多输出：** Advanced 模式可选择多个来源字段及多个目标字段，通过明确的输出声明和 JSON 校验生成内容。

### Audio

- **升级 Edge TTS：** 内置 `edge-tts` 从 **7.0.0 升级到 7.3.1**。音色列表在人名前显示地区代码（如 `US-AriaNeural`、`GB-SoniaNeural`），便于区分不同地区的发音，不改变音色筛选方式和已保存的配置。
- **改进 Speed 和 Volume：** 移除 Audio 界面中的 Pitch 滑杆，增强 Speed、Volume 的滑杆及增减按钮操作。
- **支持本地 Kokoro TTS：** 可连接独立部署的 **Kokoro TTS** 服务，包括运行于 **Mac mini M4** 的 Kokoro MLX 服务。插件负责调用服务，不负责安装或启动模型。

## v1.0.0 — 初始版本

- 支持为选中的 Anki 笔记生成文本，并提供多种 OpenAI-compatible Provider 预设（其中部分旧预设已在 2026-11-03 删除）。
- 支持提示词保存、选择后自动加载、删除、导入与导出。
- 保存最后成功使用的模型；支持视觉模型的图像来源模式。
- 支持 Edge TTS 音频生成，并在 Anki 字段插入 `[sound:...]`。
- 配置与提示词保存在升级时可保留的 `user_files` 文件夹。
- 默认不记录完整 Prompt 和响应，以保护隐私；失败时不把 `[Error]` 写入笔记。
- OCR 默认只允许读取 Anki 媒体目录；多笔记或同字段写入前确认并生成 Undo 检查点。
- 修复编辑器工具栏启动及单条笔记在 Anki 主线程应用结果的问题；修复从编辑器启动时的音频字段写入。
