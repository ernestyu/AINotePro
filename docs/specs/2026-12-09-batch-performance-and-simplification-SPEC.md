# AINotePro — Audio / Text 批处理性能与机制精简候选 SPEC（Issue #7）

- **日期**：2026-12-09（第四版，开发及本地自测已完成，待代码审计）
- **状态**：**PENDING IMPLEMENTATION AUDIT**（已完成 S01–S09 全部开发与 V01–V10 本地自动化自测及 P07/P08 实验，实际统一实施基线 `5df82169c3aac1f35d89c7f29fe6afe28910f1be`，原 Studio 功能基线 `8efad687c6177c01e82fd12524f878b79623a9ac`，正式批准 SPEC Commit `751fd8e5731ce4755f5beb629471a264cc51f0d0`，唯一开发分支 `feat/utterfolio-studio-audio-integration`；实施证据与 `NOT_VERIFIED` 边界见 [Issue #7 实现记录](../reports/2026-12-09-issue-7-implementation-record.md)；**等待独立代码技术审计、开发后架构把关与用户最终验收，严禁提前标记 `ACCEPTED` 或擅自合入 `main`/发布**）。
- **设计来源与范围决定**：[Issue #7](https://github.com/ernestyu/AINotePro/issues/7)（用户已确认范围及安全模型决定 D01–D06，2026-12-09）；独立复核参考用户提供的 `ISSUE-7-AUDIT-REPORT.md`（未提交远程仓库，其中所有耗时、内存与收益比例均为静态推断/估算，保持 `NOT_VERIFIED`）。
- **遵循治理规则**：`AGENTS.md`、`agents/design-audit.md`、`agents/architecture-review.md`、`agents/development.md`、`docs/DEVELOPMENT-WORKFLOW.md`。

---

## 2026-12-10 发布状态补记

用户已手动将最终功能提交 `a41af96f16d1f8d872c63f399271db80dcd7339a` 快进合入 main，随后运行发布脚本，GitHub [v1.4.0](https://github.com/ernestyu/AINotePro/releases/tag/v1.4.0) 已发布，源码版本提交 `104af9016a64512d476985d27f738f3d35d2d609`。原开发及 SPEC 分支已清理；本文件中的分支、基线与原裁决均为历史实施记录。本补记仅同步已发生的合并及发布事实，不将发布视作独立审计 PASS 或补造用户实机验收证据，原 `NOT_VERIFIED` 范围继续保留。现行用户文档及升级说明见 README 与 v1.4.0 changelog。

## 0. 代码基线与分支对齐边界

| 基线类型 | 分支 / 引用 | 固定 Commit | 说明 |
|---|---|---|---|
| **仓库历史 `main` 基线** | `origin/main` | `0a03fdbe38fc6ee841992e17480146b2fcfba2f3` | 当前已合入 `main` 的代码基线（未包含 Studio 音频集成与 Issue #7 变更） |
| **Issue #7 源码证据参考基线** | `feat/utterfolio-studio-audio-integration`（原 PR #6） | `8efad687c6177c01e82fd12524f878b79623a9ac` | 创建与核查 Issue #7 时的原 Studio 功能提交；PR #6 已关闭未合入 `main`，历史提交完整保留 |
| **正式批准 SPEC 基线** | `feat/utterfolio-studio-audio-integration` | `751fd8e5731ce4755f5beb629471a264cc51f0d0` | 第四版获准技术合同（P07/D06/V05 增量技术复核 PASS，最终架构把关 `ARCHITECTURE PASS`） |
| **实际统一实施基线（已锁定）** | `feat/utterfolio-studio-audio-integration` | `5df82169c3aac1f35d89c7f29fe6afe28910f1be` | 用户完成原 Studio 功能代码与正式 SPEC 整合后正式批准开发的统一起点（相对 `8efad687` 仅新增本 SPEC 文档） |

**基线差异边界（静态核实 `0a03fdbe..8efad687` 与统一基线 `5df82169`）**：
- **Text 受影响路径**（`openai_text.py`、`ollama_text.py`、`_protocol.py`、`_diagnostics.py`、`advanced_batch.py` 及 `text_tab.py` 的全部 P06/P07/P08/P09/P10/P12/P13 路径）：在 `origin/main` 与 `8efad687` 间实质一致（`text_tab.py` 仅差 Library v2 导入导出提示文案）。
- **Audio 受影响路径**（P01/P02/P03 涉及 `tts_tab.py`、`kokoro_gradio.py`、`audio_provenance.py`）：`8efad687` 引入了 Breeze/Studio、共用 `_gradio_transport.py`、Collection 身份（F10）与提交阶段分类（F12）。本 SPEC 按统一实施基线 `5df82169` 定义并落实完整的 Audio 边界（保留 F10/F12 及 Breeze B02 对齐），并在实施交付中补充跨基线回归核查证据（见实现记录）。

---

## 1. 获准范围、排除项与非目标（D01–D06）

### 1.1 用户已确认的产品范围决定

| 决策 | 用户已批准内容 | 授权与当前状态 |
|---|---|---|
| **D01** | Audio Replace 移除目标字段中全部匹配的旧 `[sound:...]` 引用，在字段末尾追加一个新引用；其余文字、HTML 与原有空白保持不变，不主动删除旧媒体文件 | 已批准并获准于 `5df82169` 实施；`PENDING IMPLEMENTATION AUDIT` |
| **D02** | 勾选 Replace 后通过现有生成前确认框明确提醒：所有来源的音频（包括真人录音）均可能被替换（单卡同样适用）；不新增独立弹窗机制 | 已批准并获准于 `5df82169` 实施；`PENDING IMPLEMENTATION AUDIT` |
| **D03** | Text Debug Logging 开关从下一批次生效；每批/独立操作开始时读取一次最新权威值 | 已批准并获准于 `5df82169` 实施；`PENDING IMPLEMENTATION AUDIT` |
| **D04** | OCR 处理当前卡片时按需读取当前图片文件内容；文件删除、路径非法或读取失败则该项失败并显示安全具体原因 | 已批准并获准于 `5df82169` 实施；`PENDING IMPLEMENTATION AUDIT` |
| **D05** | 纳入 **P01、P02、P03、P06、P07、P08、P09、P10、P12、P13** 共 10 项；**P04、P05 不做**，**P11 暂缓** | 已批准并获准于 `5df82169` 实施；`PENDING IMPLEMENTATION AUDIT` |
| **D06** | 原裁决批准方案 A：保留必要的 OCR 路径及媒体安全检查，接受针对同用户并发进程主动路径替换攻击的残余 TOCTOU 风险，删除加强型 POSIX/Windows 路径竞争防御协议；其余九项保持不变（SPEC 阶段暂不授权，后随第四版门禁通过获准实施） | 安全模型已批准并获准于 `5df82169` 实施；`PENDING IMPLEMENTATION AUDIT` |

### 1.2 明确排除项（不做 / 暂缓）

| 编号 | 处置 | 保留现状与边界 |
|---|---|---|
| **P04** | **不做** | Easy Text 与 Audio 均保留现有 `validate_batch_note_types` 全选预检及各自读取顺序；不借 P04 扩大范围改动 Easy 模态确认框后的 Collection 逻辑或引入全批 Note 缓存 |
| **P05** | **不做** | Audio 严格保留现行 F12 正常 `update_note()` 后在冻结原 Collection 上重读确认字段的合同 |
| **P11** | **暂缓** | 不引入 `requests.Session` 批内连接池、不为连接复用额外 drain SSE/NDJSON 尾部、保持顶层 `requests.post` 调用形态、不引入新网络 SDK（允许为已批准的 P06/P08/P10 等变更更新必要的测试断言） |

### 1.3 架构红线（禁止事项）

禁止在本轮引入以下任何一项：SQLite 或替代 Audio 来源索引/缓存、通用配置或网络缓存框架、全局 Text/Audio 异步调度器、线程池或并行 LLM/TTS 并发请求、跨媒体与 Collection 事务、通用跨平台文件安全框架、第三方依赖、媒体监控、文件身份缓存、POSIX `dir_fd` 逐级打开或根目录 inode 冻结协议、Windows `ctypes`/Win32 原生文件访问流程、修改 UtterFolio Studio/Lite 服务端、主动创建/修改/触发 GitHub Actions、操作真实 Anki 用户数据、借本 SPEC 修改 PR #6 或提前发布。

---

## 2. 被替换的旧合同清单

本 SPEC 经审计把关并获用户实施授权后，**仅替换下表明确列出的历史合同**；表中未列出的全部既有合同（含 F10 Collection 身份、F12 写后重读确认与 `commit_unverified`、单步 Undo、Advanced `CollectionOp` 与快照比对、JSON Schema 探针与 Endpoint 失效、Library v2 与迁移备份、Studio B01/B02/D02–D04 等）**继续有效**。

| 编号 | 被替换的历史合同来源 | 原合同内容 | 本 SPEC 替换后的新合同 |
|---|---|---|---|
| **P01** | `docs/specs/audio-v2-kokoro-profiles-implementation-spec.md`（§13.5–13.6 等）；`docs/specs/2026-12-08-utterfolio-studio-audio-integration-SPEC.md`（§7.3、§7.5、§7.6、T07/T07f） | 维护 `user_files/audio_provenance_v1.json` 索引与 SHA256 归属校验；Replace 仅替换 managed audio；存在 `generated_unmanaged` 结果分类 | 删除 `audio_provenance.py` 及全部运行时索引读写/哈希/查询与 `generated_unmanaged` 分类；Replace 不区分音频来源（D01/D02）；已确认持久化但 Undo 异常或 Collection 失效仍计 `success` 并停批提示人工核查 |
| **P02** | `docs/specs/audio-v2-kokoro-profiles-implementation-spec.md`；`docs/specs/2026-12-08-utterfolio-studio-audio-integration-SPEC.md`（§7.1、§7.2、T02/T02b/T02e） | Kokoro 校验并解析 `/synthesize` 第二个 Download 输出，URL 不同时第二次下载并比对 SHA256 | Kokoro 对齐 Breeze B02：保留三返回协议形状检查（第二输出位置必须存在），但完全忽略第二输出的内容，仅解析、下载并验证第一个 Audio 输出 |
| **P03** | `ainotepro/ui/tts_tab.py` 现行 `_advance` 实现 | Edge-TTS 在所有推进路径（含本地 skip/校验失败、取消收尾、最后一项完成）均固定等待 500ms | 仅在两次真实 Edge 远端请求之间保留 ≥500ms 既有冷却；未发请求的本地分支、取消后收尾与最后一项结束零额外冷却等待；冷却等待期间取消及时结算并结束批次 |
| **P06** | `docs/specs/2026-12-02-text-streaming-cancel-json-schema-diagnostics-SPEC.md`；`docs/ARCHITECTURE.md`（Text 请求、协议与诊断） | 每次实际 HTTP 尝试均重读磁盘 `user_config.json` 以支持批次运行中热切换 Debug Logging | 每批次及独立 Check/Schema probe 开始时读取一次权威磁盘布尔值并冻结至本批结束（D03）；未提供显式冻结键的直接 Provider 调用继续读取最新磁盘值 |
| **P07** | `docs/specs/2026-12-02-text-streaming-cancel-json-schema-diagnostics-SPEC.md`（§4.2）现行实现（以及本 SPEC 前版加强型路径竞争防御草案） | OCR 在 Qt 主线程启动前一次性读取并 Base64 编码全部选中笔记的本地图片（前版草案曾引入 POSIX `dir_fd`/inode 冻结与 Windows Win32 `ctypes` 专项防 TOCTOU 协议） | 按 D04/D06（方案 A）：主线程仅做静态 `<img src>` 解析与冻结媒体根目录路径；worker 逐项按需以标准 Python 文件机制读取、验证路径边界并释放资源；接受同用户并发进程主动路径替换攻击的残余 TOCTOU 风险；修正无引号 `src` 正则 `[^\\s>]` → `[^\s>]` |
| **P08** | `openai_text.py` / `ollama_text.py` 现行 `iter_content(chunk_size=1)` 与 `_protocol.py` `buffer += ...` 扫描 | 固定逐字节迭代并重复从头扫描 `buffer` | `_protocol.py` 改为片段列表在完整行拼接；`chunk_size` 由隔离实验决定，无合理收益或影响实时性时允许保留 `chunk_size=1` |
| **P12** | `text_tab.py` 现行 `_refresh_models` / `_test_model` 同步调用 | 点击 Refresh / Check 在 Qt 主线程同步阻塞执行网络请求 | 复用现有 `AsyncTask` 在后台执行，冻结配置与操作身份，完整覆盖四条收尾结算路径与控件所有权互斥 |

---

## 3. 逐项技术规格与最小修改范围

### 3.1 P01 — 删除 Audio Provenance，统一 Replace 合同（D01 / D02 / F01）

- **受影响文件**：
  - 删除 `ainotepro/core/audio_provenance.py`；
  - 修改 `ainotepro/ui/tts_tab.py`（移除 `owned_tag`/`record` 导入与调用、调整 `replace_check` 文案、`_confirm_write_risk`、`_next`、`_commit`）；
  - 清理/更新引用 `audio_provenance` 或 `generated_unmanaged` 的测试（如 `tests/test_audio_studio_ui_and_batch.py` 等）。
- **精确行为合同**：
  1. **彻底删除**：移除模块及所有运行时索引读写、旧/新媒体 SHA256 归属计算、来源查询与 `generated_unmanaged` 结果分类。不创建任何替代索引、内存缓存或数据库。磁盘上已存在的历史 `user_files/audio_provenance_v1.json` **不读取、不迁移、不自动删除**。
  2. **UI 文案与 D02 确认框**：
     - `self.replace_check` 文案去掉 `managed only`（改为 `"Replace existing audio"`）。
     - 在现有 `_confirm_write_risk(self, note_ids, src, dst)` 中，当 `self.replace_check.isChecked()` 为真时，向 `risks` 追加明确提醒（例如：`"Replace is enabled: all existing audio references in the destination field (including human recordings and other sources) will be replaced."`）。
     - **单卡同样适用**：即使 `len(note_ids) == 1` 且 `src != dst`，只要勾选了 Replace，`risks` 非空即弹出既有 `Confirm Audio` 确认框；未勾选 Replace 且单卡且 `src != dst` 保持原行为不弹窗。不新增独立对话框或二次确认流。
  3. **三个 TTS Provider 统一生成/跳过/替换规则**（`edge_tts`、`kokoro_gradio`、`breeze_gradio`）：
     - 目标字段无匹配 `SOUND_RE`（`r"\[sound:[^\]\r\n]+\]"`）：正常生成并追加；
     - 目标字段有匹配 `SOUND_RE` 且未勾选 Replace：跳过，计 `skipped_existing_audio`；
     - 目标字段有匹配 `SOUND_RE` 且勾选 Replace：不区分来源，允许生成并替换。
  4. **D01 目标字段内容构造（严格落实 F01）**：
     - 设 `tag = f"[sound:{filename}]"`：
     - **Replace 且原字段含 `SOUND_RE`**：先 `remainder = SOUND_RE.sub("", original)`，仅移除匹配的旧 `[sound:...]` 引用，完整保留其余文字、HTML 及全部原有空白；**严禁通过 `remainder.strip()` 分支删除剩余原始空白，不进行全局空白整理，不重构 HTML**：
       - 若 `remainder == ""`（严格空字符串，移除旧音频标签后不剩任何字符或空白）：`content = tag`；
       - 否则若 `remainder[-1].isspace()`：`content = remainder + tag`（直接衔接在原有末尾空白之后，完整保留原有空白）；
       - 否则：`content = remainder + " " + tag`（以单空格将紧邻正文与新 tag 分隔）。
     - **无旧音频的新增路径（无论是否勾选 Replace）**：**完全保留现行 `tts_tab.py:1762` 行为** `(original + " " + tag).strip()`，不借本轮修改无旧音频时的字段构造语义。
     - 不主动删除被替换的旧媒体文件（可能被其他笔记共享），交由 Anki 自身 Check Media 清理。
  5. **写前冲突检测与提交结果保护（保留 F10 / F12 / Undo / Cancel）**：
     - `_commit()` 写前继续在冻结原 Collection 上重读 `note = col.get_note(nid)`，验证 `src in note and dst in note and note[src] == raw and note[dst] == original`；不一致则计 `conflict_skipped` 且零写入。
     - 当 `not spec["replace"]` 且 `SOUND_RE.search(original)` 时保持防御性 `conflict_skipped`。
     - 保留 F12：`update_note()` 后继续在冻结原 Collection 上重读验证 `col.get_note(nid)[dst] == content`；不可验证或 Collection 失效计 `commit_unverified` 并停批；确认未持久化计 `failed_commit` 并停批。
     - **删除 `generated_unmanaged` 后的结果分类**：一旦重读确认 `confirmed_persisted = True`，即以 `record_once("success")` 记录成功（恰一次）。若随后 `merge(self._undo_id)` 失败或 Collection 失效，仍保持 `success` 计数不变、保留 `_stop_batch(...)` 停止后续笔记并提示人工核查 Undo 状态，**严禁漏计、重复计或改报 `failed_commit`**。外层 `except` 在 `confirmed_persisted` 为真且尚未计数时同样记 `success` 并停批。

---

### 3.2 P02 — Kokoro 对齐 Breeze 单 MP3 输出合同（F02）

- **受影响文件**：
  - `ainotepro/services/audio/kokoro_gradio.py`（`_read_outputs` 及移除无用 `import hashlib`）；
  - 更新对应单元测试（如 `tests/test_local_gradio_transport.py` 中原 Kokoro 双输出/T02e 断言）。
- **精确行为合同**：
  1. `KokoroGradioProvider._read_outputs(endpoint, result, deadline)` **必须保留现行三返回协议形状检查**：要求 `isinstance(result, list) and len(result) == 3`、`isinstance(result[2], str)` 及 `isinstance(result[0], (str, dict))`。若响应数组长度不为 3（包括第二个数组元素真正缺失的二元素数组），必须明确按协议错误拒绝。
  2. **仅消费首输出**：仅对 `result[0]` 调用 `resolve_file_target(endpoint, result[0], error_class=KokoroValidationError)` 和 `download_mp3(endpoint, first, deadline)`，直接返回经 `validate_mp3` 校验的 `bytes`。
  3. **完全忽略第二输出内容**：在三返回结构成立的前提下，第二输出位置（`result[1]`）必须存在，但其**内容完全忽略**——可为 `None`、空字符串、不同 URL、任意类型对象或不可访问目标，均不得对其进行类型校验、URL 解析、HTTP 下载、SHA256 比对或失败 fallback，也不得影响合法 `result[0]` 的成功返回。`result[0]` 不合法、跨源、超 20 MiB、损坏或超时则明确失败且不写 Anki。
  4. 保留全部既有传输安全约束：同源 loopback、禁用代理、禁用重定向、单一 420s monotonic deadline、20 MiB 增量限额、MP3 校验。**不修改 UtterFolio Lite 服务端**。

---

### 3.3 P03 — Edge-TTS 最小批次冷却控制与取消结算（F03）

- **受影响文件**：`ainotepro/ui/tts_tab.py`（`on_generate_tts`、`request_cancel`、`_on_collection_lifecycle_invalidated`、`_next`、`_advance`）。
- **精确行为合同**：
  1. **最小批次状态（不建立新调度器）**：在 `TTSTab` 批次局部状态中仅维护：
     - `self._next_edge_request_at: float = 0.0`（`time.monotonic()`，真实 Edge 请求结束后更新为 `time.monotonic() + 0.5`，严格保留真实 Edge 请求之间 ≥500ms 的既有冷却，不缩短、不改 Edge 重试策略、不新增设置项）；
     - 轻量等待派发标识（如 `self._edge_dispatch_gen: int = 0` 与 `self._edge_pending_dispatch: Optional[tuple] = None`），用于严格区分**等待派发（冷却定时器挂起、无在途 worker）**与**实际请求在途（`_task` worker 已启动）**两种状态。
  2. **`_advance(self, token=None)` 零等待推进**：
     - 本地跳过/校验失败分支（`skipped_invalid_fields`、`skipped_empty`、`failed_validation`、`skipped_existing_audio`）、取消收尾、以及最后一项已完成（`self._cursor >= len(self._items)`）均不再施加 500ms 延迟；`_advance()` 统一通过 `QTimer.singleShot(0, lambda t=token: self._next(t))` 让出 Qt 事件循环（**禁止改为同步递归**）。
     - 真实 Edge 请求结束（`done` 或 `failed`）时，仅在 `spec["provider"] == "edge_tts"` 更新 `self._next_edge_request_at = time.monotonic() + 0.5`，再调 `_advance(token)`；若此时已取消或已到最后一项，`_next(token)` 立刻进入 `_finish(token)`，零尾部 500ms 等待。
  3. **真实请求派发前 monotonic 复核与早唤醒补足**：
     - `_next()` 判定当前笔记需要发起真实 Edge 网络请求后，进入派发逻辑 `try_dispatch(token, dispatch_gen, item_index, nid, ...)`：
     - 每次派发尝试（含首次进入及 `QTimer.singleShot` 触发后）**必须首先按顺序校验**：
       1. `if self._closing or not self._running or token is not self._batch_token or dispatch_gen != self._edge_dispatch_gen: return`（丢弃一切过期或迟到定时器，绝不派发或重复计数）；
       2. `if not self._batch_collection_valid(token):` 清除 `self._edge_pending_dispatch`，`_count_note(token, item_index, "cancelled")`、`_stop_batch(...)`、`_finish(token)`、`return`；
       3. `if self._cancelled:` 清除 `self._edge_pending_dispatch`，`_count_note(token, item_index, "cancelled")`、`_finish(token)`、`return`；
       4. **重新检查 monotonic 冷却**：计算 `remaining = self._next_edge_request_at - time.monotonic()`。若 `remaining > 0`（包括定时器因系统时钟抖动提前唤醒的情况），保持 `self._edge_pending_dispatch` 有效并再次通过 `QTimer.singleShot(max(1, int(math.ceil(remaining * 1000))), ...)` **补足剩余冷却时间**，`return`；
       5. 冷却已满（`remaining <= 0`）：清除 `self._edge_pending_dispatch`（离开等待派发态）。允许在启动 `_task` 前执行必要的当前 Note 新鲜性检查（如重读核对源/目标字段与跳过条件，不施加不必要的“绝不重复读取 Note”硬限制，也不重新引入 P04 全批预缓存；若此时发现字段变更导致应跳过或校验失败，按既有分类计数并 `_advance(token)`，不发请求）；仍需合成则正式启动 `_task(work, done, failed)` 进入**实际请求在途**态。
  4. **等待派发期 vs 在途期的取消/失效结算**：
     - **等待派发期间取消（`request_cancel()`）或 Collection 失效（`_on_collection_lifecycle_invalidated()`）**：此时无在途 worker，立即递增 `self._edge_dispatch_gen`、取出并清空 `self._edge_pending_dispatch`，以 `_count_note(token, item_index, "cancelled")` 记该等待项为 `cancelled`（恰一次），并立即结算结束批次（调用 `_finish(token)`，其余未遍历项按既有逻辑记为 `cancelled` 并关闭进度框/允许关闭窗口），**无需等待原冷却定时器到期**；原挂起定时器随后触发时因 `dispatch_gen` 失效直接静默退出，绝不再派发请求或重复计数。
     - **实际请求在途期间取消**：不宣称中止已经在途的远端 Edge 网络请求；设置 `self._cancelled = True` 后等待该在途 worker 返回，`done`/`failed` 记该项为 `cancelled` 后以 `delay = 0` 立即 `_finish(token)`。

---

### 3.4 P06 + P13 — Debug 开关批次冻结（D03）与 TextTab 配置读取局部精简

- **受影响文件**：
  - `ainotepro/services/text/_diagnostics.py`（`debug_enabled`）；
  - `ainotepro/ui/text_tab.py`（`TextTab.__init__`、`_current_provider_config`、`_save_current_provider_config`、`_model_selection_changed`、`_populate_provider_cfg`、`_json_schema_toggled`、`_refresh_models`、`_test_model`、`on_generate_text`、`_start_advanced_generation`）；
  - `ainotepro/config/manager.py`（仅按需增加极薄只读标量读取，不改动原子写、CAS、迁移或校验）。
- **精确行为合同（P06 / D03）**：
  1. **显式内部冻结键（防旧快照污染）**：
     - `_diagnostics.debug_enabled(config)` 检查 `frozen = (config or {}).get("_debug_logging")`。**仅当 `type(frozen) is bool` 时直接返回 `frozen`**；否则继续调用 `ConfigManager.read_debug_logging()`（兼容直接调 Provider 的外部/测试调用方，**绝不读取可能过时的 `config["debug_logging"]` 内存快照**）。
     - 保持无环境变量覆盖、无持久缓存、读取失败安全回退 `False`、日志脱敏及诊断异常不影响业务请求的全部既有合同。
  2. **冻结读取时机**：
     - Easy/OCR 批次起点（`on_generate_text` 构造 `base_cfg` 前）：调用一次 `ConfigManager.read_debug_logging()`，写入 `base_cfg["_debug_logging"]`；
     - Advanced 批次起点（`_start_advanced_generation` 构造 `request_cfg` 时）：调用一次 `ConfigManager.read_debug_logging()`，写入 `request_cfg["_debug_logging"]`；
     - 独立手动操作（`_test_model` Check 与 `_json_schema_toggled` Schema probe）：在各自操作启动时调用一次 `ConfigManager.read_debug_logging()` 写入该次请求的 `cfg["_debug_logging"]`。
     - 批内所有物理 HTTP 尝试（包括重试与 stream-unsupported fallback）共享该冻结值；运行中通过 Anki Add-ons Config 更改 Debug Logging 将从下一批次或下一次独立操作起生效。
- **精确行为合同（P13）**：
  1. **区分纯表单读取与权威磁盘读取**：
     - 在 `TextTab` 拆出不读盘、不调用 `self.cfg.get_all()` 的内部辅助 `_form_provider_config(provider_key=None)`，仅从当前 UI 控件收集 `base_url` / `chat_endpoint` / `api_key` / `model` / `temperature` / `reasoning_by_model` / `provider_key`（不再为了无关字段深拷贝全部 Prompts 和 Audio Profiles）。
     - `_save_current_provider_config()` 直接使用 `_form_provider_config(pv)` 调用 `self.cfg.set_provider_config("text", pv, config)`，不再额外触发 `schema_model_state()` 读盘或 `get_all()` 深拷贝（`set_provider_config` 内部 `_replace_raw` 仍负责最新磁盘 CAS/校验/无变化不写盘）。
     - `_current_provider_config(provider_key=None)` 在 `_form_provider_config(provider_key)` 基础上仅执行一次权威 `self.cfg.schema_model_state(key, config, model)`，不再调用 `self.cfg.get_all()`。
  2. **消除同一逻辑动作内的重复读取**：
     - `_model_selection_changed()`、`_populate_provider_cfg()`、`_json_schema_toggled()` 异常分支：不再把 `_current_provider_config()`（已查过一次 `schema_model_state`）再传给外层 `schema_model_state(...)` 形成二次读盘；
     - `_refresh_models()`、`_test_model()`、`on_generate_text()`：避免在 `_model_selection_changed()` 之后无变化地重复 4–5 次读盘，同一用户点击动作内对同一 `(provider, endpoint, model)` 身份只查一次权威 Schema 状态（Endpoint 变更或保存后需要复核最新状态时仍重新读盘）；
     - `TextTab.__init__` 读取 `field_mode`、`provider`、`advanced_batch_size` 三个标量时，不再连续 3 次全量深拷贝 `self.cfg.get_all()`。
  3. **保留全部持久化保护**：`ConfigManager._replace_raw` 的磁盘最新读取、Audio 校验、Studio 备份、跨窗口 CAS、`updated == current` no-op 不写盘与原子替换均保持不变；**不引入全局内存缓存或新持久键**。

---

### 3.5 P07 — OCR 后台按需读图、最小路径安全边界与正则修正（D04 / D06 / B01）

- **受影响文件**：`ainotepro/ui/text_tab.py`（`GenerationWorker`、`on_generate_text`、`_html_to_prompt_text`、`_extract_image_reference` 拆分为主线程轻量静态解析 + 后台标准库按需读图辅助）。
- **已按 B01 与用户裁决 D06（方案 A）彻底删除的前版要求**：本节不再包含 POSIX 媒体根目录设备/inode 身份冻结协议、POSIX 基于 `dir_fd` 的逐级目录打开协议、Windows `ctypes`/Win32 原生文件访问流程（`CreateFileW`/`GetFileType`/`GetFileInformationByHandle`/`GetFinalPathNameByHandleW`/`ReadFile`/`CloseHandle`、卷与目录索引跟踪、句柄四重校验）以及针对同用户并发进程主动路径替换攻击的专项防御；不得以简化封装、替代安全库、辅助服务或其他名称重新引入上述机制，也不新增第三方依赖、通用文件访问框架、媒体监控或文件身份缓存。
- **精确行为合同**：
  1. **主线程准备阶段（复用现有 OCR 输入准备流程，不预载本地图片）**：
     - 冻结原 Collection 的媒体根目录路径（如 `media_root = os.path.realpath(mw.col.media.dir())`）；`mw.col` 绝不传给 worker 访问。
     - 合并 `text_tab.py:2285` 对同一 `src_text` 重复调用的 `_html_to_prompt_text(src_text)` 为一次。
     - 提取第一张图片的 `<img ... src=...>` 引用及必要 Prompt：
       - **修正既有正则 bug（`text_tab.py:2754`）**：将 raw string 中无引号 `src` 的字符类由 `[^\\s>]`（实际排除了 `\` 与字母 `s`）修正为 `[^\s>]`（排除空白符与 `>`），保留双引号、单引号与大小写不敏感匹配。
       - 缺失 `<img>` 或 `src` 为空：计入 `preparation_failures`，不入 worker；
       - 远程 `http://` / `https://` URL：保持原隐私安全拒绝，计入 `preparation_failures`，不入 worker；
       - 内嵌 `data:image/...`：直接作为已就绪载荷透传（既有语义不变）；
       - 其余本地图片引用（相对媒体文件名或 `file://` URL）：执行静态路径合法性检查（拒绝明显非法路径、控制字符、越界路径、UNC/设备命名空间等），不提前打开、读取或 Base64 编码全部本地图片，也不做全批 `stat`、Hash 或身份快照；仅将轻量图片引用、冻结的 `media_root` 与构造好的 `prompt` 放入 `items`。
     - 若全部笔记在主线程准备阶段已失败（`not items`），保持原警告退出行为，不创建进度对话框与 worker。
  2. **后台按需读取（复用现有 `GenerationWorker`，逐项顺序处理）**：
     - 后台 worker 绝不访问 `mw.col`，也不重新获取当前 Collection 的媒体根目录。
     - 处理当前本地图片项时按以下最小顺序执行：
       1. 检查现有 Cancel（`self.gate.is_set()`）和 Collection 生命周期保护状态；若已取消或失效则停止，不再启动下一项图片读取或模型请求；
       2. 根据冻结的 `media_root` 与图片引用构造目标路径；
       3. 在实际打开前使用 Python 标准库重新规范化并验证路径（如 `os.path.realpath` 与 `os.path.commonpath` 验证位于 `media_root` 内）；
       4. 拒绝目录越界、非法路径、远程 URL、明显不安全的符号链接、重解析点（如 `os.path.islink` / `os.lstat` 检查）及特殊文件（如目录、FIFO、设备文件、socket 等非普通文件）；
       5. 使用标准 Python 文件读取机制打开并读取普通图片文件：
          - **Windows**：直接使用标准 Python 文件访问接口（`open(...)` / 标准库 `os` / `stat`），**不调用 Win32 原生 API**；
          - **POSIX**：允许使用必要的 `os.O_NONBLOCK`、`os.O_NOFOLLOW`、`os.fstat` 等局部标准库保护（例如以非阻塞方式打开后立即校验 `stat.S_ISREG`，避免 FIFO 阻塞及明显不安全的文件访问），但**不得**重新建立逐级 `dir_fd` 目录描述符协议或根目录设备/inode 冻结协议；
          - 具体标准库函数组合由实施方在上述最小范围内选择，不新增通用文件访问抽象层；
       6. Base64 编码后调用现有视觉 Provider（`provider.generate_image_response(image_ref, prompt, cfg)`）；
       7. 当前项结束后（成功、失败或异常均在 `with` / `try...finally` 中关闭文件句柄并释放图片数据引用），使普通本地图片的 Base64 峰值内存随**单张图片**而非 N 张总量增长。
  3. **安全模型与剩余风险说明（D06）**：
     - 本实现保留普通不可信卡片内容所涉及的路径安全边界，防止静态目录逃逸及明显不安全文件引用导致非授权文件读取。
     - 按用户已批准的 **D06（方案 A）**：对于拥有同用户文件写权限、能够主动在路径检查与实际打开之间替换文件或目录的本地并发进程，本插件**不提供完整的原子路径访问安全保证**，用户已明确接受该残余 TOCTOU 风险。
     - **严禁**将 `realpath`、`commonpath`、`stat`、`lstat`、`fstat` 等普通标准库检查描述为已经彻底消除 TOCTOU 风险；亦**不得**以该剩余风险为由重新提出原生 Windows API、POSIX 逐级 `dir_fd` 打开或其他加强型防御方案。
  4. **既有业务与数据安全合同（D04）**：
     - 按 D04 读取实际处理时的当前图片文件内容；文件不存在、路径非法、不安全链接/特殊文件或读取/编码失败时，该项明确失败并构造具体、安全的错误摘要（例如 `Image file not found`、`Refusing to read an image outside the Anki media folder or through an unsafe file/link`、`Failed to read or encode image`），**不泄露本机绝对路径**，不降级为笼统网络错误。
     - 失败项不发起 LLM 请求、不写入错误文本到笔记、不无故中断同批其他合法项（非 `fatal_request_error`）。
     - 保留既有请求 gate、Cancel、Collection 生命周期写入安全、Undo 与结果结算机制；不主动删除、修改或管理用户媒体文件。

---

### 3.6 P08 — SSE / NDJSON 解析优化与读取分块隔离实验

- **受影响文件**：
  - `ainotepro/services/text/_protocol.py`（`parse_sse`、`parse_ndjson`）；
  - `ainotepro/services/text/openai_text.py`（L77）、`ainotepro/services/text/ollama_text.py`（L39、L79）——**是否修改 `chunk_size` 取决于下文隔离实验结论**。
- **精确行为合同**：
  1. **无风险解析结构优化（`_protocol.py`）**：
     - 将 `parse_sse` 与 `parse_ndjson` 中对未完成行的 `buffer += piece; while "\n" in buffer:` 改为局部片段列表（如 `pending: list[str]`）：当新解码文本 `piece` 不含 `"\n"` 时仅 `pending.append(piece)`，不做整行重扫与重复字符串拼接；当 `piece` 含 `"\n"` 时才按 `"\n"` 切分并与 `pending` 一次性拼接出完整行送入既有行处理逻辑，尾部剩余片段保留回 `pending`。
     - 流结束时仍执行 `decoder.decode(b"", final=True)` 与未完成缓冲拒绝检查，完整保留 CRLF、多字节跨 chunk UTF-8、空行、注释、多行 `data:`、`[DONE]` / `done: true` 提前返回、错误事件、异常分类及 `on_fragment`/`on_event` 脱敏诊断回调。
  2. **隔离实验选型（不预先固定 `chunk_size`，不把加速作为强制交付条件）**：
     - 在实施阶段先运行本地隔离模拟 HTTP 服务实验，覆盖 4 种载荷形态：① `Transfer-Encoding: chunked` 慢速逐事件流；② 非 chunked（`Connection: close` / `Content-Length`）慢速小事件流；③ 高频小事件流（模拟高速本地模型）；④ 500 KB 长行/长推理响应。
     - 对比候选 `chunk_size`：`1`（基线）、`64`、`256`、`1024`、`4096`（均为实验候选，**非预批准值**；禁止选择会在非 chunked 流上缓冲至 EOF 的 `chunk_size=None`）。
     - 实测记录：Python CPU 时间、首事件延迟、相邻事件延迟（P95/最大）、总耗时及输出（`content`/`reasoning`/`finish`/`usage`）字节级一致性。
     - **可回退交付条款**：只有当某候选 `chunk_size` 在 chunked 与非 chunked 慢流下均未引发不可接受的首事件/事件间延迟且具备可观察 CPU/耗时收益时才采用；若无合理收益或存在实时性/兼容性风险，允许保留原 `iter_content(chunk_size=1)`（仅保留 `_protocol.py` 片段列表修复或完整保留旧行为）。**绝不为性能等待 `[DONE]` 后的服务端 EOF**。

---

### 3.7 P09 — 删除 Advanced Schema 批次重复编译 Prompt

- **受影响文件**：`ainotepro/core/advanced_batch.py`（`generate_batches` L437–480）。
- **精确行为合同**：
  1. 根据 `batch_size` 与 `bool(config.get("json_schema_enabled"))` 直接分支，每次逻辑请求仅调用最终实际发送的那一个编译器：
     - `batch_size == 1` → `compile_prompt(parsed, pending[0].snapshot.input_values)`；
     - `batch_size > 1` 且 Schema Off → `compile_batch_prompt(parsed, pending)`；
     - `batch_size > 1` 且 Schema On → 仅调用 `schema_for_fields(destinations, call_ids)` 与 `compile_schema_batch_prompt(parsed, pending)`，**不再预先调用 `compile_batch_prompt`**。
  2. 保持编译在 `start_gate` / `register_request` 之前执行，保留既有 `worker-failed` 停止原因及对应安全错误文案（普通编译失败 vs Schema 编译失败），最终发送的请求体、token、动态 pending ID Schema 与重试逻辑零变化。

---

### 3.8 P10 — 批内有限记忆已确认的 `stream-unsupported` 结论

- **受影响文件**：`ainotepro/services/text/openai_text.py`（`__init__`、`_response`）、`ainotepro/services/text/ollama_text.py`（`__init__`、`_with_fallback`、`generate_response`、`generate_image_response`）。
- **精确行为合同**：
  1. 在 `OpenAITextProvider` 与 `OllamaTextProvider` 实例上维护小型纯内存集合（如 `self._non_stream_keys: set[tuple]`），生命周期严格绑定单个 Provider 实例（批次结束即销毁，**不持久化、不跨批共享**）。
  2. 记忆键必须完整区分能力形态：`(endpoint_url, model, protocol_kind, bool(vision), bool(has_json_schema))`（其中 `protocol_kind` 区分 OpenAI chat、Ollama `/api/chat` native、Ollama `/v1/chat/completions` vision）。
  3. **严格准入条件**：只有当首个流式请求收到现行严格白名单 `stream-unsupported`（HTTP 400/422 且错误码为 `stream_unsupported` / `stream_not_supported` / `unsupported_stream`），**且紧随其后的非流式兼容重发实际成功返回**时，才将该键加入 `self._non_stream_keys`。
     - 超时、普通 400、401/403 认证错误、断流、协议错误、Schema 不支持、或非流式重发本身失败/被取消，均**不得**写入该集合。
  4. **命中后行为**：同批次内后续匹配同一键的请求直接以 `stream=False`（沿用非流式 `(15, 900)` 超时）调用底层 POST，**不沿用首次失败的 `_fallback_from` request ID**；每次物理 HTTP 请求照常经过 `start_gate` 取消门禁、物理请求计数与诊断日志。

---

### 3.9 P12 — Refresh Models 与 Check 异步化及四路径状态结算（F06 / F06-R1）

- **受影响文件**：`ainotepro/ui/text_tab.py`（`__init__`、`_refresh_models`、`_test_model`、`_populate_provider_cfg`、`_endpoint_edited`、`_model_selection_changed`、`on_generate_text`、`_json_schema_toggled`、`_abandon_advanced_task`、`_set_provider_controls_busy`）。
- **精确行为合同**：
  1. **最小状态复用（不建全局任务管理器、不强绑 Collection 批次状态）**：
     - Refresh Models 与 Check 均属于不读写 Anki Collection 的纯网络交互操作；不引入全局 Text/Audio 任务调度系统、新锁或全局状态系统，不将其伪装成 Collection 生成批次。
     - 在 `TextTab` 仅增加局部实例状态：`self._provider_action_active: bool = False`、`self._provider_action_serial: int = 0`、`self._provider_action_gate: Optional[BatchRequestGate] = None` 及模块级防 GC 集合（如 `_PROVIDER_ACTION_WORKERS` 或复用 `_SCHEMA_CHECK_WORKERS`），直接复用 `ainotepro/core/async_task.py::AsyncTask`。
  2. **控件所有权判断的统一入口（F06-R1）**：
     - `TextTab` 中可能占用 provider 控件的四类局部异步操作标志为：`_provider_action_active`（Refresh/Check）、`_schema_probe_active`（Schema probe）、`_generation_active`（Easy/OCR）、`_advanced_active`（Advanced）。
     - **将四类 active 状态与关闭状态判断集中到现有 `_set_provider_controls_busy(self, busy: bool)` 入口**：当 `busy is False` 时，若 `self._advanced_closing` 为真，或上述四类 `*_active` 任一仍为真，**直接返回不解除控件禁用**。
     - 每个操作（包括新增的 Refresh/Check 以及既有的 Schema probe、Easy/OCR 生成、Advanced 生成、Provider/Endpoint/Model 切换）**只负责先结算自己的 `*_active = False`**，再调用 `_set_provider_controls_busy(False)`；避免在多个回调中重复编写 `can_release` 判断，且确保任何调用方都绝不会解除其他仍活跃操作占用的控件。
     - 注意既有 Schema probe 在 `_populate_provider_cfg` / `_endpoint_edited` / `_model_selection_changed` 中主动失效时的结算顺序：须先置 `self._schema_probe_active = False`，再调用 `self._set_provider_controls_busy(False)`，以便统一入口正确判断释放条件。
  3. **启动、冻结与互斥**：
     - 点击 Refresh 或 Check 时，若上述四类局部操作任一活跃，直接拒绝重入；同理，`on_generate_text()` 与 `_json_schema_toggled()` 启动前若 `self._provider_action_active` 为真，提示等待当前 Refresh/Check 完成后返回。
     - 启动前在主线程完成模型提交与基础校验（同现行逻辑），冻结本次请求配置副本 `cfg`（含按 D03 读取的最新 `_debug_logging`）与请求身份 `(serial, provider_key, model_text)`；Check 额外创建本次 `BatchRequestGate` 绑定 `self._provider_action_gate` 并传入 `cfg["_request_gate"]`。
     - 递增 `self._provider_action_serial` 取得本次 `serial`，置 `self._provider_action_active = True`，调用 `self._set_provider_controls_busy(True)`，将 `task` 加入模块级 worker 集合并连接 `task.finished` 清理引用（确保无论成功、失败或失效均释放线程引用），再调用 `task.start()`。
  4. **四条收尾路径的状态结算责任（F06 / F06-R1）**：
     - **路径 A — 正常成功回调（`finished_ok`）**：
       - 首先核验 `serial == self._provider_action_serial and not self._advanced_closing`。若不满足，**立即静默丢弃**（零 UI 修改、零弹窗、零配置保存、**绝不触碰 `_provider_action_active` 或 `_set_provider_controls_busy`**）。
       - 若有效：先复位 `self._provider_action_active = False`、清空 `self._provider_action_gate = None`，再调用 `self._set_provider_controls_busy(False)`（由统一入口按四类 active 与关闭状态决定是否恢复控件），然后执行既有成功逻辑：
         - Refresh：在 `self._loading_provider = True` 保护下更新 `model_combo` 并恢复用户手动模型 ID（不重触发 `_model_selection_changed`）；列表为空保留手动模型 ID 并提示；仅在必要时按原语义保存。
         - Check：按原语义展示 `Test result:\n{content[:200]}`，保留原保存与日志行为。
     - **路径 B — 正常失败回调（`failed`）**：
       - 同样先核验 `serial == self._provider_action_serial and not self._advanced_closing`；失效则纯丢弃（不改状态、不改控件、不弹窗）。
       - 若有效：先复位 `self._provider_action_active = False`、清空 `self._provider_action_gate = None`，调用 `self._set_provider_controls_busy(False)`，再输出既有安全终端诊断与安全 `showWarning`（不把原始未脱敏异常直接弹给 UI）。
     - **路径 C — Worker 启动失败（`task.start()` 抛异常）**：
       - 在启动调用的 `except` 中立即从模块级 worker 集合移除 `task`、递增 `self._provider_action_serial`（防后续任何残余信号误匹配）、触发并清空 `self._provider_action_gate`、复位 `self._provider_action_active = False`，调用 `self._set_provider_controls_busy(False)` 并弹安全失败提示；确保绝不遗留永久 `busy` 或泄漏 `AsyncTask` 引用。
     - **路径 D — 主动失效（Provider / Endpoint / Model 变更或窗口关闭 `_abandon_advanced_task`）**：
       - 在 `_populate_provider_cfg`（切换 Provider）、`_endpoint_edited`、`_model_selection_changed`（模型实质变化）及 `_abandon_advanced_task`（窗口关闭）处，统一调用局部失效辅助 `_invalidate_provider_action()`：
         1. 递增 `self._provider_action_serial`；
         2. 若存在 `self._provider_action_gate`，调用 `.set()` 并置 `None`（阻止 Check 取消后发起 fallback；**诚实不宣称强制中止已在途的同步 HTTP 连接**）；
         3. 若 `self._provider_action_active` 为真，立即置 `self._provider_action_active = False`；
         4. 调用 `self._set_provider_controls_busy(False)`：统一入口在窗口仍打开且无其他活跃操作占用时立即恢复控件（**避免仍打开的窗口永久停留在 `busy` 状态**），而在窗口关闭或其他操作仍活跃时保持禁用不误释放。
       - 之后迟到的旧回调进入路径 A/B 时因 `serial` 失配直接丢弃，既不破坏新操作占用的控件，也不产生任何 UI/配置副作用。

---

## 4. 验收矩阵与证据边界

测试遵循 `AGENTS.md` 与 `docs/DEVELOPMENT-WORKFLOW.md`：优先本地隔离单元测试、模拟 HTTP 服务、合成笔记与合成媒体；**禁止主动触发或依赖 GitHub Actions，禁止访问真实用户 Anki 数据或凭据**。最终验收分别报告独立 Python/Qt、真实 Anki、真实服务及 `NOT_VERIFIED` 范围，不相互替代。

| ID | 对应项 | 必测内容与明确断言 | 验证层次 |
|---|---|---|---|
| **V01** | P01 (D01/D02/F01) | `audio_provenance.py` 已删除且全仓无运行时导入/文件创建；历史 `audio_provenance_v1.json` 存在时不读取、不改写、不删除；Replace 文案不含 `managed only`；勾选 Replace 时单卡与多卡均弹出 `Confirm Audio` 提醒（未勾 Replace 单卡且 `src!=dst` 不弹窗）；验证纯空白+旧音频（如 `"  [sound:a.mp3]"`、`"\n[sound:a.mp3] "`）、严格空剩余（`"[sound:a.mp3]"`）、单/多音频、文字与 HTML 混排、非插件来源音频替换严格保留原始文字/HTML/空白（不经 `remainder.strip()` 删除原始空白）；验证无旧音频新增路径保留现行 `(original + " " + tag).strip()` 行为不变；旧媒体不自动删除；保留写前冲突跳过、F10、F12、`commit_unverified`、单步 Undo；注入 Undo merge 失败或写后 Collection 失效时计数恰为 `{"success": 1}` 且停批提示人工核查 | 独立 Python/Qt + 真实独立 Anki Profile |
| **V02** | P02 (F02) | Kokoro 响应长度不为 3（含仅 2 元素、缺失第二输出位置）明确按协议错误拒绝；三返回中 `result[0]` 合法且 `result[1]` 为 `None`、空值、不同 URL、任意非文件对象或不可访问 URL 时均仅发起 **1 次** MP3 下载且成功返回；`result[0]` 非法/跨源/损坏/超 20 MiB/超时明确失败、不 fallback 到 `result[1]`、不写 Anki；Breeze B02 回归通过 | 独立 Python + 本地模拟 HTTP 服务 |
| **V03** | P03 (F03) | 100% skip（仅使用实际适用于 Edge 的跳过条件：`skipped_existing_audio`、`skipped_empty`、`skipped_invalid_fields`，不混用仅属本地 Provider 的 `MAX_TEXT`）批次零远端请求、无 500ms/项延迟且经 `QTimer` 异步推进（非递归）；混合批次（请求 → N×skip → 请求）及模拟定时器提前唤醒场景实测两次真实 Edge 请求间 `monotonic` 间隔 `>= 500ms`（早唤醒正确补足剩余冷却）；冷却等待期间触发 Cancel 或 Collection 失效时立即结算并结束批次，迟到定时器零派发、零重复计数；在途请求取消后及最后一项结束无额外 500ms 等待；允许派发前必要新鲜性检查但不重新引入 P04 全批预缓存 | 独立 Qt 替身测试（可注入时钟/计时器） |
| **V04** | P06 + P13 (D03) | 批次内多次请求（含 retry 与 stream-unsupported fallback）仅在批次开始调用 **1 次** `ConfigManager.read_debug_logging()`；运行中修改磁盘 Debug 开关不影响当前冻结批次、在下一批生效；Check 与 Schema probe 启动时读最新值；直接调用 Provider（无 `_debug_logging`）仍读取最新磁盘值且不受旧 `config["debug_logging"]` 干扰；计数测试证明模型切换、Provider 填充、Refresh/Check/Generate 及 `TextTab.__init__` 无重复 `schema_model_state()` 读盘与无关 `get_all()` 深拷贝；无变化保存仍零写盘、跨窗口 CAS 与原子写保护不变 | 独立 Python/Qt 测试 |
| **V05** | P07 (D04/D06/B01) | 主线程准备阶段不打开、不读取、不 Base64 编码本地图片（`QProgressDialog` 立即出现）；worker 逐项按需读取当前图片并在成功与失败路径释放文件句柄及图片数据；使用代表性合成图片对比启动耗时与峰值内存（不预设固定加速比例）；普通合法媒体图片正常处理；远程 URL、路径越界、非法路径、明显不安全符号链接/重解析点与特殊文件（如目录、POSIX FIFO 非阻塞拒绝）被拒绝；图片正常修改、删除及读取失败时按 D04 报安全具体摘要（不含绝对路径、不发 LLM 请求、不写笔记、不中断其他合法项）；验证第一张图片优先、内嵌 `data:image/`、合并 `_html_to_prompt_text` 与无引号带字母 `s` 文件名（如 `<img src=sample.png>`）正则兼容；验证 Cancel 与 Collection 失效后不再打开或发送下一项及安全错误结算；不要求模拟同用户主动竞争攻击精确时序，不增跨平台专项安全认证门禁 | 独立 Python/Qt + 合成媒体测试 |
| **V06** | P08 | `_protocol.py` 片段列表解析与旧实现在全量 SSE/NDJSON 回归（含跨 chunk UTF-8、CRLF、多行 data、注释、错误事件、`[DONE]`/`done:true`、截断、脱敏回调）下结果 100% 等价；隔离本地模拟服务对比 `chunk_size` ∈ `{1, 64, 256, 1024, 4096}` 在 chunked 慢流、非 chunked 慢流、高频小事件与 500 KB 长行下的 CPU、首事件延迟、相邻事件延迟与总耗时，依实测结果记录选型或回退决策 | 独立 Python + 本地模拟 HTTP 实验 |
| **V07** | P09 | Advanced `batch_size > 1` + Schema On 首次与重试请求中 `compile_batch_prompt` 调用次数为 **0**、`compile_schema_batch_prompt` 调用次数为 **1**/请求；单条模式、Schema Off 模式及最终请求体、动态 Schema、错误分类与计数完全不变 | 独立 Python 单元测试 |
| **V08** | P10 | 模拟持续返回 `stream_unsupported` 且非流式成功的服务：10 次同形态逻辑请求共发 **11 次**物理 HTTP（首次流式 1 + 非流式 1，后续 9 次直发非流式且不沿用旧 `_fallback_from`）；模拟非流式失败、普通 400、401、超时、断流、Schema 不支持均不写入记忆；不同 endpoint/model/协议/vision/Schema 及新批次不误继承；支持流式服务仍 1 次/逻辑请求；取消 gate 仍拦住未发请求 | 独立 Python 单元测试 |
| **V09** | P12 (F06/F06-R1) | 模拟慢速 HTTP 服务时点击 Refresh 与 Check，Qt 事件循环保持响应、窗口可安全关闭；覆盖全部 **4 条状态结算路径**：正常成功、正常失败、`task.start()` 启动失败（立即清状态恢复控件、无永久 busy、无 worker 泄漏）、主动失效（Provider/Endpoint/Model 变更与窗口关闭）；断言统一入口 `_set_provider_controls_busy(False)` 在任一操作活跃或窗口关闭时不误解禁控件——包括**既有 Schema probe 或 Easy/Advanced 生成收尾时，不得解除另一个仍活跃操作（Refresh/Check/Schema probe/生成）占用的控件**；断言仍打开的窗口在主动失效且无其他活跃操作时不永久卡在 busy、旧迟到回调纯丢弃且零 UI/配置/弹窗副作用；Check 主动失效后 gate 阻止 fallback；Refresh 保留手动模型 ID 且不误触发重复保存 | 独立 Qt + 本地模拟慢 HTTP 服务 |
| **V10** | 回归与边界 | 保留项回归：P04（`validate_batch_note_types` 全选混合类型零请求）、P05（F12 写后重读确认与故障注入）、P11（不引入 `requests.Session` 批内连接池、保持顶层 `requests.post` 调用形态、不为连接池额外 drain 流；允许按已批准的 P06/P08/P10 等更新必要测试断言）、Easy/Advanced/Audio 既有 Cancel/Undo/Collection/Library 回归；确认无新增 SQLite、缓存框架、线程池、全局调度器、第三方安全库、Lite/Studio 服务端改动或 GitHub Actions 改动 | 全量本地独立测试 + 必要受控真实 Anki 验收 |

**明确 `NOT_VERIFIED` 边界**：
- 本候选 SPEC 阶段未执行任何真实 Mac mini profiling、真实 Anki 桌面压测、真实 Edge 批量压测；Issue #7 及复核报告中的理论耗时、内存（如 1000 张 1 MB 图片 ~1.33 GB、1000 张 skip ~500 秒）均属静态估算，不构成实测性能承诺。
- 真实 Windows / macOS / Linux 运行结果在实际验证前均如实标记 `NOT_VERIFIED`，不将平台未实测解释为设计缺陷。

---

## 5. 审阅与授权门禁

1. 当前文件处于 **`PENDING IMPLEMENTATION AUDIT`**（第四版技术合同原文锁定于 `751fd8e5731ce4755f5beb629471a264cc51f0d0`，P07/D06/V05 增量技术复核 PASS、最终架构把关 `ARCHITECTURE PASS`，并经用户正式批准在统一基线 `5df82169c3aac1f35d89c7f29fe6afe28910f1be` 上于 `feat/utterfolio-studio-audio-integration` 分支实施）；
2. 已完成 S01–S09 开发实现及首轮独立代码审计后的 F01–F06 局部整改，现交回**独立代码技术审计人**复核并完成全量测试核查；
3. 独立代码技术审计 PASS 后，交**独立架构把关人**执行开发后最终范围复核；
4. 仅在取得代码审计 PASS、开发后架构把关 PASS 与用户在本地真实 Anki 桌面端完成最终实机验收后，方可由用户手动决定合入 `main` 与发布；严禁提前标记 `ACCEPTED` 或擅自合入/发布。
