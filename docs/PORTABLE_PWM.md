# 在干净工作区接续公开 PWM 核验

只用于两组固定的[公开合成数据](../ecosystem/tests/synthetic_5ms_linux.json)。目标是让提交端和两个执行端可以先后退出，每端只依赖当前代码、Python 3.10+ 和一个独立保存的 POS 任务目录。每次由人明确发起，单独核验一组。可在没有模型服务、领域源码、第三方 Python 包及本机 POS_HOME 的工作区运行。

旧的 `job-…` 工作单仍固定在原节点。不要把旧单、SQLite、实验副本或快照放进这个目录。查旧单遵循[原节点接手规则](../integrations/codex/README.md#独立接手工作单)。普通研究复核可直接走[已有实验](../ecosystem/README.md#已有实验的只读复用)，无需建立可接续的工作。

## 接入任务盘前

在可信检出或[已核对的离线包](#精简节点离线交接)根目录运行。若只想检查这个接手端，不用提供任务目录。

```sh
python3 -E -B -S pos --read-only portable check
```

确认返回 pos.portable-check/1、points 为 [501, 501]、status_schemas 包含 pos.portable-status/1 和 pos.portable-status/2，reconcile_schema 为 pos.portable-reconcile/1。核对固定样本的 fixture_sha256、input 和 input_receipt。命令读取随代码分发的合成样本并校验其摘要，不重算、不预留单号，不检查存储的真实性、可写性或剩余空间。store_checked、recomputed、permits_execution 均为 false。若缺少此命令、样本错误或不支持现有记录版本，保留原盘，先换用受信任的兼容版本。不能从 `pos --version` 或生成计划推断支持失联记录。

### 更换程序版本后接手

先保持原盘不动，在**完整检出**根目录检查计划、历史和命令回复是否沿用两版公开格式。只用 Python 标准库和新临时目录，无需原索引、原盘、Git 历史或网络。

```sh
python3 -E -B -S -m unittest -v ecosystem.tests.test_portable_compatibility
```

两项检查分别覆盖首版的五条记录和含一次失联、重验的七条记录。使用公开参考值核对格式，数值复算另验。精简包只做上节的预检，发送端可在打包前用完整检出执行上述检查。

* 从旧版接手时，确认上一端已停用，仍只在原目录查单。按单号、留存的 head 和已有回执核对。未登记未知的旧单可以保留原有格式。
* #208、#209 的程序不认识后续新增的失联记录。在同一份历史里一旦出现这类记录，即使后来已通过，旧程序也会拒绝读取。保留全部记录，使用支持两版且已复核的程序。不能通过去掉失联记录、重新提交或复制目录来降级。
* 记录格式兼容不保证每个命令选项都存在。要检查计划或限定组号，另按下节检查命令帮助。新旧程序不得并行持有不同副本。

详见[跨版本接手对照](ACCEPTANCE.md#同一份任务历史能否跨版本接手)。

## 固定执行端接单

当工作区可能随 Codex 消失时，可以把唯一任务目录留在另一台获准使用、能独立执行的节点。下面的命令分两端执行。两端都用上述预检核对样本与记录版本。还须确认支持 --expect-plan 和 --group。各用自己的可信代码目录，任务盘始终只接在执行端。没有远程调用、自动同步或定时重领。详见[固定端接单验证](ACCEPTANCE.md#隔离两端的单号与计划核对)。

```sh
python3 -E -B -S pos portable submit --help
python3 -E -B -S pos portable step --help
python3 -E -B -S pos portable recheck --help
```

**发起端。** 选择本人私有目录下未使用的文件名 PLAN。只生成一次计划，记录输出文件摘要 PLAN_SHA。

```sh
(
  set -euC
  umask 077
  python3 -E -B -S pos --read-only portable plan > "$PLAN"
  sha256sum "$PLAN"
  cat "$PLAN"
)
```

核对成功、persisted=false、task.id、输入、原回执、预算及核验范围。留存 task.id 为 JOB，PLAN_SHA 是完整输出文件（含末尾换行）的 SHA-256。两端已有同一计划的其余固定字段，只需向获准的执行端提供单号和独立核实的计划摘要。传递方式与提交和单步核验的许可需由所有者确定。计划不占用单号，不授予权限。

没有 sha256sum 时，将上例的摘要命令替换为下面一行。计算其他已保存回复的摘要时将 PLAN 换成对应的文件路径。不要将 JSON 放入会去掉末尾换行的 shell 变量再计算。

```sh
python3 -I -B -S -c 'import hashlib,pathlib,sys; print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())' "$PLAN"
```

**执行端。** 仅在获准新建这张单时执行一次。STORE 按[新建要求](#仅新建合成试验)设置。命令从本地固定任务和 JOB 还原规范计划，在打开任务目录前比对 PLAN_SHA。它不读标准输入。版本或内容不一致时停止，不能去掉检查改用按单号提交。

```sh
python3 -E -B -S pos portable --store "$STORE" submit "$JOB" --expect-plan "$PLAN_SHA"
```

核对提交回复的单号、任务、persisted=true、state=queued 和 submitted_head。发起端须收到持久化成功证据才能认定交接完成。若回复丢失，先用 JOB 按下节在原目录只读查回。执行端拥有独立的进程生命周期，才有条件在发起端退出后继续。仅提交不会启动任何计算。

**限定一组。** 每次先按[接手规则](#只负责接手)从原盘查回该单，核对状态、先前版本及本次授权。这里以只获准第一组为例。查到 queued 和 0/2 后，EXPECTED 取刚查到的 head。

```sh
python3 -E -B -S pos portable --store "$STORE" step "$JOB" --expect "$EXPECTED" --group 1
python3 -E -B -S pos --read-only portable --store "$STORE" status "$JOB" --contains "$EXPECTED"
```

第一组通过后停在 paused、1/2。到此停止。只有另获授权，才可重新只读查回最新 head，核对原有第一组并用 --group 2 单独核验第二组。组号按样本顺序取 1 或 2，与尝试次数无关。--group 也适用于获准的 recheck。不符合当前组或版本时不会领取。没有许可就只查。

**回复断开。** submit、step、reconcile、recheck、cancel 向管道写回复受全局 --timeout 限制，默认 10 秒。断管或堵塞时可退出 5，操作可能已经提交。不要据此推断失败、修改超时后重发或再建一张单。回到原盘查证。此时限不涵盖磁盘访问、普通文件写入、外部传输或进程存活。

## 只有以前的状态回复

任务盘暂时不可用时，若已获准读取完整的 CLI 成功回复及独立保留的文件 SHA-256，可以离线说明当时记录了什么。只接受此公开试验的 pos.portable-status/1 或 /2，保留外层 pos.cli/1、原始字节和结尾换行。提交、查询或操作后返回上述格式的回复都可核对。不接受截图、重新排版的 JSON、单张回执、历史摘要或计划。

在原节点有权读取和另存时，可以用以下只读查询留存本单回复。使用本人的独占目录和新文件名。保存后核对命令成功、单号与进度，通过独立的可信渠道保留摘要。即使输入是公开样本，任务状态和校验值也只在批准的范围内保存。没有外发步骤。

```sh
(
  set -euC
  umask 077
  python3 -E -B -S pos --read-only portable --store "$STORE" status "$JOB" > "$SAVED"
  sha256sum "$SAVED"
)
```

在另一工作区使用此前独立保留的 SHA256，仅将原文件送到标准输入。第二条还检查两份历史依据，有相应依据时优先使用。两种可选参数均可单独提供。

```sh
python3 -E -B -S pos --read-only portable inspect "$SHA256" < "$SAVED"
python3 -E -B -S pos --read-only portable inspect "$SHA256" --expect-submit "$SUBMIT_SHA" --contains "$PRIOR" < "$SAVED"
```

| 参数 | 从哪里取得 | 能核对什么 |
|---|---|---|
| SHA256 | 这份完整回复文件的独立 SHA-256 | 文件字节、固定任务、样本、回执、进度及提交之后的摘要链是否一致 |
| SUBMIT_SHA | 首次成功提交时完整回复的 SHA-256 | 从单号和 submitted_head 还原的提交回复是否与原回复相同。同名独立提交可据此区分 |
| PRIOR | 另一次可信状态查到的 head 字段 | 所指版本是否属于这份回复的前缀。若保留有较晚版本，优先核对较晚的值。相同提交可以有不同后续历史 |

三个参数都是 64 位小写十六进制。**回复文件摘要和 head 不可混用。** 提交回复不含第一条记录的随机实例，无法重算首条原始字节，first_record_checked 为 false。没有独立提交摘要时，submission_compared 为 false。核对单个前缀不能排除其后的回滚、分叉或伪造。文件与校验值若都来自同一份未知材料，无法确认来源。

结果 pos.portable-observation/1 的 observed 仅描述保存的历史。查看 state、progress、attempts、receipts 和 lost_attempts。旧文件可能仍是 1/2，原盘已经 2/2。此命令不读目录、不重算、不证明操作人身份或停机，current_state 与 worker_present 均为空，permits_execution 为 false。证据不符、管道未结束或文件超过 8,192 字节时停止。任何续办都须回到唯一任务目录，[重新只读核对](#只负责接手)和确认授权。参见[固定执行端试验](ACCEPTANCE.md#发起机退出后固定执行端继续)。

## 只负责接手

须由所有者指定同一份可信、唯一且保留完整历史的目录 `STORE`。原工作区可以消失，目录本身必须保留。仅限本地文件系统，同时只允许一台机器挂载任务盘。已验证在同一宿主上将唯一的 ext4 试验盘依次交给不同的 Linux 虚拟机。必须先确认前一台已关机、盘已释放且文件系统正常。不要把副本作为新权威，不要同时运行两个同步副本。

1. 只获准查看时只用只读命令。只有目录、忘记单号时先查 `list`。已有单号直接查 `status`。多个候选先确认用户指定哪张，不能按先后顺序代选。若保留了任何一次回复的 `head`，在 status 后附加 `--contains "$PRIOR"`，核对它确实属于该条历史。相同单号不能证明两份记录相同。
2. 只有 `state=queued` 或 `state=paused` 且已明确授权这张单下一步时，才将刚核对的完整 `head` 作为 `EXPECTED`，运行一次 step。确认是所需的公开样本、受支持的设备和本次操作范围。该参数仅防止状态变化后误领。它没有授权作用。
3. 重新查状态核对回执。命令失联、返回错误或响应不完整时也先只查，不能凭未收到回复重发。若已领取但无结果，报告未知。未经[独立核对和单独授权](#已领取后失联)，不要处置未结领取。禁止覆盖记录或复制目录重跑。

```sh
python3 -E -B -S pos --read-only portable --store "$STORE" list
python3 -E -B -S pos --read-only portable --store "$STORE" status "$JOB"
```

以下两条是获准继续**一步**时的执行和只读复核。

```sh
python3 -E -B -S pos portable --store "$STORE" step "$JOB" --expect "$EXPECTED"
python3 -E -B -S pos --read-only portable --store "$STORE" status "$JOB" --contains "$EXPECTED"
```

例如只允许从已有版本 PRIOR 核验第二组，先运行以下查询。--contains 只证明该版本在历史中，当前 head 可能已经变化。

```sh
python3 -E -B -S pos --read-only portable --store "$STORE" status "$JOB" --contains "$PRIOR"
```

仅当当前 head **等于**获准的 PRIOR、状态仍为 paused、第一组回执和进度 1/2 一致时，执行下面的一步并复核。若先前已达 2/2，只核对结果。不要自动改用更新的 head 执行。

```sh
python3 -E -B -S pos portable --store "$STORE" step "$JOB" --expect "$PRIOR" --group 2
python3 -E -B -S pos --read-only portable --store "$STORE" status "$JOB" --contains "$PRIOR"
```

| 查到的 state | 已知结果与限制 |
|---|---|
| queued | 已提交，尚未领取。仅生成计划不算提交 |
| claimed | 这一步已有人领取。进程可能在计算、已消失或未拿到领取确认。result_unknown 为 true，receipt 为空，较早回执仍在 receipts |
| unknown | 已显式封存一次无结果的尝试。receipt 的执行和验证均为 unknown。普通 step 不能推进 |
| paused | 第一组通过，整体 pending。一次新的获准 step 只核第二组 |
| completed | 必须两组回执和摘要均匹配，最后一份回执 execution 为 completed、verification 为 passed。范围仅为仿真 |
| failed | 读本次 failure。核验不符为 verification，超出计算预算或时钟异常为 budget。后者的专业结论仍未知 |
| cancelled | 已取消，保留早先已完成的步骤和回执，不能继续 |

每份回复都指向特定版本。查看 progress、attempts、cases、receipts 和最后的 head。查询只核对已登记记录与固定参考，未重新计算轨迹，也不能确认当前进程是否存活。worker 是每次操作新生成的匿名随机标识，worker_present 留空。默认每页 50 个单号，more 为真时用 --limit 和 --offset 继续，翻页时可能已有新单。

## 已领取后失联

仅限这两组**没有外部副作用的公开数值核验**。不允许据此重试写入外部系统的任务。先核实唯一目录，按已有版本查回。如已查到已提交的结果，直接报告。若执行端还可能在运行，或机器下线、断网、关网页后无法独立确认已停，保留 claimed，仅查询。等待一段时间也不能证明旧进程退出。

1. 确认旧执行端已经停止、有权处置本次失联、所有接手端都支持这个记录版本，并再次检查 claimed 和 head。将该值记作 CLAIM。**只在获准登记未知时**运行以下两条。第一条与迟到的原结果争用同一个位置，不触发计算。--confirm-stopped 是操作者对独立证据的确认，程序没有能力远程检查关机或认证操作者。

```sh
python3 -E -B -S pos portable --store "$STORE" reconcile "$JOB" --expect "$CLAIM" --confirm-stopped
python3 -E -B -S pos --read-only portable --store "$STORE" status "$JOB" --contains "$CLAIM"
```

2. 若原结果先落盘，核对该回执，不重验。若查到 unknown，检查 lost_attempts 的尝试号、组号及原进度。**只有另一次授权允许这组纯计算可能重复**，且 recheck_available 为 true，才把刚查到的 head 记作 UNKNOWN，执行以下两条。两次授权可以由所有者一次明确给出各自的条件和范围。

```sh
python3 -E -B -S pos portable --store "$STORE" recheck "$JOB" --expect "$UNKNOWN"
python3 -E -B -S pos --read-only portable --store "$STORE" status "$JOB" --contains "$UNKNOWN"
```

3. 每组最多追加一次重验，仍限一次前台调用和 30 秒计算。若第一次重验也失联，按相同规则先独立确认停机、获准后登记未知。该组不能继续重验。unknown 状态可获准取消。无论何时丢失回复，先用对应的旧摘要查询，不得自动重发。核验确实失败或超预算时，原 failed 仍为终态。

尝试次数可能超过组数。进度只计已有通过证据的组，首次核验结果未知的组在重验后仍保留原 unknown 回执。最后一次通过也无法证明原先失联的计算是否发生。见[关机和断电试验](ACCEPTANCE.md#关机换机与失联重验)。

## 仅新建合成试验

先选一个独立于检出的专用空目录。POSIX 由本人独占，权限 0700，须支持本地硬链接。Windows 需所有者确认目录访问权限，使用支持同目录无覆盖重命名的本地文件系统。禁止指向真实工作目录、自动同步盘或会被两个写端各自复制的路径。以下第一条不打开目录，返回拟提交的 task.id 与 persisted=false。先单独留存这个 ID 为 JOB。仅获明确提交授权时才运行第二条。

```sh
python3 -E -B -S pos --read-only portable plan
python3 -E -B -S pos portable --store "$STORE" submit "$JOB"
```

成功须收到 persisted=true、task.migration=Portable、state=queued 和完整 submitted_head。若已提交但丢失回复，按留存的单号查询原目录。仅获明确取消授权且尚未领取下一步时，可用已核对的当前版本执行 `python3 -E -B -S pos portable --store "$STORE" cancel "$JOB" --expect "$EXPECTED"`。取消和领取竞争同一位置。

## 记录与证据

按[权威状态分工](ARCHITECTURE.md)，此项在 POS 内验证一份独立的本地事务记录。原节点队列无法安全地搬到新目录，普通实验投影也没有领取状态。因此只对新建的公开试验单使用追加文件。每张试验单仅有一个权威目录，不同时写入 SQLite。验证器、公开数值和标准回执沿用已有实现。

* 固定 5 ms 首周期，视频取帧 2 s、7 s，分别为 40% 和 80% 占空比，d 轴先 1 V 后 0 V、全零初态、q 轴与负载为零。每组 501 点，由[既有解析验证器](../ecosystem/verification.py)逐点核对。两组误差均须不超过 10⁻⁸ A，跨平台最大误差摘要的舍入差限 10⁻¹⁴ A。没有重新执行 OEAL、OCR 或硬件实验。
* 工作单以 pos.portable-pwm/1 记录，固定样本摘要、原实验版本和回执、零付费预算与核验版本。每步前台计算限 30 秒，计时不含文件访问与回复传输。超出预算拒绝签发通过回执。没有常驻进程、定时接单、超时接管或对外传输。
* 每份记录为以换行结尾的规范 JSON，最多 4,096 字节。单号格式为 pwm- 加 32 位小写十六进制。文件名由单号、序号和 json 后缀以点相连。正常历史依次是提交、领取一、结果一、领取二、结果二。每一条引用上一条原始字节的 SHA-256，head 是本条摘要。第一条还绑定一次随机实例。结果包含 pos.receipt/1。取消或失败终止历史。
* 普通回复沿用 pos.portable-status/1。首次登记 pos.portable-reconcile/1 后返回 pos.portable-status/2，保留 lost_attempts 和 recheck_available。每次重验另记一次领取，最多四次尝试和十条记录（含最终取消）。旧端不能解释扩展记录，使用此功能后须保留新版本和原目录。若尚未登记未知，可停用新增命令，旧历史无需迁移。
* 只有当前进程独占创建领取记录且读回确认成功，才进入计算。写入前重新读取目标目录，逐条核对已有记录的 SHA-256 和顺序。仅单号、进度和记录数相同仍可能属于不同历史。两个执行者争同一位置时只有一个能创建。已存在的位置不覆盖。遇到未知领取时不会重派。
* 每次查询核对完整前缀、尝试编号、回执及引用，额外保留的旧摘要可发现缺失后缀或同号错库。仍须只有一个权威目录，已发布文件不可改写。摘要不能认证作者，无法防止能改写整个目录的管理者伪造、回滚或复制出第二个写端。不要使用缓存副本接单。
* 目录不可用时停止，不能靠空目录证明原单不存在。若不再需要此试验，停止调用并保留目录。跨物理主机的唯一领取和云电脑回收仍需在单独获准、支持条件写入的独立存储上验收。见[已测范围](ACCEPTANCE.md#脱离原工作区的公开核验)。

### 在空工作区复验争领和断线

在完整可信检出根目录，只需 Python 3.10+ 标准库、临时目录和启动本机子进程的权限。若只持有下节的精简包，跳过此项。

```sh
python3 -E -B -S -m unittest -v ecosystem.tests.test_portable_nodes
```

试验独立创建临时目录。四个新进程经私有管道读写，只有试验协调方拿到目录路径。两端争领第一组，结果提交后丢失确认。另一端核验第二组后暂扣其结果，结束该进程，显式登记未知并单独允许第四个进程重验这一组。迟到的结果在重验中和完成后均应被拒绝。测试使用固定输入，离线运行，不接触已有单。另见[独立虚拟机实测](ACCEPTANCE.md#分开存储与执行后失联)。这些试验没有提供远程接单服务。

## 精简节点离线交接

已有可信检出时直接预检。接收端没有 Git 时，发送端可用已有的 Git 归档功能，只取固定版本的 24 个公开文件。REVIEWED 为事先核实的 personal-os 完整提交 ID，使用含 portable inspect 的版本。下列 Bash 命令只在本地新目录写一个 ZIP。没有任务、凭据、工作树改动或个人设置。传输需符合所有者指定的范围。

```bash
(
  set -eu
  umask 077
  [[ "$REVIEWED" =~ ^[0-9a-f]{40}$ ]]
  test "$(git rev-parse --verify "$REVIEWED^{commit}")" = "$REVIEWED"
  dir=$(mktemp -d)
  git archive --format=zip --prefix=pos-offline/ "$REVIEWED" \
    pos docs/PORTABLE_PWM.md \
    ecosystem/{__init__,archive,attempts,brief,checkpoint,cli,core,handoff,jobs,node,oeal,portable,portable_reply,portable_store,resources,reuse,scheduling,snapshot_exits,study,verification,worker_lifetime}.py \
    ecosystem/tests/synthetic_5ms_linux.json > "$dir/pos.zip"
  sha256sum "$dir/pos.zip"
)
```

先在发送端核对文件清单。通过受信任的独立渠道保留此次归档的 SHA-256 和提交 ID。接收端需要含 zipfile、zlib 的 Python 3.10+。在一个新的空目录中，先用系统自带的 Python 核对归档，匹配后才解包。以下 ZIP 为文件路径，EXPECTED_ZIP 为独立取得的 64 位小写校验值。不能运行来历不明的代码让它自证来源。

```sh
python3 -I -B -S -c '
import hashlib, io, pathlib, sys, zipfile
raw = pathlib.Path(sys.argv[1]).read_bytes()
if hashlib.sha256(raw).hexdigest() != sys.argv[2]:
    sys.exit("archive digest mismatch")
with zipfile.ZipFile(io.BytesIO(raw)) as kit:
    kit.extractall()
' "$ZIP" "$EXPECTED_ZIP" &&
cd pos-offline &&
python3 -E -B -S pos --read-only portable check
```

离线包仅供本手册的 portable 操作。其他手册链接、公共目录、数据库契约与专业项目未随包分发。核对任务、停机证据及本次操作授权时仍遵守[接手步骤](#只负责接手)。任务盘单独保留且一次仅交给一个节点，无需随包复制。接收端不依赖 SQLite 扩展。完整 POS 的索引和快照命令仍须 SQLite。见[跨架构离线试验](ACCEPTANCE.md#两种处理器架构间的离线接手)。
