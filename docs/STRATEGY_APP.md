# 个人策略与反馈应用

[返回 Personal OS](../README.md) · [Web 验证状态](WEB_STATUS.md) · [Android 真机验收](../evidence/android/REDMI_TURBO_RUNBOOK.md) · [应用与研究工具的边界](DOMAIN_APPLICATIONS.md)

这款应用把同一个目标的计划、执行结果和复盘保存在一起。用户决定要做什么、是否接受方案，并记录真实结果。Agent 根据已授权的历史提出下一轮调整，应用保留每个版本和修改依据。

## 在本机启动 Web 版

准备 Node.js 22+ 和 Flutter SDK。构建时若中文字体缺失或校验失败，还需要 Python 3 和网络。进入仓库根目录运行以下命令。

```sh
npm --prefix services/agent_gateway run web
```

脚本构建 Flutter Web 应用，启动本机 Node.js 网关并打开浏览器。停止进程即可关闭服务。[GitHub Pages 预览](https://lse872317312010.github.io/personal-os/)只提供静态页面，调用模型和保存历史需要网关。[历史启动包](https://github.com/lse872317312010/personal-os/releases/tag/automatic-agent-web)已暂停维护。

### 连接模型

- **本地网关**。展开「AI 连接」，选择「接入其他 AI」，填写服务地址、模型和必要的密钥。支持 Responses、OpenAI 兼容接口和 HTTP Agent。可以编辑或切换连接，删除连接后保留目标和行动历史。
- **私有 Oracle 部署**。默认使用 Codex CLI 的 ChatGPT 账号登录。在服务器上运行 `bash personal-os.sh login`，完成设备码登录后刷新页面。此模式无需 API 密钥，不会自动切换到付费 API。[部署步骤](ORACLE_ALWAYS_FREE_START_HERE.md)和[验收记录](ORACLE_ACCEPTANCE_RECORD.md)分别说明环境要求与实测范围。
- **测试连接**。「测试 AI 连接」发送固定测试内容，不读取个人资料，也不创建行动记录。模型服务可能计入用量。正式生成时，网关会把当前任务所需的上下文发给所选服务。

### 完成一轮计划与复盘

1. 填写目标、成功标准、当前情况和限制。查看 Agent 提出的计划，确认后执行。
2. 在行动卡记录执行情况、实际结果和主观反馈。应用将这些信息与原计划关联。
3. 核对复盘建议。接受复盘后，查看下一版策略如何使用第一轮结果，以及哪些假设仍待验证。

如果只想保存记录，在「AI 连接」中关闭默认开启的「自动生成计划与复盘」。之后由你手动发起生成。此设置对同一网关的所有连接生效，重启后保留，历史导出不包含它。详见[模型触发规则](decisions/0020-intent-and-agent-boundaries.md)。

## 数据与恢复

| 需要保留的内容 | 存储与恢复方式 |
| --- | --- |
| Web 个人资料与行动历史 | 网关加密保存。页面底部的「导出个人历史」生成明文 JSON，保留事件和版本引用。请妥善保管，自行输入的敏感内容会原样导出 |
| Web 模型连接与登录 | 连接配置、密钥和登录凭据不随历史导出。空白网关可以在预览确认后恢复历史，已有历史不会被覆盖。整台服务器恢复另用私有双卷备份 |
| Android 本机数据 | 使用独立的 Android Vault，已有口令加密备份、原子恢复和恢复后重新锁定流程。Web 与 Android 之间尚未实现历史同步 |

详细步骤见 [Web 历史导出与恢复](WEB_HISTORY.md)、[自动 Agent 接入](automatic-agent.md)和[Android 应用说明](../apps/personal_os_app/README.md)。

## 实现与验收

| 模块 | 已有实现 |
| --- | --- |
| 领域模型与历史 | 追加式事件存储、确定性投影、授权、敏感度、冲突处理、删除与版本演进。区分用户事实、观察、执行结果、主观反馈、Agent 推断、建议和未知项 |
| Agent 接入 | Agent Protocol v0 通过固定版本的 Context、Proposal 和 Review 传递上下文、提案与复盘。UI、MCP 和文件导入共用 Application API。Agent 只能提交获准的变更，不能改写历史 |
| Android | Flutter 界面、Dart 核心、Keystore、SQLCipher、加密附件、相册与相机接入、身份绑定、策略版本对照和冷启动恢复 |
| 自动化验证 | Web 在手机与桌面尺寸上使用模型替身验证计划、反馈、复盘与刷新恢复。Android 保留构建、测试、APK 摘要和构建来源记录 |

Web 的真实账号推理、Oracle 云端部署和同一目标的两轮实际使用仍待验收。Android 以 Redmi Turbo 为首台目标设备。按[应用验收要求](MVP_USABILITY_GATE.md)，G0–G2 由仓库 CI 验证，G3 需要真机九场景，G4 需要同一目标持续 2–6 周的两轮使用证据。所有阶段通过后才能标记为 `DOGFOOD_READY`。

MCP 已有 JSON-RPC 接入和逐次调用的权限检查，Android 前台网络监听尚未开启。原生 Windows 客户端、设备同步、内置模型和多 Agent 编排不在当前应用交付范围内。

## 设计资料

- [产品原则](PRODUCT_PRINCIPLES.md) · [MVP 范围](MVP_SCOPE.md) · [需求基线](REQUIREMENTS.md) · [端到端场景](USE_CASES.md)
- [验收标准](ACCEPTANCE_CRITERIA.md) · [需求追踪](TRACEABILITY.md) · [应用路线](ROADMAP.v1.md) · [数据规则](DATA_POLICY.md)
- [架构提案](../architecture/PROPOSED_ARCHITECTURE.md) · [平台策略](../architecture/PLATFORM_STRATEGY.md) · [架构约束](../architecture/ARCHITECTURE_REQUIREMENTS.md)
- [核心数据模型](../specs/CORE_DATA_MODEL.md) · [事件日志](../specs/EVENT_LOG.md) · [版本记录](../CHANGELOG.md)
