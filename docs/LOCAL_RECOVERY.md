# 同一台设备上的 POS 索引恢复

适用情形是本机 POS 工作目录损坏或误操作后，所有者有一份事先保存的、同一授权域内的完整快照。快照不迁移历史应用，不涉及远程仓库、专业项目原件、设备接力或账号。它不能解决整台临时云电脑消失且没有持久备份的问题。

只是原会话结束，原索引仍完好时，直接在唯一权威目录[查询或续办](../integrations/codex/README.md#独立接手工作单)。无需复制整个索引。恢复快照会在新目录安装节点暂停，新目录不能沿用原先未消费的 checkpoint 许可。已领取和撤回的许可保留快照时点的历史，快照后的变化仍需向原目录核实。

## 保存与检查

选择本人独占、受信任、未被同步或版本管理的本地目录。以下变量由操作者指定。BACKUP 和 FRESH 的父目录已经存在，二者本身都须为新目录。本版面向 Linux 与 Windows 本地文件系统，需要 SQLite 和同一文件系统内的硬链接。POSIX 使用 0700 目录。Windows 由操作者确认本地 ACL。快照未加密，不能发送、提交 Git、放入实验副本库或跨授权域同步。

```sh
./pos --timeout 60 snapshot save "$BACKUP"
./pos --read-only --timeout 60 snapshot check "$BACKUP" --sha256 "$PIN"
```

1. save 读取当前 POS_HOME。SQLite 联机备份只保存某一时点已经提交的事务，包含未归并到主文件的已提交 WAL 页。存在 private.json 时一起保留，若读到前后不一致则停止。备份不暂停源端。若需要明确的截止时点，先暂停接单，核对活动进程，停止其他写入。
2. 成功时检查 saved 为 true，把返回的 sha256 作为 PIN 单独保存在受信任位置，并核对时间与工作单统计。创建与恢复均不覆盖既有目录。遇到写入中断时检查目标，未完成的目录不要作为有效备份使用。重试使用新路径。
3. check 只核对固定清单和其中各文件的完整摘要及长度。它不打开源索引，不建立恢复目录，也不检查专业结论。校验可用没有站点包的 Python 执行。PIN 用来识别保留的版本，不能证明发送者身份。只处理可信的本机备份。

保留的 index.sqlite3 包含**整个索引**，例如资产正文投影、工作单、请求键、回执、进程和节点历史。catalog.json 是可选的本地项目清单，可能含私有项目名称及路径。原始目录中的其他文件不随快照复制。快照不使用运行中的数据库文件名。其他设备、其他 POS_HOME 和执行后新增的结果不会自动合并。

### 同机换 Linux 沙箱前保留退出证据

若原索引日后可能不可用，且需在同机另一 PID 命名空间[续办一个断点](#仅续办一个断点)或[首次领取原排队单](#仅首次领取原排队单)，可在原目录完好时用以下命令替代上面的 save。仍要独立保存 PIN 并检查。仅在已有合格断点或绑定仿真回执的未领取队首、节点本来开放、能停止其他写入和派发并确认无人执行时选用。没有任何历史尝试时用普通 save 即可，此时没有可附证的历史进程。不要为此打开已暂停的节点。

```sh
./pos --timeout 60 snapshot save "$BACKUP" --record-exits
```

* 所有读写端先统一升级。原工作单需绑定仿真回执。每次尝试都须有完整起止记录、可核对的 Linux 命令身份，且[原锁](../ecosystem/README.md#跨沙箱核对旧进程)确定已释放、进程核对为已退出。包括已不在观察名单里的尝试。旧命令还在送回复、观测不足或历史缺漏时拒绝附证。普通备份仍按原检查执行。
* 只在暂存的索引中增加 snapshot.exits，记录当时的策略摘要以及每次尝试起止记录的摘要。不复制锁，不给旧快照补证。恢复时将记录与所校验的 PIN 绑定。PIN、原提交凭证和许可应分别按原授权管理。
* 这是备份前的历史证据。备份后原目录仍可变化。谁有权继续、是否还有新的进程、是否已在别处执行，须由所有者独立核实。它不能授权执行、证明设备空闲或解除整队暂停。

## 恢复到独立目录

```sh
./pos --timeout 60 snapshot restore "$BACKUP" --sha256 "$PIN" --to "$FRESH"
POS_HOME="$FRESH" ./pos --read-only node status
POS_HOME="$FRESH" ./pos --read-only tasks
POS_HOME="$FRESH" ./pos --read-only attempts "$JOB"
```

恢复先校验暂存字节和数据库完整性，再检查记录摘要、依赖、正文、工作单输入和提交凭证。在发布新索引之前，将未确认的活动尝试转为 unknown，停止新接单。原工作目录和快照均不会被替换或切换。只使用恢复成功的目录。

| 快照中的状态 | 恢复后 | 处理方式 |
|---|---|---|
| queued 或 node_held | node_held | 节点恢复接单后才排队 |
| paused | paused | 按需单独 resume。只有完整暂停的匹配检查点可复用 |
| running、pause_requested、cancel_requested | unknown | 记录中断原因。即使进度满格也要先查原结果或副作用 |
| completed、cancelled、failed、unknown | 保持原状态 | 不自动重试。旧回执和尝试历史保留 |

**先确认哪一份索引有权继续。** 新索引不能阻止原进程或原目录继续运行。先停用旧执行端，核对备份时间之后的变化、当前本地授权和资源限制，再由所有者显式恢复。过期的历史记录不能授予新权限。不要并行使用两份索引分配同一工作。

本机恢复会保留快照中活动尝试的进程观测。若匹配的原进程仍在运行，恢复副本拒绝接单。无法观测时，按[本机暂停与恢复规则](../ecosystem/README.md#优先把本机留给用户)核对。旧快照无法发现快照之后在原目录启动的新进程。

Linux 的 worker.lock 属于原目录，不进入快照。若换到不同 PID 命名空间恢复，副本可能无法确认原进程退出，旧版本缺少观测证据也会保持未知。不要复制锁文件或手改历史。仅获单次续办权限时，不能凭原沙箱消失、进程号查不到或快照完整就解除保护。见[跨沙箱核对](../ecosystem/README.md#跨沙箱核对旧进程)。

根据实际授权选择点名或整队恢复。只想查旧结果时，不执行任何领取命令。原提交键不在手边时，下文查询中的 `outcome --key "$SUBMIT_KEY"` 可以改为 `outcome --from-submit` 并在命令末尾加 `< "$TICKET"`，使用单独保存的[完整提交回复](../ecosystem/README.md#命令断开后查询)。凭证不能替代快照摘要、独立的目录确认或执行许可。

### 仅首次领取原排队单

适用于已获准首次执行指定核验，原提交成功后、尚未领取时保存的可信同机快照。TICKET 是该次提交的完整成功输出，PIN 是另行保管的快照清单 SHA-256。确认原目录已停用、备份后没有发生过领取、写入或其他接管，FRESH 是唯一获准执行的恢复目录。无法确认时只查询。

```sh
POS_HOME="$FRESH" ./pos --read-only outcome --from-submit < "$TICKET"
POS_HOME="$FRESH" ./pos --read-only node status
```

* 核对提交凭证、输入及 input_receipt。task.state 须为 node_held，task.attempt 为 0，attempt 与 receipt 为空。initial_hold.snapshot 等于独立留存的 PIN，source_paused 为 false，initial_hold.first_job 等于凭证中的完整单号。
* first_job 只记录恢复时按快照队列和可用来源选出的第一张合格单。快照里有活动尝试、原节点已暂停、起止记录缺失、队首未绑定原回执或曾经执行过时，不提供这条路径。普通暂停或旧版已恢复的目录不能事后补证。
* active 为空。核对 workers 和可选的 recovery_workers。每项 present 须为 false，或满足[同机退出附证](#同机换-linux-沙箱前保留退出证据)条件且 present 为 null、exited_before_backup 为 true。两种点名方式都拒绝缺失历史的接管。所有读写端先升级到支持所选方式的版本。
* 初始保护暂停及目标单必须没有被改动。领取时重新按优先级、同级入队顺序和当前资格核对所有挂起单。后来到达的高优先级合格单会挡住原单，本次不改领其他单。普通 node plan 在保护暂停下仍显示 selected 为空。

只有获得本次点名授权、以上条件全部满足时，选择新键 ONE_KEY 并执行一次。不附加单号。此操作和下面的断点续办**共用同一个快照的一次许可**。不释放节点暂停。

```sh
POS_HOME="$FRESH" ./pos node resume-one --from-submit --from-snapshot "$PIN" --key "$ONE_KEY" < "$TICKET"
```

领取后或没收到回复时，回到同一恢复目录查证，**不要重发**。

```sh
POS_HOME="$FRESH" ./pos --read-only outcome --from-submit --admission-snapshot "$PIN" < "$TICKET"
```

核对 admission.attempt 为 1，admitted_attempt.id 对应原单第 1 次尝试。完成时须有匹配的通过回执，复用步数为 0。若要查两组结果，在同一查询加 `--recorded-cases`。用 `node status --attempt "$ATTEMPT_ID"` 核对该尝试进程已退出、整队仍暂停。中断、未知或查不到许可时按[丢回复核对](#点名续办没有收到回复)处理。不要改用整队恢复或另起副本。

### 仅续办一个断点

若所有者只允许某张核验单在前台继续一次，在新恢复目录按原提交键查回。确认源目录已停用、恢复目录是唯一权威副本。PIN 是独立保留的快照清单 SHA-256，SUBMIT_KEY 是原提交键。

```sh
POS_HOME="$FRESH" ./pos --read-only outcome --key "$SUBMIT_KEY"
POS_HOME="$FRESH" ./pos --read-only node status
```

逐项确认以下前提。任一不满足时保留暂停，不退回整队恢复。

* node status 中 initial_hold.snapshot 等于独立保留的 PIN，initial_hold.source_paused 为 false，表示备份时节点没有暂停。缺字段或值未知时停止。工作单已绑定原执行回执 input_receipt。当前 task.id 与 submission.id 相同，输入和回执相符，状态 paused，最近一次尝试干净暂停在 1/2。未开始的单、按内容提交的单和结果未知的单不适用。
* 恢复时使用支持本命令的代码。节点仍处在这次恢复建立的保护暂停。其后没有开放、重新暂停或调整节点设置，目标单也没有被重新暂停。
* active 为空。核对 workers 和可选的 recovery_workers。后者列出恢复时仍需核对且不在常规观察名单的旧进程。每项 present 须为 false。唯一例外是按[上面的附证方式](#同机换-linux-沙箱前保留退出证据)保存，同机跨视图恢复时该项 present 为 null 且 exited_before_backup 为 true。现存进程、其他未知项、锁文件异常均不能靠历史证明放行。不能用 --ack-unobserved 代替。
* 历史证明仅供本次初始暂停下的点名续办使用。watched_processes_exited 仍只描述原观察名单的实时结果，可以为 null。blocked_by 仍可能显示名额受限。不要据此改节点策略或删锁。

把刚核对的 ID 赋给 PAUSED_JOB，为这次许可选择新键 ONE_KEY。以下命令在同一事务内只领取点名的一张单，前台复用第一组并核验剩余一组。队列保持关闭。不要另行执行 `control resume` 或 `worker`。

```sh
POS_HOME="$FRESH" ./pos node resume-one "$PAUSED_JOB" --from-snapshot "$PIN" --key "$ONE_KEY"
POS_HOME="$FRESH" ./pos --read-only outcome --key "$SUBMIT_KEY"
POS_HOME="$FRESH" ./pos --read-only node status
```

admission 记录本次获准的尝试，task 为查询到的当前状态。已提交的请求重放时只返回原许可和当前状态，replayed 为 true。命令成功不保证核验通过。前台执行期间 policy.paused 仍为 true，active 可有一项。用新键发出 `node pause` 仍会请求它停止。资源降到预留以下时按[运行中复查规则](../ecosystem/README.md#领取后资源不足时暂停)暂停。

若结果为 completed，且需要汇报已记录的两组数值，用 `POS_HOME="$FRESH" ./pos --read-only outcome --key "$SUBMIT_KEY" --recorded-cases`。查看 recorded.cases 与 attempt.reused。顺序从第一组开始，前 reused 组来自断点，其余由这次尝试核验。只读历史摘要，不加载轨迹或重算。

一次恢复只允许这样领取一次。即使中途中止，也不能从同一保护暂停继续领取其他单。快照和原目录之间没有共享锁，绝不能另起恢复副本绕过这个限制。

### 点名续办没有收到回复

回到当时实际执行的唯一恢复目录。有原续办键时按键确认该请求。仅保留原清单 PIN 时，按同一工作单和 PIN 查已提交的点名许可。任选一种。不要重发 `node resume-one` 来查询。若上次请求未提交，重发可能第一次开始执行。

```sh
POS_HOME="$FRESH" ./pos --read-only outcome --key "$SUBMIT_KEY" --admission-key "$ONE_KEY"
POS_HOME="$FRESH" ./pos --read-only outcome --job "$JOB" --admission-snapshot "$PIN"
```

* 核对 admission.job、admission.snapshot 与此前留存的完整单号和 PIN。generation 是当时的保护暂停代次。摘要校验只证明本机记录间的绑定，不能认证操作者。
* 两种许可查询都可搭配工作单号、提交键或完整提交回复。按原 PIN 查询时不用提供键，也不会返回键。核对请求、回复、恢复时的暂停、许可摘要和具体尝试。一次只查一份索引。原备份或后来从它恢复的另一目录无法证明备份后谁执行过。
* admission.attempt 是这次获准的编号。admitted_attempt 给出该次尝试的状态、复用步数及回执引用。若有回执，可在同一目录用 `./pos --read-only receipt "$RID"` 查看。
* task、attempt、receipt 仍描述当前工作单和最近一次尝试。后来重查成功时，以前结果未知的尝试仍为 unknown。可选的 --recorded-cases 只返回最近一次已完成核验的分组结果，须核对编号。
* 返回 3 表示本副本未找到索引或所查记录。按 PIN 查到另一张单的许可、重复记录、请求或许可摘要只剩一侧时返回 4。去掉许可查询参数可以单查工作单。不能凭任务已完成认定某个键已生效，也不能凭查不到就补发。

### 恢复整个节点接单

**只有获准重新开放整个队列时，才能执行本段。** `node resume` 会让所有 node_held 重新排队，其他进程可以立即领取它们，后续提交也可排队。逐项暂停当前可见的其他任务也无法保护随后到达的工作。整队恢复沿用节点的常规观察名单，旧版本未纳入名单的进程须独立核实。

在恢复目录的 tasks 中确认目标 ID 和状态。也可用原提交键执行 `POS_HOME="$FRESH" ./pos --read-only outcome --key "$SUBMIT_KEY"`。下面假定目标状态为 paused，将其 ID 赋给 PAUSED_JOB。只有 paused 需要下面的 `control resume`。逐条核对结果，遇到失败或状态变化先停下查回。

```sh
POS_HOME="$FRESH" ./pos node resume --key recovery-open-001
POS_HOME="$FRESH" ./pos control resume "$PAUSED_JOB" --key resume-one-001
POS_HOME="$FRESH" ./pos --read-only node plan
```

核对 plan 中的 selected。它应当是准备继续的那张工作单。确认后再运行以下命令。

```sh
POS_HOME="$FRESH" ./pos worker --expect "$PAUSED_JOB"
POS_HOME="$FRESH" ./pos --read-only task "$PAUSED_JOB"
```

若有另一项优先或资源条件改变，指定的任务可能无法领取。`--expect` 只约束当前进程，无法阻止其他 worker 领取工作。保留原队列，按[选择规则](../ecosystem/README.md#预览并限定下一张单)查明原因。若回复丢失，先在同一恢复目录按[原提交键查回](../ecosystem/README.md#命令断开后查询)。

对 unknown，普通 retry 被拒绝。只有在核对原结果且确认允许从头重做纯读取核验时，才单独使用 `control recheck`。已失去许可或已确认不应继续时用 cancel。原键仅用于查询或重放同一请求，不能用既有键代替新的恢复指令。

## 可靠性边界

快照清单最后发布。恢复时挂起的数据库最后发布。POSIX 上同步文件和目录，其他平台受文件系统及设备缓存影响。磁盘不足、损坏、权限不符、硬链接不可用、格式不兼容或超时均应保留原件。全局超时控制锁等待、备份和校验过程中的检查点，不能中断阻塞中的每个系统调用。没有实机断电、异地容灾、在线副本一致性或整机失效保证。
