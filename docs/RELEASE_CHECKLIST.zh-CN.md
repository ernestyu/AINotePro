# AINotePro 发布检查表

[English](RELEASE_CHECKLIST.md) | [简体中文](RELEASE_CHECKLIST.zh-CN.md)

本检查表适用于 v1.5.0 及后续版本。v1.4.0 已于 2026-12-10 在 GitHub 发布；AnkiWeb 上传与功能验收仍是独立事项。已记录证据及 NOT_VERIFIED 范围见 [Studio 接入 SPEC](specs/2026-12-08-utterfolio-studio-audio-integration-SPEC.md) 和 [Issue #7 实施记录](reports/2026-12-09-issue-7-implementation-record.md)。本检查表不表示所有检查已通过。

## 1. 发布前功能检查

- 启用插件并启动 Anki，确认没有启动异常。
- 从 Browse 菜单及笔记编辑器工具栏打开 AINotePro。
- 选择一条笔记生成 Text，确认输出写入目标字段；再验证选择多条笔记时的生成与写入。
- 在 Advanced 中验证来源/目标字段与 `{OUT:字段名}` 声明、严格 JSON 格式以及整批预检。选中**超过 100 条有效笔记**时，不应再因固定条数限制拒绝；不合格笔记仍须在发出请求前拒绝整批。
- **v1.2.1 历史回归项目：** 验证 Advanced 多字段复选框、已选字段摘要、来源/目标互斥和弹窗跟随选择器；GitHub 设置按钮显示为标准 **Settings** 文字；Easy OCR 不受 Provider 名称白名单限制，明确不支持图像输入时弹窗并停止剩余请求；当前窗口标题显示 `AINotePro — v1.5.0`。
- **v1.2.0 历史验收项目（JSONL 适用于 Schema Off；取消及超限合同以 Issue #4 为准）：** 检查 Advanced Batch Size 可编辑下拉框（预设 1–10、默认 1、可输入 1–99，最多两位，可保存），灰色 Resolve 按钮已移除且失效字段仍可取消勾选，Easy OCR 显示及行为不变；B=1 原单 JSON、B=10 JSONL 的 10→2→下一批 10、重复/未知 ID、截断与损坏行、连续三次零进展终止、明确上下文超限弹窗，以及非取消部分成功安全提交。
- 使用真实 Anki 检查 Advanced 整批 Undo、快照冲突、生成 Cancel 保留合法结果，以及 Collection/生命周期安全停止阻止不安全写入；关闭 TextTab 后后台协调对象正确结算。Easy/OCR 与 Remove 使用原生逐张撤销且不再出现旧 checkpoint 警告，Audio 原分组不变。Mock 测试不能替代用户实机验收。
- 记录 `.github/workflows/advanced-batch-tests.yml` 在待发布 Commit 已存在的结果；未经单独授权不得主动触发 CI，失败或未运行不得记为通过。
- 测试提示词 New、Save、Save As、Delete、Import、Export。确认已删除的 Online 提示词按钮不再显示，Default 保护仍有效。
- 至少对一个远程 Provider 使用 Check；确认关闭并重新打开后模型选择保持不变。
- 确认 13 个 Provider 的 Reasoning 均可选择。Model Default 不向请求加入推理覆盖字段；对自定义 OpenAI-compatible NInfer，验证 Off 发送 `reasoning_effort: "none"`，并通过服务器日志判断实际行为。不能将不支持该字段的官方平台视为已经生效。
- 新配置默认 Temperature 0.5、Reasoning Model Default、JSON Schema 关闭、Advanced Batch Size 1；升级保留已保存偏好，Restore Default LLM Parameters 按原有范围恢复温度 0.5。
- 验证 SSE/NDJSON、超时及明确拒绝 Streaming 时的兼容重发。Easy/OCR 20 张任务在第 8 次请求中取消，保留其合法结果且不发送第 9 次；Advanced 分别验证 Schema Off/On、部分结果及重试边界。Debug On 时执行 Schema 探针，核查失败及 Endpoint/Model 状态保存。
- Debug Off 仅摘要；On 输出实际请求体、Prompt、推理、答案、错误、请求 ID、耗时和可用 Usage，替换单片段完整已知凭据并隐藏图片数据。普通文本 JSON 转义不丢失；诊断异常不影响请求与写入。
- 检查底部左侧 GitHub → Restore Default LLM Parameters → Help，以及右侧 Close → Generate。Restore 仅恢复当前 Text Provider，保留 API Key 和本地服务器地址，在 Audio 标签隐藏。
- **Mac mini 实机**检查 Audio 所有 Speed/Volume 滑杆两端的 Qt 左右箭头可见；每次点击调整 1%，边界及不支持的控件保持正确禁用。
- 使用 Edge TTS 和可用的本地 Lite/Studio 测试 Audio Profile、Voice、生成及 `[sound:...]` 字段写入，确认切换 Profile 不错误保存草稿。Edge 音色列表显示地区代码加人名（如 `US-AriaNeural`、`GB-SoniaNeural`）；Voice ID 与筛选逻辑不变。
- **Library 回归：** 检查新版 v2 导出包含 Easy/Advanced Prompt 与三个 Audio Provider 配置，不含凭据或本地 Profile ID；导入 v1/v2，验证已有数据保留、冲突重命名及幂等。旧单 Prompt JSON 和旧客户端读取 v2 均应拒绝。
- **V1.1.1 GitHub：** 使用临时测试仓库和最小权限 Fine-grained Token，检查包含子目录路径的 Save/Load、公开与私有仓库的权限表现、切换仓库的 Token 状态、Replace/Remove 确认及非覆盖合并。公开仓库可被他人读取，测试不得上传私人 Prompt。
- **V1.1.1 Audio 与批量预检：** 检查四个 Voice 区块、已有三槽 Profile 的迁移，以及 Edge/Kokoro 生成；Text Easy 和 Audio 遇到混合 Note Type 时必须在请求或写入前拒绝整批，同一 Note Type 不同 Card Template 可一起处理。
- 按 `docs/testing/library-github-sync-v1-acceptance.md` 在支持的桌面系统执行真实 Anki/Qt 和凭据库验收。GitHub Actions 使用 Mock 代替系统凭据服务，不能视为真实平台测试完成。
- 记录 `.github/workflows/library-sync-tests.yml` 对待发布 Commit 已存在的四平台结果；未经单独授权不得主动触发 CI，未运行、排队或失败不得记录为通过。
- **当前源码版本为 1.5.0：** `manifest.json` 是唯一权威版本号，`ainotepro/version.py` 负责读取，`__init__.py` 不重复硬编码数值。核查安装包 manifest，安装前备份 `user_files`，GitHub 发布不等于 AnkiWeb 上传。
- 视本次发布的功能声明，测试真实视觉模型的 OCR。
- 确认 `user_files/user_config.json` 及提示词跨版本升级仍保留，失败请求不将 `[Error]` 写入字段。
- 确认 OCR 拒绝 Anki 媒体目录外的 `file://` 文件，以及远程 `http(s)://` 图像 URL。

### v1.4.0 回归项目

- 独立启动 Lite（7860）及 Studio（7861），验证 loopback 音色发现、Lite 多语言目录、Studio 已保存音色、试听、离线/Retry、新增音色后重开窗口、仅下载一次 MP3。记录实际可用语言，不以目录推断 G2P 可用性。
- 验证迁移保留现有 Profile，确需迁移时创建私有升级前备份；失败不覆盖原配置。检查 v1/v2 导入、v2 导出及 GitHub Save、旧客户端拒绝 v2。共用 Library 的设备应先全部升级。
- 验证 Skip、Replace 确认（含单卡及真人录音）、保留其他文字/HTML/空白、不主动删除旧媒体、Collection 安全写入及 Undo。Edge 跳过与末尾不额外等待，实际请求之间保持 ≥500ms；等待期间取消正确结算。
- 验证批次固定 Debug Logging 和非流式回退记忆、OCR 按需读图（缺失或非法路径安全失败）、SSE/NDJSON 部分结果、Advanced Prompt 复用、异步 Refresh Models/Check 及失败/取消/关闭处理。范围与证据以现有 SPEC 和实施记录为准。
- 分别记录真实 Anki、真实服务及各平台测试结果。打包、历史测试和用户决定的 GitHub 发布不等于独立桌面验收。

### v1.5.0 发布覆盖

- 使用隔离 Profile，在无缓存和有有效缓存时打开 **Resource**：确认首次打开不联网，Refresh 只由用户触发，Recipe 仅添加一个兼容本地 Prompt，确认后的 Demo Deck 使用 Anki 原生 importer 导入。只使用公开测试内容，不使用个人 Collection。
- 为 Custom Endpoint 分别建立一个 OpenAI-compatible 和 Anthropic-compatible 测试端点，Refresh Models 并生成文本；确认 Anthropic Reasoning 被禁用、JSON Schema 失败关闭、3xx 与远端 HTTP 被拒绝；删除活动端点后，只应使 Text Provider 回退到 OpenAI。
- 使用临时 GitHub 仓库执行 Save → 本地删除 → Save → Load。Load 必须解释覆盖、默认 Cancel，确认后只替换 Easy Prompt、Advanced Prompt 与 Audio Profile。本地 JSON Import 和 Resource Recipe Import 仍应分别保持增量合并/添加。
- 用 Lite 和 Studio 验证 Compact 默认开启、调用 `synthesize_compact`、生成可播放的紧凑 MP3，并可关闭为标准输出；旧 Audio Profile 未包含该字段时仍默认开启。
- 真实 Anki 与真实服务结果要和离线测试分开记录；未运行的平台或服务检查不得写成通过。

## 2. 文档检查

- 同步 `README.md` 和 `README.zh-CN.md`。
- 同步 `changelog.md` 和 `changelog.zh-CN.md`。 发布脚本运行前，中英文日志均应存在目标版本标题。
- 同步 `docs/ANKIWEB_DESCRIPTION.md` 和 `docs/ANKIWEB_DESCRIPTION.zh-CN.md`。
- 行为变更时同步本检查表和 PRIVACY 的中英文版本。
- 检查 GitHub Issues 链接及外部说明是否有效；确认隐私文字与实际传输一致。
- 核对 `LICENSE`、`THIRD_PARTY_NOTICES.md` 和 `libs/` 中第三方依赖的许可信息。

## 3. 打包前清理

包中不得包含：

- `__pycache__/`、`*.pyc`、`*.pyo`
- `user_data/`
- `user_files/user_config.json`、`user_files/gen_text/`
- `ainotepro/logs/`
- `.git/`、`.DS_Store`、`*.bak`、`meta.json`

`meta.json` 是 Anki 安装插件后生成的元数据，不是发布源文件。

## 自动发布（当前常规流程）

在完整克隆的本地仓库中完成 main 开发和用户验收，保持工作区干净。安装 GitHub CLI 并登录具备仓库写权限的账号，然后在项目根目录执行：

~~~bash
git switch main
git pull --ff-only origin main
./scripts/release.sh v1.5.0 --dry-run
./scripts/release.sh v1.5.0
~~~

将版本号替换为实际目标版本。需要 Python 3.9+（仅标准库）、Git 和 gh。dry-run 只进行发布前核验；若本地缺少待核验的 Git 对象，先 fetch 分支和标签。

正式命令更新唯一权威 manifest 版本，在 main 提交版本号，创建 annotated 源码 Tag，并通过临时 Git 索引从已提交源码的运行文件白名单生成独立 addon/vX.Y.Z 分支，不切换主工作区。插件包与 SHA256SUMS.txt 保存在项目根目录，均被 Git 忽略。核验归档文件及版本后推送源码、Tag 和发行分支，创建 GitHub Release 草稿、上传并校验两个附件，再正式发布。Release Notes 优先采用对应英文 changelog 小节，否则采用上一版本以来的源码提交标题；需要时仍应独立维护双语 changelog。

只有发布与附件验证成功后才清理本地及 origin 的旧分支，最终仅保留 main 与当前 addon 分支。存在未合并的独有提交或其他 worktree 正占用分支时拒绝删除；历史孤立发行分支仅在文件完全匹配已有源码 Tag 的运行文件快照时允许删除。历史 Tag 和 Release 不动。

若中途失败，检查错误并在 main 仍指向同一发布源码时重新执行相同版本；不强制覆盖 Tag 或不匹配的 Release 附件，已核验的附件可以复用。脚本不代替真实 Anki 功能测试，也不自动上传 AnkiWeb；正式执行发布前应完成用户验收。

## 4. 历史参考：v1.3.0 手动分发流程

以下仅保留历史命令，不用于当前发布。新版采用上方自动发布流程。

完整源码、文档、测试、Agent 规则及现有工作流保留在 **main**。合并已验收的开发分支后，在 main 源码提交建立 `v1.3.0` Tag，不重写历史 Tag 或 Release。本轮用户明确授权清理旧开发、设计及分发分支（本地和远端），随后从 main 的版本快照建立独立无父提交的 **addon/v1.3.0**；最终仅保留 main 与 addon/v1.3.0。删除旧分支不删除历史 Tag 和已发布附件。

沿用 addon/v1.2.1 的运行文件白名单：根目录 `__init__.py`、`manifest.json`、`ainotepro/`、`libs/`、`user_files/README.txt`、`LICENSE`、`THIRD_PARTY_NOTICES.md`、`PRIVACY.md`、`PRIVACY.zh-CN.md`。保留依赖许可及分发元数据。显式排除已跟踪的 `ainotepro/logs/` 和 `ainotepro/ainotepro_gui.py.bak`，以及缓存、用户配置、凭据、笔记媒体和备份。不得暂存本地未跟踪文件，推送前核查白名单。AGENTS.md、agents/、README、changelog、docs/、tests/、scripts/、.github/、.gitignore 均不进入分发快照。

从已提交的分发分支打包，不直接打包 main：

~~~bash
git fetch origin --prune --tags
git archive --format=zip --output=AINotePro-v1.3.0.ankiaddon origin/addon/v1.3.0
unzip -t AINotePro-v1.3.0.ankiaddon
unzip -p AINotePro-v1.3.0.ankiaddon manifest.json
shasum -a 256 AINotePro-v1.3.0.ankiaddon
~~~

安装包根目录直接包含插件入口和 manifest，版本必须是 1.3.0，上传前核查归档文件清单。GitHub 源码 Tag 对应 main 的提交，.ankiaddon 附件来自 addon/v1.3.0。历史 Tag 与已发布附件保留。源码合并与打包不等于已上传 AnkiWeb。

## 5. 上传 AnkiWeb

1. 打开 https://ankiweb.net/shared/addons/ ，按页面流程上传 `.ankiaddon`。
2. 标题使用 `AINotePro - AI-powered note enhancement for Anki`。
3. 支持地址使用 GitHub Issues；说明来自英文 `docs/ANKIWEB_DESCRIPTION.md`（需要中文介绍时使用中文同名文件）。
4. 受测 Anki 版本应填写实际完成验证的版本，不得以静态检查代替实测。

## 6. 上传后

- 在全新 Anki Profile 中安装插件，检查启动、Browse、编辑器、Text、提示词、Audio 及写入。
- 将正式 AnkiWeb 插件代码更新到 README。
- 确认当前版本源码 Tag 与已发布附件对应批准的快照，不重写历史 Tag。
