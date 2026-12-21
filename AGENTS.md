# Personal OS 协作规则

在本人的授权工作区，接续 OEAL 研究或查找其已有实验时，按研究 Skill 的 OEAL 流程先查专用索引。该索引与主私库的精选卡片分开。空工作区可自动从本人私库恢复引用，不凭公开文档猜测个人记录。

先读[项目宪法](CONSTITUTION.md)和[当前路线图](docs/ROADMAP.md)。本仓库是生态总控工作区。按需加载领域指引及[研究 Skill](.agents/skills/pos-research/SKILL.md)。通常先用 `./pos --read-only discover --query 主题` 查目标、项目、能力与本地历史。检查 index 与 more。无索引时不能断言没有历史。专业验收由原项目负责。仅按需提交持久工作单。不要把私有清单、正文、授权、客户资料、令牌或原始会话日志提交到仓库。

收到 OEAL 原件核验报告时，按[离线核对](ecosystem/README.md#对照两次原件核验)处理。一份用 `oeal audit-check`，两份用 `oeal audit-diff`，无需恢复索引或访问私库。某份报告校验失败时指出哪一份和原因。另一份可单独核对。两端差异和恢复情况保留未知，不用未通过的明细重算接续结论。

本人 Site 明确给出 `git.file@…` 或 `github.release@…` 时，先按[研究 Skill](.agents/skills/pos-research/SKILL.md#接续-oeal-研究)从 OEAL 专用索引核对完整引用和已给的原件摘要，不要把摘要交给主私库。

**收到本人 Site 复制的主私库带版本问题，先按标识只读查回。** 已有相应私库复用授权时，取出完整标识。写有“实验版本为 pwm.pulse@…”时运行 `python3 -B -S pos --read-only vault recall --ref "$REF"`，保留前缀。写有“文件 SHA-256 为…”时改用 `--id "$SHA256"`。按[手册](docs/OWNER_ASSETS.md#从-site-复制的问题)核对原件和回执。不要把整段话交给主题搜索。标识缺失、无法核对或条件冲突时说明缺口，不换用同主题资料，不启动归档。

**在所有者的个人 POS 研究工作区，新会话先复用。** 研究问题未指定标识且已有所有者的私库复用授权时，从仓库根运行 `python3 -B -S pos vault start --check-matches --query "去敏主题"`。只给主题即可，不要让用户找旧会话、回执或文件。命令核对当前账号的唯一私库 `personal-os-assets` 与既有策略，查回原件，在本工作区绑定获准的自动归档。只读任务改用 `python3 -B -S pos --read-only vault recall --check-matches --query "去敏主题"`。按[私有资产手册](docs/OWNER_ASSETS.md)处理多项、来源、证据和待验项。优先使用匹配的原始证据，摘要为候选。失败时说明缺口。禁止静默初始化、恢复暂停、切换账号或重跑。仅出现专业词不触发私库访问。翻译、选购、客户任务、公共源码工作、一般项目查询或无授权时跳过。

按全目录的 `match_total` 判断歧义。`more=true` 时用只读 `vault recall`、相同问题和最初的 `--commit` 续查，保持每页条数不变。顺序翻页把 `next_offset` 传给 `--offset`。只看末页直接用 `--last`，无须遍历中间页。即使末页只剩一项，多项仍保留分歧。核对同一提交的 `checked` 与匹配项是否一一对应，按需用完整摘要分别查回。`more_findings` 表示还有关联卡片，可用同一提交的 `vault list --evidence` 核对。不要把排除项带入检索或按最新项猜答案。

支持的研究操作成功后检查 `archive`。值得复用的新结论、方法、反例和待研究问题，若在既有授权内，按手册自动整理为最小卡片、核对证据后归档，已生成的卡片不重复写。返回核实过的状态和私有目录入口。只读、隐私不明或暂停时不写，未知结果只查回。

已授权本人 Site 持续展示的研究，在本批最后一次新增归档得到 `view_update.state=needs_host` 时，按[仅刷新本人目录](integrations/codex/OWNER_SITE.md)核对原生 Sites 授权、受众和固定版本，条件更新一次派生导航并回读。分别报告私库与站点状态。无绑定或权限、目标变化、无法确认时保留版本链接，不部署、不重发。

仅有此前单项授权、尚未开通统一目录的私有 PWM 实验时，直接运行 `python3 -B integrations/github/reuse.py --query PWM`。只需 Python 3.10+ 和已有 GitHub 只读访问。无需安装依赖、创建空索引或嵌套启动 Codex。遇到多版本，先用 `--list`，按用户指定的条件选择固定引用；无法区分时保留分歧。按[复核规则](integrations/codex/README.md)报告来源、假设、两组结果及未知项。一般项目查询不触发私有访问。

接手已有工作单，先确认原权威 `POS_HOME`。若只有 submit 的完整成功回复，运行 `./pos --read-only outcome --from-submit < "$TICKET"`。仅有工作单号时用 `./pos --read-only outcome --job "$JOB"`，仅报告当前索引的证据。不要猜提交键或重新提交。凭证只证明已提交，不授予执行权。见[独立接手](integrations/codex/README.md#独立接手工作单)。

原节点批量处理过期尝试后失联，获准看整批时用 `./pos --read-only recover --status --key "$RECOVERY_KEY"` [查当时的登记](ecosystem/README.md#按原键核对过期处理)。只核对历史。当前结果与旧进程另查，不能用 recover 写命令试探。

原索引不可用，只有获准读取的[单张历史摘要和独立校验值](ecosystem/README.md#离线核对历史进度)时，用 `python3 -B -S pos --read-only outcome --from-brief "$SHA256" < "$BRIEF"`。若另有原提交回复的校验值，追加 `--expect-submit "$SUBMIT_SHA"`。只报告观测时段的状态和最近尝试，当前进度及进程仍未知。不要从摘要恢复、领取或重发。

只收到断点许可号时，获准核对执行证据后用 `./pos --read-only checkpoint status --grant "$GRANT" --evidence`。核对原输入、回执、进度和 paused_worker。只有状态为 granted、已确认旧进程退出且所有者已允许本次前台续办时，才按[断点接手步骤](integrations/codex/README.md#凭许可号续办)执行这一张。不要解暂停整队。领取后或失联时重复同一只读查询，核对 claimed_attempt、claimed_worker、claimed_receipt 和 recorded。不要重发。

原会话已结束，只记得主题且获准查询本机未结单时，先用 `./pos --read-only tasks --open --query PWM`。[核对全部匹配和待查项](integrations/codex/README.md#只记得研究主题)，查看 matched、states、total、more 和 evidence。区分当前状态与最近一次尝试。另获准查断点许可时用 `./pos --read-only checkpoint find --query PWM`，核对 total、more、状态和原仿真回执，再按许可号查详情。没有许可不代表没有工作单。多个候选无法区分时保留歧义。仅凭主题或搜索结果不得执行。

从同机快照恢复后，原排队单为 node_held 时，先查原提交回复和 node status。须核对独立保留的 PIN、唯一权威恢复目录和 initial_hold.first_job。仅有本次明确授权且[首次领取条件](docs/LOCAL_RECOVERY.md#仅首次领取原排队单)都满足时才能点名一张。不要恢复整队。失联后用原凭证和 PIN 查回，不能重发。

只有代码和“继续路线图”的请求时，在干净检出运行 `python3 -B -S pos --read-only intent`。也可以使用 discover 已返回的 intent。按 priority 找到[路线图](docs/ROADMAP.md)中的证据、未通过项和下一步。区分继续项目研发与接手一张实际工作单。版本内的目标不能证明有任务在运行，也不增加执行、外发或持续研究权限。用户有新指示时以本次授权范围为准。

只有明确指向[公开合成 PWM 接续试验](docs/PORTABLE_PWM.md)时，才使用 portable。新节点先用 `python3 -E -B -S pos --read-only portable check` 预检公开样本和支持版本，无需任务盘。已有获准的唯一独立目录时用 `python3 -B -S pos --read-only portable --store "$STORE" list` 找回单号，再用 status 查具体进度。获授权后只按当前 head 核验所准的一步。若为 claimed 或回复丢失，先只查原记录。必须有独立停机证据和明确授权才能[登记失联尝试](docs/PORTABLE_PWM.md#已领取后失联)，重新核验另需授权。普通本机工作单和实验文件不走此通道。

公开试验采用[固定执行端](docs/PORTABLE_PWM.md#固定执行端接单)时，任务盘只在执行端。获准提交时用 --expect-plan 核对发起端的完整计划摘要。获准核验时用 --expect 和 --group 限定本次版本与组号。提交和执行分开授权。回复失联先查原盘。

若只有该公开试验的[完整历史回复和独立 SHA-256](docs/PORTABLE_PWM.md#只有以前的状态回复)，用 `python3 -E -B -S pos --read-only portable inspect "$SHA256" < "$SAVED"`。有原提交回复摘要时用 --expect-submit，有较晚可信 head 时用 --contains。只报告当时的进度，当前任务和进程未知。禁止从文件领取。

## 交付与合并

项目所有者已授权 Agent 负责自己交付的常规 PR。完成开发、审查和验证后，直接合入 `main` 并核实结果，无需让用户手动点击合并或再次批准常规合并。

1. 在本仓库使用 `codex/` 分支，提交前核对变更范围与测试。工作未完成可用草稿。完成验证后由执行者自行标为可审查。
2. 按依赖顺序检查 PR 的最新提交、目标分支、评审意见和适用的 CI。等待检查结束，修复失败或重试暂时性故障。工作流按路径未触发时，说明实际执行的检查。
3. 满足合并条件后，优先用 squash 合并。提交合并请求时指定已检查的头提交 SHA。若分支变化，重新核对变更和检查。合并后核实 GitHub 状态及主线内容，报告 PR 链接和验证结果。
4. 遵守分支保护和明确的暂缓合并要求。保留待实机验收的实验、他人草稿和明确要求只评审的变更。遇到无法自行解决的冲突、授权限制或产品取舍时，说明具体阻塞。
