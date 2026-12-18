# 隐私政策

[English](PRIVACY.md) | [简体中文](PRIVACY.zh-CN.md)

AINotePro 不运行自有云端服务。它将处理所需的数据发送至用户配置的文本 Provider Endpoint 或所使用的音频生成服务。

## 文本生成时发送的数据

生成文本时，插件将选中的来源字段内容和 Prompt 文本发送至所选 LLM Provider。Text 的 Temperature、Reasoning 等请求设置也可能一起发送。**Model Default** 不发送推理覆盖字段。

## 图像识别时发送的数据

启用图像来源模式后，AINotePro 可能读取笔记字段中引用的 Anki 媒体目录图像，将其编码为 Base64，并发送至配置的视觉模型 Endpoint。它也接受已有的 `data:image/...;base64,...` 数据。

插件默认拒绝读取 Anki 媒体目录外的 `file://` 图像，也不会自动下载或转发远程图像 URL。

## 语音生成时发送的数据

生成语音时，根据选择的 Audio Provider，AINotePro 会将来源字段文本发送至 **Edge TTS、UtterFolio Lite（Kokoro MLX）或 UtterFolio Studio（Breeze TTS）**。得到的 MP3 会存入 Anki 媒体库。本地语音引擎独立运行，插件不负责安装或启动。两个本地适配器仅连接 loopback HTTP，不使用代理或重定向。发现音色时从本地服务读取音色元数据；试听会发送试听文本和所选音色设置，播放临时 MP3，不写入 Anki 媒体库。本地服务可能按自身配置保留合成文件。

## 公共 Resource 目录

只有点击 Resource 页面的 **Refresh** 时，AINotePro 才会访问官方公开 GitHub 仓库，解析当前提交并读取公开目录及用户选择的公开文件；插件本地保存校验后的目录缓存。打开 Resource 页面本身不联网。Recipe 文本和确认下载的 Demo Deck 都是公开内容；Deck 的实际导入交由 Anki 原生 importer 完成。

## 本地保存的数据

Provider 配置（包含 Temperature 及按模型保存的 Reasoning）、API Key、模型名称、Audio Profile 与 Prompt 模板等保存在插件的 `user_files` 目录。Anki 升级插件时会保留该目录。已有配置确需 Studio 迁移时，会在该目录创建原始配置备份 `user_config.json.pre-studio-audio.bak`，可能含 API Key；不会导出或同步该备份，请私下保存。

## Custom Text Endpoint

Custom Endpoint 会将与其他 Text Provider 相同的选定笔记文本、Prompt、模型名和适用请求设置发送到你填写的 Base URL。其 API Key 只保存在本地 `user_files/user_config.json`，不会进入 Library、公共 Resource 或 GitHub 凭据。明文 HTTP 只允许 localhost、loopback、私网和 link-local IP；远端或域名必须 HTTPS，且请求不跟随重定向。

## 可选的 GitHub Library 手动同步

只有在用户主动点击 **Save to GitHub** 时，AINotePro 才通过 GitHub HTTPS Contents API 将一个完整 Library v2 JSON 写入所设置的仓库、分支和路径。文件包含已保存的 Easy/Advanced Prompt 文本与 Audio Profile 设置（Voice、Provider、来源/目标字段名称、Lite/Studio 本地服务地址、保存的试听文本等）。**有权限读取该仓库的其他人也能读取这些内容；如果仓库是公开的，任何人都可以查看。** **Load from GitHub** 会先显示默认取消的覆盖提示；确认后以远端快照替换本地 Easy Prompt、Advanced Prompt 和 Audio Profile，远端没有的本地 Library 条目会被删除。旧快照通过 GitHub Commit History 恢复，旧客户端不能读取 v2。此功能不做后台自动同步。

Library 不包含 Text Provider 的 API Key 和配置、Custom Endpoint 及其 API Key、GitHub Token、未保存的草稿、Audio Profile 的本地 UUID、当前选中项、动态音色发现列表、参考音频/编码、生成的媒体及公共 Resource cache。GitHub Fine-grained Token 按仓库存入操作系统凭据库（macOS Keychain、Windows Credential Manager 或 Linux Secret Service），不写入 Library 或 `user_config.json`。进行需要身份验证的 HTTPS 请求时，GitHub 会收到相应的认证凭据。

GitHub 同步日志位于 `user_files/logs/github_sync.log`，并同步输出到启动 Anki 的终端，记录操作阶段、HTTP 状态、GitHub Request ID、仓库/分支/路径以及是否提供 Token；不会主动记录 Token 值、Authorization 请求头或 Library 内容。仓库名称与路径本身也可能透露信息，公开日志前应检查并脱敏。

## 诊断日志

启用 Debug Logging 后（设置变更从下一批次或操作生效），插件会在 Anki 启动终端记录 Provider、模型、经过脱敏的 Endpoint URL、实际发出的 Temperature 与 Reasoning 请求参数、可获取的 Token 统计及耗时，也可能记录完整 Prompt、生成响应和请求体。日志副本会替换单个片段中完整出现的已知 API Key 并隐藏图片 Base64 数据；跨片段或以其他编码形式出现的凭据可能未被识别，分享终端记录前仍应审查内容。

日志不影响外部服务接收处理所需的笔记字段数据；请依据实际使用的服务判断是否适合处理敏感信息。

## 敏感信息

“附加组件 → AINotePro → 配置”中的 Debug Logging 默认关闭。开启后，Anki 启动终端会输出完整提示词、序列化请求体和模型回复；日志副本会替换单个片段中完整出现的已知 API Key 并隐藏图片 Base64 数据；跨片段或以其他编码形式出现的凭据可能未被识别，用户笔记文本也可能含敏感信息。分享前请保护或清理终端记录。

如果不信任所使用的服务或不了解其隐私及数据保留政策，请勿使用 AINotePro 处理隐私、医疗、法律或其他保密笔记。
