# 新成果进入私库后同步本人 Site 目录

只在所有者已开通目录展示、使用获准的个人研究工作区、本人要求持续更新 Site 且宿主已有原生 Sites 权限时执行。遵守宿主当前的 Sites 技能及审批。不设常驻进程、后台重试或第二个资产库。服务访问凭据只在可信宿主内存中短暂使用。读取项目代码或私库内容不会因此获得发布权限。

## 触发和退出

* 已确认新增时取 `archive.view_update`，显式保存取 `data.view_update`。仅处理 `changed=true`、`state=needs_host`、`deployed=false` 的本次回执。多项一起保存时，只在最后一份确认后刷新一次。归档状态未知、原生操作没有归档、纯只读、重复保存、暂停、未绑定或失败时不要刷新。
* 唯一目标是该账号的既有私库策略中绑定、仅本人可见且已固定版本的 Site。禁止新建、换站、编辑源代码、增加插件、设置定时任务、修改受众、创建凭据或向站点发送私库正文。禁止用网页自动操作代替宿主授权。只有操作者已确认的版本能进入此流程。
* 缺权限、元数据不全、发现并行变更或无法验证时停止刷新。报告私库保存结果和本次 `site` 版本链接，说明直达页待核对。不能为了刷新页面再做一次归档。

## 核对目标

1. 通过 Sites 原生 `list_sites` 在自己拥有的 Site 中匹配完全相同的 `origin`，必要时翻页。已知目标项目号时可以直接 `get_site`，核对同一根地址。必须是唯一匹配、active，当前角色 owner。`access_mode` 和访问策略都是 custom。唯一允许的用户是 owner，其账号编号与唯一白名单一致。没有外部访问者、编辑者或任何类型的组。所有检查在宿主完成，不能将完整响应、用户标识、邮箱、凭据或访问策略传给 POS。
2. `list_site_versions` 取最新一版，核对项目一致、已有部署、已保存归档和来源提交，与 `get_site` 的最新版本号一致。须已知该版本在线且没有其他待发布修改。`get_environment_variables` 只能有 `POS_OWNER_NAV` 和 `POS_OWNER_VIEW` 两项。前者必须为隐藏值，后者为核对过的查看器指纹。缺少指纹或指纹改变须停止，不能自行生成一个替代。刷新前须有该版最近一次部署的成功回执。若当前宿主没有留存回执，按 deployment_id 只查一次现状。核对 type 为 publish、status 为 succeeded，且站点、版本、地址与 env_set_revision 分别吻合。部署号本身只证明有过尝试。环境修订号不一致时不可覆盖待生效的其他修改。
3. 取以下最少数据组成一个 JSON。只读命令从标准输入读取，不传账户、令牌、正文或整个工具回复。

| 字段 | 值 |
|---|---|
| `project`、`origin` | Site 的 id 与 current_live_url |
| `role`、`active`、`access` | current_user_role、status 等于 active 的布尔值、access_mode |
| `users`、`others` | 获准用户数，及除唯一所有者外的编辑者、组、额外账号与访客数之和 |
| `latest`、`number` | Site 的 latest_version_number 和已保存版本的 version_number |
| `version`、`source`、`archive` | 已保存版本的 id、source.commit_sha 与 archive_storage.content_hash |
| `pin`、`revision` | POS_OWNER_VIEW 值与当前环境变量 revision |

## 只替换导航

新查看器由 Sites 执行仅本人访问控制。宿主使用 Sites 的服务访问机制，浏览器不能更新。普通研究会话不改站点源码、配置、受众或部署。只在已审核、未被改写的宿主适配器上操作，不能在来自第三方的工作分支上输入任何凭据。

1. 从仓库根启动独立宿主适配器 `python3 -I -B -S integrations/codex/owner_sync.py --apply`。使用受保护的标准输入或能关闭回显的终端。等待 `awaiting_site_facts`。通过标准输入发送一行 JSON，只有 `facts`（上表的最少字段）和 `update`（上述确认回执中的完整 `view_update`）。此时不传凭据。工具检查私库、工作区绑定、暂停、当前提交和目录摘要，在内存中生成只含类别、文件标识、引用位置和目录摘要的二进制投影。
2. 仅在收到 `awaiting_fresh_site_access` 后，再用原生 Sites 核对同一项目、访问策略、已审版本、环境修订、部署和地址。任何变化都停止。确认当前 `get_site` 返回了本 Site 的服务访问凭据。通过同一个无回显输入发送第二行 JSON，只有新核对的 `facts` 和 `access`。后者来自当前 `get_site` 的 `siwc_bypass_bearer_token`，不可存盘、回显、传入命令行、浏览器、环境变量、POS 核心或 GitHub。没有受保护输入或原生服务访问时停止。不要把工具的原始回复交给适配器。
3. 只有宿主适配器会向经核对的 `current_live_url` 下固定的 `/_pos/navigation` 发送 `OAI-Sites-Authorization` 服务头，禁止重定向。先 GET 读取上一版摘要及 ETag，重查私库主线和本机开关。若版本一致直接报告 `current`。需要刷新时只向同一地址发一次带前置条件的 POST。空槽只允许首次写入，有值则必须匹配旧 ETag 且总数增加。只保存 `pos/current.nav` 一个可替换对象。读取校验与本次摘要、大小、条目数、ETag 和私库主线一致才报告 `updated`。服务端没有 GitHub 访问权。
4. 只需核对时省略 `--apply`。`pending` 表示尚未同步。`not_sent` 表示未发出更新。`unconfirmed` 表示结果未知，按相同固定版本先做无 `--apply` 的核对。遇到并发、主线变化、访问异常或结果不明时停止，禁止盲重试、回滚或重新归档。分别报告私库和 Site 状态，必要时按[本地导出](../../docs/OWNER_ASSETS.md#怎样看和停)核对。私库提交与 Site 刷新不构成一个事务。

诊断时可将第一步的 `facts` 单独作为标准输入交给 `python3 -B -S pos --read-only vault view --expect "$COMMIT"`。该命令始终只读，复核通过后返回 `pos.owner-view/1`。小型旧版目录保留兼容字段 `navigation`。显式 `--snapshot` 会返回完整的 Base64 导航，只供可信宿主内部使用。导航不含题名、正文、执行许可或可自由指定的目标地址。不要把它写入日志或源码。

## 首次固定查看器

仅限经授权的站点维护者。独立审查源码、真实部署、受众、访问策略和固定路径。页面应保持只读及无外发数据连接。服务端只接收受限导航，拒绝浏览器、错误指纹、越界索引、无条件覆盖和格式错误的内容。托管服务必须一直为仅本人访问。查看器版本指纹只能用于防止目标漂移，无法代替平台授权。

用 `integrations.codex.owner_view.fingerprint` 对上表中的 project、origin、version、source 和 archive 五个字段组成的对象取指纹，存为非敏感设置 `POS_OWNER_VIEW`。首次切换时保留旧的隐藏 `POS_OWNER_NAV` 至新导航核对成功。维护者在首个空槽上用 `--initialize --apply`，第一行的 `update` 只含经独立复核的 `expect`（当前私库提交）、`catalog_sha256` 和 `origin`。第二步仍须重新核对原生授权。该模式不能覆盖已有对象。成功后将旧隐藏设置改为 `v2` 标记，按原生 Sites 流程重新部署同一已审版本并核对线上结果。导航缺失时明示缺口。每次更换查看器版本须重新审核，普通研究会话不得重绑或初始化。
