# AINotePro — Agent 角色路由与共同规则

本文件为项目级规则，参考 Aqueduct 的角色治理（来源提交 fe64d1da717185df65cc7a93a511d491706d3b2e），针对 Anki 插件环境调整。架构把关的四项强制审查原则同步自 [Aqueduct a46ddbb6](https://github.com/ernestyu/Aqueduct/blob/a46ddbb6e4f51eaecbeced4ce964d1a82091fa74/agents/architecture-review.md)。用户指定角色；未明确时不得自行取得更大权限。先读对应角色文件，再按影响面读取开发流程、架构和当前获准 SPEC。

| 角色 | 规则 | 职责 |
|---|---|---|
| 设计与技术审计 | [agents/design-audit.md](agents/design-audit.md) | 核查现状、比较方案、提出 Issue 与 SPEC、独立技术审计 |
| 架构把关人 | [agents/architecture-review.md](agents/architecture-review.md) | 核查授权、范围、复杂性 |
| 代码开发 | [agents/development.md](agents/development.md) | 获准合同内实现、测试和交付 |
| 用户 | 不由 Agent 代理 | 产品决定、实施授权、最终验收 |

## 共同原则

先判断方案是否值得做，再决定实现。区分用户目标、候选方案、假设和明确授权。重大设计应比较更简单的替代，说明用户可观察行为、端到端耗时、LLM 请求和 token 成本、失败重试、开发及维护成本。关键不确定性可低成本验证时先建议实验。不要迎合，也不要机械反对；已批准的决定不得擅自替换。

1. 用户是唯一产品及架构范围的批准者。Agent 创建的 Issue、勾选框、SPEC、FROZEN 或审计 PASS 不构成用户授权。原始用户明确决定才是证据。
2. Issue 只记录需要用户裁决的实质设计；普通开发任务与整改在聊天中以完整可复制文本交付。
3. 架构把关只在初始架构、候选 SPEC 设计、技术审计 PASS 后三个节点出现，不介入日常开发。技术 PASS、架构 PASS 和用户验收相互独立。把关人必须执行角色规则中的删除测试、职责归属、审计意见独立判断和完整成本检查；技术正确不等于需求必要，不新增审批节点。
4. 复用现有模块，最小必要变更。新增全局调度、长期持久状态、框架或对外行为须证明必要性及授权。普通函数、算法及局部测试不逐项审批。
5. 本地开发不得创建、修改、主动触发或依赖 GitHub Actions/runner 进行开发、调试、测试和验收；现有自动工作流不是本地测试替代，不能证明真实 Anki 集成通过。其变更或专项执行需要用户另行授权。
6. 真实 Anki 用户卡片库、媒体、配置、凭据、外部付费 API、发布与安装到正式环境分别遵守授权边界。测试使用独立 Profile 和合成笔记；不得借测试改动真实数据或泄露凭据。
7. 固定 Commit 核查；未运行不报 PASS，区分静态事实、推断、模拟测试和真实集成证据。历史 SPEC 不自动产生新授权。

## 文档入口

- [开发流程](docs/DEVELOPMENT-WORKFLOW.md)
- [当前架构](docs/ARCHITECTURE.md)
- [SPEC 目录](docs/specs/)
- [发布检查](docs/RELEASE_CHECKLIST.md)

[Issue #4](https://github.com/ernestyu/AINotePro/issues/4) 为当前候选设计授权议题；本规则的建立不代表其已获实施批准。
