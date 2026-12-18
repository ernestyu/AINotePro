# AINotePro — AnkiWeb 简体中文说明草稿

[English](ANKIWEB_DESCRIPTION.md) | [简体中文](ANKIWEB_DESCRIPTION.zh-CN.md)

AINotePro 为 Anki 浏览器和笔记编辑器提供 AI 文本与语音生成工具。

## 功能

- **Text Easy：** 根据一个来源字段生成文本并写入目标字段，支持复用 Prompt。Image Recognition 不受 Provider 名称白名单限制；模型或接口明确不支持图像输入时，弹窗提示并停止剩余 OCR 请求。
- **Text Advanced：** 支持通过复选框选择多个来源及目标字段，通过 `{OUT:字段名}` 定义输出。Batch Size 可编辑下拉框（预设 1–10，默认 1，最大可输入 99）允许一次请求处理多条笔记，按 Note ID 独立验证 JSONL（Schema Off）或结构化 JSON 记录（Schema On），保留有效结果、仅重试缺失项；Batch Size 1 仍使用原单笔记 JSON 协议。生成前统一预检全部笔记；不存在固定的 100 条选择上限。
- 保存、复用提示词；内置 Default 提示词受到保护。
- **统一 Library 导入/导出：** 读取 v1/v2，新导出及 GitHub Save 使用 v2，包含 Edge/Lite/Studio Audio Profile。导入保留本地已有数据；旧客户端不能读取 v2，共用 Library 的设备应先升级。
- **GitHub Library 快照：** Save 将当前完整 Library 快照写入 GitHub；Load 默认取消，确认后只替换 Library 域。Token 仍保存在操作系统凭据库，同步从不自动进行。
- **公共 Resource：** 缓存优先的 Resource 页面浏览官方公开 Recipe 和 Demo Deck。打开页面不联网，Refresh 由用户主动触发；Recipe 增量添加，确认后的 Demo Deck 通过 Anki 原生 package importer 导入，并校验路径、大小和 SHA-256。
- **Custom Text Endpoint：** 在独立窗口管理不限数量的 OpenAI-compatible 或原生 Anthropic-compatible 端点。模型仅来自 Refresh Models；请求不跟随重定向，远端或域名必须 HTTPS，端点凭据不进入 Library 或公共 Resource。
- **GitHub 手动同步：** 通过 Save/Load 旁的 **Settings** 设置按钮管理配置，可通过 GitHub Contents API Save/Load 完整 Library，支持仓库子目录；Fine-grained Token 保存在操作系统凭据库中，不需要 Git、gh 或 SSH，也不启用自动同步。
- 支持 13 个内置 Text Provider：OpenAI、Anthropic、DeepSeek、OpenRouter、DashScope/Qwen、Moonshot/Kimi、Zhipu GLM、SiliconFlow、Groq、Gemini、llama.cpp、vLLM 和 Ollama。云端 Chat Endpoint 或本地 Server Address 可编辑。
- 全部 13 个预设均可设置 **Temperature** 与按模型保存的 **Reasoning**（Off、Low、Medium、High、Model Default）。Model Default 不发送推理覆盖参数；其他档位是否有效取决于服务端接口。原生 Ollama 只保证 Think 开关，不保证三级推理强度。
- **默认设置与结构化输出：** Temperature 0.5、Reasoning Model Default、JSON Schema 关闭、Advanced Batch Size 1。可选 JSON Schema 启用前对当前 Provider、Endpoint、Model 执行能力探针，升级保留已保存设置。
- **Text 流式生成与取消：** 支持 SSE 和原生 Ollama NDJSON；Cancel 停止新请求并保留在途请求的合法结果。Easy/OCR 逐张写入并使用原生撤销，Advanced 保留整批撤销。附加组件 → AINotePro → 配置中可主动开启本地 Debug Logging，默认关闭。
- 支持模型列表 Refresh 或手动输入模型；Models Endpoint 保留为内部设置，界面不提供单独的地址编辑框。
- **Audio：** 支持 Edge TTS、[UtterFolio Lite（Kokoro MLX）](https://github.com/ernestyu/utterfolio-lite) 和 [UtterFolio Studio（Breeze TTS）](https://github.com/ernestyu/utterfolio-studio)。Lite 支持八种语言分类；Studio 发现已保存的英语、中文和参考音色。最多四个 Voice 区块、试听、具名 Profile、后台合成及受控音频替换。实际可用音色取决于独立运行的服务。
- **紧凑本地音频：** Lite 和 Studio Profile 默认输出 Compact 48 kbps MP3，也可切回标准输出。
- **v1.4.0 批处理改进：** 本地 TTS 单次 MP3 下载，Edge 仅在实际请求间冷却，OCR 按需读图，减少 Text 解析与 Prompt 重复处理，Refresh Models 与 Check 后台执行。
- **批量安全检查：** Text Easy 与 Audio 在生成前检查所选笔记属于同一 Note Type，且来源及目标字段有效；不符合条件时整批停止。
- 支持一条或多条笔记处理，并保留保守的笔记与媒体写入规则。

## 环境要求

- 目标版本为 Anki 26.05 或更新版本；可用音色取决于所选语音服务。
- 远程 Provider 需要网络和相应 API Key；本地文本服务和 UtterFolio Lite/Studio 需独立启动。两个本地音频适配器仅连接 loopback HTTP（默认端口 7860/7861）。
- OCR 需要实际支持视觉输入的接口。为保护隐私，只支持 Anki 媒体图像和 `data:image/...;base64,...`，不自动抓取远程图片 URL。

## 升级说明

安装前备份 user_files。配置确需迁移时会创建私有的 Studio 升级前备份。旧客户端无法读取新的 Library v2。下载：https://github.com/ernestyu/AINotePro/releases/tag/v1.5.0 。

## 隐私

AINotePro 会向选择的 LLM Endpoint 发送来源字段文本与 Prompt；开启图像输入时，可能将 Anki 媒体图像编码为 Base64 发送。Audio 会将文本发送到 Edge TTS 或配置的本地 UtterFolio Lite 或 Studio 服务。API Key 等配置保存在本地。手动使用 GitHub Sync 时，完整 Library JSON（包含提示词内容和 Audio Profile 设置）会写入用户指定的 GitHub 仓库；公开仓库中的内容可被他人读取。GitHub Token 保存在系统凭据库，不随 Library 上传。处理敏感笔记前请先阅读所用服务的隐私政策。

主动开启 Debug Logging 后，Anki 启动终端可能输出完整 Prompt、请求体及模型回复。日志副本隐藏单个片段中完整出现的已知凭据和图片数据，但不能保证隐藏跨片段或其他编码形式的凭据及私人笔记内容。分享前请审查终端记录。

## 支持

问题反馈：https://github.com/ernestyu/AINotePro/issues

请提供 Anki 版本、操作系统、Provider、Chat Endpoint/Server Address、模型名称和错误信息；**不要提交 API Key 或笔记隐私内容**。
