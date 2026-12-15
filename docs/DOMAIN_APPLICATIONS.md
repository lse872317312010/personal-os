# Personal Strategy & Feedback Application

v1 作为垂直应用留在原目录和原发布链。原 [Android 架构提案](../architecture/PROPOSED_ARCHITECTURE.md)、[应用验收](ACCEPTANCE_CRITERIA.md)、[W/M 路线](ROADMAP.v1.md)与 [Web 实况](WEB_STATUS.md)均限于该应用。旧文档中的“当前”指其记录时点。原有 G 级、失败、证据及决策全部保留。

| 审查对象 | V2 决定及理由 |
|---|---|
| packages/application、domain、policy | 保留领域命令、会话和用户事实权限。生态层不直接操作策略 |
| events、storage_api、sqlite_vault、recovery | 保留应用事件投影与备份恢复。复用不可覆盖、固定版本的设计，不以策略事件表存实验 |
| agent_protocol、Context / Proposal / Review、MCP | 保留领域格式和生命周期校验。只经授权引用导出的版本，不直接转交会话 |
| services/agent_gateway、history-export、protected-store、codex-cli | 保留网关的连接、触发及空库恢复限制。通用 CLI 不依赖 Web 的账号或模型 |
| Android Vault、密钥与媒体、sync_engine | 仍由原适配器控制。不得用索引替换 Vault、合并设备历史或绕开锁定 |
| 来源摘录原型 | 历史路线指向 f630d7e，本次 clone 未解析到该对象。暂不移植未确定的修订语义 |

本次未迁移数据。将来如需迁移，先确认范围，原应用导出并制作加密备份，隔离保存凭据，校验摘要和旧版本可恢复性。在空白副本试迁，核对事件总数、版本、父子引用、附件、权限、投影与反例，通过重启及回退演练后才可申请切换。失败时停写新库并恢复原应用与原卷，保留差异供审查。不可逆操作另行确认。
