# 同一台设备上的 POS 索引恢复

适用情形是本机 POS 工作目录损坏或误操作后，所有者有一份事先保存的、同一授权域内的完整快照。快照不迁移历史应用，不涉及远程仓库、专业项目原件、设备接力或账号。它不能解决整台临时云电脑消失且没有持久备份的问题。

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

```sh
POS_HOME="$FRESH" ./pos node resume --key recovery-open-001
POS_HOME="$FRESH" ./pos control resume "$PAUSED_JOB" --key resume-one-001
POS_HOME="$FRESH" ./pos worker
```

worker 仍按优先级领取一项，检查返回的任务 ID。对 unknown，普通 retry 被拒绝。只有在核对原结果且确认允许从头重做纯读取核验时，才单独使用 `control recheck`。已失去许可或已确认不应继续时用 cancel。原键仅用于查询或重放同一请求，不能用既有键代替新的恢复指令。

## 可靠性边界

快照清单最后发布。恢复时挂起的数据库最后发布。POSIX 上同步文件和目录，其他平台受文件系统及设备缓存影响。磁盘不足、损坏、权限不符、硬链接不可用、格式不兼容或超时均应保留原件。全局超时控制锁等待、备份和校验过程中的检查点，不能中断阻塞中的每个系统调用。没有实机断电、异地容灾、在线副本一致性或整机失效保证。
