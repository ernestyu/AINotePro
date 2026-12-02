# AINotePro — 开发流程与文档治理

本文件为长期项目规则，不是产品 SPEC。权限边界见 [AGENTS.md](../AGENTS.md)。采用 Aqueduct 的阶段交付原则，适配 Anki 插件。

## 文档职责

- 本文件记录工作流程；[ARCHITECTURE.md](ARCHITECTURE.md) 记录已实现代码结构及证据限制，不是未来设计。
- `docs/specs/YYYY-MM-DD-<topic>-SPEC.md` 是一轮获准变更的实施合同。同一阶段仅一个现行版本；如用户明确批准分阶段，可以提前拟定后续 DRAFT，但不能提前开发。
- `docs/audits/`、`docs/reports/` 保存需要追溯的技术记录；结束后可按需归档至 `docs/archive/`，保留文件名及提交证据。历史文档不能重新形成授权。现有文档本次不迁移。
- SPEC 状态使用 DRAFT / NOT AUTHORIZED、APPROVED / AUTHORIZED、IN DEVELOPMENT、PENDING IMPLEMENTATION AUDIT、ACCEPTED、TERMINATED。用户实施授权和最终验收分别是 APPROVED 与 ACCEPTED 的依据，不是新增程序状态机。

## 阶段流程

1. 设计审计核对固定源码、用户目标与候选方案。重大决策以编号 Issue 提交，用户逐项裁决；原始聊天中明确决定可追溯时不重复审批。
2. 编写候选 SPEC，说明当前基线、实际行为差异、失败和验收条件。设计审计自查条款和调用链；架构把关独立核查授权与最小必要性。待授权条款可先审合理性，不可实施。只有用户明确批准实施才进入开发。
3. 开发按合同实施、在本地运行必要测试并提交。隔离测试 Profile 与真实用户数据。现有 GitHub Actions 并不启动 Anki，不能替代真实集成测试；主动使用或变更须单独授权。
4. 独立技术审计对固定 Commit 做全局核查，集中反馈仍未解决的缺陷。普通整改通过聊天交付；重大新增设计先由用户裁决。技术 PASS 后交架构把关做一次范围复核。
5. 用户最终验收。同步架构文档中的实际实现和核验状态，记录未验证限制；经用户验收的 SPEC 标记 ACCEPTED 并保留原文归档。未完成继续整改，用户终止则标记 TERMINATED。发布与安装正式环境另行授权。

架构把关仅在初始整体架构、候选 SPEC 设计、技术 PASS 后出现，不重复参与普通整改。普通小修不机械建立重大设计 Issue 或重复批准局部参数，但仍须有用户任务授权、适当测试和证据；若扩张产品或架构范围，返回重大决策流程。

## 验收层次

独立 Python / Qt 测试证明局部逻辑；真实 Anki 测试验证入口、实际线程与 UI、写入及 Undo 等集成行为；真实服务测试验证协议兼容及服务端行为。分别报告 PASS、FAIL、NOT_VERIFIED、BLOCKED，不相互替代。真实 Anki 验收按当前任务影响面执行，发行候选参考 [发布检查](RELEASE_CHECKLIST.md)。现有检查清单中的历史 CI 检查不是本地开发触发 CI 的授权。

用户真实批准优先于文档标签和 Agent 转述。Issue 不是普通任务发布平台。架构文档按已实现事实更新，注明版本及真实运行证据；不得把候选写成现状。
