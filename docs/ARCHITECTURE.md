# AINotePro — 当前架构参考

代码参考基线：[e85ed51c](https://github.com/ernestyu/AINotePro/commit/e85ed51c87b3b141f3af1286d037db4b9598dd82)（Issue #4 实现及旧 checkpoint 清理），[885e1f26](https://github.com/ernestyu/AINotePro/commit/885e1f26bb159779fce54b225a60ac3b522f4184)（默认温度调整）。用户已确认最终架构把关与用户验收通过，批准版本升级至 1.3.0 及分发准备；manifest 为 1.3.0，尚未执行 AnkiWeb 上传。实际证据及未验证范围见 [Issue #4 实现记录](reports/2026-12-03-issue-4-implementation-record.md)。历史 SPEC 仅供追溯。

## 插件入口与 UI

根 `__init__.py` 加载随插件分发的 `libs/`，注册 Anki Browser 菜单、editor 按钮和 Add-ons Config 自定义 Debug Logging 入口；`ainotepro/ainotepro_gui.py::show_ainotepro_dialog` 打开 `AiNoteProConfigDialog`（TextTab、TTSTab）。版本从 manifest.json 读取。窗口和 Collection 生命周期停止信号与生成 Cancel 分离。

## Text 请求、协议与诊断

`services/provider_factory.py` 路由 13 个 Provider；OpenAI-compatible 走 `openai_text.py` SSE，Ollama 原生文本和 data URL 视觉走 `ollama_text.py` NDJSON，非 data URL 视觉兼容路径走 SSE。底层仍为同步 Requests，网络在后台 worker 执行。`_protocol.py` 解析增量 UTF-8 和协议结束标志；`services/base.py::TextResponse` 携带内容、协议完整性、finish、usage 和 request ID。连接超时 15 秒、流式读取超时 300 秒，无总时限；明确拒绝 Streaming 才允许一次独立门禁的非流式兼容重发（读取 900 秒）。模型列表短超时不变。Reasoning 映射保留既有 API 行为，发送参数不证明模型执行。

`_diagnostics.py` 记录请求摘要；ConfigManager 的 text.debug_logging 是唯一 Debug 权威，默认 Off，每次实际 HTTP 尝试读最新磁盘值，不再支持环境变量覆盖。On 输出实际请求体、推理、回答、错误、ID、时间及可用 usage；不输出认证头、URL 认证信息或图像 Base64；仅在当前日志片段替换完整已知凭据，不承诺跨片段或编码形式识别。诊断失败不得改变业务请求、结果或结算。

## JSON Schema 与 Advanced

`config/manager.py` 按 Provider、配置 Endpoint 身份和 Model 保存 Schema 能力状态；Off→On 经随机 enum 探针验证，Endpoint 变化和配置代次阻止旧验证恢复。Easy/OCR Schema On 请求 content 字符串对象；Advanced B=1 目标字段对象，B>1 Schema Off 使用 JSONL，On 使用 records 数组及当前 pending ID 枚举。由 `core/advanced_text.py`、`core/advanced_batch.py` 编译和验证；只重试缺失记录、三次无进展停止。明确输出截断可恢复完整合法 Schema 记录，网络断流或 normal/unknown 的损坏 JSON 不恢复。默认 Temperature 0.5，Reasoning Model Default，Schema Off，Batch Size 1；升级保留已存偏好。

## 取消与写入边界

Easy/OCR 由 `GenerationWorker` 后台生成并发送 Qt 结果信号，主线程逐张 `update_note()`，使用 Anki 原生单笔记 Undo。Advanced 由 `AdvancedGenerationWorker`、`BatchRequestGate`、`AdvancedCommitCoordinator` 管理；生成 Cancel 只阻止未来请求（包括重试及 fallback），在途合法结果保留。一次最终 CollectionOp 通过 `commit_validated_results` 重读和比较快照，逐笔写入、合并自定义 Undo；`AdvancedBatchLedger` 区分验证、写入、失败、取消和未开始。窗口关闭或 Collection 失效触发写入安全停止；更新/Undo 合并异常可能存在持久化不确定性，不声称整体回滚。Remove 保留逐笔更新；已删除旧 mw.checkpoint 接口。Audio 既有 Undo 分组不变。

## 配置、音频及同步

`config/manager.py` 管理持久配置；`provider_presets.py` 定义 Provider 默认参数；`core/endpoint_urls.py` 处理接口地址。Prompt 与 Audio Profiles 的库导入导出见 `core/prompt_bundle.py`；GitHub 同步见 `services/github_prompts.py`、`github_credentials.py`、`github_settings_transaction.py`。Audio 入口为 `ui/tts_tab.py`，适配 `services/audio/edge_tts.py` 与 `kokoro_gradio.py`；配置、预览及来源保护见 `config/audio_profiles.py`、`core/audio_preview.py`、`core/audio_provenance.py`。本轮没有重新审计 Audio 和 GitHub 同步完整调用链。

## 测试与核验边界

`tests/` 包含独立 unittest、模拟 HTTP、Qt 及 Collection 替身测试。Issue #4 用户报告最终架构把关通过；用户提供的 2026-12-03 Anki 26.09.3 / Bonsai 日志显示 Advanced B=10、Schema On、Debug On 一次请求验证和写入 10/10，未重试；并非所有模式验收。用户已明确确认最终验收完成。审计记录仍区分用户验收裁决与独立测试证据：未取得完整自动化执行报告，未逐项获得其他真实场景与跨平台原始记录，不据此宣称这些测试独立通过。现有 Actions 不启动 Anki，且不得用作本地开发替代。详见 [开发流程](DEVELOPMENT-WORKFLOW.md) 与 [发布检查](RELEASE_CHECKLIST.md)。
