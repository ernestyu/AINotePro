# AINotePro — 当前架构参考

代码参考基线：`a787a51de2cf5667b5b011f5f39d604e9d26a48b`（README 标记 1.2.1 release candidate）。本初版是源码导航及静态核查记录，不代表本次执行了真实 Anki 验收。后续按实际验收后的变更同步。历史 SPEC 仅供追溯。

## 插件入口与 UI

根 `__init__.py` 加载随插件分发的 `libs/`，注册 Anki Browser 菜单和 editor 按钮，调用 `ainotepro/ainotepro_gui.py::show_ainotepro_dialog`。实际主界面为 `AiNoteProConfigDialog`，包含 `ui/text_tab.py::TextTab` 与 `ui/tts_tab.py::TTSTab`，不是仅凭名称推断的旧 `ui/main_dialog.py`。关闭路径统一检查草稿、设置与 Advanced 取消。版本以 `manifest.json` 为准，由 `version.py` 读取。

## Text 生成

`services/provider_factory.py` 将 OpenAI 兼容 Provider 路由到 `services/text/openai_text.py`，Ollama 到 `ollama_text.py`。当前同步非流式 HTTP；Reasoning 由每模型配置映射到请求字段，发送字段不证明服务端执行。Easy 由 `text_tab.py::GenerationWorker` 调用 Provider，视觉路径在 Easy 中单独处理。Advanced 由 `AdvancedGenerationWorker`、`core/advanced_text.py`、`core/advanced_batch.py` 编译和调度请求。Batch Size 1 使用单笔记 JSON，2–99 使用 JSONL；独立验证记录，仅重试缺失记录，三次无进展停止。Advanced 批量请求硬编码300秒；Cancel 主要设置状态及阻止后续请求，未主动中断在途 HTTP。

## 写入边界

Advanced 由 `ui/advanced_coordinator.py` 接收生成结果，通过 CollectionOp 调用 `core/advanced_commit.py::commit_validated_results`；`core/advanced_ledger.py` 记录结果。写入前重读笔记，检查快照、字段和取消状态，按笔记写入并合并 Undo。更新或 Undo 合并异常可能存在持久化不确定性，不声称整体事务回滚。真实 Anki 的 Undo、线程及生命周期需独立环境验收。

## 配置、音频及同步

`config/manager.py` 管理持久配置；`provider_presets.py` 定义 Provider 默认参数；`core/endpoint_urls.py` 处理接口地址。Prompt 与 Audio Profiles 的库导入导出见 `core/prompt_bundle.py`；GitHub 同步见 `services/github_prompts.py`、`github_credentials.py`、`github_settings_transaction.py`。README 描述手动同步及凭据保护，具体运行证据需按任务核验。

Audio 入口为 `ui/tts_tab.py`，适配 `services/audio/edge_tts.py` 与 `kokoro_gradio.py`；相关配置、预览及来源保护见 `config/audio_profiles.py`、`core/audio_preview.py`、`core/audio_provenance.py`。本初版未逐项审计 Audio 和 GitHub 同步调用链，后续相关任务应直接核查源码。

## 诊断及测试

`services/text/_diagnostics.py` 当前记录请求概要、耗时、可用 token 统计；Debug 由 `text.debug_logging` 或 `AINOTEPRO_DEBUG=1` 启用，不输出完整 Prompt/响应。Issue #4 是候选变更，不是现状。

`tests/` 包含独立 unittest 与部分真实 Qt 测试。两个现存 GitHub Actions 工作流安装 Python（Advanced 流程安装 PyQt6），不启动 Anki；`advanced_commit.py` 明确使用 Collection 测试替身。真实 Profile、真实 API、跨平台集成与发布需分别核验。详见 [开发流程](DEVELOPMENT-WORKFLOW.md) 和 [发布检查](RELEASE_CHECKLIST.md)。
