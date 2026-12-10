# AINotePro — UtterFolio Studio 接入与本地 TTS 多语言候选 SPEC

日期：2026-12-08（第六版，B01–B03 架构把关精简）  
状态：**PENDING IMPLEMENTATION AUDIT**（第二轮审计整改 F14/F15/F18/F20 及代表性真实 T08 验收已完成，提交独立技术复审；未自行宣布最终验收）。固定实施依据：用户实施授权（2026-12-08）及 SPEC 固定基线 `46d5e6a6c673ffae1df2d28dd3b4da7074831dc4`。关联实施提交：UtterFolio Studio 接口分支 `feat/list-voices-api` 固定提交 `7db88cf17d24cf6ac72ef410516d16bbb3d96f60`；UtterFolio Lite 接口分支 `fix/public-synthesize-api-name` 固定提交 `5736ea016f687221be0dc122a625e091ba33683d`（已修复 Gradio 6 `/synthesize` 冲突，L01/L01-T 已解除原 BLOCKED）；AINotePro 开发分支 `feat/utterfolio-studio-audio-integration`。最新本地及真实环境验证：Studio 41 tests PASS；Lite 在真实 Gradio 6.30.0 与 5.49.1 下均 3 tests PASS；AINotePro 124 headless tests PASS（skipped=2）、37 offscreen PyQt6 + 真实 Anki 26.9.3 `Collection` tests PASS（skipped=9，含同实例 `close/reopen` 拦截 `{"cancelled": 2}`）；代表性真实 `Gust` + Studio Gradio 5.49.1（16 个已保存音色 `/list_voices`、Preview MP3/`QMediaPlayer` 状态与临时文件清理、临时 Anki 写入与单步 Undo、停服 `Retry` 恢复）PASS；代表性真实 `Kokoro-MLX` + Lite Gradio 6.30.0（54 音色、英语与西班牙语/法语及临时 Anki 写入、缺省可选 G2P 的中文/日文安全报错传递）PASS。仍为 **NOT_VERIFIED** 范围：物理扬声器人耳听觉播放、桌面有头 Anki 主程序人工交互、未安装额外 G2P 语言的实际发音推理、真实远端 GitHub API 同步（无适用测试仓库/凭据）及非 macOS 平台。首版 12d42f833c3a71b06e0672100b969733b9c0ae42 的独立技术设计审计裁决 FAIL；第二版 bc7f632f01d54ac553af7648a9e86c4b8a303064 的第二轮独立审计裁决 BLOCK，F01–F04 修订方向总体合理但尚未全部确认关闭，新增 F05/F06。第三版 0059155c9f43afe1250b045a2e8030c19119dc57 的第三轮独立审计仍裁决 BLOCK；F05/F06 设计整改通过，F02 核心版本转换、SHA 与重试合同通过，新增 F07/F08/F09。第四版 4da52c38e79beb00cd6dc1074adcb16b07abae9b 的第四轮独立审计裁决 FAIL，正式关闭 F01–F09，新增 F10/F11/F12。第五版 b27b59b4e732014c7ca75e264d51a65f7cf586b0 获第五轮独立技术设计 PASS（F01–F12 关闭）。新版架构把关规则复核撤回此前 ARCHITECTURE PASS，裁决 ARCHITECTURE BLOCK（B01–B03）；第六版完成 B01–B03 精简后通过独立技术设计审计及独立架构把关，并获得用户实施授权（2026-12-08）。

