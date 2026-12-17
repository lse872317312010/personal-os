# Personal OS V2.0

以长期资产连接独立项目、原生 Agent 和设备。第一条研究路径从离线资料出发，经专业仿真和独立验证，登记可追溯结果，供下一次会话复用。

[宪法](CONSTITUTION.md) · [章程](docs/PROJECT_CHARTER.md) · [生态清单](docs/ECOSYSTEM.md) · [架构](docs/ARCHITECTURE.md) · [路线](docs/ROADMAP.md) · [验收与阻塞](docs/ACCEPTANCE.md)

在本仓库根目录使用原生 Codex 或直接调用 CLI。Python 3.10+，依赖见 [操作手册](ecosystem/README.md)。

**个人研究先查[唯一私有资产库](docs/OWNER_ASSETS.md)**。在已开通的工作区，问“上次回测落后，都是手续费造成的吗？”即可。Codex 先按问题找回证据，按授权归档新增结果。私库首页可在个人 Site 查看来源、候选和复用方法。纯只读可运行 `python3 -B -S pos --read-only vault recall --check-matches --query 手续费`，无需原索引。

**新会话只剩代码，想继续研发**时，先看[本版目标和可复验的步骤](integrations/codex/README.md#只有公开代码时继续研发)。可以直接对 Codex 说“从 personal-os 主线接续 V2.0，核对现有证据，离线复验争领与失联。未提供原索引或任务盘时，不补提旧单，不查私库。” 在完整检出运行 `python3 -B -S pos --read-only intent` 即可找回优先级。只凭代码无法知道个人工作单是否已完成。

**换到新的 Codex 网页工作区**时，若账号已有授权的私有研究副本，可直接说“从我的私有资产库复核已有的 PWM 实验，说明证据、假设和未知项，不重跑仿真。” [只读入口](integrations/codex/README.md)使用已有的 GitHub CLI 读权限和 Python 标准库，不依赖上一次会话的磁盘。多版本时先列出候选，按实验条件选取，不能自动挑最新的。单个实验副本不含工作单。只有已获准的单个文件时，按[离线手册](ecosystem/README.md)用事先独立留存的 SHA-256 和完整引用 REF 复核原始字节。

**查哪个项目能做这件事**时，在全新检出运行 `python3 -B pos --read-only discover --project 回测` 即可找到 [QuantOs](docs/QUANTOS.md)。也可以查“接单”“成片”或“微信”。仅查随版本发布的公共目录时无需安装第三方库。若 index 为 missing，本机历史未知。查询不授予执行权限。

**执行中断**时，有原提交键就先[查回工作单](ecosystem/README.md#命令断开后查询)。QuantOs 前台回放单独用 [status 和 inspect](docs/QUANTOS.md#换会话后没有调用键)按原键、调用号或输出位置查回。若索引损坏，按[本机恢复说明](docs/LOCAL_RECOVERY.md)检查已有快照。结果仍未知时保留现场，避免重复执行。

**原 Codex 已退出，仍有原索引**时，若只记得 PWM 且获准查未结单，运行 `./pos --read-only tasks --open --query PWM`。另获准查断点许可时用 `./pos --read-only checkpoint find --query PWM`。按[独立接手步骤](integrations/codex/README.md#只记得研究主题)核对任务、尝试、许可与进程。查到记录不授予执行权。所有读写端先升级，保留原 POS_HOME 和锁文件。

**原宿主关闭后有完整提交回复**，对 `job-…` 单在原权威索引先用 `./pos --read-only outcome --from-submit < "$TICKET"` 查是否已经领取。按[交接步骤](integrations/codex/README.md#发起宿主关闭后只有提交回复)核对尝试、回执和进程。仅获准首次执行的未领取排队单可按完整凭证领取。沙箱内后台进程可能随宿主退出，回执和已提交进度仍可在保留的索引中查回。

**想看一张工作单如何走到这一步**时，在原索引用 `./pos --read-only outcome --job "$JOB" --timeline` 查看[每次尝试、断点复用和回执](ecosystem/README.md#查看一张单的执行链)。这是私有历史视图，未连接实时进程。

**希望任务独立于发起工作区**时，可先用 `python3 -E -B -S pos --read-only portable check` 预检[公开 PWM 接续试验](docs/PORTABLE_PWM.md)。`pwm-…` 试验单只含两组固定样本。可将任务保留在[固定执行端](docs/PORTABLE_PWM.md#固定执行端接单)，用单号和计划摘要交接。只有预先保存的状态回复时，[离线核对](docs/PORTABLE_PWM.md#只有以前的状态回复)只说明当时的进度。原工作单不迁移，系统不会主动连接另一台机器。

已在使用本机索引，或明确需要初始化一个新索引时，运行以下命令。仅查询已有记录时加 `--read-only`。

```sh
python3 -m pip install -r ecosystem/requirements.txt
./pos projects
./pos capabilities
./pos assets --query PWM
./pos status
```

## Personal Strategy & Feedback Application

下文保留原个人策略与反馈应用的使用说明和设备决策，仅限此应用。旧版[里程碑](docs/ROADMAP.v1.md)与[迁移边界](docs/DOMAIN_APPLICATIONS.md)单列。

## 自动 Agent Web 闭环

[既有公开入口](https://lse872317312010.github.io/personal-os/) · [历史启动包（暂停维护）](https://github.com/lse872317312010/personal-os/releases/tag/automatic-agent-web)

当前直接验证编译后的浏览器应用，测试服务由 Node 启动，不依赖 Windows 批处理或桌面启动包。CI 覆盖 390×844 和 1440×900 两种浏览器尺寸，从页面内填写 Agent 连接开始，完成计划、反馈、复盘及刷新恢复。网关仍承担凭据和历史存储；公开静态入口尚不是可独立调用 AI 的线上应用。

从源码运行 Web 版需要 Node.js 22+、Flutter SDK；字体缺失或校验失败时还需要 Python 3 和网络。在仓库根目录执行 `npm --prefix services/agent_gateway run web`，脚本会构建 Web 应用、启动本机网关并打开浏览器。中文字体使用仓库固定版本。停止进程即可关闭本地服务。

私有 Oracle 部署默认使用 **Codex · ChatGPT 账号**：在服务器执行 `bash personal-os.sh login`，由用户完成设备码登录，再刷新网页连接。该模式不填写 API 地址或密钥，不自动切换付费 API；真实推理权限和额度仍需账号验收。完整步骤见[Oracle 启动流程](docs/ORACLE_ALWAYS_FREE_START_HERE.md)。请求与回复在应用内自动完成，无需搬运提示词或 JSON。

保存目标、成功标准、当前情况和执行限制 → 自动生成行动计划 → 用户确认并执行 → 记录结果 → 自动复盘 → 用户接受复盘 → 自动生成下一轮。行动卡在首屏；AI 连接集中在一张可折叠卡片，资料在一个编辑区维护，行动历史单独查看。当前目标和现状不会再重复出现在第二张资料卡。结构化资料和事件历史加密保存在所选网关的资料卷中，刷新或重启后可以接续；请求 AI 时会向所选服务发送当前上下文。

**只记录，稍后再复盘**。展开 AI 连接，关闭默认开启的“自动生成计划与复盘”。目标、反馈和复盘决定仍会保存，重新打开页面或切换服务也会等待你点击生成。开关对该网关所有连接生效，重启后保留，导出的历史不含此设置。手动模式仍可单独测试 AI 连接。详见[决策 0020](docs/decisions/0020-intent-and-agent-boundaries.md)。

展开 AI 连接，点击“接入其他 AI”，填写服务地址、模型和必要的密钥即可使用 Responses、OpenAI 兼容 API 或 HTTP Agent。连接加密保存在网关，可随时选择和编辑；切换 Agent 或删除连接保留目标与行动历史，下一次复盘继续带上已有结果。日常接入不需要设置环境变量。

页面底部的“导出个人历史”可下载保留事件与版本引用的明文 JSON。导出只读取历史，不打包网关保存的连接或登录凭据；你自行填写的内容原样保留。空白网关启动时可选择该文件，预览并确认后恢复个人历史；已有历史的网关拒绝覆盖。恢复不会带回 AI 连接或登录，服务器完整恢复仍使用私有双卷备份。

“测试 AI 连接”发送固定测试内容，确认模型能否响应；不会读取个人资料或创建行动记录，服务可能计入用量。已保存的目标与个人条件、行动历史分别在折叠卡片中查看。正式计划仍需校验和用户确认。

接入方法与数据边界见[自动接入说明](docs/automatic-agent.md)，当前优先级见[路线图](docs/ROADMAP.md)。实际应用依赖本机或用户自管的私有网关，GitHub Pages 无法单独运行当前 AI 闭环。测试使用明确的模型替身；真实账号推理、OCI 上机和两轮实际使用仍待[逐项验收](docs/ORACLE_ACCEPTANCE_RECORD.md)，不构成 Android 真机或真实效果验收。

## 核心闭环

个人资产与状态  
→ 目标与约束  
→ 外部Agent提出Strategy  
→ 用户接受Plan  
→ 用户执行并反馈<br>
→ 保存Execution、Outcome和Feedback  
→ Agent生成Review  
→ 创建Strategy新版本。

产品的核心价值不是一次性AI分析，而是让第二轮策略明确利用第一轮真实结果，并且更换模型或Agent后仍能继续同一历史。

## 策略应用的既有决策

- 最终设备 MVP 保留 Android；当前按用户要求优先交付 Web 自动 Agent 闭环和用户自管的私有部署；
- Redmi Turbo是首个Primary Vault和dogfood设备；
- Flutter UI + Dart-first core继续保留；
- Android Vault 的权威边界继续适用；Web 网关的独立加密事件存储不冒充 Android Vault，也未实现两端同步；
- 外部 Agent/Harness 按授权提出建议，应用校验结果，用户决定是否接受；
- Web 复用现有网关和协议。需要宿主发现工具时优先评估 MCP；
- JSON/JSONL Context与Proposal Bundle是兼容和退出接口；
- UI、MCP和文件导入共享同一Application API；
- Agent可以维护资产、创建策略、计划和复盘，但不能篡改历史；
- 原生 Windows 客户端、Windows/Linux 启动包维护、多设备同步、内置模型、多Agent编排和高级披露暂缓；当前直接验证 Web 页面及其网关。

## MVP目标

围绕一个真实Goal完成两轮策略迭代：

1. 用户建立个人资料、目标和约束；
2. 外部Agent读取目标上下文；
3. Agent写入Strategy v1和有限周期Plan；
4. App监督执行并记录结果；
5. Agent读取第一轮历史，生成Review；
6. Agent创建Strategy v2；
7. App展示v1到v2变化和证据；
8. 第二种Agent可以不修改核心Schema继续历史；
9. 数据可以无损导出和恢复。

## 权威对象

- PersonalAsset
- Goal / Constraint
- Observation
- Strategy
- Plan / Task
- Execution
- Outcome
- Review
- Attachment / Blob
- AgentSession / AgentAudit

系统严格区分UserFact、Observation、DeterministicOutcome、SubjectiveFeedback、AgentInference、Recommendation和Unknown。

## 当前工程基线

项目已经拥有：

- append-only EventStore与确定性投影；
- Consent、敏感度、冲突、删除和Schema演进；
- Flutter Android Shell；
- Android Keystore primitive；
- native SQLCipher存储；
- Encrypted Blob；
- Photo Picker和Camera；
- Task、Execution、Outcome与结构化Review流程；
- PersonalAsset、Strategy、AgentSession领域对象与生命周期；
- 厂商无关Agent Protocol v0和固定revision Context/Proposal/Review Bundle；
- 自动 Agent 网关、ChatGPT 授权、通用模型适配、单页行动卡及本机历史恢复；
- Android两轮Strategy UI、Harness身份绑定、handoff与冷启动恢复；
- 可验证无损事件归档和口令加密的Android备份/原子恢复；
- 构建、测试、APK SHA-256和provenance链。

这些代码是新方向的重要基础。现有 Android 内置 OpenAI 路径、原生 Windows spike 和多设备同步不属于当前 MVP 主线；本机 Web 自动接入沿用共享策略协议和 Application API。

## 当前状态

当前 Web 阶段的验证结果、未验收项和下一阶段顺序见[Web 阶段记录](docs/WEB_STATUS.md)。

外部Agent策略主链已进入设备与真实使用验证阶段：

- 本机 Web 入口已自动发送上下文、接收计划/复盘/下一轮，并持久保存连续历史；真实账号推理仍待首次授权验收；
- 领域、事件、SQLite projection、Application authority与Agent Protocol v0已经落地；
- Context、Proposal和Review Bundle使用同一厂商无关协议，并已验证两个Harness的历史接续；
- Android可完成策略提案确认、执行/结果记录、结构化复盘、Strategy v2谱系展示和冷启动恢复；
- 加密备份支持错误口令/篡改拒绝、原子恢复和恢复后强制重锁；
- G0–G2由仓库CI验证；G3必须在Redmi真机执行规范九场景；
- MCP 2025-06-18 JSON-RPC适配与逐调用capability校验已实现，但Android前台网络监听仍未开启；
- 同一Goal的2–6周真实两轮dogfood尚未完成；
- 在G3与G4真实证据齐备前，项目不能宣称 `DOGFOOD_READY`。

## 文档入口

- [自动 Agent 接入与启动](docs/automatic-agent.md)
- [项目章程](docs/PROJECT_CHARTER.md)
- [产品原则](docs/PRODUCT_PRINCIPLES.md)
- [MVP范围](docs/MVP_SCOPE.md)
- [需求基线](docs/REQUIREMENTS.md)
- [端到端场景](docs/USE_CASES.md)
- [验收标准](docs/ACCEPTANCE_CRITERIA.md)
- [路线图](docs/ROADMAP.md)
- [数据规则](docs/DATA_POLICY.md)
- [需求追踪](docs/TRACEABILITY.md)
- [推荐架构](architecture/PROPOSED_ARCHITECTURE.md)
- [平台策略](architecture/PLATFORM_STRATEGY.md)
- [架构约束](architecture/ARCHITECTURE_REQUIREMENTS.md)
- [M1核心数据模型](specs/CORE_DATA_MODEL.md)
- [M1事件日志](specs/EVENT_LOG.md)
- [变更记录](CHANGELOG.md)
