# 新成果进入私库后同步本人 Site 目录

只在所有者已开通目录展示、使用获准的个人研究工作区、本人要求持续更新 Site 且宿主已有原生 Sites 权限时执行。遵守宿主当前的 Sites 技能及审批。这里没有常驻进程、后台重试、第二个资产库或任何访问令牌。读取项目代码或私库内容不会因此获得发布权限。

## 触发和退出

* 已确认新增时取 `archive.view_update`，显式保存取 `data.view_update`。仅处理 `changed=true`、`state=needs_host`、`deployed=false` 的本次回执。多项一起保存时，只在最后一份确认后刷新一次。归档状态未知、原生操作没有归档、纯只读、重复保存、暂停、未绑定或失败时不要部署。
* 唯一目标是该账号的既有私库策略中绑定、仅本人可见且已固定版本的 Site。禁止新建、换站、编辑源代码、增加插件、设置定时任务、修改受众、创建凭据或向站点发送私库正文。禁止用网页自动操作代替宿主授权。只有操作者已确认的版本能进入此流程。
* 缺权限、元数据不全、发现并行变更或无法验证时停止刷新。报告私库保存结果和本次 `site` 版本链接，说明直达页待核对。不能为了刷新页面再做一次归档。

## 核对目标

1. 通过 Sites 原生 `list_sites` 在自己拥有的 Site 中匹配完全相同的 `origin`，必要时翻页。已知目标项目号时可以直接 `get_site`，核对同一根地址。必须是唯一匹配、active，当前角色 owner。`access_mode` 和访问策略都是 custom。唯一允许的用户是 owner，其账号编号与唯一白名单一致。没有外部访问者、编辑者或任何类型的组。所有检查在宿主完成，不能将完整响应、用户标识、邮箱、凭据或访问策略传给 POS。
2. `list_site_versions` 取最新一版，核对项目一致、已有部署、已保存归档和来源提交，与 `get_site` 的最新版本号一致。须已知该版本在线且没有其他待发布修改。`get_environment_variables` 只能有 `POS_OWNER_NAV` 和 `POS_OWNER_VIEW` 两项。前者必须为隐藏值，后者为核对过的查看器指纹。缺少指纹或指纹改变须停止，不能自行生成一个替代。首次修改变量前，须有该版最近一次部署的成功回执。若当前宿主没有留存回执，按 deployment_id 只查一次现状。核对 type 为 publish、status 为 succeeded，且站点、版本、地址与 env_set_revision 分别吻合。部署号本身只证明有过尝试。环境修订号不一致时不可覆盖待生效的其他修改。
3. 取以下最少数据组成一个 JSON。只读命令从标准输入读取，不传账户、令牌、正文或整个工具回复。

| 字段 | 值 |
|---|---|
| `project`、`origin` | Site 的 id 与 current_live_url |
| `role`、`active`、`access` | current_user_role、status 等于 active 的布尔值、access_mode |
| `users`、`others` | 获准用户数，及除唯一所有者外的编辑者、组、额外账号与访客数之和 |
| `latest`、`number` | Site 的 latest_version_number 和已保存版本的 version_number |
| `version`、`source`、`archive` | 已保存版本的 id、source.commit_sha 与 archive_storage.content_hash |
| `pin`、`revision` | POS_OWNER_VIEW 值与当前环境变量 revision |

运行 `python3 -B -S pos --read-only vault view --expect "$COMMIT"`，其中 COMMIT 取 `view_update.expect`。将上述 JSON 送入标准输入。命令再次检查本工作区绑定、暂停、私库及当前版本。它不会部署。指纹防止误选版本，无法认证输入，宿主必须自行核对原生结果。

## 只替换导航

1. 核对输出的 `schema=pos.owner-view/1`、`commit`、`catalog_sha256`、`project`、`version`、`revision` 与刚才的回执和当前事实完全一致。`navigation` 是一串短 JSON，仅含目录摘要、类型码、文件标识和依赖序号。不得放入其他内容。大于 3500 字节时命令会拒绝，改用仓库首页或在浏览器本地打开目录。
2. 写前重查授权、当前在线版本及环境修订号。调用原生 `update_environment_variables` 只设置 `POS_OWNER_NAV` 为该字符串，`is_secret=true`。保留其他设置。核对返回的新修订号和隐藏状态，不把变量内容打印到日志。
3. 部署前再次核对当前私库提交、本机暂停、同一项目、仅本人访问、同一查看器版本、指纹和新环境修订号。可用同一命令传入新 revision 重做核对。只用 `deploy_private_site_version` 部署原先固定的归档版本。不要附带隧道、覆盖其他配置或切换版本。
4. 记录原生结果的 `version_id`、`env_set_revision`、`status` 和 `url`。仅在成功且项目、版本、修订号和地址都吻合时确认。进行中只按部署号跟踪。最后对照主线和目录摘要；若主线又推进，标记本次展示的版本与尚待刷新。更新变量和部署不与 Git 构成同一事务。回复丢失、并发更新或部署失败先查平台现状，不重发、不回滚、不改受众。

## 首次固定查看器

由经授权维护该私有 Site 的人在审核查看器源码、真实部署和受众之后单独配置。仅限支持 `pos.owner-view/1`、无站点数据库、无外发请求的只读查看器。使用 `integrations.codex.owner_view.fingerprint` 对上表中的 project、origin、version、source 和 archive 五个字段组成的对象取版本指纹，将其存为非敏感设置 `POS_OWNER_VIEW`。`POS_OWNER_NAV` 是私有导航，必须隐藏。若平台不支持这两项设置，不启用自动刷新。每次更换查看器版本须重新核对，普通研究会话不得重绑。
