# AINotePro — UtterFolio Studio 接入与本地 TTS 多语言候选 SPEC

日期：2026-12-08  
状态：**DRAFT / NOT AUTHORIZED**，待独立设计审计、架构把关与用户实施授权。用户要求提交候选 SPEC 供审计，不授权实现。

固定基线：
- [AINotePro c22f957e7f1877c843c05e74521fb4d6dd681561](https://github.com/ernestyu/AINotePro/tree/c22f957e7f1877c843c05e74521fb4d6dd681561)。
- [UtterFolio Studio 0922ab170ec209c8091b998c4fd0a2bfe3e81e83](https://github.com/ernestyu/utterfolio-studio/tree/0922ab170ec209c8091b998c4fd0a2bfe3e81e83)。
- [UtterFolio Lite c8d13a53ebe66c989801e07028f3dfa8d3130772](https://github.com/ernestyu/utterfolio-lite/tree/c8d13a53ebe66c989801e07028f3dfa8d3130772)。用户报告 Lite 可运行，不等于全部语言均完成实际合成验收。

遵循 AGENTS.md、agents/design-audit.md、docs/DEVELOPMENT-WORKFLOW.md。本阶段仅此候选规范；不修改现行架构文档。批准后仅替换本文件明确涉及的 Audio V2 合同，其余继续有效；现行四 Voice 实现优先于历史三 Voice 描述。

## 1. 用户决定、候选方案及范围

| ID | 决策 | 授权状态 |
|---|---|---|
| U01 | Breeze 像 Kokoro 一样在现有 Audio Tab 中使用；模型与推理服务继续独立运行 | 用户明确目标 |
| U02 | 启动时发现 Studio 当前保存的所有音色，含默认及新增；插件运行期间不要求自动发现新增声音，下次启动再检查 | 用户明确决定 |
| U03 | 将启动定义为新建 Audio 界面会话首次使用 Studio，关闭再打开重新发现；不必重启 Anki | 候选解释，待审 |
| D01 | Studio 新增只读 /list_voices，插件新增 breeze_gradio，复用 Gradio transport 及原 Audio V2 流程 | 候选 |
| D02 | 每 Voice 可选 Delivery instruction（空）及 CFG（1）；Seed 固定42 | 候选，可简化为固定默认值，待裁决 |
| D03 | 同步解除 AINotePro 内 Kokoro 纯英语限制，复用 Lite 的多语言能力 | 候选，须明确批准才替换历史 Audio V2 §12/13 |
| D04 | 保持 Audio V2 加法迁移及兼容 Library 导入导出，避免旧版静默丢数据 | 候选，版本策略见 §5 |

无论 D02/D03 是否获批，U01/U02 可独立实现。禁止自动启动或安装模型、实时同步、文件监听、全局后台服务、局域网远程 URL、重型 SDK、并行批量、Studio 音色设计/导入/删除/Settings 嵌入插件、Text 功能改动及提前发布。

候选比较：直接读取 Studio 资产文件需要共享路径且可能遗漏运行时音色；裸 Gust API 不含应用显示名称、需另处理 PCM/MP3；只读 Studio Gradio API 可复用现有实际注册表、名称、MP3转换、并发与服务部署，不需新数据库或额外进程，因此推荐。硬编码16个默认 ID 不满足后续保存音色发现要求。

## 2. 现状与受影响代码

AINotePro:
- services/provider_factory.py 注册 edge_tts、kokoro_gradio；services/audio/kokoro_gradio.py 标准库 urllib 访问 /gradio_api/info、/gradio_api/call/synthesize POST + SSE GET，下载三个输出中的两个 MP3 并校验一致性。_endpoint 要求三参数，_voice_choices 与 generate 仅接受 af/am/bf/bm。
- config/audio_profiles.py：schema_version=2、VOICE_SLOTS=4，provider_configs 分开保存；migrate_audio 已有旧 Edge 与三至四 slot 迁移；validate_audio 强制 Kokoro language=en、locale/accent/gender 前缀一致。config/manager.py 负责原子配置、revision 与迁移。
- ui/tts_tab.py：_capture/_apply_draft/_provider_changed/_set_languages/_populate_voice/_probe/_preview/on_generate_tts/_next 等含 Kokoro 专用分支。探测已有 request ID、draft revision、URL、关闭状态检查；每笔记均匀随机四 Voice 中启用声；_next 注入 base_url，音频数据走 _commit、来源保护与 Undo。
- core/prompt_bundle.py 的 provider/voice 白名单及 _profiles 目前只接受 Edge/Kokoro；ConfigManager 及 GitHub/本地 Library 导入导出必须联合检查，不能仅扩展 validator。core/manager.py::generate_audio_for_field 等旧入口需核查不可绕过安全编排。
- core/audio_preview.py 管理临时 MP3，core/audio_provenance.py 按文件哈希确证来源；不重写这些机制。

Studio:
- scripts/webui.py::build 中公开 /synthesize 为 text, voice, speed, instruction="", seed=42, cfg_scale=1；返回两个 MP3 路径和 status。隐藏 Textbox 用于 API voice ID，无音色枚举；WebUI State 为浏览器会话私有。
- src/breeze_client.py::Client.voices() 读取 Gust /v1/voices 中 saved=true；voice_labels(names) 读取显示标签。src/voice_catalog.py 提供分类及 registered: 前缀。启动由 supervisor 导入缺失的 assets/voices。当前仓库16个已认可美式音色，但实际 registry 才是权威。
- Lite 的 /synthesize 保持三参数三输出；隐藏 API dropdown 提供完整原生 ID 枚举。WebUI 语言筛选不限制 API 参数；G2P 由 Lite 自行管理。

## 3. Studio 只读音色 API

3.1 新增命名 Gradio /list_voices，零输入、一个 JSON 输出，不触发合成、不需要 API Key。使用现有 Gradio 5.49.1 命名 API 协议（例如隐藏按钮绑定只读函数）。返回对象：

```json
{
  "schema_version": 1,
  "voices": [
    {
      "id": "registered:us_female__94bdf4a3e0e24dd59e19ae73bbfa4bb3",
      "name": "Warm — Emma",
      "language": "en",
      "category": "us_female",
      "accent": "American",
      "gender": "Female"
    }
  ]
}
```

示例并非固定枚举或客户端默认值。使用 Client.voices()、Client.voice_labels(names)，分类复用 CLASSIFIED/CATEGORIES。ID 必须是 synthesis 接受的 exact registered:<native ID>。en/us_female、en/us_male、en/uk_female、en/uk_male、zh/zh_female、zh/zh_male 映射 American/British/Mandarin × Female/Male。未分类历史 ID 不猜测语言/性别：language=null、category="registered"、accent=null、gender=null，name 缺标签用 native ID。AINotePro 在独立 Reference voices 类别显示此类声音；已分类声音不混入。重复显示名通过 ID 区分，必要时显示 ID；ID 唯一。不传 ref_text、codec codes、WAV、路径、Prompt、推理设置或用户笔记。

3.2 POST /gradio_api/call/list_voices {"data":[]} → event_id；GET /gradio_api/call/list_voices/<event_id> SSE complete，预期外层结果为单元素数组，元素为上述对象。不能假设普通 GET 或直接 JSON REST，真实 Gradio wire format 必须实测（含 /info 参数/返回定义）。列表成功但为空表示在线无音色，不是连接失败。标签缺失可回退 native ID；读取失败、Gust 离线或响应不完整报错，不能伪装空列表。无需为短暂注册变化引入事务锁；实际生成仍校验声音存在。

3.3 合成合同不变，插件显式发送 [text, id, speed, instruction, 42, cfg_scale]，不依赖 Gradio 客户端补默认参数；若 D02 不批准，后3参数固定 "",42,1。服务端已有长度6000、速度0.7–1.3、instruction 最大2000字符、CFG 1–4、uint32 seed 约束；客户端同时校验。Breeze Provider 只接受保存的原生声音，不调用设计或克隆接口。

3.4 Studio 测试：默认16资产存在时正确列出；保存新声后下一次 API 获取包含新声，删除后消失；重复标签、缺标签、legacy、空列表、Gust 离线、非法 ID；检查 JSON 无私有字段；旧 /synthesize 合同及 WebUI 不变。先交付 Studio 固定接口提交，再接插件，两仓库记录对应 SHA。

## 4. AINotePro 连接、启动发现与界面

4.1 Provider ID breeze_gradio，显示 Breeze TTS (UtterFolio Studio)，默认 http://127.0.0.1:7861。Kokoro 旧 ID 不改，可在显示名加 UtterFolio Lite。URL 沿用 loopback HTTP、hostname/port、禁止凭据/路径/query/fragment、禁止重定向、localhost 解析及同源文件下载；直接连接禁用系统 HTTP proxy，避免笔记发往代理。不得凭端口开放或 UI 标题证明兼容。

4.2 将已有 transport 的 HTTP、有限 JSON/SSE、文件 URL、MP3 下载/结构及一致性验证提取为小型共用函数；不复制整个 provider、不建通用插件框架。Kokoro 保持其 schema 验证；Breeze probe 校验 /synthesize 精确六参数及三返回、/list_voices 零参数单 JSON 返回，再请求列表。整个 probe 共用10秒 deadline（含排队/SSE），限制响应2 MiB及音色数量（候选最多1000，超限报错不截断），严格校验版本、唯一 ID、分类一致性、单行显示名长度及字段类型。名单无效整次失败；不自动猜测。MP3 大小仍20 MiB。异常分类保留 failed_probe/failed_synthesis/failed_download/failed_validation；不得输出全文笔记、隐藏路径或完整响应。

4.3 发现生命周期：新 Audio 界面拥有仅内存的 Studio snapshot，按规范化 provider+base_url 区分。初次激活 Studio 或打开已保存 Studio Profile 时后台探测一次；同一界面换 Profile/切换 Provider 又回同一 URL、调整参数、开始 Preview/批次，不重新发现成功名单。用户修改 URL 后丢弃该快照并探测新 URL；首次失败、离线或明确连接失败可 Retry。成功状态不需刷新按钮（可隐藏/禁用 Retry）；关闭界面丢弃快照。用户添加声音后当前会话不要求看到，关闭重开才再次发现。不启用轮询、监听、后台定时或全局持久缓存，不在 Anki 全局启动阻塞 UI。若删除当前声音，快照仍可能包含它，实际合成由服务器拒绝；当前请求失败，无隐式换声、重新抽签或写入，下次启动标记该保存 ID 不可用。

4.4 探测与 Qt：独立 worker，不阻塞主线程；现有 request ID、窗口/会话身份、provider、URL、草稿版本匹配后才应用响应；陈旧结果不可覆盖其他 Profile/URL/选择。不得因普通草稿修改持续重复网络探测；可对相同 endpoint 已验证 snapshot 重新过滤当前草稿，不带入过期选择。Checking/Unavailable/Ready · N voices/Ready · No saved voices 分开显示；空/失败禁用需要音色的 Preview/Generate，允许配置/保存/删除 Profile；Edge/Kokoro 独立。

4.5 保留紧凑四 Voice 区块和音频 tab 入口。Provider 顶部 Language 选项按 Studio 返回的已分类语言（English/Chinese）及 Reference voices 类别过滤，每 slot 保留 Accent/Gender 或等价 Voice Category 与原 Voice combo，显示服务 name，itemData=exact ID。语言是 Profile 范围，四 slot 可混合相同语言口音/性别；Reference voices 单独显示未知语言声音，不推断性别。离线时使用已保存语言/分类/ID 显示 Unavailable / saved（最近保存名称仅提示），不默认选新声。改变语言/分类不隐式替换已启用声；不匹配配置不得生成，用户明确重选或禁用清除不匹配 ID 后才成为有效新配置。速度 UI -30..+30% 映射 0.7..1.3，Volume/Pitch 不支持且不发送。D02 批准时每 Voice 提供紧凑 optional instruction 和 CFG 控制；Seed 固定42。Profile save/restore、Preview、字段、Replace、Generate、Cancel 原位置及语义保留。

## 5. Profile、迁移与库同步（D04）

5.1 保留 audio/profile schema_version=2、原 Profile ID、名称、last_profile_id、legacy_edge_v1_done、source/destination、random_strategy=uniform_per_note。provider 增加 breeze_gradio。每个 profile 新增独立 breeze_gradio config，不改旧两套内容：

```json
{
  "base_url": "http://127.0.0.1:7861",
  "language": "en",
  "voices": [
    {"enabled": false, "voice": "", "name": "", "category": "us_female", "accent": "American", "gender": "Female", "speed": 1.0, "instruction": "", "cfg_scale": 1.0, "preview_text": ""},
    {"enabled": false, "voice": "", "name": "", "category": "us_male", "accent": "American", "gender": "Male", "speed": 1.0, "instruction": "", "cfg_scale": 1.0, "preview_text": ""},
    {"enabled": false, "voice": "", "name": "", "category": "uk_female", "accent": "British", "gender": "Female", "speed": 1.0, "instruction": "", "cfg_scale": 1.0, "preview_text": ""},
    {"enabled": false, "voice": "", "name": "", "category": "uk_male", "accent": "British", "gender": "Male", "speed": 1.0, "instruction": "", "cfg_scale": 1.0, "preview_text": ""}
  ]
}
```

默认全部禁用、无固定 ID；name 可选提示，不是 identity。language=en/zh/registered；registered 时 category=registered, accent/gender=null；已分类 ID 与 slot category/accent/gender 和语言一致。结构校验独立于实时可用性，离线合法 ID 可保存/加载。保持现有严格跨字段结构：改变筛选后不匹配的旧 slot 暂为无效草稿，不能保存为不一致的正式配置；提示用户明确重选或禁用并清除不匹配 ID；不得自动修改原 Profile。禁用空 ID 合法。D02 若取消，instruction/cfg_scale 不纳入新 UI 配置，传固定默认。其余字段、unknown keys 及 Text 凭据不改动。

5.2 migrate_audio 深复制，先完成已有旧 Edge 和三 slot 升级，再仅为确实缺失 breeze_gradio 的 Profile 加入四 slot disabled 默认。已存在但畸形的新配置不是缺失，拒绝修复覆盖。无需真实服务在线。幂等、一次性备份原配置、原子写、revision 冲突保护、不复活删除 Profile、不填补用户未选 voice、不更改 Edge/Kokoro 当前选择及速度。ConfigManager default、snapshot、save、import 均统一执行迁移/验证，不能依赖一般 deep merge 吞掉 provider 独立配置。旧版 downgrade 不承诺使用新 provider，保留升级前备份且不得静默降级覆盖。

5.3 core/prompt_bundle.py 的 _PROVIDER_FIELDS/_VOICE_FIELDS/_profiles 及校验、merge_audio_profiles、manager 导入/导出、GitHub Library 同步均核查。旧 AINotePro.library version=1 可无损导入；补 disabled Studio 默认及旧 locale，不丢旧数据。候选导出策略：所有 Profile 可无损投影为旧 Edge/英文 Kokoro 合同且 Studio config 完全为未使用默认时沿用 v1（省略默认 Studio）；其余使用 version=2，显式含新字段，旧插件应拒绝不认识的版本而非静默丢失。若现有 GitHub 库同步跨版本策略不能安全支持此选择，审计提出更简单明确的版本门槛，冻结前决定；不能未经授权使旧客户端覆盖新配置。新版本严格验证 v1/v2，不允许 v1 夹带扩展而被剥离；不改 Text prompt 内容及凭据、库限额、ID/合并规则。不导出动态 snapshot、音频、路径、编码、授权/凭据。测试 v1 import/export、v2 roundtrip、本地及 GitHub 导入/导出、旧版拒绝 v2、不跨 provider 串值。

## 6. Kokoro 多语言候选（仅 D03 批准实施）

保持现有 kokoro_gradio ID、3参数 schema、旧英文 profile、端口、评级及显示习惯。使用同一份 native prefix 映射服务探测/结构验证/Qt 筛选/配置转换；仅根据服务 API schema 实际 enum，不手工宣称所有54音色可合成；老只英语服务仍工作。支持 language=en/zh/ja/es/fr/hi/it/pt，locale 与 accent/gender：af/am→en-US American；bf/bm→en-GB British；zf/zm→zh-CN Mandarin；jf/jm→ja-JP Japanese；ef/em→es Spanish；ff/fm→fr French；hf/hm→hi Hindi；if/im→it Italian；pf/pm→pt-BR Brazilian。末字母 f/m 对应 Female/Male；只显示非空实际分组。英文官方评级保留，其他可用已核实官方元数据，无则 Unrated，不创造风格。语言匹配检查须随 provider profile language、每 slot locale/voice 一致；旧 en-US/en-GB 默认不变，转换无损，禁用空 slot 合法。改变语言不自动替换已配置声音。连接探测仍遵旧 Kokoro 合同，不强制 Lite 新增 endpoint；G2P 缺失在合成时明确失败，插件不自动安装。Edge 多语言不变。
如 D03 未授权，不修改 Kokoro 英语范围、配置及 UI；共用传输仍须回归现有 Kokoro 行为。

## 7. 合成、批处理、安全与性能

7.1 create_provider("audio","breeze_gradio",...) 新路由返回 bytes；Breeze generate 校验有效 registered ID、非空文本最大6000、速度/CFG 有限数值且合法、instruction 长度及控制字符规则与 Studio 相同。完整六参数请求；Gradio event_id/SSE、完成三输出、状态字符串、同源两个 MP3 路径及哈希一致性（复用现有 validate_mp3）后才返回 bytes。不要将服务器文件路径写入 Anki 或删除服务端文件。现有 HTTP 429、队列/合成/下载失败分类；不自动重发合成或回退 Provider。

7.2 现有 queue=120s、process=300s、total=420s 是 Kokoro 适配器限额；Studio 暂沿用同一限额作为候选，实际 Gradio simple-call SSE 可能只有 heartbeat/complete，无法可靠识别处理中；审计必须检查当前 _consume_events 对无阶段事件的120s误判。最小修正候选：若无可信阶段信号，统一以有限 total deadline（420s）等待，不能凭 heartbeat 猜测运行状态；有可靠阶段事件才应用相应阶段限额。保持真实网络读取/总时限覆盖下载，超时不自动重发；6000字是输入上限不是420s内成功承诺。更长请求/新超时 UI 不在本阶段。现有 M4短句热 RTF约1.45（Studio validation.md），3–6s 音频约4–9s生成是估计；不承诺批量速度，无额外 LLM 请求/token。顺序一次一张，复用服务串行 GPU queue。

7.3 _preview、on_generate_tts、_next 必须对两本地 Provider 使用正确 ready 状态/URL、冻结完整 Voice 参数、6000 字边界。预览不写入 collection；随机从四个已启用且已通过可用性检查的 Voice 均匀取一个，并带该 Voice 全部参数。任何启用声不在 snapshot 或筛选不一致，开始前明确阻断，不修改随机权重。批次 snapshot 不受会话 UI 或新音色改变；取消停止后续请求且迟到结果不写入（遵当前 Audio _next done 检查），不新增远程取消承诺。现有安全停止、关闭/Collection 失效、写前比较、字段 HTML 与 sound tag、Skip/Replace、Undo、provenance 规则完全保留；新 Provider record provider=breeze_gradio。不得增加第二媒体链或借文件名推断归属。
7.4 错误时无媒体或字段写入，单张失败沿用现有计数/继续规则；系统性故障按现行安全停止，不自动换 Provider。日志只记必要类别与 note ID，不泄露全文、prompt 或凭据。生成 MP3 成功不代表声学内容完整或质量合格，须用户试听。

## 8. 实施顺序和测试

仅批准后：先 Studio list_voices + 接口测试；再 AINotePro 配置/库迁移与 transport/Provider；最后 Qt 接线、回归、真实 Anki 测试。两个仓库分别固定提交；不要改 Lite 服务，除非独立审计发现必须修复且用户批准。不大规模重构 Audio/Qt。禁止主动创建、修改、触发或依赖 GitHub Actions/runner。测试使用本地独立 Profile、合成笔记、模拟 HTTP 与实际 Mac 服务，真实用户数据不得触碰。

| ID | 必测验收 |
|---|---|
| T01 | Studio 实际 Gradio info/list SSE；默认16（以实际 registry 为准）、新增/删除、legacy/空/离线、重复名、缺标签；仅 metadata；synthesize 旧参数和输出回归。 |
| T02 | Provider Factory；旧 Kokoro三参数与 Studio六参数区分；错误服务/URL/redirect/proxy、非同源下载、恶意 JSON/ID/重复/超限、无阶段 SSE、queue/total deadline、429、损坏/不同 MP3、失败不重发。 |
| T03 | 新 Audio 会话首次发现一次；同会话切换 Voice/Profile/Provider、Preview/Generate 不重新发现；Studio 新增声音当前不出现；重开出现；失败 Retry、变更 URL、过期回调、关闭、删除已选声不替换/不写入；空名单不伪装失败。 |
| T04 | 四 Voice 各参数独立、语言/分类、真实 ID/名称、重名、离线恢复、速度/默认值；D02批准则 instruction/CFG 按 slot 保存/随机/传递；没有未支持控件误传。 |
| T05 | 旧 Edge/三 slot/V2 四 slot 迁移无损、幂等、备份、坏数据拒绝、revision、删除不复活；新旧 Profile/Library v1/v2 roundtrip、GitHub 导入导出、旧客户端拒绝不兼容数据、Text 数据不变。 |
| T06 | D03批准则 8语言/9口音、实际 subset、英文评级、旧英语服务、旧 locale、G2P failure；未批准则完整纯英语 Kokoro 回归。 |
| T07 | Preview 不写媒体；1/10/100 合成测试笔记、随机参数冻结、空/超长/HTML、已有音频 Skip、确证 Replace、写前冲突、Cancel/close/迟到、媒体写失败/Undo、来源记录、旧入口不绕过；Edge 和 Kokoro 回归。 |
| T08 | 真实 Mac/Anki：先启动 Studio/Lite；独立测试 Profile 中实际探测、试听、合成、重开音色发现、关闭服务失败及 Retry；至少英语不同性别两种声音，已有中文音色时实测中文（无则记录 NOT_VERIFIED，不为测试自动造声）；D03批准则逐个可用语言验证。MP3 在 Anki 内可播放，移动同步按现行发布门槛。 |
| T09 | 本地测试命令及结果、固定 SHA、打包依赖、未验证平台/条件明确；没有新 SDK、模型、自动服务、实时同步、额外 LLM 请求或真实库数据变更。 |

独立审计必须覆盖配置/Library、完整 Qt 线程及可达入口，而非只看 Provider 函数。设计审计、架构 PASS、用户实施授权、技术 PASS、用户最终验收各自独立。此候选仅静态研究，未执行代码或真实 Anki；当前无实施/发布授权。