固定基线：
- [AINotePro c22f957e7f1877c843c05e74521fb4d6dd681561](https://github.com/ernestyu/AINotePro/tree/c22f957e7f1877c843c05e74521fb4d6dd681561)。
- [UtterFolio Studio 0922ab170ec209c8091b998c4fd0a2bfe3e81e83](https://github.com/ernestyu/utterfolio-studio/tree/0922ab170ec209c8091b998c4fd0a2bfe3e81e83)。
- [UtterFolio Lite c8d13a53ebe66c989801e07028f3dfa8d3130772](https://github.com/ernestyu/utterfolio-lite/tree/c8d13a53ebe66c989801e07028f3dfa8d3130772)。用户报告 Lite 可运行，不等于全部语言均完成实际合成验收。

遵循 AGENTS.md、agents/design-audit.md、agents/architecture-review.md、docs/DEVELOPMENT-WORKFLOW.md（治理基线 0a03fdbe38fc6ee841992e17480146b2fcfba2f3，SPEC 分支同步 1279f0a0e2dab5fb3ad4992df5f208fc4c40dfd0）。本阶段仅此候选规范；不修改现行架构文档。批准后仅替换本文件明确涉及的 Audio V2 合同，其余继续有效；现行四 Voice 实现优先于历史三 Voice 描述。

## 2026-12-10 发布状态补记

用户已手动将最终功能提交 `a41af96f16d1f8d872c63f399271db80dcd7339a` 快进合入 main，随后运行发布脚本，GitHub [v1.4.0](https://github.com/ernestyu/AINotePro/releases/tag/v1.4.0) 已发布，源码版本提交 `104af9016a64512d476985d27f738f3d35d2d609`。原开发及 SPEC 分支已清理；本文件中的分支、基线与原裁决均为历史实施记录。本补记仅同步已发生的合并及发布事实，不将发布视作独立审计 PASS 或补造用户实机验收证据，原 `NOT_VERIFIED` 范围继续保留。现行用户文档及升级说明见 README 与 v1.4.0 changelog。

## 1. 用户决定、候选方案及范围

| ID | 决策 | 授权状态 |
|---|---|---|
| U01 | Breeze 像 Kokoro 一样在现有 Audio Tab 中使用；模型与推理服务继续独立运行 | 用户明确目标 |
| U02 | 启动时发现 Studio 当前保存的所有音色，含默认及新增；插件运行期间不要求自动发现新增声音，下次启动再检查 | 用户明确决定 |
| U03 | 将启动定义为新建 Audio 界面会话首次使用 Studio，关闭再打开重新发现；不必重启 Anki | 候选解释，待审 |
| D01 | Studio 新增只读 /list_voices，插件新增 breeze_gradio，复用 Gradio transport 及原 Audio V2 流程 | 候选 |
| D02 | 仅 Voice、Speed 等既有控件，固定 instruction=""、seed=42、cfg_scale=1；不增加对应 UI/Profile/Library 字段 | 用户已批准产品决定（2026-12-08 20:25 UTC 原始对话记录）；最终实施授权独立 |
| D03 | 同步解除 AINotePro 内 Kokoro 纯英语限制，复用 Lite 的多语言能力 | 用户已批准产品决定（2026-12-08 20:25 UTC 原始对话记录）；本次合同替换历史 Audio V2 §12/13 英语限制，实施仍待授权 |
| D04 | 保持 Audio V2 加法迁移；新版读取 Library v1/v2，所有新导出及显式 GitHub Save 统一写 v2，旧插件不能读 v2 | 用户已批准产品决定及兼容代价（2026-12-08 20:27 UTC 原始回复：“行，批准D04”）；实施仍待授权 |

D02–D04 已获产品决定批准，实施仅采用本版单一合同，不设置按授权状态切换的产品分支、动态 Library 写入版本或可调推理参数分支。U01/U02 的目标已由原始对话明确；U03、D01 具体方案仍随最终 SPEC 实施授权确认。D02/D03 的来源为已检索用户历史回复内容记录，不冒充完整逐字引文；最终实施授权不由审计报告或本表产生。禁止自动启动或安装模型、实时同步、文件监听、全局后台服务、局域网远程 URL、重型 SDK、并行批量、Studio 音色设计/导入/删除/Settings 嵌入插件、Text 功能改动及提前发布。

候选比较：直接读取 Studio 资产文件需要共享路径且可能遗漏运行时音色；裸 Gust API 不含应用显示名称、需另处理 PCM/MP3；只读 Studio Gradio API 可复用现有实际注册表、名称、MP3转换、并发与服务部署，不需新数据库或额外进程，因此推荐。硬编码16个默认 ID 不满足后续保存音色发现要求。

## 2. 现状与受影响代码

AINotePro:
- services/provider_factory.py 注册 edge_tts、kokoro_gradio；services/audio/kokoro_gradio.py 标准库 urllib 访问 /gradio_api/info、/gradio_api/call/synthesize POST + SSE GET，下载三个输出中的两个 MP3 并校验一致性。_endpoint 要求三参数，_voice_choices 与 generate 仅接受 af/am/bf/bm。
- config/audio_profiles.py：schema_version=2、VOICE_SLOTS=4，provider_configs 分开保存；migrate_audio 已有旧 Edge 与三至四 slot 迁移；validate_audio 强制 Kokoro language=en、locale/accent/gender 前缀一致。config/manager.py 负责原子配置、revision 与迁移。
- ui/tts_tab.py：_capture/_apply_draft/_provider_changed/_set_languages/_populate_voice/_probe/_preview/on_generate_tts/_next 等含 Kokoro 专用分支。探测已有 request ID、draft revision、URL、关闭状态检查；每笔记均匀随机四 Voice 中启用声；_next 注入 base_url，音频数据走 _commit、来源保护与 Undo；Audio 当前在 Qt 主线程直接调用 mw.col.update_note()，不是 Advanced Text 的 CollectionOp 写入流程。现有批次没有冻结 Collection 身份，媒体 helper 也读取全局 mw.col（F10）。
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

示例并非固定枚举或客户端默认值。使用 Client.voices()、Client.voice_labels(names)，分类复用 CLASSIFIED/CATEGORIES，名称与 ID 复用 voice_choices() 的现行合同（F04）；必要时仅提取小型共享名称解析函数供 WebUI 与 API 使用，不复制目录逻辑。已分类声音优先使用有效 label，缺 label 时使用 CLASSIFIED 捕获的名称部分（双下划线后的内容）；未分类声音使用完整 native ID。ID 必须是 synthesis 接受的 exact registered:<native ID>。en/us_female、en/us_male、en/uk_female、en/uk_male、zh/zh_female、zh/zh_male 映射 American/British/Mandarin × Female/Male。未分类历史 ID 不猜测语言/性别：language=null、category="registered"、accent=null、gender=null。AINotePro 在独立 Reference voices 类别显示此类声音；已分类声音不混入。重复显示名通过 ID 区分，必要时显示 ID；ID 唯一。不传 ref_text、codec codes、WAV、路径、Prompt、推理设置或用户笔记。

3.2 POST /gradio_api/call/list_voices {"data":[]} → event_id；GET /gradio_api/call/list_voices/<event_id> SSE complete，预期外层结果为单元素数组，元素为上述对象。不能假设普通 GET 或直接 JSON REST，真实 Gradio wire format 必须实测（含 /info 参数/返回定义）。列表成功但为空表示在线无音色，不是连接失败。标签缺失按 §3.1 回退，与 WebUI 一致；读取失败、Gust 离线或响应不完整报错，不能伪装空列表。无需为短暂注册变化引入事务锁；实际生成仍校验声音存在。

3.3 合成合同不变，按已批准 D02 显式发送 [text, id, speed, "", 42, 1]，不依赖 Gradio 客户端补默认参数。客户端校验文本长度1–6000、速度0.7–1.3、有效 saved voice ID；固定参数符合 Studio 现有约束。不新增 instruction/seed/CFG 控件或持久字段；Studio WebUI 自身仍可配置它们，不改变服务端合同。Breeze Provider 只接受保存的原生声音，不调用设计或克隆接口。

3.4 Studio 接口测试（B03）：完整列出实际 registry 中符合条件的 saved voices，不以默认资产数量为验收门槛；用已有声音或测试替身验证 registry 增删后下一次 API 获取反映变化；重复标签、缺标签、legacy、空列表、Gust 离线、非法 ID；检查 JSON 无私有字段；旧 /synthesize 合同及 WebUI 不变。不测试整个音色设计、克隆或资产管理系统。先交付 Studio 固定接口提交，再接插件，两仓库记录对应 SHA。

## 4. AINotePro 连接、启动发现与界面

4.1 Provider ID breeze_gradio，显示 Breeze TTS (UtterFolio Studio)，默认 http://127.0.0.1:7861。Kokoro 旧 ID 不改，可在显示名加 UtterFolio Lite。URL 沿用 loopback HTTP、hostname/port、禁止凭据/路径/query/fragment、禁止重定向、localhost 解析及同源文件下载；两个本地 Provider 的所有请求（探测、POST、SSE、下载及兼容路径）共用明确禁用代理的 opener（F03），例如 urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)；不能依赖环境 NO_PROXY 或系统设置。若采用其他标准库 transport，须等价保证直连。localhost 必须连接已确认的数值 loopback 地址，禁止校验后再次不受控解析或连接非 loopback；URL 验证/解析受 §7.2 总时限约束。不得改变 Edge 或 Text/GitHub 的代理行为。不得凭端口开放或 UI 标题证明兼容。

4.2 将已有 transport 的 HTTP、有限 JSON/SSE、文件 URL、MP3 下载及结构验证提取为小型共用函数；Kokoro 原有双输出一致性验证仅作为 Kokoro 专用策略保留，Breeze 不调用该策略（B02，见 §7.1）；不复制整个 provider、不建通用插件框架。Kokoro 保持三参数及三返回 schema 验证，但音色来源必须遵守 §6 的 endpoint-bound fallback（F11）；Breeze probe 校验 /synthesize 精确六参数及三返回、/list_voices 零参数单 JSON 返回，再请求列表。两个本地 Provider 的 probe 从首次网络操作前起共用10秒 monotonic deadline，覆盖地址处理、info/兼容 fallback、config（Kokoro 必要时）、list POST/SSE（Studio）、解析及校验，不因新请求重置。具体有界读取和连接清理见 §7.2。限制单 JSON 响应2 MiB及音色数量（候选最多1000，超限报错不截断），严格校验版本、唯一 ID、分类一致性、单行显示名长度及字段类型。名单无效整次失败；不自动猜测。MP3 大小仍20 MiB。异常分类保留 failed_probe/failed_synthesis/failed_download/failed_validation；不得输出全文笔记、隐藏路径或完整响应。

4.3 发现生命周期（F07）：新 Audio 界面拥有仅内存的 Studio snapshot 与同一会话内对应的 in-flight 发现状态，按规范化 provider+base_url 区分。初次激活 Studio 或打开已保存 Studio Profile 时后台探测一次；同一界面换 Profile/切换 Provider 又回同一 URL、调整参数、开始 Preview/批次，不重新发现成功名单，也不重复提交仍在进行的同地址探测。空但成功的名单同样属于已完成 snapshot。首次失败、明确连接失败可由用户 Retry；失败状态不会因普通编辑、重新应用草稿或 Profile 切换自动重试。实际 URL 编辑提交为不同规范化地址时，撤销旧地址的发现代次并废弃相应 snapshot，针对新地址启动一次探测（使该地址旧请求失效）；只改变空白、等价根斜线等不改变规范化地址的编辑不触发重新探测。正常成功状态不需刷新按钮（可隐藏/禁用 Retry）；检查中禁用重复 Retry，失败后才允许再次提交。关闭界面丢弃 snapshot、请求代次和在途状态。用户添加声音后当前会话不要求看到，关闭重开才再次发现。不启用轮询、监听、后台定时或全局持久缓存，不在 Anki 全局启动阻塞 UI。若删除当前声音，快照仍可能包含它，实际合成由服务器拒绝；当前请求失败，无隐式换声、重新抽签或写入，下次启动标记该保存 ID 不可用。

4.4 探测与 Qt（F07）：独立 worker，不阻塞主线程。Studio 发现请求的身份是 Audio 界面会话、provider、规范化 endpoint、该 endpoint 的请求代次及关闭状态；**不包含普通 draft revision、Profile ID 或 Voice 参数**。不直接继承现有 Kokoro _probe() 中草稿 revision 不一致即再次 _probe() 的逻辑。_apply_draft/_mark_dirty/_voice_filter_changed/_provider_changed/URL 提交均遵守 §4.3；普通编辑既不使同地址请求失效，也不启动新请求。回调分两步：先验证会话、endpoint 和代次，仅对仍有效的请求更新其对应内存 snapshot/失败状态；再检查当前实际激活 provider 与规范化地址，只对匹配的当前编辑器刷新显示。若切换至另一 Provider 或另一 Profile 的不同地址，仍有效的后台结果可保留在原 endpoint 的内存状态，绝不写入当前界面；若旧地址已因实际 URL 编辑被撤销代次或窗口关闭，则整个结果丢弃。返回后按当前草稿（不是请求发出时的草稿）重新过滤、保留当前 slot ID/参数及主动清除状态；在信号屏蔽及 _loading 保护下更新列表，不触发自动 _capture 写回、自动选择第一项或递归探测。成功、失败均不因 revision 变化重新探测。Checking/Unavailable/Ready · N voices/Ready · No saved voices 分开显示；空/失败禁用需要音色的 Preview/Generate，允许配置/保存/删除 Profile；Edge/Kokoro 独立。原 draft revision、Profile 保存 CAS 以及取消切换的语义不变，仅将 Studio 发现从普通草稿身份解耦。无需新的通用请求调度器。

4.5 保留紧凑四 Voice 区块和音频 tab 入口。Provider 顶部 Language 选项按 Studio 返回的已分类语言（English/Chinese）及 Reference voices 类别过滤，每 slot 保留原 Voice combo 和可复用的 Accent/Gender 控件或等价 Voice Category，显示服务 name，itemData=exact ID。Breeze 持久分类仅 category；界面 Accent/Gender 由 category 映射生成，选择变化只更新 category，不写重复字段（B01）。语言是 Profile 范围，四 slot 可混合相同语言口音/性别；Reference voices 单独显示未知语言声音，不推断性别。离线时使用已保存语言/分类/ID 显示 Unavailable / saved（最近保存名称仅提示），不默认选新声。改变语言/分类不隐式替换已配置声；不匹配配置不得生成或保存，按下述 F08 明确恢复合法配置。速度 UI -30..+30% 映射 0.7..1.3，Volume/Pitch 不支持且不发送。按已批准 D02 不增加 Delivery instruction、CFG 或 Seed 控件，调用固定默认值。Profile save/restore、Preview、字段、Replace、Generate、Cancel 原位置及语义保留。

4.6 主动清除 Voice 的 UI 合同（F08）：在现有本地 Provider 每个 Voice Combo 中提供显式 “No voice (clear selection)” 选项，包含离线和名单未返回时；无需新窗口或额外按钮。区分该可主动选择的项（例如保留空字符串 itemData）与程序化的无选中项（currentIndex=-1/currentData=None）及 Unavailable / saved 占位项（保留原始非空 ID）。仅用户明确激活清除项才将当前 slot 草稿 voice 置空并清除相应的旧 name 提示；不得仅因 currentData 为空、加载过程中信号、列表重建、探测失败、语言/分类切换而清除。_capture/_populate_voice/_voice_filter_changed 的组合必须保留该区别，可由现有 activated 信号或等价的明确用户操作路径直接写入草稿；普通 _capture 不得将程序化空状态当成用户清除。刷新列表时以当前草稿为准，不恢复已主动清除的 ID。仅取消勾选 Enabled 不自动删除 ID，便于暂时停用后恢复。启用且空 ID 的 slot 是未完成配置，须用户重选或取消启用；禁用且空 ID 合法。对于分类不匹配的旧非空 ID，保留并标记不可用，允许用户选新 ID，或取消启用并主动选择清除项；不得以禁用状态绕过 §5.1 的结构约束。离线时仍可清除旧 ID，不能因网络不可用卡死草稿。取消 Profile 切换（含 Save 校验失败）时保留完整当前草稿及主动清除结果，不能重载已保存值或把清除传播至其他 slot/Provider/Profile。未保存的清除不改磁盘；Discard/恢复已保存 Profile 沿用现有语义。此交互用于 Studio 及本地 Kokoro，不改变 Edge 原有选择合同或引入新的持久字段。

## 5. Profile、迁移与库同步（D04）

5.1 保留 audio/profile schema_version=2、原 Profile ID、名称、last_profile_id、legacy_edge_v1_done、source/destination、random_strategy=uniform_per_note。provider 增加 breeze_gradio。每个 profile 新增独立 breeze_gradio config；Edge 原合同不变，Kokoro 仅按 D03 扩展语言能力并保留旧字段及既有设置：

```json
{
  "base_url": "http://127.0.0.1:7861",
  "language": "en",
  "voices": [
    {"enabled": false, "voice": "", "name": "", "category": "us_female", "speed": 1.0, "preview_text": ""},
    {"enabled": false, "voice": "", "name": "", "category": "us_male", "speed": 1.0, "preview_text": ""},
    {"enabled": false, "voice": "", "name": "", "category": "uk_female", "speed": 1.0, "preview_text": ""},
    {"enabled": false, "voice": "", "name": "", "category": "uk_male", "speed": 1.0, "preview_text": ""}
  ]
}
```

默认全部禁用、无固定 ID；name 可选提示，不是 identity。language=en/zh/registered；registered 时 category=registered；已分类 ID 与 slot category 和 Profile language 一致。Breeze 每 slot 的唯一持久分类字段为 category（B01），映射 us_female/us_male→American、uk_female/uk_male→British、zh_female/zh_male→Mandarin，后缀映射 Female/Male，registered 为未知。Accent/Gender 如用于 Qt 显示或筛选，仅从 category 推导；Studio API §3.1 的 metadata 保持不变。Profile/Library v2 的 Breeze 白名单、默认、校验、规范化、合并及保存均不定义 accent/gender；不为未实施的旧草案建立迁移或双结构兼容层。Edge/Kokoro 既有字段不删除。结构校验独立于实时可用性，离线合法 ID 可保存/加载。保持现有严格跨字段结构：改变筛选后不匹配的旧 slot 暂为无效草稿，不能保存为不一致的正式配置；按 §4.6 提示用户明确重选或禁用并主动清除不匹配 ID；不得自动修改原 Profile。仅禁用不自动清除，启用空 ID 无效，禁用空 ID 合法。D02 不保存 instruction/cfg_scale/seed，调用固定默认。其余字段、unknown keys 及 Text 凭据不改动。

5.2 本地 Audio 配置迁移与持久化（F05）

- migrate_audio 是纯内存深复制变换，先完成已有旧 Edge 和三 slot 升级，再仅为确实缺失 breeze_gradio 的 Profile 加入四 slot disabled 默认。已有但畸形的新配置不是缺失，拒绝修复覆盖。完整候选配置须通过校验；无需真实服务在线。保留现有本地 Profile mapping key/UUID（含 legacy-edge-default）、last_profile_id、legacy_edge_v1_done、当前 provider、全部已有 slot/速度/选择及其他域业务数据；不复活删除 Profile、不填补未选 voice。新建 Profile 使用完整新默认值，不属于旧配置迁移。
- **独立备份身份和触发条件**：使用 CONFIG_FILE + ".pre-studio-audio.bak"（通常 user_config.json.pre-studio-audio.bak），独立于 .pre-audio-v2.bak、schema_version=2 和旧迁移标记。在已有磁盘配置首次确实需要 Studio 加法迁移（包括直接从旧 Edge 升级而新建的迁移 Profile），且完整候选通过校验、即将原子写入时，必须先备份本次读取的原始完整配置字节。备份不是规范化后的 JSON、不是仅 Audio 子树，也不包含本次内存迁移或其他清理的修改。既有历史 Audio V2 备份不能替代本备份；旧 Edge 备份的既有合同仍保留。全新配置、已迁移配置的重复启动、正常新增/保存 Profile、普通 Library 导入不生成本升级备份。
- **顺序和失败**：在 ConfigManager 现有 _CONFIG_LOCK 范围内完成读取、内存变换、校验、备份、原子写入及发布内存快照；备份成功且完整可读之前不得写回原配置，也不得把新配置发布为已提交状态。备份采用私有同目录临时文件与不覆盖既有备份的安全发布，权限不得比原配置更宽（POSIX 最多0600）；保留原始完整字节，禁止导出/同步/记录备份内容，因为可能包含其他域凭据。备份创建、校验或原子写失败明确报错，原配置与既有备份保持完整，不进入后续写入。若上次备份已成功但配置写入失败，重新启动时仅在既有备份与本次待迁移原始字节一致且安全可读时复用；若不同或备份不完整，不覆盖、不误认完成，明确提示用户保留旧备份后处理冲突，再重新尝试。成功迁移后不重写备份。无需新增迁移标记、状态机或跨进程同步协议。
- **调用链边界**：_load_config 是既有配置的升级入口，在任何其他内存清理写回之前捕获原始文件并检查上述备份条件；不得将一般 deep merge 作为迁移。_replace_raw、get_audio_snapshot、replace_audio、library_snapshot、merge_library 等后续路径均使用同一新结构校验；这些读写入口遇到尚未升级或已畸形的磁盘数据时，拒绝本次操作并要求重新加载，不能在普通保存、Text/UI 修改、导入或 snapshot 时绕过备份静默迁移。_replace_raw 必须在接受 mutator 前确认磁盘基线已升级且结构有效，在写回前验证完整候选，继续使用原有 revision/Audio CAS 及原子整文件写入。Audio revision 从实际读取/提交的 Audio 数据计算；Text/UI 无关写入不改变 Audio CAS 语义。迁移失败时不将陈旧或半迁移快照用于后续保存。旧版 downgrade 不承诺使用新 provider，保留升级前备份且不得静默降级覆盖。

不改变本地 Audio schema_version=2；迁移备份由真实缺失字段与实际持久化动作触发，不由版本号推断。

5.3 Library 跨版本合同（F02/F06，已批准 D04）：

- **单一新写入版本**：新插件读取 v1 和 v2；所有新本地导出、GitHub Save 的目标 wire format 为 v2。相比按 Profile 内容动态选择版本，此方案减少降级、默认值判断及重试分支。代价是旧插件不能读取新版 v2 文件（即使当前只使用 Edge）；用户须先升级需要共享同一 Library 的客户端，或继续保留旧版备份。用户已接受该兼容代价，不宣称旧版可读取 v2。不实现条件式 v1 写入，不允许远程已是 v2 时降为 v1。
- 读取阶段按原始 wire version 分别解析并验证：v1 使用旧已支持的 Edge/英文 Kokoro 合同，接受历史合法可选字段及既有迁移；拒绝夹带 Breeze/非英语等新版语义，不能先白名单投影丢弃已知新字段再验旧版本。v2 使用完整的新 Profile 合同。未知版本、错误格式、损坏配置或无法无损迁移均报错，保留原始文件；不得当成空 Library。白名单导出仍防止未知字段和凭据泄露，不能静默剥离已定义业务设置。v2 按已批准 D03 支持合法多语言 Kokoro；不支持的语言、未知版本或畸形数据明确拒绝，不写回降级。
- 验证后统一转换为同一内存表示：对 v1 补齐确定性的 disabled Studio 默认、现有合法缺省 locale 等；v2 使用同一默认规范化规则，只处理合法缺省，不修复畸形数据。名称、全部已保存 provider（含未激活 provider）、四 slot、字段、速度、预览等可移植业务语义不变。**本地 Profile UUID 不属于 Library 统一内存表示或 wire format**（F06）：v1/v2 的 Profile 均不包含本地 mapping key、id、profile_id、last_profile_id；输入含 id/profile_id 须沿用现有明确拒绝规则，不能先投影删除后接受。规范化校验若需要临时 UUID，只能在内部校验容器使用，不参与比较、返回、序列化或导入身份。Studio native voice ID（registered:...）和 Kokoro voice ID 是可移植业务字段，与本地 Profile UUID 不同，必须保留。_same_profile 比较除名称外的已规范化业务字段；可选显示名称仅作提示，不能造成相同 voice ID/配置的重复条目。保持现有大小写/NFC 名称、编号冲突、幂等 union、Advanced Default 等合同；同名实际不同配置仍按原规则保留，不覆盖或按内容全局去重。对于同一名字的等价 v1/v2 Profile，缺少/补齐默认 Studio 不能产生编号副本。ConfigManager.merge_library 保留目标设备现有 Profile mapping key/UUID、last_profile_id 和已有条目；对真正新增条目（包括同名不同配置经现有编号冲突规则改名的条目）才分配新的本地 UUID，并在同一次原子配置提交中写入。等价 Profile 不重建、不改 ID、不改选择状态；重复导入不额外分配 UUID。不同设备的同名等价业务配置可以有不同本地 UUID，不新增跨设备身份或映射机制。本地升级保留 UUID 的要求仅适用 §5.2 及目标设备既有条目，不适用于 Library 数据。
- core/prompt_bundle.py 中 _PROVIDER_FIELDS/_VOICE_FIELDS/_profiles、make_bundle/parse_bundle/serialize_bundle/merge_audio_profiles/merge_bundles 及 ConfigManager、本地导入导出、GitHub load/save 必须使用上述同一合同。内部统一表示与输入 wire version 分离，保留实际远程版本信息以正确判断是否需要写入。新本地导出总为 v2；GitHub Save 先读取真实远程并解析，再规范化合并，序列化 v2；远程 v1 即使业务内容无变化，用户显式 Save 仍为一次 v2 升级写入（须在 UI/文档明确告知）；远程 v2 且规范化业务内容完全相同则沿用不写入语义。Load/普通打开不改远程文件。
- GitHub 只有现有权限/仓库/分支检查确认目标文件确实不存在时才以空 Library 开始；解析/不支持版本/认证或其他错误终止整个 Save，零 PUT。使用当前远程 SHA 进行条件 PUT；409/422 冲突沿用现有最多3次尝试，每次重新读取实际远程文件、重新解析/规范化/合并并以最新 SHA 写 v2，不复用旧合并或旧 SHA，不降级，不覆盖并发新增内容。最终失败明确报错，不尝试无条件覆盖。旧插件读取远程 v2 应拒绝并终止 Save；须用固定旧版本行为回归验证，不能假定所有外部客户端都遵守此规则。
- 保持现有900 KB/500 Profile 限额与凭据过滤，不导出动态 snapshot、音频、路径（既有允许的 loopback base_url 除外）、编码或授权信息。Text prompt 内容、本地 Profile UUID 分配与名称合并规则、既有 GitHub 配置不变。新增/变化的 schema 与完整示例在批准前明确；不得引入新的同步服务。

F02/F05/F06 的核心合同已通过独立设计审计。B01 仅需增量复核 Breeze 字段白名单、默认及规范化是否一致；不改变已通过的迁移、UUID、并发合并及版本合同。D04 兼容代价已获用户决定批准，最终实施授权仍独立。

## 6. Kokoro 多语言（已批准 D03）

保持现有 kokoro_gradio ID、3参数 schema、旧英文 profile、端口、评级及显示习惯。使用同一份 native prefix 映射服务探测/结构验证/Qt 筛选/配置转换；仅根据公共 /synthesize 实际 Voice 输入的 enum 或下述可靠绑定的 choices，不手工宣称所有54音色可合成；老只英语服务仍工作。支持 language=en/zh/ja/es/fr/hi/it/pt，locale 与 accent/gender：af/am→en-US American；bf/bm→en-GB British；zf/zm→zh-CN Mandarin；jf/jm→ja-JP Japanese；ef/em→es Spanish；ff/fm→fr French；hf/hm→hi Hindi；if/im→it Italian；pf/pm→pt-BR Brazilian。末字母 f/m 对应 Female/Male；只显示非空实际分组。英文官方评级保留，其他可用已核实官方元数据，无则 Unrated，不创造风格。语言匹配检查须随 provider profile language、每 slot locale/voice 一致；旧 en-US/en-GB 默认不变，转换无损，禁用空 slot 合法。改变语言不自动替换已配置声音。连接探测保留三参数及三返回合同，按下述 F11 修正兼容 fallback，不强制 Lite 新增 endpoint；G2P 缺失在合成时明确失败，插件不自动安装。Edge 多语言不变。
按 D03 实施多语言合同，同时回归旧英语服务及旧 Profile；不存在按授权状态切换产品实现的分支。F11 同时修正现有 Kokoro probe 正确性。

### 6.1 Kokoro 音色来源与兼容 fallback（F11）

- 首先验证命名 /synthesize 的公共 API schema：参数顺序严格为 text、voice、speed，三返回。音色优先取该 endpoint 第二个参数 voice 的 type.enum；仅接受实际值（字符串或合法的 [display_label, native_id] choices 结构按原合同解析），去重并按 §6 的18个合法 prefix 筛选。已有权威 enum 时不与其他组件 choices 取并集；若 enum 存在但无合法音色，明确探测失败，不借 fallback 扩大名单。参数自身直接关联且能可靠证明为该输入的组件 choices 可作为无 enum 时的来源。
- 仅在该参数没有可用的枚举定义且需兼容旧 Gradio 服务时，读取 /config，按 dependencies 中公共 api_name 为 synthesize（兼容 /synthesize 的规范化拼写）的事件找到唯一实际依赖；要求其三个有序 inputs 与已验证 API 对应，第二个 input 的组件 ID 在 components 中唯一匹配一个实际 Voice Dropdown（含隐藏 Dropdown），读取其 props.choices。拒绝 private/非公开事件、重复或歧义依赖、缺失/重复组件 ID、错误输入数量或组件类型、无法证明映射的响应；不得扫描全部 Dropdown、使用当前浏览器筛选后的可见列表或以合法前缀猜测 API 能力。对实际旧/新版 Gradio config 结构进行固定版本验证，不假定所有版本字段都相同；不能可靠定位时明确 failed_probe。不得为兼容而新增 Lite API 或修改 Lite 服务。
- 使用 §4.1/§4.2/§7.2 共用10秒 probe deadline、无代理与有界读取；不启动合成来猜测音色。旧英语服务的实际 API enum 或可靠映射照常支持；统一使用 §6 多语言前缀；旧英语服务实际只提供英语时正常返回相应 subset。G2P 实际失败仍归合成错误，不将 UI 列表视为合成质量证明。

## 7. 合成、批处理、安全与性能

7.1 create_provider("audio","breeze_gradio",...) 新路由返回 bytes；Breeze generate 校验有效 registered ID、非空文本最大6000、速度为有限且合法数值，后3参数固定为 "",42,1（已批准 D02）。完整六参数请求；Gradio event_id/SSE 成功完成后校验结果为三元素、状态为字符串；**仅使用第一项 Audio 输出**（B02），按现有 _file_url 同源 loopback 规则解析并下载一次，复用有界下载及 validate_mp3 后返回 bytes。第二项 WebUI Download 输出不作为插件数据源，不解析其 URL、不请求、不校验与第一项的内容一致性；不因第二项不同、无效或不可访问而拒绝有效第一项，也不以第二项作为第一项失败时的 fallback。仍验证命名 API 的三返回合同，不修改 Studio WebUI 输出。Kokoro 保留现有两个输出类型/URL 校验、不同 URL 时第二次下载及哈希一致性检查；仅底层传输和 MP3 校验共享，不把 Kokoro 专用策略扩展到 Breeze。不要将服务器文件路径写入 Anki 或删除服务端文件。现有 HTTP 429、队列/合成/下载失败分类；不自动重发合成或回退 Provider。

7.2 共用 Gradio transport 的真实 deadline 与内存边界（F01/F03）

现有 _consume_events 仅收到 generating/processing/started 才离开120秒队列阶段；heartbeat 不代表运行阶段。_json/_download 的 socket operation timeout 也不等于整个调用 deadline；现有无界 queue 与行读取需要修正，不直接原样搬入共用 transport。

- **统一时间预算**：Kokoro 与 Studio 的 simple-call synthesis 从网络调用开始前起使用单一420秒绝对 monotonic deadline，覆盖地址校验/连接、POST、event_id、SSE、所需 MP3 下载及验证（Breeze 一份，Kokoro 按原合同最多两份）。探测使用 §4.2 的单一10秒 deadline。首版不再对 simple-call 实施120秒 queue / 300秒 processing 独立硬截止；没有可靠阶段信号，不由 heartbeat、未知事件、首次数据或等待时长猜测阶段。任何子调用、fallback、心跳、处理完成或 Kokoro 的第二文件下载均不得重置/延长总时限。6000字是输入上限，不保证420秒内成功；不新增超时 UI。
- **可终止 I/O**：连接、响应头、JSON、SSE 与 MP3 都使用剩余 deadline，必须限制实际 wall-clock 耗时而非仅限制一次 socket read。仅在 read() 前检查时间或一次设置 socket timeout 不满足合同：慢速逐字节响应可能无限续期。可采用标准库有界 I/O + deadline 监督，或等价的可中断传输；不得用无期限后台 future 伪造及时返回。超时时主动 shutdown/close 底层连接以解除阻塞读取（不能仅依赖可能等待内部锁的 response.close），终止/回收本次 reader，停止生产及消费，不遗留线程/连接/无界队列；如仍用 reader 线程，队列写入须可取消并有界。实际地址处理也不得绕过截止时间。所有异常、正常完成和窗口关闭后晚到结果路径均清理客户端资源；不承诺远端已经中止合成，不自动重发 POST。真实本地慢速服务器测试须证明在预算耗尽后有限清理误差内返回且线程/连接退出；建议测试容差不超过1秒，测试用缩短可注入 deadline，不增加生产配置项。
- **内存边界**：普通 JSON 最大2 MiB；SSE 单行最大2 MiB（含终止符）、单事件累计数据最大2 MiB（含拼接换行）、整个 SSE 流最多8 MiB（含注释/未知事件）；必须在积累前实施增量限额，禁止无界 readline/迭代后才检查。若用队列，最多8个待处理事件，满时有界等待且可取消，不能无界累积。MP3 每个最多20 MiB，增量读取并在超限立即拒绝；不信任 Content-Length 单独作为校验。超大、非法编码/JSON、缺 completion 或提前 EOF 显式失败，丢弃部分音频。上述限额同时适用两个本地 Provider，不改变 Edge/GitHub/Text。
- **安全与错误**：所有 HTTP 请求都走 §4.1 无代理、无重定向、loopback 直连；探测失败归 failed_probe，生成请求/SSE 总时限归 failed_synthesis，文件传输中超时归 failed_download，协议及大小非法归相应现有验证类别；不输出原始 SSE 数据、全文笔记、URL 凭据等。真实 SSE 兼容性须实测；不引入新网络 SDK、通用调度器或永久线程。复用已有 MP3 验证与同源约束。

M4 短句热 RTF 约1.45（Studio validation.md），3–6s 音频约4–9s 生成仅为估计。不承诺批量速度，无额外 LLM 请求/token。顺序一次一张，复用服务串行 GPU queue。

7.3 _preview、on_generate_tts、_next 必须对两本地 Provider 使用正确 ready 状态/URL、冻结完整 Voice 参数、6000 字边界。预览不写入 collection；随机从四个已启用且已通过可用性检查的 Voice 均匀取一个，并带该 Voice 全部参数。任何启用声不在 snapshot 或筛选不一致，开始前明确阻断，不修改随机权重。批次 snapshot 不受会话 UI 或新音色改变；取消停止后续请求且迟到结果不写入（遵当前 Audio _next done 检查），不新增远程取消承诺。保留现有主线程提交、安全停止、关闭、写前比较、字段 HTML 与 sound tag、Skip/Replace、Undo、provenance 机制；Collection 身份保护和提交阶段结果边界按 §7.5–7.6 局部补足（F10/F12），不声称现有实现已具备完整保护。新 Provider record provider=breeze_gradio。不得增加第二媒体链或借文件名推断归属。
7.4 Preview 异步生命周期（F09）：复用当前 _task 和 _preview，不新增后台服务。每个 Audio 会话只允许最新一次 Preview 成为可播放结果（全界面请求代次，覆盖四个 slot）；记录请求发出时的已激活 Profile/草稿所有者、provider、规范化服务地址（适用时）、slot、文本及实际生成参数快照。发出替代 Preview（包括其他 slot）即撤销旧请求的界面有效性。已成功切换 Profile/Provider、实际 URL 修改、窗口关闭或请求对应 slot 的文本/有效音色/生成参数/启用状态改变时，撤销当前 Preview 有效性；无关 slot 编辑不必撤销，取消 Profile 切换或等价 URL 编辑不视为成功切换。即使先切走再切回相同配置，也不能使已撤销代次复活。回调在 Qt 主线程首先核对会话未关闭、最新有效请求代次与实际当前上下文；失效的成功/失败回调不调用 play_preview、不创建试听临时文件、不弹旧错误、不改变按钮/状态，不触发新请求。仅有效结果可播放或报告错误；无论成功或失败均释放该请求的 pending 状态，并通过 _refresh_availability 或等价统一入口按当前 provider readiness、slot 可用性、_running 和有效 Preview pending 状态重新计算控件，不无条件 setEnabled(True)。撤销请求时即清除相应 UI pending 状态并重新计算控件；其他有效操作仍按原规则可用，不能等待旧请求回来才恢复。普通 availability 刷新也不能提前重新启用仍属于当前 pending Preview 的按钮；替代请求可由其他合法 slot 发出。已有 Preview 播放器、临时文件清理、音频批处理安全边界不变；仅阻止迟到结果产生新的播放或界面副作用，不承诺中止已经开始播放的音频或远端正在生成的请求。旧 worker 仍按既有有限 deadline 完成及清理；不得自动重发，不写 collection/媒体/字段。此局部有效性检查覆盖现有 Edge/Kokoro 与新增 Studio 的共同 Preview 回调，不改 Edge 合成参数或 transport。批次开始时撤销仍在途的 Preview UI 请求，迟到 Preview 不污染批次控件；批次自身 snapshot、Cancel 与媒体提交合同仍按 §7.3。

7.5 Collection 身份与批次提交边界（F10）

- 适用于 Edge、Kokoro、Studio 共用 Audio 批次。on_generate_tts 在取得所选 Note IDs、笔记类型验证及写入风险确认之前捕获当前有效 Collection 实例与本次打开生命周期身份（进程内引用及必要的现有生命周期失效标记）；确认后再检查仍是同一个有效打开实例才建立 batch snapshot。不能仅使用路径、Profile 名称、Note ID、字段内容或 Python id 数值作为身份依据；关闭后重新打开同一路径也不能让旧批次复活。优先复用现有 Anki Collection 生命周期/窗口关闭机制，不新增永久监听服务或持久身份库。独立测试和真实 Anki 测试须证明能可靠区分关闭、失效、替换与重开；无法确定有效性时拒绝写入。
- _next() 在读取下一 Note、来源验证及发出请求之前检查冻结的 Collection/批次身份；异步 success/failure 回调、延迟 _advance/_next 也核对原批次仍有效，防止旧回调驱动新批次。worker 只使用冻结文本/配置，不访问 Collection。Collection 消失/变化时停止后续请求与提交，丢弃迟到音频；不得把变化当普通单笔记错误而继续推进。现有 Cancel 和关闭策略不变，不要求远端取消。
- _commit() 进入时及最终 cancellation gate 之后、首个 Undo/媒体副作用之前重新检查原 Collection 仍有效且为当前活动 Collection。所有 Note 读取、media.dir()/owned_tag、add_custom_undo_entry、media write、update_note、持久化重读、merge_undo_entries 及 provenance 都绑定冻结的 Collection/其媒体上下文，不再从可能变化的 mw.col 隐式重新选择目标；如现有 add_audio_to_media_collection/helper 需要调整，采用显式 Collection 或 media 参数的最小扩展，保留其他调用方合同。沿用现有不主动让出 Qt 主线程的单笔记提交段；若调用异常或生命周期变化导致原对象失效，不继续向任何新 Collection 写入，在下一副作用前停止，按 §7.6 判断已发生的提交阶段。任何情况下不得将原 Undo ID 传给新 Collection，不尝试在新 Collection 中重读旧 Note 确认提交，不以新 Collection 的媒体目录更新原 provenance。_finish/_refresh_editor 等也不得对已切换 Collection 执行旧批次的刷新/重置操作；允许仍存活的原窗口安全结束进度及报告停止原因。
- 若 Collection 在提交开始前变化，即使新 Collection 有相同 Note ID、字段及媒体文件，原迟到结果必须产生零媒体写入、零字段写入、零 Undo 操作、零 provenance 更新；已经在原 Collection 中完成的早期笔记保留，不回滚。若提交开始后才失效，禁止后续副作用及跨 Collection 操作，但不声称已发生的原 Collection 写入自动回滚（§7.6）。不新增跨 Collection provenance 身份迁移或重构历史索引；本项针对本批次迟到写入及当前来源验证上下文。真实 Anki 生命周期防护效果仍 NOT_VERIFIED，不声称已有实际损坏事件。

7.6 提交前失败与提交阶段失败（F12）

直接复用现有 _commit 主线程提交序列，不另建提交状态机；仅补 F10 的 Collection 绑定和未覆盖的异常分类边界：写前检查 → 建立或复用本批次 Undo group → 媒体管理器写入 → update_note → 在原 Collection 中重读确认字段 → 合并 Undo → record provenance。不是跨媒体/Note/索引的原子事务，不迁移至 CollectionOp。

| 失败阶段 | 结果与继续/停止合同 |
|---|---|
| Provider、协议、下载、MP3 校验、空/超长或无效输入；提交前取消/字段/来源/Collection 冲突 | 不开始提交，零媒体、Note、Undo、provenance 写入；沿用现有失败/跳过/取消分类，Collection 失效停止批次 |
| Undo API 不可用或创建 Undo group 失败 | failed_commit，停止；不进入媒体/Note 写入；创建调用异常不得承诺 Undo 状态必然未变 |
| 媒体写入失败 | failed_commit，不调用 update_note 或 record；媒体或 Undo 可能已改变；原 Collection 仍有效时沿用现有单笔失败继续规则，Collection 失效则停止 |
| update_note 后重读确认未持久化目标字段 | failed_commit，停止；可能遗留未引用媒体或改变 Undo 状态 |
| 已尝试 update_note 但无法在原 Collection 重读确认（含 Collection 失效） | commit_unverified，停止；明确告知可能已写入，不能当普通失败或自动重试 |
| update_note 抛异常但重读确认目标字段已持久化 | 按已提交处理，继续适用 Undo/provenance 分支；不重复生成或写入 |
| Note 已确认持久化，Undo 合并失败 | 停止后续笔记，保留已提交事实；原 Collection 仍有效时仍尝试 provenance，报告 Undo 异常；不得归为普通 failed_commit |
| Note 已确认持久化，provenance 记录失败或因 Collection 失效不能安全记录 | generated_unmanaged，保留 Note 和媒体，不宣称可安全 Replace；普通 provenance 失败沿用既有继续规则，Collection 失效/Undo 合并失败仍停止 |
| Note 已确认持久化且 provenance 成功 | success；若 Undo 合并失败仍按上述规则停止并报告；不得因后续刷新失败改报普通生成失败 |

提交开始定义为通过最终 cancellation/Collection gate 后即将执行第一个 Undo 或媒体副作用；其后不再承诺零写入或整体回滚。任何未知异常按已经到达的阶段保守分类：已尝试 Note 更新且未确认则 commit_unverified，已确认 Note 写入则保留已提交分类；其他失败遵现有安全停止，不允许外层异常处理将已确认/不确定提交重计为普通失败。每条笔记只计一次最终结果，停止原因可另报。禁止自动重试提交失败、自动换 Provider、删除可能被媒体管理器复用或其他笔记引用的文件；不新增清理/回滚机制。现有取消在单笔记提交开始前生效，已开始的不可中断提交段不因普通 Cancel 承诺回滚；Collection 失效仍按 §7.5 安全停止。日志只记必要类别与 note ID，不泄露全文、prompt 或凭据。MP3 成功不代表声学内容完整，须用户试听。

## 8. 实施顺序和测试

仅批准后：先 Studio list_voices + 接口测试；再 AINotePro 配置/库迁移与 transport/Provider；最后 Qt 接线、回归、真实 Anki 测试。两个仓库分别固定提交；不要改 Lite 服务，除非独立审计发现必须修复且用户批准。不大规模重构 Audio/Qt。禁止主动创建、修改、触发或依赖 GitHub Actions/runner。测试使用本地独立 Profile、合成笔记、模拟 HTTP 与必要的真实 Mac 服务，真实用户数据不得触碰。B03：验收以功能行为与安全不变量为目标，不规定固定音色数量或批量规模；单笔、多笔、取消、异常及顺序推进可以用测试替身充分覆盖。真实服务只验证本次新增/改变的接口、代表性合成、试听及 Anki 写入；所有语言的映射和异常用确定性替身验证，不要求逐语言实际语音质量认证。外部 G2P 缺失独立记录，插件错误处理必须正确。Library 验证版本转换、无损合并、幂等、实际获准测试 GitHub 接口；不新增独立跨设备认证或移动同步门槛，沿用既有发布要求。

| ID | 必测验收 |
|---|---|
| T01 | Studio 实际 Gradio info/list SSE；完整实际 registry（不规定数量）、增删反映、legacy/空/离线、重复名；已分类缺 label 取名称部分、legacy 用完整 native ID，API 与 WebUI 完全一致；仅 metadata；synthesize 旧参数和输出回归。 |
| T02 | Provider Factory；旧 Kokoro三参数与 Studio六参数区分；错误服务/URL/redirect、非同源下载、恶意 JSON/ID/重复、429、损坏 MP3、失败不重发；Kokoro 原双输出不一致拒绝回归，Breeze 仅第一输出有效即可且只下载一次（T02e）。T02a–d 专门验证 F01/F03，见下。 |
| T03 | 新 Audio 会话首次发现一次；同会话切换 Voice/Profile/Provider、Preview/Generate 不重新发现；Studio 新增声音当前不出现；重开出现；失败 Retry、变更 URL、过期回调、关闭、删除已选声不替换/不写入；空名单不伪装失败；T03a–b 验证在途发现与编辑解耦。 |
| T04 | 四 Voice 各参数独立、语言/分类、真实 ID/名称、重名、离线恢复、速度/默认值；D02 固定后三参数，确保无对应新增 UI/Profile/Library 字段；没有未支持控件误传；Breeze 仅 category 持久化，Accent/Gender 由其推导；T04a–b 验证明确清除与离线保留。 |
| T05 | 旧 Edge/三 slot/V2 四 slot 迁移无损、幂等、备份、坏数据拒绝、revision、删除不复活；新旧 Profile/Library v1/v2 roundtrip、GitHub 导入导出、旧客户端拒绝不兼容数据、Text 数据不变；T05a–f 详见下（包含独立升级备份及本地/Library 身份边界）。 |
| T06 | 8语言/9口音映射（测试替身覆盖完整前缀）、实际 subset、英文评级、旧英语服务、旧 locale、G2P failure；T06a–b 的 endpoint-bound fallback 按单一获批 D03 合同测试。 |
| T07 | Preview 不写媒体；单笔与多笔合成测试、顺序推进与失败/取消（规模按行为覆盖，不设固定数量）、随机参数冻结、空/超长/HTML、已有音频 Skip、确证 Replace、写前冲突、Cancel/close/迟到、媒体写失败/Undo、来源记录、旧入口不绕过；Edge 和 Kokoro 回归；T07a–b 验证 Preview 生命周期，T07c–f 验证 Collection 身份及提交阶段分类。 |
| T08 | 真实 Mac/Anki：先启动 Studio/Lite；独立测试 Profile 中实际探测、试听、合成、重开音色发现、关闭服务失败及 Retry；对 Studio 和 Lite 执行代表性实际合成与 Anki 播放/写入，并验证非英语代表性路径及错误传递（仅在已有可用声音/G2P 环境下，不为测试造声或安装语言依赖）；未执行的语言运行效果如实 NOT_VERIFIED，不要求逐语言模型质量认证。移动同步仅沿用现行发布要求，不新增本次门槛。 |
| T09 | 本地测试命令及结果、固定 SHA、打包依赖、未验证平台/条件明确；没有新 SDK、模型、自动服务、实时同步、额外 LLM 请求或真实库数据变更。 |

### F01–F12 与 B01–B02 针对性回归（B03 统一验收范围见本节开头）

| ID | 测试与明确断言 |
|---|---|
| T02a | simple-call SSE 只有 heartbeat/complete，模拟等待超过旧120秒但在420秒内完成，正常返回；持续 heartbeat 不延长420秒。探测 info+list 或 fallback 共用10秒；阶段事件不重置预算。 |
| T02b | 本地真实测试 HTTP server 分别慢速发送响应头、JSON、SSE（包括无换行的慢流）、MP3；单次 read 未超 socket timeout 但总耗时超 deadline 仍按总时限失败；Breeze 单次下载与 Kokoro 原有最多两次下载分别受同一总预算；正常/超时/异常均终止读取及连接，无残留 reader，客户端不重复提交。可注入缩短测试时限。 |
| T02c | 超大单行、多个 data 行累积超限、总 SSE 超限、大量小事件、超大 JSON/MP3；在分配/累积前拒绝，有界队列满时也能取消，不无限累计内存，错误不写媒体。 |
| T02d | 设置 HTTP_PROXY/http_proxy、ALL_PROXY/all_proxy 及系统代理测试替身，清空 NO_PROXY/no_proxy；对两个 Provider 的 probe、POST、SSE、download 和兼容 fallback 断言代理捕获零请求，仅目标 loopback server 收到；拒绝非本地重定向/下载及解析非 loopback。 |
| T05a | v1 与等价 v2 同名 Profile 在统一规范化后不产生编号副本；缺省 Studio/locale 与显式默认等价；非默认 Studio/不同 Voice 等真实差异按现有规则保留；双向合并及重复合并幂等。 |
| T05b | v1 本地导入后无损导出 v2；远程 v2 + 本地 v1 语义、远程 v1 + 本地 v2、两者均旧语义时的显式 Save 均输出 v2；v2 等价内容不 PUT；Load 不改远端；未知版本、v1 夹带新版语义、坏数据零 PUT。 |
| T05c | 模拟 GitHub 409/422 后远程被另一客户端升级为 v2 或新增 Studio Profile；下一次 GET/parse/normalize/merge 保留新增设置，以新 SHA PUT v2；最多3次尝试，冲突耗尽明确失败；不可识别远程版本终止，不替换空 Library。 |
| T05d | 固定旧版本 parse_bundle 对新版 v2 拒绝，旧版 GitHub Save 不 PUT；D04 已批准兼容代价，发布仍按现有授权流程。新版白名单仍不导出凭据/动态列表，旧本地备份可读。 |
| T05e | F05：已有 .pre-audio-v2.bak 的 V2 配置首次升级、混合已迁移/未迁移 Profile、直接旧 Edge 升级，断言独立 .pre-studio-audio.bak 为升级前完整原始字节且旧备份不变；新建配置/重复启动/普通保存与导入不额外备份。注入备份失败、既有不匹配或不完整备份、原子写失败及重启重试、畸形 breeze_gradio；断言原文件不被修改，成功备份不被覆盖，未提交快照不可用。验证 _load_config、_replace_raw、get_audio_snapshot、replace_audio、library_snapshot、merge_library 的入口保护，旧/坏磁盘基线不能由普通写入绕过备份；原本地 UUID、last_profile_id、Provider、Voice、Text/UI 数据与 Audio CAS 保持合同。 |
| T05f | F06：v1/v2 解析、规范化、合并、导出均无本地 UUID、id/profile_id/last_profile_id；带 id/profile_id 输入拒绝，内部临时校验 UUID 不泄露；等价导入保留目标 UUID 及选择状态，真正新增/同名冲突改名仅分配新 UUID，重复导入不重复分配。不同设备本地 UUID 不影响等价比较，原生 voice ID 完整保留；原子提交失败不改变既有 mapping/选择。 |
| T03a | F07：以可控异步测试替身挂起首次 Studio 列表，分别修改 Speed、Preview Text、Voice Category、其他 slot 参数、切换同地址 Profile、切至其他 Provider 后返回同地址；完成成功/失败结果，断言实际 list 请求计数均为1（包括在途合并与成功/空快照复用），最新草稿参数与 ID 不变，失败不自动重试；仅明确 Retry 产生一次新请求。 |
| T03b | F07：探测期间实际修改 URL，旧代次成功/失败晚到全部丢弃；等价 URL 编辑不新增探测；切换不同地址 Profile 时有效旧 endpoint 结果仅保存至原内存状态，不影响当前控件；关闭后回调零 UI 操作，重开重新发现。用户新增声音当前成功 snapshot 不自动感知。 |
| T04a | F08：四 slot 已配置英文 ID，切换中文/不匹配 Category 后旧 ID 保留且不静默替换，不能保存/生成；明确重选匹配 ID 恢复，或取消启用后激活 No voice 使 ID/name 清空，保存合法 disabled slot；启用空 ID 拒绝，单纯禁用不擦除。Studio 和 Kokoro 本地路径分别回归。 |
| T04b | F08：离线、空名单、延迟探测、失败、程序化 currentIndex=-1、信号屏蔽重建不得擦除旧 ID；离线主动清除可用，迟到名单不得复活清除项；取消 Profile 切换（含 Save 失败）保留当前草稿及清除操作，其他 slot/Provider 与磁盘旧 Profile 不变，Discard 恢复已保存值。 |
| T07a | F09：挂起 Preview 后成功切换 Provider/Profile、修改实际 URL、切换后返回、改变该 slot 有效参数/文本或关闭窗口；分别令旧请求成功与失败，断言无 play_preview、无临时试听文件、无旧错误、无按钮/状态修改、无媒体写入。取消 Profile 切换及等价 URL 编辑不使原请求无故失效。 |
| T07b | F09：两个 slot 发出前后 Preview，旧成功/失败先后到达均不得影响最新请求；availability 刷新不能提前解禁当前 pending 按钮，撤销时按当前上下文恢复可用性，最新成功/失败后按 ready/running/slot 状态计算，不能在服务离线或批次运行时强制启用；批次开始使在途 Preview 失效，旧 worker 仍有界结束。Edge/Kokoro/Studio 共用回调回归。 |
| T06a | F11：旧英语与完整多语言服务的权威 /synthesize voice enum、无 enum 但 /config 唯一公共依赖第二个输入可准确定位（含隐藏 Dropdown）；只返回对应输入的合法 ID，其他 UI Dropdown 中合法形式的额外 ID 不进入名单；权威 enum 不与组件取并集。验证统一18前缀合同、旧英语 subset 与不支持的前缀拒绝。 |
| T06b | F11：无公共依赖、重复/歧义 api_name、错误 inputs 数量、缺失/重复组件 ID、错误组件类型、无合法 enum、无法可靠映射均明确 failed_probe；全程共用10秒 deadline，不发送试合成请求，不修改 Lite。 |
| T07c | F10：风险确认期间、下一 Note 前、在途合成返回及最终提交 gate 前模拟 mw.col=None、失效、替换或关闭重开（含相同路径、Note ID、字段、媒体）；迟到结果不读取新 Note 或推进旧批次，零新媒体/Note/Undo/provenance 写入；原已完成笔记保留，停止且不刷新新 Collection。覆盖三 Provider。 |
| T07d | F10/F12：模拟提交阶段生命周期失效，验证所有操作绑定冻结对象且后续副作用停止，旧 Undo ID 永不用于新 Collection；不能确认原 Note 时 commit_unverified，已确认提交不重报普通失败；旧 success/failure/定时推进不污染新批次；真实 Anki 验证生命周期钩子及主线程提交边界。 |
| T07e | F12：注入 Provider/下载/验证失败、Cancel/字段/来源冲突、Undo API 不可用/创建异常、媒体写失败，断言提交前零副作用，提交后不虚假承诺回滚；媒体失败不更新 Note 或 provenance，保留对应继续/停止行为。 |
| T07f | F12：注入 update_note 异常后已持久化/未持久化/无法确认、Undo merge 失败、provenance 失败、提交后刷新失败；按 §7.6 断言计数恰一次、保留成功或不确定事实、正确停止/继续、无自动重试或删除可能共享媒体；既有 Skip/Replace、单步 Undo 与原有来源保护回归。 |
| T02e | B02：Studio 成功三元素结果中第一项是合法同源 MP3，第二项相同、不同、不可访问或不合法时均只请求第一项一次，不解析或请求第二项；第一项非法、跨源、损坏、超限或超时明确失败且无提交，不使用第二项 fallback；Kokoro 原双输出验证和不同内容拒绝保持。 |
| T04c | B01：Breeze 全部分类（含 registered）由 category 派生 Accent/Gender，Profile 默认/保存/加载、Library v2 导入导出/规范化及同名等价合并只含 category；名称提示与实际 ID 保留；不持久化重复字段、不新增未实施草案迁移；Edge/Kokoro 历史结构不变。 |

## 9. 独立审计整改追踪与复审边界

| 审计项 | 本版修订 | 状态 |
|---|---|---|
| F01 | §4.2、§7.2、T02a–c：统一 wall-clock deadline、有界 I/O 和读取清理，消除120秒误判 | 第四轮正式关闭（设计 PASS），保留实施验收 |
| F02 | §5.3、T05a–d：规范化、统一写 v2、不降级、SHA 与重试合同 | 第四轮正式关闭（设计 PASS；D04 产品决定已批准），保留实施验收 |
| F03 | §4.1、§7.2、T02d：两个 Provider 全链路明确禁用代理 | 第四轮正式关闭（设计 PASS），保留实施验收 |
| F04 | §3.1–3.2、T01：名称回退与 Studio voice_choices 一致 | 第四轮正式关闭（设计 PASS），保留实施验收 |
| F05 | §5.2、T05e：独立 Studio 升级前完整备份、失败阻止写入、持久化入口保护 | 第四轮正式关闭（设计 PASS），保留实施验收 |
| F06 | §5.3、T05f：本地 UUID 与可移植 Library 明确分离，保持既有导入身份分配 | 第四轮正式关闭（设计 PASS），保留实施验收 |
| F07 | §4.3–4.4、T03a–b：发现请求身份与普通编辑解耦，同 endpoint 在途复用、回调按当前草稿过滤 | 第四轮正式关闭（设计 PASS），保留实施验收 |
| F08 | §4.5–4.6、§5.1、T04a–b：明确空选项、主动清除与异步空列表分离 | 第四轮正式关闭（设计 PASS），保留实施验收 |
| F09 | §7.4、T07a–b：Preview 最新代次与有效上下文检查，迟到结果无 UI/播放副作用 | 第四轮正式关闭（设计 PASS），保留实施验收 |

第四轮独立审计正式关闭 F01–F09。随机选择、完整批次主要函数体、媒体/Note/Undo、provenance、旧入口、Lite 多语言映射/API、GitHub Save/Load 与本地 Library 主调用链已核查；第五轮独立技术设计审计已关闭 F10–F12，累计 F01–F12 关闭。已关闭条款不重复全量审计，B01–B03 影响到的合同按实际差异增量复核：

| 审计项 | 本版修订 | 状态 |
|---|---|---|
| F10 | §2、§7.3、§7.5、T07c–d：冻结 Collection 与批次身份、同对象提交及失效停止 | 第五轮设计 PASS，保留实施验收 |
| F11 | §4.2、§6.1、T06a–b：公共 API 第二输入绑定，禁止任意 Dropdown fallback | 第五轮设计 PASS，保留实施验收 |
| F12 | §7.6、T07d–f：区分提交前零写入与提交后不确定/已持久化结果 | 第五轮设计 PASS，保留实施验收 |

### 第六版架构把关整改追踪

新版四项强制检查的补充把关报告撤回之前的 ARCHITECTURE PASS，裁决 BLOCK。整体路线及 F01–F12 的安全/正确性要求保留；B01–B03 局部修订如下：

| 整改 | 最小变化及边界 | 状态 |
|---|---|---|
| B01 | §4.5、§5.1、§5.3、T04c：Breeze category 单一持久分类，UI 派生，Studio API、Edge/Kokoro 历史结构不变 | 已修订，待增量技术与架构复核 |
| B02 | §4.2、§7.1–7.2、T02/T02b/T02e：Breeze 仅第一 Audio 输出下载校验；Kokoro 双输出历史行为保留 | 已修订，待增量技术与架构复核 |
| B03 | §1、§3.4、§5.3、§6、§8/T01/T04/T06/T07/T08：去掉固定数量及未批准分支、外部模型质量和跨设备额外认证责任；保留全部必要安全与行为回归 | 已修订，待增量技术与架构复核 |

D02–D04 产品决定已批准，不再作为待决条件或实现分支。U03/D01 的具体方案随最终实施授权确认。下一轮仅对 B01–B03 及受其影响的合同增量技术复核，再交独立架构把关人局部复核；无直接冲突不重新打开 F01–F12。实际 Gradio wire format、deadline 与资源清理、代理隔离、真实 Anki 生命周期/媒体/Undo、迁移故障注入、Library 接口与多语言 G2P 仍按精简后的 §8 作为实施后验收，未执行标注 NOT_VERIFIED。治理规则与三个源码基线不变，本版不授权代码实施、发布、合并或删除当前 SPEC 分支。

独立审计必须覆盖配置/Library、完整 Qt 线程及可达入口，而非只看 Provider 函数。设计审计、架构 PASS、用户实施授权、技术 PASS、用户最终验收各自独立。此候选仅静态研究，未执行代码或真实 Anki；当前无实施/发布授权。
