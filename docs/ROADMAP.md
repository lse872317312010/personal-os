# 发展路线与里程碑

## 当前产品方向

验收记录更新于 2026-12-12（Asia/Shanghai）。

Personal OS 保存结构化个人资料和连续行动历史，用户选择的 GPT 或其他
Agent 提供计划与复盘。**当前推进 Web 自动 Agent 闭环和用户自管的私有部署**，Android
保留为后续设备方向。Windows/Linux 启动包维护、Android 真机、同步和多
Agent 编排后排，依据决策 0019。

主线已合并 [#131](https://github.com/lse872317312010/personal-os/pull/131) 和 [#133](https://github.com/lse872317312010/personal-os/pull/133)。
[Web CI #239](https://github.com/lse872317312010/personal-os/actions/runs/48974768040)
在手机和桌面尺寸完成了自动计划、确认、反馈、复盘、下一轮、刷新和历史文件恢复。
测试使用替身 Agent。真实账号推理、真实两轮使用和跨服务接续仍待验收。
详细证据见 [WEB_STATUS.md](WEB_STATUS.md)。

## 当前执行计划

阶段以完成判据推进，不按测试数量或新增功能数量宣布完成。

| 顺序 | 交付目标 | 工作范围 | 完成判据 |
| --- | --- | --- | --- |
| W0：完成 | 固定一个可复现的 Web 与私有部署候选 | 固定 Web #239 的编译产物和配套网关 | `46f050a` 的来源、CI 和产物校验值可追溯，部署清单另记打包所用的 Git 提交 |
| W1：优先 | 一种真实 Agent 自动接入成功 | 先按 Oracle 启动流程完成实例与隧道，服务器执行 Codex 设备码登录，再显式测试一次 AI 响应并请求正式计划 | `test-ai` 成功且网页收到真实模型生成、通过协议校验的计划；全程无需手动搬运提示词/回复，记录不含凭据 |
| W2：优先 | 同一目标完成两轮真实闭环 | 用户明确确认计划并反馈实际完成或跳过；Agent 复盘后生成 v2；刷新及网关重启恢复；根据这段实际流程修复问题 | v2 沿用同一目标，明确引用第一轮结果；原始事实不被改写，无重复执行/结果，历史和当前行动恢复一致；保存两轮验收记录 |
| W3：展示已实现，真实接续待验收 | 让历史价值可见，并验证换 Agent | 行动卡已提供折叠调整依据，按固定版本显示已接受复盘和结果原文；缺失/歧义明确提示；接入第二种真实服务继续同一目标 | 用户能直接看懂 v1→v2 的主要变化与证据；第二个服务无需重填资料或导入历史即可生成后续复盘/计划 |
| W4：编译页面验收通过 | Web 数据能退出和恢复 | 下载历史 JSON，预览并确认后恢复到空白网关 | 两种尺寸均保留完整事件和版本引用，重新进入后显示下一轮计划。网关测试另验异常输入、并发和写入失败 |

下一项为 W1。当前缺少可访问的 OCI 实例，首次 ChatGPT 账号登录需用户在自己的浏览器完成。
按[上机验收记录](ORACLE_ACCEPTANCE_RECORD.md)分别记录部署、模型响应与实际两轮使用。
W2 的行动与反馈必须
来自用户，测试记录不能代替。W3 可提前实现展示，但完成跨 Agent 验收需要
两种实际可用服务。

每轮迭代固定处理一项真实使用阻塞或一项上述交付目标，验证后记入阶段记录。
不继续无限扩充模拟用例；发现具体数据完整性或恢复缺陷时仍及时补回归。

## 宪法落地与适配顺序

按[项目宪法](../CONSTITUTION.md)和[决策 0020](decisions/0020-intent-and-agent-boundaries.md)推进。
W1、W2 仍优先。等待真实账号或真实行动时，独立验证下表，不以这些工程结果替代真实使用。
Web #239 包含自动生成开关。桌面编译页面已验证关闭后保存和刷新目标均不触发 AI 请求。

| 顺序与状态 | 交付内容 | 如何验收 |
| --- | --- | --- |
| 1 · 已实现，随新版本回归 | Web 把事实记录和推理触发分开 | 关闭自动生成后，保存和重开目标、反馈、切换连接及接受复盘均无自动推理。按次生成计划、复盘、修订。开启时原流程仍通过 |
| 2 · 下一项 | 验证一个只读来源适配器，先核对已有接口和去敏样本 | 先离线重放同一批输入两次，核对去重、修订、断点恢复和撤销授权。Windows Node 的 wechat-ext 另需真实来源联调 |
| 3 · 待验证 | 按目标、时间和来源检索历史，显式选择可交给 Agent 的依据 | 模型断开仍可查询，返回固定版本引用。缺失或歧义可见，未选正文不发给模型 |
| 4 · 依赖真实重复案例 | 将有效的复盘经验写成可复用流程 | 以独立案例和反例验证，记录适用条件、耗时、调用次数、失败和退回人工的方式。规则清楚后用脚本或服务承接 |
| 5 · 按宿主需要 | 复用同一命令和验证规则，按需提供 CLI、API、MCP、Skill 或 Plugin | 用第二个宿主复现同一任务，核对输入、权限、拒绝结果、证据及替换成本。无实际需求时不新增适配层 |

第 2 项先复核独立的本地摘录原型（`local-source-excerpts`，`f630d7e`）。它使用
`readChanges(cursor, limit)` 读取记录，按来源和记录 ID 去重，记录和游标同时提交。
2026-12-12 在原型分支重跑 8 项来源、摘录与交互测试通过。该原型尚未合入本分支，
同一 ID 内容改变时目前拒绝整批。需先根据真实来源确定修订与撤回语义，再扩展接口。

## 当前试用验收与长期验收

- W0–W3 完成，才可称为“Web 真实两轮闭环和跨 Agent 接续已验收”；
- W4 完成后再扩大到持续日常试用，之后用 2–6 周记录判断复盘是否有实际价值；
- 两轮功能验收不等于长期效果验证，也不代表 Android 的 G3/G4 或
  `DOGFOOD_READY` 已通过；
- 当前不引入多用户云端托管。允许用户自管的私有 Oracle 网关，经 SSH 隧道访问；
  公开 GitHub Pages 不能独立运行当前 AI 闭环。服务器卷备份不等于 W4 的网页历史导出。

## 长期里程碑记录

以下 M0–M6 保留既有 Android 设备与生产就绪标准。它们不是当前 Web 工作的
执行顺序；Android 在线 MCP、Redmi 真机和同步等待后续恢复。

## M0：产品与领域契约 — Completed

- Android-only MVP、Redmi Primary Vault；
- 外部 Agent 推理与 Android 权威边界；
- 事实、观测、结果、反馈、推断和建议分离；
- D0–D4 数据分类与 R0–R4 风险边界；
- Windows、同步、Relay、内置模型和多 Agent 编排延期。

## M1：Core Data Model & Event Log — Completed

- PersonalAsset、Goal、Strategy、Execution、Outcome、Review、AgentSession；
- append-only 事件、revision、谱系、确定性投影；
- Strategy proposed/accepted/active 生命周期；
- Agent 提案与用户执行/结果权限分离；
- 旧事件兼容和 SQLite schema v2 migration。

## M2：Android 权威 Vault — Build verified，device verification pending

已完成：

- [x] Flutter Android Shell 与 Dart-first core；
- [x] Android Keystore + native SQLCipher；
- [x] Encrypted Blob、Photo Picker 与 Camera；
- [x] EventStore 完整分页与冷启动投影恢复；
- [x] 口令加密 `.posb` 备份、认证导入、原子恢复与强制重锁；
- [x] APK SHA-256、provenance 与 rolling Release；
- [x] G3 九场景的唯一规范、schema v2 与验证器。

剩余：

- [ ] 在同一已验证 APK 上完成 Redmi 九场景；
- [ ] 保存去敏的 real-device v2 证据；
- [ ] 不以 CI、模拟器或 synthetic record 替代真机结论。

## M3：Agent Gateway — Protocol complete，live transport pending

已完成：

- [x] 厂商无关 Agent Protocol v0；
- [x] 固定 revision 的 Context Bundle；
- [x] Proposal Bundle 与 Review Bundle；
- [x] read/write Session、Harness 身份绑定与关闭失效；
- [x] Application Command 权限边界；
- [x] 第二 Harness 接续同一历史的契约测试；
- [x] Android 离线复制/导入兼容路径；
- [x] MCP 2025-06-18 JSON-RPC握手、工具发现、调用适配和稳定错误；
- [x] 每次调用重验Session生命周期、Harness身份和授予的capability。

剩余：

- [x] 冻结 Android 前台临时 MCP 传输威胁模型；
- [ ] 仅在 Vault 解锁且用户显式启动时开放；
- [ ] 短期凭证、loopback/ADB 或受控局域网绑定；
- [ ] 锁定、退后台、超时和 Session 关闭时立即终止；
- [ ] 用真实外部 Harness 完成在线连接，不能放宽离线路径的同一校验。

## M4：两轮真实策略 Dogfooding — Not run

同一 Goal、同一候选版本、2–6 周内完成：

第一轮：

- Strategy v1 与有限期 Plan；
- 用户确认、真实 Execution、Outcome 和 Feedback；
- Agent Review 明确引用第一轮证据。

第二轮：

- 不同 Harness 接续完整历史；
- Strategy v2 以 v1 为 parent；
- v2 明确使用 v1 证据并因反馈产生可解释变化；
- 完成第二轮执行、结果和两轮比较。

退出条件：

- G0–G4 schema v2 审计输出 `DOGFOOD_READY`；
- 用户确认连续策略或复盘价值高于一次性对话；
- 无 Critical/High 未缓解的数据完整性或安全缺陷。

## M5：策略资产增强 — Deferred until M4 passes

- 策略效果统计与相似条件检索；
- 跨领域策略迁移；
- 可重建时态索引；
- 多 Agent 候选比较与细粒度授权；
- 数据连接器和传感器输入。

## M6：多设备与平台化 — Deferred

- Windows Secondary Trusted Device；
- Android↔Windows E2EE；
- Encrypted Relay 与 Restricted Collector；
- iOS/Web、多用户和商业化。

## 长期阶段中仍延期的事项

- Android 内置 OpenAI/其他模型 SDK；
- Android 内置模型接入与选择；Web 已通过本机网关支持服务与模型配置；
- Windows 生产开发；
- 多设备同步与 Relay；
- 多 Agent 编排和自动策略选择；
- 高级渐进披露、向量数据库和个人模型训练。

旧决策 0016 的执行顺序已由 0017–0019 及本页当前计划更新。手动回复导入只
保留为兼容路径，不是 Web 日常操作主线；下一步不推进 APK 或桌面启动包。
