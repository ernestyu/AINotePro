# AINotePro Issue #7 — 实现与自测报告（2026-12-09）

## 2026-12-10 发布状态补记

用户已手动将最终功能提交 `a41af96f16d1f8d872c63f399271db80dcd7339a` 快进合入 main，随后运行发布脚本，GitHub [v1.4.0](https://github.com/ernestyu/AINotePro/releases/tag/v1.4.0) 已发布，源码版本提交 `104af9016a64512d476985d27f738f3d35d2d609`。原开发及 SPEC 分支已清理；本文件中的分支、基线与原裁决均为历史实施记录。本补记仅同步已发生的合并及发布事实，不将发布视作独立审计 PASS 或补造用户实机验收证据，原 `NOT_VERIFIED` 范围继续保留。现行用户文档及升级说明见 README 与 v1.4.0 changelog。

## 1. 基线、分支与审批状态

| 项目 | 值 |
|---|---|
| Repository | `ernestyu/AINotePro` |
| Issue | [#7](https://github.com/ernestyu/AINotePro/issues/7) |
| 开发分支 | `feat/utterfolio-studio-audio-integration` |
| 原 Studio 功能基线 | `8efad687c6177c01e82fd12524f878b79623a9ac` |
| 正式批准 SPEC Commit | `751fd8e5731ce4755f5beb629471a264cc51f0d0` |
| 实际统一实施基线 | `5df82169c3aac1f35d89c7f29fe6afe28910f1be` |
| 现行 SPEC 状态 | **`PENDING IMPLEMENTATION AUDIT`**（已批准 D01–D06、技术设计审计 PASS、B01 `ARCHITECTURE PASS`；等待独立代码技术审计、开发后架构把关与用户本地 Anki 实机验收；**未自行标记 `ACCEPTED`**） |

## 2. P01–P13 最终处置与 S01–S09 完成状态

| 编号 | 对应子任务 | 最终处置 | 实现摘要 |
|---|---|---|---|
| **P01** | **S01** | 已完成 | 删除 `ainotepro/core/audio_provenance.py` 与全部运行时来源索引读写、`owned_tag()`、`record()`、`generated_unmanaged`；保留磁盘遗留 `audio_provenance_v1.json` 不读、不迁、不删；Replace 改为 `Replace existing audio`，单卡与多卡均在确认框提醒所有来源音频（含真人录音）；严格按 D01/F01 构造字段，保留原文字/HTML/空白，不删旧媒体；确认持久化后若 Undo 合并失败或 Collection 失效仍计 `success: 1` 并停批提示人工核查 |
| **P02** | **S02** | 已完成 | `ainotepro/services/audio/kokoro_gradio.py` 对齐 Breeze B02：保留三返回协议形状、首 Audio 类型及第三状态文本校验，完全忽略第二输出内容并仅下载验证 `result[0]`；移除无用 `import hashlib`，不修改 UtterFolio Lite 服务端 |
| **P03** | **S03** | 已完成 | `ainotepro/ui/tts_tab.py` 使用最小批次局部状态 `_next_edge_request_at`、`_edge_dispatch_gen`、`_edge_pending_dispatch` 与 `QTimer.singleShot`：本地跳过/校验失败/末项结束/取消收尾零 500ms 延迟；仅真实 Edge 请求结束后设 `time.monotonic() + 0.5`；`_try_dispatch_edge` 早唤醒时补足剩余冷却并执行派发前 Note 新鲜性检查；冷却等待期间取消或 Collection 失效立即结算 `cancelled` 并结束批次，迟到定时器严格 no-op |
| **P04** | — | 明确排除 | 保留 `validate_batch_note_types` 全批预检与既有 Note 读取顺序 |
| **P05** | — | 明确排除 | 保留 Audio F12 `update_note()` 后冻结原 Collection 重读确认与 `commit_unverified` |
| **P06** | **S04** | 已完成 | `_diagnostics.debug_enabled(config)` 仅信任显式布尔内部键 `_debug_logging`（绝不信任旧 `config["debug_logging"]`）；Easy/OCR、Advanced、Check 与 Schema probe 在操作开始时调用 `read_debug_logging()` 冻结；直接 Provider 调用继续实时读盘 |
| **P07** | **S05** | 已完成 | 严格按 D06 方案 A 与第四版 SPEC §3.5 实现：`on_generate_text` 仅冻结 `media_root` 并合并两次 `_html_to_prompt_text()` 调用，修正无引号 `src` 正则 `([^\s>]+)` 与空双/单引号捕获 `([^\"]*)`/`([^']*)`；`GenerationWorker._load_local_image` 在后台逐项按需读取并通过 Python 标准库校验路径边界、拒绝符号链接/重解析点/特殊文件（POSIX 使用 `O_NONBLOCK|O_NOFOLLOW|fstat S_ISREG`，Windows 使用标准 `os.lstat`/`open`/`fstat`；未引入 POSIX `dir_fd`/root inode 冻结或 Windows `ctypes`/Win32 API），每项结束立即关闭句柄并释放图片数据；错误摘要安全具体且不含本机绝对路径 |
| **P08** | **S06** | 已完成 | `ainotepro/services/text/_protocol.py` 改为 `_iter_lines` 片段列表在完整行拼接，消除长行 O(L²) 扫描拼接；经隔离本地 HTTP 服务实验验证（见 §3），`slow_nonchunked` 下 `chunk_size>=64` 会因 `urllib3` 缓冲引发事件延迟，因此按 SPEC §3.6 回退准则在 `openai_text.py` 与 `ollama_text.py` 保留 `iter_content(chunk_size=1)` |
| **P09** | **S07** | 已完成 | `ainotepro/core/advanced_batch.py` 在 `batch_size > 1` 且 `json_schema_enabled` 时仅调用 `compile_schema_batch_prompt`，彻底消除多余 `compile_batch_prompt` 调用 |
| **P10** | **S08** | 已完成 | `OpenAITextProvider` 与 `OllamaTextProvider` 在实例上维护纯内存 `_non_stream_keys`，键为 `(endpoint_url, model, protocol_kind, vision, has_json_schema)`；仅在严格白名单 `stream-unsupported` 且非流式重发成功后写入，同批后续同形态请求直发 `stream=False` 且不复用旧 `_fallback_from`；负例（400/401/超时/断流/`schema-unsupported`/重发失败）不写入 |
| **P11** | — | 暂缓 | 保持顶层 `requests.post` 调用形态，不引入 `requests.Session` 连接池，不在终止事件后等待 EOF |
| **P12** | **S09** | 已完成 | `_refresh_models` 与 `_test_model` 复用 `AsyncTask` 后台执行，冻结请求配置与身份并覆盖正常成功、正常失败、`task.start()` 失败与主动失效（Provider/Endpoint/Model 变更及窗口关闭）四条收尾路径；集中四类 `*_active` 与 `_advanced_closing` 判断至 `_set_provider_controls_busy(False)` 入口并修正 Schema probe 失效置位顺序 |
| **P13** | **S04** | 已完成 | 新增 `ConfigManager.get_text_setting` 标量只读访问，拆分 `TextTab._form_provider_config` 与 `_current_provider_config`，消除 `TextTab.__init__`、`_save_current_provider_config`、`_model_selection_changed`、`_populate_provider_cfg`、`_json_schema_toggled` 等路径的重复 `schema_model_state()` 读盘与全量 `get_all()` 深拷贝；保留全部 CAS/校验/原子写保护 |

## 3. P07 / P08 本地实测实验结果

### 3.1 P07 代表性合成图片实验（100 张 × 1 MiB 合成 PNG，macOS Python 3.13 + offscreen PyQt6）

| 实现方式 | 主线程启动准备耗时 (ms) | 总执行耗时 (ms) | `tracemalloc` 峰值 (MiB) | 进程峰值 RSS (MiB) |
|---|---:|---:|---:|---:|
| 旧方案：主线程预读取+全批 Base64 编码 | `128.17` | — | `136.60` | `296.00` |
| 新方案：主线程静态准备 + `GenerationWorker` 逐项按需读取 | `14.62` | `151.75` | `3.99` | `154.00` |

### 3.2 P08 隔离本地模拟 HTTP 服务分块实验（real `requests.post(stream=True)` + `parse_sse`）

| 载荷形态 | `chunk_size` | CPU (ms) | Wall (ms) | 首事件延迟 (ms) | 相邻事件 P95 (ms) | 相邻事件 Max (ms) | 发送→解析滞后 Max (ms) | 输出一致性 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `slow_chunked` (15×25ms) | `1` | `5.95` | `488.54` | `1.85` | `35.18` | `35.18` | `0.45` | True |
| `slow_chunked` (15×25ms) | `64` | `7.21` | `488.21` | `5.59` | `35.19` | `35.18` | `0.55` | True |
| `slow_chunked` (15×25ms) | `256` | `6.89` | `502.59` | `5.53` | `35.25` | `35.23` | `0.52` | True |
| `slow_chunked` (15×25ms) | `1024` | `7.03` | `492.17` | `5.51` | `35.17` | `35.16` | `0.52` | True |
| `slow_chunked` (15×25ms) | `4096` | `7.40` | `483.96` | `5.35` | `35.11` | `35.11` | `0.52` | True |
| `slow_nonchunked` (15×25ms) | `1` | `21.32` | `489.01` | `6.59` | `35.14` | `35.14` | `1.53` | True |
| `slow_nonchunked` (15×25ms) | `64` | `7.56` | `462.29` | `40.32` | `35.12` | `35.09` | `35.19` | True |
| `slow_nonchunked` (15×25ms) | `256` | `6.83` | `486.45` | `102.97` | `136.84` | `131.93` | `132.17` | True |
| `slow_nonchunked` (15×25ms) | `1024` | `6.31` | `479.67` | `415.45` | `73.52` | `63.93` | `410.37` | True |
| `slow_nonchunked` (15×25ms) | `4096` | `6.08` | `493.73` | `493.48` | `0.06` | `0.06` | `488.46` | True |
| `high_freq` (1000 events) | `1` | `153.40` | `154.67` | `3.31` | `0.16` | `0.18` | `0.00` | True |
| `high_freq` (1000 events) | `64` | `5.72` | `6.63` | `2.49` | `0.01` | `0.01` | `0.00` | True |
| `high_freq` (1000 events) | `256` | `3.50` | `4.22` | `2.27` | `0.00` | `0.01` | `0.00` | True |
| `high_freq` (1000 events) | `1024` | `2.95` | `3.59` | `2.18` | `0.00` | `0.01` | `0.00` | True |
| `high_freq` (1000 events) | `4096` | `2.75` | `3.41` | `2.15` | `0.00` | `0.01` | `0.00` | True |
| `long_line_500k` (500 KB) | `1` | `1046.55` | `1047.51` | `1047.05` | `0.75` | `0.42` | `0.00` | True |
| `long_line_500k` (500 KB) | `64` | `19.43` | `20.01` | `19.69` | `0.57` | `0.31` | `0.00` | True |
| `long_line_500k` (500 KB) | `256` | `6.91` | `7.25` | `6.94` | `0.55` | `0.30` | `0.00` | True |
| `long_line_500k` (500 KB) | `1024` | `3.67` | `4.12` | `3.81` | `0.55` | `0.30` | `0.00` | True |
| `long_line_500k` (500 KB) | `4096` | `2.58` | `3.02` | `2.71` | `0.55` | `0.30` | `0.00` | True |

**`_protocol.py` `_iter_lines` 片段列表 vs 旧 `buffer +=` 实测（50/100/500 KB 长行，纯解析）**：

| 载荷 | 旧 `buffer +=` (ms) | 新 `_iter_lines` (ms) | 倍率 |
|---|---:|---:|---:|
| 50 KB / 1B chunks | `25.32` | `5.41` | 4.7× |
| 100 KB / 1B chunks | `87.13` | `10.96` | 7.9× |
| 500 KB / 1B chunks | `2032.05` | `56.66` | 35.9× |
| 500 KB / 64B chunks | `33.29` | `1.42` | 23.4× |
| 500 KB / 256B chunks | `8.65` | `0.60` | 14.4× |

**P08 选型结论**：在 `slow_nonchunked` 载荷下，`chunk_size>=64` 会因 `urllib3.HTTPResponse.read(chunk_size)` 等满缓冲区才返回而带来 `35ms–488ms` 实时事件滞后；因此依据 SPEC §3.6 可回退条款，**保留 `iter_content(chunk_size=1)`**，并保留 `_protocol.py` `_iter_lines` 的 O(L) 片段列表优化。

## 4. V01–V10 本地自测汇总（按测试层次严格区分）

1. **全量 Anki + PyQt6 + Requests 隔离自动化测试**（`PYTHONPATH=/Applications/Anki.app/Contents/Resources/app_packages QT_QPA_PLATFORM=offscreen python3.13 -m unittest discover -b -s tests -p "test_*.py" -v`）：
   - 运行 **388** 个测试：**386 通过、0 失败、0 错误、2 跳过**（全发现过程中 `RealQtAndAnkiCollectionTests` 因前序 `requests` 替身跳过）。
2. **独立真 Anki 临时 Profile + Real Qt / Real Local HTTP 集成补测**（`tests/test_audio_studio_ui_and_batch.py` 与 `tests/test_issue7_performance_and_simplification.py` 于同一 Python 3.13 Anki/Qt 环境单独运行）：
   - `test_audio_studio_ui_and_batch.py`：`RealQtAndAnkiCollectionTests` **2/2 通过**（9 个 headless 替身测试跳过）。
   - `test_issue7_performance_and_simplification.py`：含真实临时 `anki.collection.Collection` Profile 的 V01 Replace/Undo、`QApplication` real PyQt6 + 真实本地 HTTP 的 V02/V04/V05(含 POSIX FIFO 非阻塞)/V06/V07/V08/V09 共 **14/14 活动测试通过**（3 个仅限 headless `tts_tab` 替身时钟注入的测试跳过）。
3. **无头替身环境测试**（`python3 -m unittest tests/test_issue7_performance_and_simplification.py tests/test_audio_studio_ui_and_batch.py tests/test_local_gradio_transport.py -b -v`）：
   - 运行 **45** 个测试：**34 通过、0 失败、0 错误、11 跳过**（覆盖全部 headless D01/D02/P01、V03 Edge 时钟与取消注入、`StudioAudioUIAndBatchTests` 及 `LocalGradioTransportTests`）。
4. **语法字节码校验**：`python3 -m compileall -q __init__.py ainotepro` 退出码 `0`。

### `NOT_VERIFIED` 边界（明确未验证范围）

- **真实 Windows 与 Linux 平台运行**（含 Windows `os.lstat` 重解析点检查与路径边缘情况、Linux 桌面 Qt）：**`NOT_VERIFIED`**。
- **真实外部在线 LLM API、真实 Edge-TTS 服务与真实 UtterFolio Lite / Studio 桌面端联合压测**：**`NOT_VERIFIED`**。
- **用户本地桌面 Anki 实际 UI 交互操作与最终验收**：**`NOT_VERIFIED`**（待审计把关后由用户在本地 Anki 实机验证）。

## 5. 用户本地 Anki 实机测试指南

1. 确认 Anki 已加载当前 `feat/utterfolio-studio-audio-integration` 分支目录（或通过 symlink 指向 `/Volumes/MacM2Data/Code/ernestyu/AINotePro`），关闭任何独立启动的旧版窗口并重启 Anki（确保 `audio_provenance.py` 已被清理且无旧 `.pyc` 残留）。
2. **V01 Audio Replace（D01/D02）**：准备含手工 `[sound:manual.mp3]` 与无音频的笔记，分别在取消/勾选 `Replace existing audio`（单卡与多卡）下测试 Edge/Kokoro/Breeze：确认单卡勾选 Replace 也会弹出全源音频替换提醒、原正文/HTML/空白保留且 `manual.mp3` 未被删除、单步 `Ctrl/Cmd+Z` Undo 正常恢复。
3. **V03 Edge-TTS 冷却**：选 10+ 张仅空文本或已有音频（不勾 Replace）的笔记运行 Edge-TTS，观察几乎瞬时完成（无 500ms/项延迟）；再选 5 张需合成文本中途点 Cancel，确认立即或本条结束后快速停止无额外尾部延迟。
4. **V04 Debug 冻结（D03）**：在 Tools → Add-ons → AINotePro → Config 将 `debug_logging` 设为 `false`，开始批处理中途改为 `true`，核对当前批终端不打印详细 `request-body`、下一批生效。
5. **V05 OCR 按需读图（P07/D06）**：用含 `<img src=sample.png>`（无引号且含字母 `s`）、有效本地图片、缺失图片与 `https://` 远程图片的多张笔记跑 Easy OCR，确认缺失/远程项报安全具体错误且其余正常项成功写入，中途点 Cancel 不继续读后续图片。
6. **V09 异步 Refresh / Check（P12）**：对慢速本地服务点击 Refresh 或 Check，确认弹出/控件禁用期间窗口可拖动关闭、取消切换 Endpoint 后控件立即恢复且不会误解锁另一正在运行的生成批。

## 6. 首轮独立代码审计局部整改记录（F01–F06）

基于被审计提交 `10c3f7855ae93b32e60b57f5952fa77f446548ec`，针对独立代码审计报告（`FAIL — LOCAL CORRECTIONS REQUIRED`）完成以下局部整改（状态保持 `PENDING IMPLEMENTATION AUDIT`）：

| 整改项 | 修复位置 | 修复摘要 |
|---|---|---|
| **F01** (P07 异常脱敏) | `ainotepro/ui/text_tab.py` `GenerationWorker.run()` | 本地图片加载失败直接在 OCR 分支结算 `[Error] <safe_summary>` 并跳过 Provider 与 Schema 解析；删除 `elif ocr and getattr(exc, "category", None) is None and str(exc):` 泛化输出分支，未分类普通 OCR 异常统一回退固定安全提示 `"[Error] Generation failed; see terminal diagnostics."` |
| **F02** (P07 路径与非普通文件边界) | `ainotepro/ui/text_tab.py` `_extract_image_reference()`、`_load_local_image()` | 对 `unquote()` 解码后的 `path`/`src` 及 `_load_local_image` 输入补全全量控制字符（`ord < 32` 或 `== 127`）与 UNC / Windows 设备命名空间拦截；在 `_load_local_image` 取得 `os.lstat` 后、`os.open`/`open` 调用前通过 `stat.S_ISREG(st_leaf.st_mode)` 拒绝目录、FIFO、socket 等静态非普通文件；保持 D06 方案 A（无 `dir_fd`、root inode 冻结或 Windows `ctypes`） |
| **F03** (P12 控件所有权) | `ainotepro/ui/text_tab.py` `_model_selection_changed()`、`_populate_provider_cfg()`、`_endpoint_edited()`、`_apply_provider_capabilities()`、`on_generate_text()` | 删除三处配置变更函数直接调用 `json_schema_checkbox.setEnabled(True)` 绕过统一入口的路径；在 `_apply_provider_capabilities()` 中检查窗口关闭与四类活跃标志，忙/关闭期间不误解禁 `reasoning_combo` 与 `refresh_button`；移除 `on_generate_text()` 重复 `_provider_action_active` 检查 |
| **F04** (P12 成功回调顺序) | `ainotepro/ui/text_tab.py` `_refresh_models::okay()`、`_test_model::okay()` | 严格按 SPEC §3.9.4 路径 A 在校验 `serial`/关闭并清除 `_provider_action_active`/`gate`/`task` 后**立即**调用 `_set_provider_controls_busy(False)`，再执行列表更新、空列表弹窗和配置保存 |
| **F05** (P13 重复 Schema 状态读取) | `ainotepro/ui/text_tab.py` `_save_current_provider_config()`、`_model_selection_changed()`、`on_generate_text()` | 通过 `_model_selection_changed(_out_config=...)` 与 `_last_saved_endpoint_text` 在单次 Easy Generate 内复用同调用权威 `schema_model_state`（Model/Endpoint 无变化时仅读 **1** 次，未保存的 Endpoint 变化后补查最新失效状态），不引入跨操作缓存并兼容 AST 提取单测 |
| **F06** (文档一致性) | `docs/specs/2026-12-09-batch-performance-and-simplification-SPEC.md`、`docs/ARCHITECTURE.md`、本报告 | 对齐 SPEC §0/§1.1/§5 统一基线 `5df82169`、SPEC 基线 `751fd8e5`、授权历史与 `PENDING IMPLEMENTATION AUDIT` 状态；在 `ARCHITECTURE.md` 恢复 Issue #4 历史验收与 2026-12-03 日志范围并与 Issue #7 明确隔离 |

### 整改后本地测试核查结果

- **定向 Anki/PyQt6 + Requests 套件**（`PYTHONPATH=/Applications/Anki.app/Contents/Resources/app_packages QT_QPA_PLATFORM=offscreen python3.13 -m unittest tests/test_issue7_performance_and_simplification.py tests/test_advanced_qt_controls.py tests/test_text_provider_minimal.py tests/test_issue4_regressions.py tests/test_batch_note_types.py -b -v`）：运行 **154** 个测试，**151 通过、0 失败、0 错误、3 跳过**（跳过仅限 headless `tts_tab` 替身的 V01/V03 注入测试）。
- **全量发现测试**（`PYTHONPATH=/Applications/Anki.app/Contents/Resources/app_packages QT_QPA_PLATFORM=offscreen python3.13 -m unittest discover -b -s tests -p "test_*.py" -v`）：运行 **389** 个测试，**387 通过、0 失败、0 错误、2 跳过**（多模块同进程顺序导致的 `RealQtAndAnkiCollectionTests` 跳过）。
- **独立真 Anki + Real Qt 音频测试**（`PYTHONPATH=/Applications/Anki.app/Contents/Resources/app_packages QT_QPA_PLATFORM=offscreen python3.13 -m unittest tests/test_audio_studio_ui_and_batch.py -b -v`）：运行 **11** 个测试，**2/2** `RealQtAndAnkiCollectionTests` 通过，0 失败，9 个 headless 替身测试跳过。
- **无头 `python3` 套件**（`python3 -m unittest tests/test_issue7_performance_and_simplification.py tests/test_audio_studio_ui_and_batch.py tests/test_local_gradio_transport.py -b -v`）：运行 **46** 个测试，**34 通过、0 失败、0 错误、12 跳过**（执行全部 V01/V03 headless `tts_tab` 替身测试，无 PyQt6/Anki/`requests` 依赖环境按条件跳过其余 12 项）。
- **字节码编译校验**（`python3 -m compileall -q __init__.py ainotepro tests`）：退出码 `0`。
- 真实 Windows/Linux、真实外部服务及本地桌面 Anki 实机最终验收仍保持 **`NOT_VERIFIED`**。

## 7. 第二轮技术复审局部整改记录（F05-R1 / F05-R2）

基于 `252bd8e5e0eae816a1cdbd2c673ab99c91010dcd`，针对第二轮技术复审仅余的 F05-R1 / F05-R2 完成如下局部整改（状态保持 `PENDING IMPLEMENTATION AUDIT`）：

- **代码调整**（`ainotepro/ui/text_tab.py`）：
  - 在 `_model_selection_changed(*_, _out_config=None)` 中调整执行顺序为：**收集当前表单配置 → 执行 `_save_current_provider_config()` 写盘 → 读取一次最新权威 `schema_model_state()` → 同步 UI 并填充 `_out_config`**；若处于 `_loading_provider` 且调用方请求 `_out_config` 则返回 `False` 防止读取未就绪配置。
  - 删除 `_last_saved_endpoint_text` 及其在 `_save_current_provider_config()`、`_populate_provider_cfg()` 中的维护和二次 `schema_model_state()` 判断逻辑，不新增配置缓存、版本协议、CAS 或事务框架。
- **专项测试强化**（`tests/test_issue7_performance_and_simplification.py`）：
  - `V04DebugFreezeAndConfigTrimTests.test_p06_batch_freeze_and_p13_config_read_counts` 直接拦截 `requests.post` 请求体并校验真实 `TextTab.on_generate_text()` 行为：已验证 Schema 且无变化时仅读 **1** 次 `schema_model_state()` 并发送 `response_format`；外部另一 `ConfigManager` 实例改写 Endpoint 或本地未保存编辑 Endpoint 后均仅读 **1** 次且不发送失效 `response_format`；模型切换仅读 **1** 次；`schema_model_state` 或 `set_provider_config` 失败时发出 **0** 次 HTTP 请求。
- **第二轮整改后受影响路径定向回归结果**：
  - `PYTHONPATH=/Applications/Anki.app/Contents/Resources/app_packages QT_QPA_PLATFORM=offscreen python3.13 -m unittest tests/test_issue7_performance_and_simplification.py tests/test_advanced_qt_controls.py tests/test_text_provider_minimal.py tests/test_issue4_regressions.py tests/test_batch_note_types.py tests/test_main_dialog_close.py -b -v`：运行 **158** 个测试，**155 通过、0 失败、0 错误、3 跳过**（仅跳过 headless `tts_tab` 替身专用的 V01/V03 注入测试）。
  - `python3 -m compileall -q __init__.py ainotepro tests`：退出码 `0`。
- 真实 Windows/Linux、真实远端服务及本地桌面 Anki 实机最终验收仍保持 **`NOT_VERIFIED`**。

## 8. 开发后架构把关局部整改记录（B01-IMP）

基于 `df6fdd3da99de56af19cea4bce093e1104c81c1c`，完成架构把关提出的唯一阻塞项 **B01-IMP** 整改（状态继续保持 `PENDING IMPLEMENTATION AUDIT`）：

### B01-IMP-A — 删除生产代码中的测试替身兼容分支（`ainotepro/ui/text_tab.py`）

1. 在 `TextTab.__init__()` 显式初始化 `self._schema_probe_active = False` 与 `self._frozen_ocr_media_root: Optional[str] = None`，消除相关后续读取的缺省保护必要。
2. 删除本轮新增且仅服务不完整 AST 测试对象的内部方法/属性存在性判断与回退路径：
   - `_save_current_provider_config()`：直接调用 `self._form_provider_config(provider_key=pv)`。
   - `_model_selection_changed()`：删除 `form_fn`/`save_fn`/`if form_cfg is None` 及属性 `getattr(..., 0/False)` 兼容，直接按 **F05-R1/F05-R2 顺序**执行 `form_cfg = self._form_provider_config()` → `if not self._save_current_provider_config(): return False` → 一次 `self.cfg.schema_model_state(...)`，未恢复 `_last_saved_endpoint_text`。
   - `_json_schema_toggled()`（含 `okay()` 与异常处理）：直接调用 `self._form_provider_config()`、访问 `self._provider_action_active` 及 `self.cfg.read_debug_logging()`。
   - `_populate_provider_cfg()`、`_endpoint_edited()`：直接访问 `self._schema_probe_active`、`self._schema_check_serial`，直接调用 `self._invalidate_provider_action()` 与 `self._form_provider_config(pv)`。
   - `_apply_provider_capabilities()`、`_set_provider_controls_busy()`：将五项已初始化布尔状态检查直接写作直接属性布尔表达式，删除 `getattr` 循环。
   - `_refresh_models()`、`_test_model()`：直接访问 `self._advanced_closing`/`_generation_active`/`_advanced_active`/`_schema_probe_active`/`_provider_action_active`/`_provider_action_serial`/`_loading_provider`，直接调用 `self._form_provider_config()`、`self._set_provider_controls_busy(...)`、`self.cfg.read_debug_logging()`。
   - `on_generate_text()`：删除 `if callable(getattr(self, "_form_provider_config", None)): ... else: ...` 双分支与 `read_debug` 回退，统一走 `request_cfg = {}; self._model_selection_changed(_out_config=request_cfg)` 与 `self.cfg.read_debug_logging()`。
   - `_start_advanced_generation()`、`_abandon_advanced_task()`、`_extract_image_reference()`：分别直接访问 `self._provider_action_active` / `self.cfg.read_debug_logging()`、`self._invalidate_provider_action()` 与 `self._frozen_ocr_media_root`。
3. 保留的既有/真实防御性判断及生产依据：`os`/`stat` 跨平台属性检查（POSIX vs Windows）、`Exception` 安全摘要字段读取（`category`/`safe_summary`）、`Qt`/`gui_hooks` 与懒创建对话框控件检查（如 `json_schema_checkbox`、窗口按钮、`_generation_gate`、`_schema_probe_gate`、`_advanced_progress`）、外部 `mw.col.media.dir` 接口边界以及既有 `self._schema_config_unavailable`。

### B01-IMP-B — 删除冗余状态 `_provider_action_task`

- 全仓删除 `self._provider_action_task` 的初始化、赋值与清空（`TextTab.__init__`、`_invalidate_provider_action`、`_refresh_models`、`_test_model`）；worker 引用生命周期继续完全由 `_PROVIDER_ACTION_WORKERS` 与 `AsyncTask.finished` 管理，请求隔离与门禁继续由 `_provider_action_serial`、`_provider_action_gate` 与 `_provider_action_active` 承担。

### 测试侧同步与 B01-IMP 回归验证结果

- 补齐 AST 提取测试对象的标准 `TextTab` 内部属性/方法契约，未减弱任何断言或增加 skip/xfail：
  - `tests/test_batch_note_types.py`：兼容 `self._model_selection_changed(_out_config=...)` 调用形式。
  - `tests/test_text_provider_minimal.py`（3 处）与 `tests/test_advanced_qt_controls.py`（12 处）：在 AST 提取桩上补全 `_form_provider_config`、`_invalidate_provider_action`、`cfg.read_debug_logging` 及五项控件忙/关闭标志，真实对齐生产接口。
  - `tests/test_issue7_performance_and_simplification.py`：`V09AsyncRefreshAndCheckTests` 增加断言验证无 `_provider_action_task` 属性，且在途期间 `_PROVIDER_ACTION_WORKERS` 持有 worker 并在结束后清理为空。
- **T04 定向及必要回归套件**（`PYTHONPATH=/Applications/Anki.app/Contents/Resources/app_packages QT_QPA_PLATFORM=offscreen python3.13 -m unittest tests/test_issue7_performance_and_simplification.py tests/test_advanced_qt_controls.py tests/test_text_provider_minimal.py tests/test_issue4_regressions.py tests/test_batch_note_types.py tests/test_main_dialog_close.py -b -v`）：运行 **158** 个测试，**155 通过、0 失败、0 错误、3 跳过**（仅跳过 headless `tts_tab` 替身专用 V01/V03 注入测试）。
- **全量发现复核**（`PYTHONPATH=/Applications/Anki.app/Contents/Resources/app_packages QT_QPA_PLATFORM=offscreen python3.13 -m unittest discover -b -s tests -p "test_*.py" -v`）：运行 **389** 个测试，**387 通过、0 失败、0 错误、2 跳过**（同进程多模块顺序下的 `RealQtAndAnkiCollectionTests` 跳过）。
- **无头 `python3` 补跑**（`python3 -m unittest tests/test_issue7_performance_and_simplification.py tests/test_batch_note_types.py tests/test_advanced_ui_state.py tests/test_main_dialog_close.py -b -v`）：运行 **44** 个测试，**34 通过、0 失败、0 错误、10 跳过**（3 项 V01/V03 headless stub 测试均在此通过）。
- **字节码编译校验**（`python3 -m compileall -q __init__.py ainotepro tests`）：退出码 `0`。
- 真实 Windows/Linux、真实外部远端服务及本地桌面 Anki 实机最终验收仍保持 **`NOT_VERIFIED`**。
