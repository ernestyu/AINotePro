# Text Streaming、取消、JSON Schema 与诊断技术 SPEC

**状态：ACCEPTED（2026-12-03 用户确认最终验收已完成；用户此前报告最终架构把关通过；独立自动化执行证据边界见实现记录）**
**版本收尾：** 用户批准升级至 v1.3.0，准备源码合并、分支清理及独立分发打包。实际上传 AnkiWeb 尚未执行。
**实现及收尾记录：** [2026-12-03 Issue #4 实现记录](../reports/2026-12-03-issue-4-implementation-record.md)。用户明确批准默认值调整：Temperature 0.5、Reasoning Model Default、JSON Schema Off、Advanced Batch Size 1；升级保留已保存偏好。Temperature 的预设、UI、请求缺省及 Restore 同步为 0.5；不改变 Restore 范围。该参数修订替代历史 SPEC 中 0.7 的默认值要求。
**源码基线：** `main` / `8e13bb8baa4becc96b9a4470834d7145c990a5ea`（以下简称基线）。  
**设计来源及实施授权：** [Issue #4 v2](https://github.com/ernestyu/AINotePro/issues/4)，[用户原始授权评论](https://github.com/ernestyu/AINotePro/issues/4#issuecomment-7348460776)（“同意实施并转写为SPEC”）。用户在设计交接对话中进一步明确同意生成 Cancel 后保留有效结果，并指示核查通过后发布代码开发任务。2026-12-02 独立架构复审 PASS，R01–R06 均已关闭，无阻断事项。技术设计冻结基准为 [1488a6f9d70edeafe59f796dec843a1fc413858c](https://github.com/ernestyu/AINotePro/commit/1488a6f9d70edeafe59f796dec843a1fc413858c)；本次只同步授权、冻结状态及相应历史合同表述，不改变技术设计。架构 PASS 不等于实现审计、真实运行验收或发布授权。  
**证据：** 本文的现状是固定源码静态阅读；未运行真实 Anki 或真实模型。API 参数、结束标记及 GUI 行为均需下文验收，不把设计写成现有功能。  
**范围：** Text Generation、所需配置/文档/测试；不增加异步网络框架、全局调度、日志数据库、主动关闭在途 HTTP、模型发现超时设置或 Audio 功能。

| Issue | 合同位置 |
|---|---|
| ANP-01 | §2、§3、§7 |
| ANP-02 | §3 |
| ANP-03 | §4、§7 |
| ANP-04 | §5、§7 |
| ANP-05 | §6、§7 |

## 1. 现状与影响面

- `TextProvider` 返回字符串；`openai_text.py` 使用 OpenAI Chat Completions，`ollama_text.py` 普通文本和 data URL 视觉走 `/api/chat`，非 data URL 视觉走 `/v1/chat/completions`。后一路径是选择不同输入的既有分支，不是请求失败后的自动重试。三条路径目前非流式；后一路径使用 OpenAI 响应形状但调用 Ollama `_apply_reasoning`，此差异不能因格式转换悄悄改变 Reasoning 行为。`remove_think_tags` 与 `clean_html_output` 在 Provider 清洗，后者删除换行，Advanced 通过 `preserve_output` 避免后者。
- OpenAI 文本默认单值 timeout 60、视觉 90；Ollama 300，Advanced B>1 在 `text_tab.py` 覆盖为 300。Requests 的单值用于连接及读取等待，非绝对总时长。`_diagnostics.py` 现将部分输入及输出限制错误合并，日志只含摘要，环境变量也可开启 Debug。
- Easy `GenerationWorker.run` 提交全部 Future，线程池只有一个执行者；`progress.canceled` 连接工作线程对象的 `cancel`，其事件循环被 `run` 占用可能延迟；`as_completed` 的取消分支提前 break。OCR 在 GUI 线程对选中笔记逐次同步网络并调用 `update_field_content`，进度显示不证明当前 HTTP 时可接收取消。
- Advanced `generate_batches` 有 `BatchRequestGate`、三次无进展停止、按 Note ID 验证及重试。返回后检查取消早于写入 accepted；`AdvancedBatchLedger.stage_batch_result(cancelled=True)` 会把 accepted 一并标取消；`AdvancedCommitCoordinator.start` 和 `commit_validated_results` 共用同一取消标志阻止提交。窗口关闭也设置该标志。`BatchRunResult` 保有 accepted/current pending/not started 分区；写入有快照复核、逐笔记结果、CollectionOp、Undo 及不确定性报告。
- `ConfigManager` 将配置保存在 `user_files/user_config.json`，读实例快照，`_replace_raw` 在 `_CONFIG_LOCK` 下读最新值并原子替换。TextTab 构造时保存配置快照，不能依赖该实例看见其他窗口修改。根入口未注册 Add-ons Config 动作；另有 `ainotepro/config.py` 的旧 Anki 配置接口，不能凭其存在认定它是现行权威配置。`tests/test_advanced_batch.py`、`test_advanced_coordinator.py` 等包含旧取消行为断言，须有针对性改写，不能把原断言当新合同。

## 2. 通用请求接口与协议（ANP-01）

保留同步 Requests 及现有 Provider/worker 结构。定义内部 `TextResponse`，至少包括 `content: str`、`protocol_complete: bool`、`finish: normal | output_limit | other | unknown`、`usage: dict | None`、`request_id: str`。协议完成与模型结束原因是两个独立事实；`unknown` 表示服务未提供或无法识别原因，不能伪造为 normal，也不自动视为失败。错误继续使用 `ProviderRequestError`，增加受控类别或字段，绝不把原始异常直接展示在 UI。Provider 增加返回该结果的内部调用入口；原 `generate`/`generate_with_image` 字符串调用方可用薄包装适配，也可一次迁移所有真实调用方，但不得让既有模型检查、Easy、Advanced 或测试替身意外收到对象。Advanced 明确取得结束状态；Schema 模式在 JSON 解析前取得原始正式答案，解析后再对 Easy 的 content 做现有清洗。Off 模式 Easy 保持当前清洗；Advanced 保持 `preserve_output`。

- OpenAI-compatible 设置 `stream: true`，以 HTTP `stream=True` 增量读取 SSE；正确处理 UTF-8 分段、CRLF、空行、注释、同一事件多行 data、事件错误及 `[DONE]`。拼接 `choices[0].delta.content`；已知分离字段如 `delta.reasoning_content` 或 `delta.reasoning` 单独记录，不拼进答案。对多个 choice 只使用请求约定的首 choice；不把空 usage chunk 当作答案。`finish_reason=stop` 为 normal，`length` 为 output_limit；明确的拒绝、过滤或其他异常结束为 other，保留受控标识且不作为成功答案；未提供或不认识的原因记 unknown。收到 `[DONE]` 并成功解码即协议完成；协议完成而无 finish 时将完整内容送后续模式验证，不要求猜测结束原因。`[DONE]` 本身不证明 length，unknown 不得触发截断恢复。
- Ollama `/api/chat` 设置 `stream: true`，逐行解码 NDJSON，累积 `message.content`，`message.thinking` 单列；必须观察到 `done: true`，记录 `done_reason`（已知 stop / length 映射，未知或缺失为 unknown）、最终统计；有 `done: true` 而无原因时仍将完整内容送后续验证。嵌入 error 的事件即失败。历史视觉 OpenAI 路径使用 SSE 解析与 OpenAI Schema 参数，不复用 NDJSON 解析。考虑服务版本差异，真实服务验证结果决定支持表，不以端点名称推断能力。
- 协议完成且 finish 为 normal 或 unknown 时：Easy/OCR 依其模式验证或清洗后处理；Advanced B=1 要求完整合法对象，Schema 批量要求完整合法外层，Schema Off 批量保留既有独立 JSONL 行验证。unknown 下任何不完整 Schema 文档不得作截断恢复；明确异常 finish、缺少协议完成标记、错误或断流均失败。非流式兼容路径以完整 HTTP 响应及可解析的响应结构作为协议完成依据，缺少结束原因亦按 unknown 处理。
- `<think>...</think>` 仍按既有文本清洗合同处理；不能把没有单独分类的文本臆称 reasoning。部分字节、缺终止标志、错误事件、解码或网络异常均为传输/协议失败，丢弃本次部分输出，先前已接受结果保留。使用上下文管理确保响应关闭；已取消不主动关闭在途响应。
- 只有首个流式请求在**任何响应内容之前**收到可识别的结构化“stream 参数不支持”明确拒绝，才可进行一次 `stream:false` 兼容重发；普通 400、认证、429、超时、断流、空响应、任何已收到的流数据均不是证据。实现维护最小、逐 Provider 由测试和真实响应证明的代码/字段白名单；未能证明时不重发并报告不兼容。每次重发必须重新过 §4 门禁并有新请求 ID，绝不静默撤销 Schema。兼容请求返回完整 JSON 后读取对应 message/finish_reason/usage；若结束原因不可用标 unknown。

## 3. 超时（ANP-02）

仅 Text 生成及能力检查采用 `(connect=15, read=300)` 秒；移除 Advanced 的覆盖和 Provider 文本/视觉分歧。300 秒是 socket 两次收到数据间最长等待，包括首次响应头/首字节等待与后续等待；持续收到数据超过 300 秒允许继续。Requests 不提供可靠的端到端总时限，首响应前排队与预填充不可从客户端准确区分，均报告读取等待超时；连接超时单独标识。接收到 TCP 字节并不一定有完整 SSE 事件，日志应区分首字节/首事件，只在确实观测到时报告。

非流式明确兼容路径建议 `(15, 900)` 秒：本地大批生成可能需 600 秒，900 秒提供有限余量，但不是无限等待或总时长保证；不增 UI 设置。模型列表沿用原短超时。不得将生成期间超过 300 秒直接当超时。异常按现有受限重试规则处理，取消后不再重试。

## 4. 取消、调度与写入（ANP-03）

### 4.1 原子发送边界

每次实际 HTTP 尝试（首发、批次重试、非流式重发）在 Provider 内、构造完请求且紧邻 `requests.post` 前调用统一门禁。调用 `gate.try_start(register)` 与 UI 调用 `gate.set()` 同锁，注册成功定义为本次请求已开始：即使线程尚未进入 Requests，也视为在途，允许发出并完整处理；取消先获得锁则绝不发出。锁不跨网络调用；这是可实现、可测试的线性化边界，不声称物理发包与点击的精确时间顺序。调度器的批次激活和计数随首个实际尝试同一注册回调执行；兼容重发增加 HTTP 尝试数但不重复激活外层批。Provider 包装与测试替身都要适配，禁止调度器和 Provider 各自二次登记同一次请求。门禁在能力检查中亦适用对应任务生命周期。

### 4.2 Easy 与 OCR

UI 线程直接调用线程安全 gate 的 `set`，不依赖投递到忙碌 worker 的 Qt slot。Easy 可保留单工作者线程池，也可简化为同一后台线程的顺序循环；若保留 Future，开始前每个 Future 经门禁，停止派发并取消排队项，仍收集并交付已发请求的结果，不能在 `as_completed` 因取消 break。结果和完成信号按同一发送者顺序交付；在主线程处理已完成结果后才给最终回执，分别统计成功写入、失败、未发送。沿用 `_apply_generated_text_result` 与主线程逐张 `update_note()` 写入；不使用已弃用的旧版 checkpoint 接口，也不新增整批 Undo 分组；生命周期失效时不得访问销毁的 widget 或失效 collection。

OCR 把网络工作移至现有 worker/QThread 模式，主线程预备不可变笔记 ID、源文本及图片引用，worker 逐次调用 `generate_with_image`，结果经信号回主线程按原 `update_field_content` 流程处理；不得在线程中访问 `mw.col` 或 QWidget。保留无图片、vision-unsupported 处理及结果统计，避免一次错误被重复记两次。对大量媒体，允许逐笔准备/提交以限制内存，但主线程不得被单次 HTTP 阻塞。进度对话框 Cancel 必须在第 8 次请求运行中可交付：第 8 次完成处理后不发第 9 次。用户界面应显示正在等待当前请求，不把关闭进度窗口等同于请求已停止。

### 4.3 Advanced 与生命周期

按 `compile -> gate -> HTTP -> parse -> validate all -> accepted -> cancel check -> retry/next` 顺序执行；发生网络错误时保留先前 accepted，取消优先禁止后续发送。完成当前响应的记录扫描和重复 ID 判定后一次性合并 accepted，再停止。示例 20 已 accepted、下一批返回 18 且中途 Cancel：安全时提交 38，不重试其余 2。

拆分 `generation_stop` 与 `write_safety_stop`：前者仅阻止新 HTTP，不能传入 commit 的取消参数；后者由窗口/collection 生命周期及写入阶段真实不安全事件触发，维持 `commit_validated_results` 的逐笔记保护。生成任务的 Cancel 在 GENERATING、FINALIZING、COMMITTING 的任何时点以及重复点击均只设置前者，不能因阶段变化改作写入取消，也不能丢弃有效结果。只有窗口/Collection 生命周期或确实不安全的独立事件才能触发后者；不增设写入取消按钮，也不回溯声称已写入项撤销。关闭窗口、Profile/Collection 关闭或更换必须使 safety stop 生效；不能把无 widget 误当安全许可证。提交前及 CollectionOp 实际运行入口验证同一个活动 collection 身份及仍可用；提交排队后生命周期变化仍由 safety stop 和权威回调决定。无法证明安全时不启动/不继续写入，结果说明未提交或不确定，不能保证 38 条必然写入。

`_finish_advanced_requests`/coordinator/ledger 分开处理两种标志；取消生成时 accepted 标为 validated，pending 中已请求但未获有效的标 not-generated，未发的标 not-started；先前 commit 结果仅由权威 callback 分类。复用 run_id、弱引用与 active coordinator、快照比对、单次提交和 Undo；写入异常、Undo 合并异常的既有 commit-uncertain/persisted-undo-uncertain 语义不变。关闭与回调竞态不得双提交或访问失效 collection。每项结果有唯一终态。

## 5. JSON Schema（ANP-04）

### 5.1 设置与能力测试

在 Text 的 Reasoning 同行加入 Off/On，默认 Off，Easy/Advanced 切换不影响。配置通过 ConfigManager 原子更新，用户设置身份为 `(provider_key, configured_service_endpoint_identity, model)`：服务地址按该 Provider 的配置与规范化规则确定，保留影响路由的路径及非凭据查询；不可仅按 host、显示名或 model 判等，也不以凭据作为身份。对于 Ollama，以用户配置的规范化服务地址为身份，内部 `/api/chat` 与 `/v1/chat/completions` 是实际协议路径，不是两个用户开关。可以用身份安全摘要作为键，不持久化 URL 用户信息、API Key 或其他凭据。

**内部路径和验证失效：** On 是全局模型设置，四种模式均根据各自实际协议发送 Schema；视觉路径拒绝时明确报错，不静默关闭或降级。文本探针不证明视觉能力。正常切换模型时，可恢复同一 Provider、当前服务配置下该模型的 On/Off 和已验证状态；重启亦然。用户保存的服务 Endpoint 发生实质变化时，原子使该 Provider 下所有模型的旧验证失效，并令受影响状态 Off；即使之后改回原地址也不恢复旧验证，须重新 Off→On 探测。未保存的编辑不触发失效；规范化后完全相同的地址不视为实质变化；切换 Provider 不等于修改 Endpoint。插件根据输入选择内部路由不触发失效。可采用单一配置代次或定向清除旧验证来实现，必须处理跨窗口并发更新和检查中的迟到结果；不得引入按时间失效或能力数据库。服务版本、凭据变化不自动触发复验，真实请求仍须处理拒绝。

Off→On 先保持 Off 并禁用相关控制，使用 `AsyncTask`/现有 Provider 异步发实际短请求：Prompt 固定要求 `{"value":"hello"}`，Schema 的 value enum 为每次使用安全随机值 `schema_test_<随机>`，该随机值不得进入 Prompt。只有协议正常完成、结束原因为 normal 或 unknown、严格解析的唯一 value 等于该随机值才通过；拒绝 Schema、返回 hello、非法对象、auth、网络/超时分别告知，均不保存 On。使用身份、配置代次及单次检查序号防止切换模型/endpoint、其他窗口修改 Endpoint、地址改回或关闭窗口后的迟到结果更新 UI 或持久化；并发保存失败回滚显示 Off。On→Off 立即原子保存；检查、生成运行时不得将未验证配置生效。已保存 On 的模型切换或重启不重新发测试；实际生成时失败直接提示。新增配置只做定向更新，保护其他 Provider、音频、提示词与未知字段。

### 5.2 请求与格式

OpenAI Chat 路径发送 `response_format: {"type":"json_schema","json_schema":{"name":"ainotepro_output","strict":true,"schema":S}}`；Ollama `/api/chat` 发送 `format: S`；兼容视觉使用前者。能否支持 `strict` 和动态 Schema 必须以目标服务实测为准，明确拒绝即非重试的 `schema-unsupported`，不自动改用 JSON mode 或关闭 Schema。不会承诺所有兼容服务支持这些参数。

四种 `S`：Easy/OCR 是仅含必需字符串 `content` 的 object；Advanced 单条是以所有目标字段名为 required、值为字符串、`additionalProperties:false` 的 object；B>1 是仅含 required `records` 数组的 object，数组项为仅含 required `note_id` 字符串和 `fields` object 的 object，fields 如单条，note_id enum 为本次 pending 的字符串 ID。各对象禁止额外属性；数组不要以固定数量阻止恢复不完整记录。用户目标字段名通过 JSON 编码，不拼接成不安全字面量。服务端 Schema 是约束而不是本地验证替代品。每个重试按剩余 ID 重建 Schema 及 Prompt。针对不同协议的 Schema 子集不兼容时报告错误，不扩大约束能力。

Easy/OCR 保留原任务指令，追加仅输出指定 `content` 对象的指令；先原样严格解析唯一字段、字符串、有效 Unicode 和大小，再提取字符串，之后运行原有 think/HTML 处理并写入。Advanced B=1 在原 `compile_prompt` 的字段合同上与 Schema 一致；B>1 使用 `compile_batch_instruction` 而非旧 JSONL 尾部，附加唯一 records 数组协议。Off 下 B=1 的 Prompt 和解析保持原状，B>1 保持 JSONL；用户 Prompt 不需重写。

### 5.3 截断与严格验证

**协议完成且 finish 为 normal 或 unknown，Schema On，B>1：** 必须验证完整文档外层是且仅是一个带 `records` 数组的 JSON 对象，数组闭合、根对象闭合且无尾随垃圾；再逐条验证。根对象重复键、缺失/额外键、非数组、分隔符错误、损坏或不完整的 JSON 语法导致外层结构无法确认时整次零接受，不能把它当截断。语法完整但单条记录有重复键、字段集合/类型错误、非法常量或 Unicode、超单记录大小时，只拒绝该记录；其余独立有效记录可接受。JSON 不允许的语法（例如缺逗号或非法转义）不同于可完整定位的记录级语义错误，不能通过猜测恢复其他记录。

**明确 `output_limit`、Schema On、B>1：** 完整文档按以上规则处理；不完整时只允许从严格识别的唯一根 `records` 数组开头起按顺序逐项解码，接受在截断处之前已经完整解码的记录，遇到未完成项停止。最后完整对象后的空白直接到流末尾时，即使未生成逗号或 `]` 也允许纳入验证；若出现逗号后截断亦允许此前完整项。已出现的非法分隔符、额外根键、非预期前缀或可确认的外层语法错误导致整个响应拒绝；不跳过坏语法、不修补、不搜索任意大括号。若尾部未生成，无法声称已检查未生成内容，按明确截断合同只验证已观察到的前缀。普通结束或原因 unknown 的不完整文档不适用此恢复。

**共同记录验证：** 不能对完整响应使用遇到任何重复键就立即抛异常的全局 `object_pairs_hook`，否则第 20 条重复键会丢掉前 19 条。可用标准库解析时保留对象键值对及其重复信息，或先验证固定外层结构、按 JSON 语法逐项定位/解码，再对每项使用保留重复信息的 decoder；无需通用修复器。外层重复键单独判定，记录及嵌套 fields 的重复键使该记录无效。按原始 UTF-8 切片计量：总响应 >20 MiB 整次零接受，单记录 >1 MiB 仅拒绝该记录，不能用重新序列化绕开限制。使用深度/资源限制使恶意嵌套有限失败。

先收集全部可解析记录再判重复 ID：唯一且明确的合法字符串 ID 即使其 fields 无效也计入该 ID 的出现次数；同 ID 多次出现则该 ID 的所有记录均不接受。记录的 note_id 字段本身重复、缺失、非字符串或未知时不能猜测其身份；本记录无效，不凭不可信值给其他合法 ID 制造重复。随后复用现有严格校验（字段集合、非空字符串、非法常量、Unicode 等）；accepted、pending 的更新一次性完成。完整响应的单记录错误不能变成整份文档的全局 duplicate-key 异常。

Schema Off 正常完成的响应保留现有 JSONL 逐行规则，明确 output_limit 时同样复用完整行。网络异常/未确认协议完成时整次传输失败，不恢复本次片段；输入上下文超限或请求参数拒绝立即停止，不自动缩批；单条截断需完整合法输出才能接受，否则失败/既有零进展策略。可靠结束原因不可用时不能猜测为 output_limit。输出截断有进展则重试剩余，无进展进入既有三次无进展机制；若取消则先接受已验证记录，再不重试。
## 6. Config 与终端诊断（ANP-05）

在根 `__init__.py` 通过 Anki Add-on Manager 的自定义 Config action 注册入口，打开只含 Debug Logging 的小对话框；由它读取和更新 ConfigManager 的 `text.debug_logging` 唯一字段，不创建第二份 Anki `config.json` 权威设置。Anki 对版本与该入口的可用性需真实集成验证；注册失败必须可见，不能声称 Config 已可用。保存用 `_replace_raw` 的定向变更，失败保留旧值并提示。中英文说明写明终端可能输出完整卡片/提示词/模型回复、仅在主动开启时输出，建议处理终端记录；同步相关 PRIVACY/README 中直接冲突内容。

在每次 HTTP 尝试紧邻门禁处，通过锁保护的 ConfigManager **只读最新磁盘字段**得到 bool，不重新构造可能触发迁移的 manager、也不刷新任务参数；一次请求固定该快照直到结束。若读取失败，按 Off 处理并输出不含敏感值的配置读取失败提示；不能虚称已开启。已有窗口/批次下一次尝试生效。移除 `AINOTEPRO_DEBUG` 覆盖，Off 保持摘要。

**脱敏范围修订（用户明确授权）：** 用户在第六轮实现审计后的讨论中明确同意简化 Debug 脱敏。本条及 §7 的独立配置/日志验收项替代原跨片段、跨类别、最长未决凭据前缀及多层编码匹配合同。Debug 是默认关闭、用户主动开启的本地终端调试功能，不是完整的信息防泄漏系统；接受凭据恰好跨输出片段或类别、以非字面编码形式出现时可能未被识别的剩余风险。其余技术合同保持不变。

每次 HTTP 独立产生 request ID；在 `_diagnostics` 的受控上下文中保存 start、debug、ID，Provider 传回结果/异常，调度层用同 ID 报告 requested、validated、pending、是否重试和原因。若某尝试没有启动，不生成伪请求完成记录。On 记录实际准备发送的序列化 body（包括最终 Prompt、reasoning 参数和 Schema），不输出 HTTP 请求认证头；请求 URL 日志仅保留安全的 scheme/host/port，省略用户名、密码、路径、查询及 fragment。请求体日志副本省略 data URL 与 Ollama images Base64 内容，以媒体类型（已知时）及长度代替。对于当前请求已知的非空 API Key 和 URL 认证凭据，若完整字面值出现在待输出的请求体、响应文本、错误文本或相关诊断元数据中，使用简单的完整字符串替换；优先在普通文本或日志副本的字符串值中替换，再采用标准 JSON 序列化。结构化错误保留可安全输出的字段和值，不重复输出同一个错误对象；不为寻找凭据片段而跨字段拼接或递归匹配后缀。

流式 reasoning、answer 及 error 按当前收到的文本片段独立处理并实时按序输出，不等待后续片段进行脱敏，不维护跨片段、跨类别或跨请求的凭据前缀缓冲区，不维护第二层编码缓冲区，不要求对 JSON 转义、Unicode 转义或其他多层编码表示实施额外凭据匹配。使用标准日志格式化与 JSON 序列化，保留正常文本中的换行、引号、反斜杠及 Unicode 信息。不能保证识别卡片正文内用户自行输入的私人信息或非完整字面凭据，因此保留隐私提示，提醒用户谨慎保存和分享终端记录。脱敏只作用日志副本，原始请求、响应、验证及写入不变。

保留诊断异常隔离：配置读取、日志准备、脱敏、序列化、增量输出、结束统计或错误输出失败时，按安全方式降级或省略受影响日志，不以未脱敏的原始内容作为回退；诊断异常不得阻止实际请求、Schema 探针、合法结果接受、写入、统计及任务结算。reasoning/answer 分开标识，对未分类内容如实标 unavailable；多请求日志每行带 ID，使用局部锁防止混行，不能为输出改变业务内容。结束日志包含服务提供的 finish reason、首事件及总耗时、真实 usage（Ollama 原生统计映射亦标明原字段），缺失值标 N/A，不由请求参数推断模型实际 reasoning。解析完成后记录现有验证和调度结果；已取消时 retry=no，传输正常则仍记录正常结束。不得为诊断额外发请求或二次解析实际 HTTP 响应。

## 7. 联合不变量及验收矩阵

生成设置和输入在任务开始冻结；唯一例外是每个实际 HTTP 开始时读取最新 Debug。Schema 检查与正式生成均使用相应协议和诊断；首次 streaming 明确拒绝后若用户已取消，兼容重发被 gate 阻止。对于明确 length 且 Schema 的 18/20，先严格验证并接受 18，取消则 18 加前批已接受结果进入安全提交，不取消则只请求剩余 2。对协议完成且 normal 或 unknown、但缺记录按现有重试；对网络断流不使用片段。任何新增 Schema 拒绝分类不得被现有 unknown 三次重试吞掉。发送、完成、解析与实际写入计数分别记录，不能把验证成功当写入成功。

| 层次 | 验收场景与可观察结果 |
|---|---|
| 独立 Python/HTTP | SSE 与 NDJSON 将多字节 UTF-8、转义、换行、reasoning/answer、结束 chunk 拆分；完成拼接一致；错误事件、缺终止、断流失败；stop/length/未知及 usage 如实映射；完整协议结束但无 finish 的合法答案在四模式进入正常验证，unknown 的不完整 Schema 不恢复；缺结束标志失败。历史 Ollama 视觉走 SSE；测试 Provider 返回类型及现有调用方。 |
| 独立 HTTP | 模拟连接失败、首次读取和中途读取超时；虚拟时钟或短等效间隔证明持续数据无总时长上限；非流式 900 秒语义与模型列表短超时。仅证明明确 stream 不支持可一次重发；取消发生在两尝试之间时重发数为零。 |
| 独立调度/Qt | 门禁在取消前后两种顺序、排队 Future、当前请求失败或正常、重复 Cancel 在 FINALIZING/COMMITTING 不阻止安全提交、连续三次无进展、不可重试错误；Easy/OCR/Advanced 四种模式请求数精确，结果不丢不重复；run_id 和完成信号仅结算一次。 |
| 独立解析 | 四模式 Schema 与 Prompt、随机 enum 能力测试通过/忽略/拒绝；模型切换恢复设置；Endpoint 修改、改回、重启及跨窗口旧探针均不能复活旧验证；On 后 Ollama 两种视觉路径均发送 Schema，拒绝时不降级。完整数组第20条重复键时前19条仍可接受；根重复键拒绝全份；明确截断18/20、最后完整对象紧接截断、零有效、重复键/ID、未知 ID、转义及嵌套、上限及非法 Unicode；normal 非法 JSON 和断流不能恢复。 |
| 独立写入 | accepted 与 pending 分区、用户生成取消与 lifecycle stop 分离；CollectionOp 前/排队中/写入中关闭、快照冲突、更新/Undo 错误、不确定状态；不双提交、不虚报回滚。 |
| 独立配置/日志 | 两窗口及两请求间切换 Debug、进行中不变、保存失败；日志关联当前实际 body、错误、reasoning、usage、验证与 retry；不输出认证头、URL 认证信息或图像 Base64；当前日志处理单元中完整出现的已知字面凭据被替换；普通文本按片段实时输出，标准 JSON 序列化保留正常转义和 Unicode，结构化错误不重复输出；并发日志 ID 明确、无混行；诊断异常不影响请求、Schema 探针、结果、写入和结算，原始结果不变，不可用标 N/A。跨片段、跨类别凭据拼接、最长前缀缓冲及多层编码匹配不再是验收要求。 |
| 真实 Anki | 在独立 Profile 和合成笔记/媒体验证插件加载、Add-ons Config、Qt Cancel 事件实际可达、OCR 第 8 张在途取消、Easy 与 Advanced 结果、窗口关闭/collection 切换、CollectionOp、Undo、终端和配置持久化。不得操作用户正式库。 |
| 真实模型 | 分别记录 llama.cpp OpenAI 路径、Ollama 原生及其 OpenAI 视觉路径实际版本、请求/finish 形状；测试 streaming、length、Schema 探针和四模式实际能力；不把文本探针作为视觉证明。Bonsai 实际提供哪些 reasoning/usage 需另记录。 |

本节原始矩阵为验收要求，不是执行报告。用户已确认最终验收完成（ACCEPTED）；独立测试与真实场景的原始证据范围见实现记录，不以用户裁决或模拟测试虚报未获得的单项执行结果。既有 GitHub Actions 不启动 Anki，不能代替后两层；不得创建、修改或主动触发工作流。网络/真实服务不可用时按 BLOCKED/NOT_VERIFIED 报告，不虚报通过。

## 8. 独立判断与待核查

1. **取消与安全的冲突和追溯：** 历史 `docs/specs/2026-11-08-text-advanced-multi-note-batch-SPEC.md` 第 105、115 行，以及 BAT-16、BAT-30 中“生成 Cancel 后丢弃 accepted、不再开始提交/同一取消标志进入 commit”的部分，由本 SPEC §4 的生成取消语义正式替换；BAT-30 中安全生命周期、排队后权威回调和单次结算等仍保留。现有 `tests/test_advanced_batch.py::test_cancel_after_first_batch_keeps_not_started_partition` 和 `tests/test_advanced_coordinator.py::test_cancel_before_queuing_discards_all_accepted` 等旧断言须按两类标志分别修订，原先针对真实写入安全停止的测试不能一并删除。Issue v2 与本轮用户直接要求保留结果；关闭期间无法证明 Collection 安全时不承诺提交。历史文档保留原文，无需重新裁决已明确的生成取消决定。
2. **Config 权威源：** Anki 原生 JSON 编辑器及本项目 user_config 是不同存储。推荐 Add-on Manager 自定义 Config action 打开专用开关并调用 ConfigManager，避免双写同步；是否被目标 Anki 版本显示必须实测。若目标版本不支持该注册，实施前提出可审查替代方案，不能静默改放主面板。
3. **兼容证据：** 不同服务可能忽略 Schema、缺少 stream 结束原因或拒绝严格 schema；能力探针只能验证当前身份基本文本 Schema。明确错误白名单和协议结束映射须以受控测试及目标服务响应为证，不把泛化猜测当事实。若无法识别明确不支持 streaming，选择报错，不盲目再发；若无可靠 length，不能恢复截断。
4. **成本：** 流式连接通常更早暴露输出，不减少模型 token/生成时间；Schema 探针 Off→On 多一次短请求，批量部分失败仅重发未完成笔记；非流式兼容在明确拒绝时最多多一次尝试。单 worker 与局部解析较引入异步框架、通用 JSON 修复器或持久调度系统更少维护状态。日志开启产生大量终端输出，默认关闭。
5. **本 SPEC 审查与实施授权：** 独立架构复审 PASS，用户明确实施授权已核实；当前冻结合同可交开发组实施。真实环境、所支持 Anki 版本和模型服务响应尚未验证；如发现与合同不可兼容的重大问题，先集中报告证据、备选与影响，不擅自改变用户决定。
