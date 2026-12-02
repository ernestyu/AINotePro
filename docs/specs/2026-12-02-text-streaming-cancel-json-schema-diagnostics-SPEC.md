# Text Streaming、取消、JSON Schema 与诊断技术 SPEC

**状态：DRAFT / NOT AUTHORIZED FOR IMPLEMENTATION**  
**源码基线：** `main` / `8e13bb8baa4becc96b9a4470834d7145c990a5ea`（以下简称基线）。  
**设计来源：** [Issue #4 v2](https://github.com/ernestyu/AINotePro/issues/4)，本轮检查时 Issue 无评论；其正文记录早前用户决定，但也明确说转述不是实施授权。本次用户直接要求编写 SPEC，并直接重申四模式取消、Schema、调试等产品合同；这授权设计和提交草案，不授权开发。历史 SPEC 仅供核对；本草案中与历史取消条款冲突的部分，是拟议替换，须经审查及用户授权后实施。  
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

保留同步 Requests 及现有 Provider/worker 结构。定义内部 `TextResponse`，至少包括 `content: str`、`finish: normal | output_limit | unknown`、`usage: dict | None`、`request_id: str`；成功路径还应能记录协议终止是否已确认。错误继续使用 `ProviderRequestError`，增加受控类别或字段，绝不把原始异常直接展示在 UI。Provider 增加返回该结果的内部调用入口；原 `generate`/`generate_with_image` 字符串调用方可用薄包装适配，也可一次迁移所有真实调用方，但不得让既有模型检查、Easy、Advanced 或测试替身意外收到对象。Advanced 明确取得结束状态；Schema 模式在 JSON 解析前取得原始正式答案，解析后再对 Easy 的 content 做现有清洗。Off 模式 Easy 保持当前清洗；Advanced 保持 `preserve_output`。

- OpenAI-compatible 设置 `stream: true`，以 HTTP `stream=True` 增量读取 SSE；正确处理 UTF-8 分段、CRLF、空行、注释、同一事件多行 data、事件错误及 `[DONE]`。拼接 `choices[0].delta.content`；已知分离字段如 `delta.reasoning_content` 或 `delta.reasoning` 单独记录，不拼进答案。对多个 choice 只使用请求约定的首 choice；不把空 usage chunk 当作答案。`finish_reason=stop` 为 normal，`length` 为 output_limit；其他值保留原始受控标识并按非成功/unknown 处理，不能假装 normal。收齐协议终止及可信 finish 后才交付。`[DONE]` 本身不证明 length；若缺乏 finish 则标 unknown，不能截断恢复。
- Ollama `/api/chat` 设置 `stream: true`，逐行解码 NDJSON，累积 `message.content`，`message.thinking` 单列；必须观察到 `done: true`，记录 `done_reason`（已知 stop / length 映射，未知保持 unknown）、最终统计。嵌入 error 的事件即失败。历史视觉 OpenAI 路径使用 SSE 解析与 OpenAI Schema 参数，不复用 NDJSON 解析。考虑服务版本差异，真实服务验证结果决定支持表，不以端点名称推断能力。
- `<think>...</think>` 仍按既有文本清洗合同处理；不能把没有单独分类的文本臆称 reasoning。部分字节、缺终止标志、错误事件、解码或网络异常均为传输/协议失败，丢弃本次部分输出，先前已接受结果保留。使用上下文管理确保响应关闭；已取消不主动关闭在途响应。
- 只有首个流式请求在**任何响应内容之前**收到可识别的结构化“stream 参数不支持”明确拒绝，才可进行一次 `stream:false` 兼容重发；普通 400、认证、429、超时、断流、空响应、任何已收到的流数据均不是证据。实现维护最小、逐 Provider 由测试和真实响应证明的代码/字段白名单；未能证明时不重发并报告不兼容。每次重发必须重新过 §4 门禁并有新请求 ID，绝不静默撤销 Schema。兼容请求返回完整 JSON 后读取对应 message/finish_reason/usage；若结束原因不可用标 unknown。

## 3. 超时（ANP-02）

仅 Text 生成及能力检查采用 `(connect=15, read=300)` 秒；移除 Advanced 的覆盖和 Provider 文本/视觉分歧。300 秒是 socket 两次收到数据间最长等待，包括首次响应头/首字节等待与后续等待；持续收到数据超过 300 秒允许继续。Requests 不提供可靠的端到端总时限，首响应前排队与预填充不可从客户端准确区分，均报告读取等待超时；连接超时单独标识。接收到 TCP 字节并不一定有完整 SSE 事件，日志应区分首字节/首事件，只在确实观测到时报告。

非流式明确兼容路径建议 `(15, 900)` 秒：本地大批生成可能需 600 秒，900 秒提供有限余量，但不是无限等待或总时长保证；不增 UI 设置。模型列表沿用原短超时。不得将生成期间超过 300 秒直接当超时。异常按现有受限重试规则处理，取消后不再重试。

## 4. 取消、调度与写入（ANP-03）

### 4.1 原子发送边界

每次实际 HTTP 尝试（首发、批次重试、非流式重发）在 Provider 内、构造完请求且紧邻 `requests.post` 前调用统一门禁。调用 `gate.try_start(register)` 与 UI 调用 `gate.set()` 同锁，注册成功定义为本次请求已开始：即使线程尚未进入 Requests，也视为在途，允许发出并完整处理；取消先获得锁则绝不发出。锁不跨网络调用；这是可实现、可测试的线性化边界，不声称物理发包与点击的精确时间顺序。调度器的批次激活和计数随首个实际尝试同一注册回调执行；兼容重发增加 HTTP 尝试数但不重复激活外层批。Provider 包装与测试替身都要适配，禁止调度器和 Provider 各自二次登记同一次请求。门禁在能力检查中亦适用对应任务生命周期。

### 4.2 Easy 与 OCR

UI 线程直接调用线程安全 gate 的 `set`，不依赖投递到忙碌 worker 的 Qt slot。Easy 可保留单工作者线程池，也可简化为同一后台线程的顺序循环；若保留 Future，开始前每个 Future 经门禁，停止派发并取消排队项，仍收集并交付已发请求的结果，不能在 `as_completed` 因取消 break。结果和完成信号按同一发送者顺序交付；在主线程处理已完成结果后才给最终回执，分别统计成功写入、失败、未发送。沿用 `_apply_generated_text_result`、Undo checkpoint 与主线程写入；生命周期失效时不得访问销毁的 widget 或失效 collection。

OCR 把网络工作移至现有 worker/QThread 模式，主线程预备不可变笔记 ID、源文本及图片引用，worker 逐次调用 `generate_with_image`，结果经信号回主线程按原 `update_field_content` 流程处理；不得在线程中访问 `mw.col` 或 QWidget。保留无图片、vision-unsupported 处理及结果统计，避免一次错误被重复记两次。对大量媒体，允许逐笔准备/提交以限制内存，但主线程不得被单次 HTTP 阻塞。进度对话框 Cancel 必须在第 8 次请求运行中可交付：第 8 次完成处理后不发第 9 次。用户界面应显示正在等待当前请求，不把关闭进度窗口等同于请求已停止。

### 4.3 Advanced 与生命周期

按 `compile -> gate -> HTTP -> parse -> validate all -> accepted -> cancel check -> retry/next` 顺序执行；发生网络错误时保留先前 accepted，取消优先禁止后续发送。完成当前响应的记录扫描和重复 ID 判定后一次性合并 accepted，再停止。示例 20 已 accepted、下一批返回 18 且中途 Cancel：安全时提交 38，不重试其余 2。

拆分 `generation_stop` 与 `write_safety_stop`：前者仅阻止新 HTTP，不能传入 commit 的取消参数；后者由窗口/collection 生命周期及写入阶段真实不安全事件触发，维持 `commit_validated_results` 的逐笔记保护。用户在 GENERATING 点击 Cancel 仅设置前者；FINALIZING/COMMITTING 中再次发生的用户写入取消沿用现有写入保护并如实提示其作用，不回溯声称已写入项撤销。关闭窗口、Profile/Collection 关闭或更换必须使 safety stop 生效；不能把无 widget 误当安全许可证。提交前及 CollectionOp 实际运行入口验证同一个活动 collection 身份及仍可用；提交排队后生命周期变化仍由 safety stop 和权威回调决定。无法证明安全时不启动/不继续写入，结果说明未提交或不确定，不能保证 38 条必然写入。

`_finish_advanced_requests`/coordinator/ledger 分开处理两种标志；取消生成时 accepted 标为 validated，pending 中已请求但未获有效的标 not-generated，未发的标 not-started；先前 commit 结果仅由权威 callback 分类。复用 run_id、弱引用与 active coordinator、快照比对、单次提交和 Undo；写入异常、Undo 合并异常的既有 commit-uncertain/persisted-undo-uncertain 语义不变。关闭与回调竞态不得双提交或访问失效 collection。每项结果有唯一终态。

## 5. JSON Schema（ANP-04）

### 5.1 设置与能力测试

在 Text 的 Reasoning 同行加入 Off/On，默认 Off，Easy/Advanced 切换不影响。配置通过 ConfigManager 原子更新，存储每个 `(provider_key, actual_chat_endpoint, model)` 的开启和已验证身份；endpoint 使用同 Provider 相同的 URL 构造/规范化规则，包含路径和非凭据查询中实际影响路由的部分，不存 URL 用户信息或 API Key。可以使用该身份的安全摘要作键，但不能仅按 host、显示名称或 model 判等。Ollama 原生和兼容视觉是不同实际 endpoint；基础测试覆盖当前文本路径，不宣称视觉路径已验证，实际 OCR 拒绝时明确报错，不降级。模型切换读取对应配置；endpoint 变化使用新身份默认 Off，切回精确原身份可恢复其已保存设置。凭据、服务版本变化无法被此身份检测，真实调用仍要处理拒绝。

Off→On 先保持 Off 并禁用相关控制，使用 `AsyncTask`/现有 Provider 异步发实际短请求：Prompt 固定要求 `{"value":"hello"}`，Schema 的 value enum 为每次使用安全随机值 `schema_test_<随机>`，该随机值不得进入 Prompt。只有正常结束、严格解析的唯一 value 等于该随机值才通过；拒绝 Schema、返回 hello、非法对象、auth、网络/超时分别告知，均不保存 On。使用身份及单次检查序号防止切换模型/endpoint 或关闭窗口后迟到结果更新 UI；并发保存失败回滚显示 Off。On→Off 立即原子保存；检查、生成运行时不得将未验证配置生效。已保存 On 的模型切换或重启不重新发测试；实际生成时失败直接提示。新增配置只做定向更新，保护其他 Provider、音频、提示词与未知字段。

### 5.2 请求与格式

OpenAI Chat 路径发送 `response_format: {"type":"json_schema","json_schema":{"name":"ainotepro_output","strict":true,"schema":S}}`；Ollama `/api/chat` 发送 `format: S`；兼容视觉使用前者。能否支持 `strict` 和动态 Schema 必须以目标服务实测为准，明确拒绝即非重试的 `schema-unsupported`，不自动改用 JSON mode 或关闭 Schema。不会承诺所有兼容服务支持这些参数。

四种 `S`：Easy/OCR 是仅含必需字符串 `content` 的 object；Advanced 单条是以所有目标字段名为 required、值为字符串、`additionalProperties:false` 的 object；B>1 是仅含 required `records` 数组的 object，数组项为仅含 required `note_id` 字符串和 `fields` object 的 object，fields 如单条，note_id enum 为本次 pending 的字符串 ID。各对象禁止额外属性；数组不要以固定数量阻止恢复不完整记录。用户目标字段名通过 JSON 编码，不拼接成不安全字面量。服务端 Schema 是约束而不是本地验证替代品。每个重试按剩余 ID 重建 Schema 及 Prompt。针对不同协议的 Schema 子集不兼容时报告错误，不扩大约束能力。

Easy/OCR 保留原任务指令，追加仅输出指定 `content` 对象的指令；先原样严格解析唯一字段、字符串、有效 Unicode 和大小，再提取字符串，之后运行原有 think/HTML 处理并写入。Advanced B=1 在原 `compile_prompt` 的字段合同上与 Schema 一致；B>1 使用 `compile_batch_instruction` 而非旧 JSONL 尾部，附加唯一 records 数组协议。Off 下 B=1 的 Prompt 和解析保持原状，B>1 保持 JSONL；用户 Prompt 不需重写。

### 5.3 截断与严格验证

`normal` + Schema：必须严格解析完整 JSON 文档、外层只有 records 数组，然后逐条检查；合法文档有无效记录时仅接受独立有效项并重试剩余。`output_limit` + B>1：先尝试完整文档；若不完整，**仅**在严格确认文档根对象的唯一预期 `records` 数组开头后，以 `JSONDecoder.raw_decode` 按数组顺序解析完整项，并要求每项后是合法逗号或 `]`；遇到不完整项立即停止，不能修补、跳过损坏项或扫描任意大括号。若已解析项之后出现完整但非法的分隔符或额外外层键，拒绝整份恢复，不将格式错误当作截断；不接受裸数组或任意前缀。允许在最后一个完整记录之后结束，此记录有效。将全部可解析项先收集再进行跨项重复 ID 检查，同 ID 出现多次则全拒绝该 ID。对象重复键由 `object_pairs_hook` 拒绝；非法常量、代理项、未知/非字符串 ID、缺/多字段、空白值均按既有严格验证处理。统一总响应上限 20 MiB、单记录 UTF-8 上限 1 MiB；总限额超出整个响应零接受，单记录超限不得影响完整文档中其他可解析合法项。实现应将现有 JSONL 验证提取成公共记录验证，而非通过重新序列化绕过原始大小及重复键检查。

Off 时正常完整响应保留现有 JSONL 的逐行规则；明确 output_limit 时同样复用完整行。网络异常/未确认协议结束、正常结束但 Schema 文档非法，均不能使用截断恢复；输入上下文超限或请求参数拒绝立即停止，不自动缩批；单条截断需完整合法输出才能接受，否则失败/既有零进展策略。可靠结束原因不可用时不能猜测为 output_limit。输出截断有进展则重试剩余，无进展进入既有三次无进展机制；若取消则先接受已验证记录，再不重试。安全解析不得忽略重复根键、非法转义、字符串内大括号、超限及恶意嵌套；解析失败必须有限结束。

## 6. Config 与终端诊断（ANP-05）

在根 `__init__.py` 通过 Anki Add-on Manager 的自定义 Config action 注册入口，打开只含 Debug Logging 的小对话框；由它读取和更新 ConfigManager 的 `text.debug_logging` 唯一字段，不创建第二份 Anki `config.json` 权威设置。Anki 对版本与该入口的可用性需真实集成验证；注册失败必须可见，不能声称 Config 已可用。保存用 `_replace_raw` 的定向变更，失败保留旧值并提示。中英文说明写明终端可能输出完整卡片/提示词/模型回复、仅在主动开启时输出，建议处理终端记录；同步相关 PRIVACY/README 中直接冲突内容。

在每次 HTTP 尝试紧邻门禁处，通过锁保护的 ConfigManager **只读最新磁盘字段**得到 bool，不重新构造可能触发迁移的 manager、也不刷新任务参数；一次请求固定该快照直到结束。若读取失败，按 Off 处理并输出不含敏感值的配置读取失败提示；不能虚称已开启。已有窗口/批次下一次尝试生效。移除 `AINOTEPRO_DEBUG` 覆盖，Off 保持摘要。

每次 HTTP 独立产生 request ID；在 `_diagnostics` 的受控上下文中保存 start、debug、ID，Provider 传回结果/异常，调度层用同 ID 报告 requested、validated、pending、是否重试和原因。若某尝试没有启动，不生成伪请求完成记录。On 记录实际准备发送的序列化 body（包括最终 Prompt、reasoning 参数和 Schema），不记录认证头；剔除 URL 用户名、密码、查询及路径中的潜在凭据，已知 API Key 即使出现在错误、正文中也替换；data URL 与 Ollama images base64 替换为类型及长度，绝不修改实际请求。错误响应也先脱敏后输出；不能保证识别卡片正文内用户自行输入的所有私人信息，因此提示风险。实时按序输出增量，reasoning/answer 分开标识，对未分类内容如实标 unavailable；多请求日志每行带 ID，使用局部锁防止混行，不能为输出改变业务内容。结束日志包含服务提供的 finish reason、首事件及总耗时、真实 usage（Ollama 原生统计映射亦标明原字段），缺失值标 N/A，不由请求参数推断模型实际 reasoning。解析完成后记录现有验证和调度结果；已取消时 retry=no，传输正常则仍记录正常结束。不得为诊断额外发请求或二次解析。

## 7. 联合不变量及验收矩阵

生成设置和输入在任务开始冻结；唯一例外是每个实际 HTTP 开始时读取最新 Debug。Schema 检查与正式生成均使用相应协议和诊断；首次 streaming 明确拒绝后若用户已取消，兼容重发被 gate 阻止。对于明确 length 且 Schema 的 18/20，先严格验证并接受 18，取消则 18 加前批已接受结果进入安全提交，不取消则只请求剩余 2。对 normal 但缺记录按现有重试；对网络断流不使用片段。任何新增 Schema 拒绝分类不得被现有 unknown 三次重试吞掉。发送、完成、解析与实际写入计数分别记录，不能把验证成功当写入成功。

| 层次 | 验收场景与可观察结果 |
|---|---|
| 独立 Python/HTTP | SSE 与 NDJSON 将多字节 UTF-8、转义、换行、reasoning/answer、结束 chunk 拆分；完成拼接一致；错误事件、缺终止、断流失败；stop/length/未知及 usage 如实映射。历史 Ollama 视觉走 SSE；测试 Provider 返回类型及现有调用方。 |
| 独立 HTTP | 模拟连接失败、首次读取和中途读取超时；虚拟时钟或短等效间隔证明持续数据无总时长上限；非流式 900 秒语义与模型列表短超时。仅证明明确 stream 不支持可一次重发；取消发生在两尝试之间时重发数为零。 |
| 独立调度/Qt | 门禁在取消前后两种顺序、排队 Future、当前请求失败或正常、连续三次无进展、不可重试错误；Easy/OCR/Advanced 四种模式请求数精确，结果不丢不重复；run_id 和完成信号仅结算一次。 |
| 独立解析 | 四模式 Schema 与 Prompt、随机 enum 能力测试通过/忽略/拒绝；模型和 endpoint 切换及迟到响应。完整数组部分无效、length 18/20、零有效、重复键/ID、未知 ID、转义及嵌套、上限及非法 Unicode；normal 非法 JSON 和断流不能恢复。 |
| 独立写入 | accepted 与 pending 分区、用户生成取消与 lifecycle stop 分离；CollectionOp 前/排队中/写入中关闭、快照冲突、更新/Undo 错误、不确定状态；不双提交、不虚报回滚。 |
| 独立配置/日志 | 两窗口及两请求间切换 Debug、进行中不变、保存失败；日志关联当前实际 body、错误、reasoning、usage、验证与 retry；密钥、认证 URL 和图像 Base64 不泄露；不可用标 N/A。 |
| 真实 Anki | 在独立 Profile 和合成笔记/媒体验证插件加载、Add-ons Config、Qt Cancel 事件实际可达、OCR 第 8 张在途取消、Easy 与 Advanced 结果、窗口关闭/collection 切换、CollectionOp、Undo、终端和配置持久化。不得操作用户正式库。 |
| 真实模型 | 分别记录 llama.cpp OpenAI 路径、Ollama 原生及其 OpenAI 视觉路径实际版本、请求/finish 形状；测试 streaming、length、Schema 探针和四模式实际能力；不把文本探针作为视觉证明。Bonsai 实际提供哪些 reasoning/usage 需另记录。 |

本轮没有执行上述实现测试；均为未来验收要求，状态 **NOT_VERIFIED**。既有 GitHub Actions 不启动 Anki，不能代替后两层；不得创建、修改或主动触发工作流。网络/真实服务不可用时按 BLOCKED/NOT_VERIFIED 报告，不虚报通过。

## 8. 独立判断与待核查

1. **取消与安全的冲突：** 基线旧 SPEC、测试明确要求取消后丢弃 accepted；Issue v2 与本轮用户直接指令要求保留。依 §4 限定替换生成取消语义，生命周期和写入安全独立保留；关闭期间无法证明 Collection 安全时不承诺提交。无需重新裁决已明确的生成取消决定。
2. **Config 权威源：** Anki 原生 JSON 编辑器及本项目 user_config 是不同存储。推荐 Add-on Manager 自定义 Config action 打开专用开关并调用 ConfigManager，避免双写同步；是否被目标 Anki 版本显示必须实测。若目标版本不支持该注册，实施前提出可审查替代方案，不能静默改放主面板。
3. **兼容证据：** 不同服务可能忽略 Schema、缺少 stream 结束原因或拒绝严格 schema；能力探针只能验证当前身份基本文本 Schema。明确错误白名单和协议结束映射须以受控测试及目标服务响应为证，不把泛化猜测当事实。若无法识别明确不支持 streaming，选择报错，不盲目再发；若无可靠 length，不能恢复截断。
4. **成本：** 流式连接通常更早暴露输出，不减少模型 token/生成时间；Schema 探针 Off→On 多一次短请求，批量部分失败仅重发未完成笔记；非流式兼容在明确拒绝时最多多一次尝试。单 worker 与局部解析较引入异步框架、通用 JSON 修复器或持久调度系统更少维护状态。日志开启产生大量终端输出，默认关闭。
5. **本草案审查与实施授权：** 待独立架构把关；用户明确授权实施后才进行代码修改。真实环境、所支持 Anki 版本和模型服务响应尚未验证；如发现与合同不可兼容的重大问题，先集中报告证据、备选与影响，不擅自改变用户决定。
