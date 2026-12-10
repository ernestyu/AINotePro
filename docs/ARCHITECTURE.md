# AINotePro — 当前架构参考

当前发布基线：[v1.4.0 / 104af901](https://github.com/ernestyu/AINotePro/commit/104af9016a64512d476985d27f738f3d35d2d609)，功能实现固定提交 [a41af96](https://github.com/ernestyu/AINotePro/commit/a41af96f16d1f8d872c63f399271db80dcd7339a)。用户已于 2026-12-10 手动合并 main 并完成 GitHub v1.4.0 发布；原开发/SPEC 分支已清理。当前实现包含 [Studio 接入](specs/2026-12-08-utterfolio-studio-audio-integration-SPEC.md) 与 [Issue #7 批处理优化](specs/2026-12-09-batch-performance-and-simplification-SPEC.md)。历史 Issue #4 的 v1.3.0 验收证据见 [实施记录](reports/2026-12-03-issue-4-implementation-record.md)，仅限该范围。本轮独立审核及实机核验状态以原有证据为准；GitHub 发布不自动关闭未验证项目，也不等同于 AnkiWeb 上传。

## 插件入口与 UI

根 `__init__.py` 加载随插件分发的 `libs/`，注册 Anki Browser 菜单、editor 按钮和 Add-ons Config 自定义 Debug Logging 入口；`ainotepro/ainotepro_gui.py::show_ainotepro_dialog` 打开 `AiNoteProConfigDialog`（TextTab、TTSTab）。版本从 manifest.json 读取。窗口和 Collection 生命周期停止信号与生成 Cancel 分离。

## Text 请求、协议与诊断

`services/provider_factory.py` 路由 13 个 Provider；OpenAI-compatible 走 `openai_text.py` SSE，Ollama 原生文本和 data URL 视觉走 `ollama_text.py` NDJSON，非 data URL 视觉兼容路径走 SSE。底层仍为同步 Requests，网络与 Refresh Models / Check 均在后台 worker（`AsyncTask` / `QThread`）执行；`_set_provider_controls_busy(False)` 统一检查关闭状态与四类局部活动操作标志，避免控件互斥误解锁。`_protocol.py` 使用片段列表在完整行拼接解析（避免未完成长行重复扫描拼接）；经隔离本地 HTTP 服务实测（`slow_nonchunked` 下 `chunk_size>=64` 会因 `urllib3` 缓冲造成事件延迟），`openai_text.py` 与 `ollama_text.py` 保留 `iter_content(chunk_size=1)` 以确保流式实时响应。`services/base.py::TextResponse` 携带内容、协议完整性、finish、usage 和 request ID。连接超时 15 秒、流式读取超时 300 秒，无总时限；明确拒绝 Streaming 且非流式兼容重发（读取 900 秒）成功后，会在当前批次的 Provider 实例内存中记忆该能力形态键值，同批后续同形态请求直接走非流式（不跨批或写盘）。模型列表短超时不变。Reasoning 映射保留既有 API 行为，发送参数不证明模型执行。

`_diagnostics.py` 记录请求摘要；ConfigManager 的 `text.debug_logging` 是唯一 Debug 权威，默认 Off；由 Easy/OCR、Advanced、Check 与 Schema probe 在操作或批次开始时读取一次最新磁盘值并通过内部键 `_debug_logging` 冻结至该批次结束（运行中修改设置自下一批次起生效），直接调用 Provider（未传入 `_debug_logging`）仍读取最新磁盘值并忽略旧内存快照。On 输出实际请求体、推理、回答、错误、ID、时间及可用 usage；不输出认证头、URL 认证信息或图像 Base64；仅在当前日志片段替换完整已知凭据，不承诺跨片段或编码形式识别。诊断失败不得改变业务请求、结果或结算。

Easy OCR 在主线程准备阶段仅冻结媒体根目录路径与提取 `<img src=...>` 静态引用，不预读或 Base64 编码全部本地图片；后台 `GenerationWorker` 在每项发送前按需通过标准库路径检查（POSIX 含 `O_NONBLOCK`/`O_NOFOLLOW`/`fstat` 防 FIFO 阻塞与符号链接逃逸，Windows 使用标准 Python 文件接口，按用户批准 D06 接受同用户并发进程主动路径替换的残余 TOCTOU 风险）读取并编码当前图片，结束后立即释放句柄与图像数据。

## JSON Schema 与 Advanced

`config/manager.py` 按 Provider、配置 Endpoint 身份和 Model 保存 Schema 能力状态；Off→On 经随机 enum 探针验证，Endpoint 变化和配置代次阻止旧验证恢复。Easy/OCR Schema On 请求 content 字符串对象；Advanced B=1 目标字段对象，B>1 Schema Off 使用 JSONL，On 使用 records 数组及当前 pending ID 枚举。由 `core/advanced_text.py`、`core/advanced_batch.py` 编译和验证；只重试缺失记录、三次无进展停止。明确输出截断可恢复完整合法 Schema 记录，网络断流或 normal/unknown 的损坏 JSON 不恢复。默认 Temperature 0.5，Reasoning Model Default，Schema Off，Batch Size 1；升级保留已存偏好。

## 取消与写入边界

Easy/OCR 由 `GenerationWorker` 后台生成并发送 Qt 结果信号，主线程逐张 `update_note()`，使用 Anki 原生单笔记 Undo。Advanced 由 `AdvancedGenerationWorker`、`BatchRequestGate`、`AdvancedCommitCoordinator` 管理；生成 Cancel 只阻止未来请求（包括重试及 fallback），在途合法结果保留。一次最终 CollectionOp 通过 `commit_validated_results` 重读和比较快照，逐笔写入、合并自定义 Undo；`AdvancedBatchLedger` 区分验证、写入、失败、取消和未开始。窗口关闭或 Collection 失效触发写入安全停止；更新/Undo 合并异常可能存在持久化不确定性，不声称整体回滚。Remove 保留逐笔更新；已删除旧 mw.checkpoint 接口。Audio 既有 Undo 分组不变。

## 配置、音频及同步

`config/manager.py` 管理持久配置（含 `get_text_setting` 轻量标量只读访问，减少 UI 触发无关全量深拷贝）；`provider_presets.py` 定义 Provider 默认参数；`core/endpoint_urls.py` 处理接口地址。Prompt 与 Audio Profiles 的库导入导出见 `core/prompt_bundle.py`；GitHub 同步见 `services/github_prompts.py`、`github_credentials.py`、`github_settings_transaction.py`。Audio 入口为 `ui/tts_tab.py`，适配 `services/audio/edge_tts.py`、`kokoro_gradio.py` 与 `breeze_gradio.py`（共走 `_gradio_transport.py`）；配置与预览见 `config/audio_profiles.py`、`core/audio_preview.py`。历史 `core/audio_provenance.py` 机制已按 Issue #7 P01 彻底退役（不读、不迁、不删磁盘遗留 `audio_provenance_v1.json`）；Replace 移除字段中全部匹配的旧 `[sound:...]` 引用（无论来源，含单卡亦弹出确认提醒）并在保留原有文字/HTML/空白的前提下追加新引用，不主动删除旧媒体文件。本地 Lite/Studio 仅连接 loopback HTTP，禁用代理及重定向，分别默认 7860/7861；Studio 通过 /list_voices 获取当前会话音色列表，Lite 从服务接口发现多语言音色；两者只下载首项 MP3。Library 读取 v1/v2、新写入 v2；本地 Audio schema_version 保持 2，确需迁移时保留独立 pre-studio-audio 原始配置备份。Kokoro 对齐 Breeze B02 单 MP3 输出合同；Edge-TTS 仅在两次真实远端请求之间保留 ≥500ms 冷却。

## 测试与核验边界

`tests/` 包含独立单元测试、模拟 HTTP、Qt 替身及临时隔离 Anki Collection 集成测试。历史 Issue #4 阶段用户已确认最终验收与架构把关通过，用户提供的 2026-12-03 Anki 26.09.3 / Bonsai 日志显示 Advanced B=10、Schema On、Debug On 一次请求验证和写入 10/10，未重试（并非所有模式验收，且审计仍区分用户验收裁决与独立完整测试证据；该历史记录**不自动继承为 Issue #7 已验证证据**）。Issue #7 本轮具体实施基线、受控实验数据、本地测试统计与未验证范围见 [Issue #7 实现记录](reports/2026-12-09-issue-7-implementation-record.md)；真实 Windows / Linux 运行、真实外部付费/远端 LLM 与 Edge/UtterFolio 服务端交互及用户桌面端对 Issue #7 的实机最终验收均保持 `NOT_VERIFIED`，不以本地隔离测试或静态推断替代。现有 Actions 不启动 Anki，且不得用作本地开发替代。详见 [开发流程](DEVELOPMENT-WORKFLOW.md) 与 [发布检查](RELEASE_CHECKLIST.md)。
