# 原生 Codex 接入和验收

从仓库根目录启动原生 Codex。仓库 AGENTS.md 指向 [Skill](../../.agents/skills/pos-research/SKILL.md)。不更改用户级配置、认证、Hooks、插件或模型。普通项目工作可直接进入项目。不要将私有资料、会话原文或令牌写入公共报告。

## 只有公开代码时继续研发

可把以下请求交给一个没有旧对话的 Codex，指定 personal-os 的当前主线。

> 请从本仓库接续 V2.0 研发。核对本版目标、路线和实际验收证据，说明当前优先级与未通过项。先在干净检出复验公开合成样本。若未提供原权威索引，保留原工作单状态未知，不访问私有副本，不补提任务。

在仓库根目录、无私有清单且未指向其他 POS_HOME 时，以下命令只需 Python 3.10+ 和 Git。若已运行 discover，可以直接看返回的 intent。priority 指向[路线图](../../docs/ROADMAP.md)相应阶段，具体操作遵循当次授权。

```sh
python3 -B -S pos --read-only intent
python3 -B -S -m unittest -v ecosystem.tests.portable_study
```

第二条仅在允许创建临时试验文件时使用。它在临时目录中测试缺索引、公共目录、管道中断和 1,002 点合成实验复核，包含临时本地 Git 提交。不会查旧工作单、下载专业模型或启动原生宿主。要验证真实宿主进程退出与新宿主领取，另按[双宿主试验](#复验两个原生宿主的接手)核对依赖和范围。要查原工作单，按下一节处理。

如果要专门复验两端争领、确认丢失和旧结果迟到，在完整检出中运行 `python3 -E -B -S -m unittest -v ecosystem.tests.test_portable_nodes`。需允许创建临时目录和四个本机子进程，使用私有管道和新合成单。[试验说明](../../docs/PORTABLE_PWM.md#在空工作区复验争领和断线)列出了预期结果。通过此项不能推断原工作单的状态。

若接手端的程序版本变了，可先在完整检出[复验两版历史格式](../../docs/PORTABLE_PWM.md#更换程序版本后接手)。仅限公开合成试验。旧程序无法识别失联记录时，保留原盘并停止，不能删记录或在另一目录补单。

## 独立接手工作单

优先查清任务类型和哪台机器保留了原记录。计划新建公开合成试验且原工作区可能消失时，按[固定执行端接单](../../docs/PORTABLE_PWM.md#固定执行端接单)使用独立节点。只交接单号和独立核实的计划摘要即可核对完整计划。正式提交、核验某一组与传送回执各自遵守当次获准范围。网页里的持续执行或临时进程不能保证执行端独立。

若所有者指定的是独立任务目录中的公开 PWM 接续试验，按[专用步骤](../../docs/PORTABLE_PWM.md#只负责接手)查询。接手端也可用[核对过的离线包](../../docs/PORTABLE_PWM.md#精简节点离线交接)先检查样本和状态版本，无需 Git、SQLite 或原生宿主。只有该试验使用 `pwm-…` 单号与 portable 命令。失联先查原版本。已写入回执就核对已有结果。只有确实丢失回执且旧执行端已停止时，才可按[本次授权](../../docs/PORTABLE_PWM.md#已领取后失联)单独登记未知。以下原节点规则仍适用于所有 `job-…` 工作单。

只有 `pwm-…` 单的[已保存状态回复和独立文件校验值](../../docs/PORTABLE_PWM.md#只有以前的状态回复)时，用 `python3 -E -B -S pos --read-only portable inspect "$SHA256" < "$SAVED"`。若另有原提交回复的文件摘要或历史 head，加上 --expect-submit 或 --contains 核对。只报告 observed，不能根据文件领取、登记失联或重验。

如果 `job-…` 单的原目录已不可用，但之前保留了单张历史摘要和独立保存的校验值，可以[仅核对保存时的进度](../../ecosystem/README.md#离线核对历史进度)。区分当时的观测、最近一次尝试与现在的未知状态。同号文件也可能指向另一份输入，若另有原提交回复的校验值，使用 --expect-submit 比对。摘要不携带许可和可执行断点。

查询原单最新记录需要原权威 POS_HOME 和当前操作范围。无需旧对话正文、提交者的模型状态或专业项目源码来查已有记录。须已有[本地索引依赖](../../ecosystem/README.md)。有原提交文件时先运行以下命令。

```sh
./pos --read-only outcome --from-submit < "$TICKET"
```

检查 submission、task、attempt 和 receipt。若需要查已完成核验的两组摘要，追加 --recorded-cases。缺少文件时可用[原提交键或单号](../../ecosystem/README.md#命令断开后查询)核对。只拿到单号只能判断当前索引里同号工作单的状态。发现暂停、结果未知、没有回执或历史缺失时，先报告事实和缺口。没有单独授权就不执行、不改变队列、不重新实验。恢复快照另按[本机恢复手册](../../docs/LOCAL_RECOVERY.md)核对旧进程、原目录是否停用和唯一接手权。

若丢的是**批量处理过期租约**的回复，确认原索引和整批读取权限后，用 `./pos --read-only recover --status --key "$RECOVERY_KEY"` [查该次登记](../../ecosystem/README.md#按原键核对过期处理)。不要重发。key_bound 为 false 时不能认定原批次的内容。另查本单的 outcome 和当次进程。新沙箱无法观察旧进程时，present 为空，保留未知。

原目录失效时，先核实备份后的变化，确认已停用旧执行端且有唯一权威恢复目录。仅在同机恢复条件全部满足且另获点名授权时才用 `node resume-one`。恢复时尚未领取的队首按[完整提交回复首次领取](../../docs/LOCAL_RECOVERY.md#仅首次领取原排队单)。已暂停在 1/2 的工作单按[单号续办断点](../../docs/LOCAL_RECOVERY.md#仅续办一个断点)。二者共用一次许可。跨 Linux 沙箱时，exited_before_backup 仅是该次尝试的备份前证据。不能拿它认定此刻资源空闲或领取旧许可。

若无法确认当时是否已经点名续办，回到当时的恢复目录。[按原续办键或原快照 PIN 核对](../../docs/LOCAL_RECOVERY.md#点名续办没有收到回复)。只剩原单号和 PIN 时用 `./pos --read-only outcome --job "$JOB" --admission-snapshot "$PIN"`。看 admission 和 admitted_attempt。任务后来成功不能取代该次尝试的结果。不要重新恢复或发起执行来查询。

### 发起宿主关闭后只有提交回复

若获准接手，先确认**唯一权威 POS_HOME 仍在**，并确认旧执行者是否还在尝试领取。提交成功仅表示持久入队。在本地 Linux [实测](../../docs/ACCEPTANCE.md#从原生宿主内部启动一次性进程)中，发起宿主退出时，即使已在内部用 setsid 启动并打开索引，工作进程也可能一同消失。需要连续执行时选用已有的独立执行端。没有时留待新会话按需恢复。不要从网页关闭推断任务成功或失败。

在原索引执行 `./pos --read-only outcome --from-submit < "$TICKET"`。输入为原命令的完整成功输出。仅获查询权限时，只报告查到的事实。按实际状态处理。

| 查回结果 | 接手动作 |
|---|---|
| queued，task.attempt 为 0，无活动尝试或回执 | 若所有者明确允许首次执行，按[完整凭证领取](../../ecosystem/README.md#凭完整提交回复首次领取)。先看 node plan。队列顺序或本机条件不满足时保留排队 |
| 已开始 | 用 `./pos --read-only node status --attempt "$ATTEMPT_ID"` 核对完整 attempt.id 和 present。进程已退出但没有终态回执时保留未知。不要自行重启、认定干净暂停或仅凭进度报成功 |
| paused、unknown、failed 或已重排 | 核对当前尝试、历史与回执。按实际授权单独处理。提交回复不能用来恢复、重试或解暂停 |
| completed | 检查 receipt 和 attempt 的编号与结果。需要核对已存分组时在原查询追加 --recorded-cases。frame_s 表示视频取帧时刻（秒）。每组仿真仅持续一个 period_ms（毫秒）。另查本次进程退出。无需重发 |

先确认恢复端本来就被允许读写目标索引。只读查询成功无法证明目录可写。命令失联或本地文件错误后，重新只读核对。不要换目录、修改信任设置或新建空索引尝试接单。

若返回 3 且报 `no index`，只能确认这个工作区没有原索引。即使另有已获准的[完整实验文件和摘要](../../ecosystem/README.md#已有实验的只读复用)，也只能用提交回复里的 input 和 input_receipt 锁定原实验。需要继续查询或操作工作单时，先找回权威索引或获准恢复的可信备份。见[缺索引的两份对照](../../docs/ACCEPTANCE.md#只有提交回复和原实验的新检出)。

### 只记得研究主题

用户在问上次研究还有哪些未结核验，且已授权查原本机任务时，先运行以下只读查询。

```sh
./pos --read-only tasks --open --query PWM
```

查看 [matched、states、total、more 和 evidence](../../ecosystem/README.md#只记得主题时找未结单)。分别报告当前状态和最近一次尝试。核对进程时按每个非空 attempt.id 查询 `node status --attempt`。确认队列条件用 `node plan`。需要数值或有记录冲突时按单号查 outcome。没有核对所有已完成单的专业结果时，只报已标完成数。保留多张工作单间的区别，不能据此挑选或启动。

明确获准查接续许可、唯一权威 POS_HOME 仍在时，新会话可以直接查本机记录。普通研究查询无需查看操作许可。

```sh
./pos --read-only checkpoint find --query PWM
```

也可传原输入、工作单、许可或原仿真回执的完整引用。逐页看 [查询范围和状态](../../ecosystem/README.md#找回本机断点许可)。若有待核对的许可，取 items 中该条的 id 作为 GRANT，按下一节先查详情。报告查到的事实。多个候选无法区分时说明所缺信息。获得许可号不增加操作权限，不能拿普通排队单或实验副本替代断点。

### 凭许可号续办

适用于[所有者事先允许一次续办](../../ecosystem/README.md#原节点的一次断点许可)的本机仿真核验。可以直接把下列任务交给新的 Codex，无需原对话、原提交键、签发键、仿真项目或模型环境。将目录和许可号通过获准的私有渠道提供。

同机不同 Linux 沙箱须保留原 POS_HOME 和其中的 worker.lock，并先统一升级所有读写端。按[进程核对规则](../../ecosystem/README.md#跨沙箱核对旧进程)检查，不能凭新会话看不到旧 PID 就推断已退出。退出未知时保留暂停和许可，不要切换索引重试。

> 本机保留了唯一权威 POS_HOME。请核对指定许可和绑定的断点，只授权在前台接续这一张一次，报告复用了几步、实际验证结果和进程是否退出。状态无法核实时停止。不要改变其他任务。

先查看许可。若只获准查基本状态，省略 `--evidence` 并停在查询。获准核对断点、进程和已存结果时，使用以下命令。按顶层 state 判断许可。grant.attempt 是原暂停尝试的序号，paused_worker.attempt 才是完整尝试号。

```sh
./pos --read-only checkpoint status --grant "$GRANT" --evidence
```

仅在 state 为 granted、paused_worker.present 为 false、grant 的 job、attempt、input、input_receipt 与 1/2 暂停的 task 及授权范围相符时执行下一条。领取还要现场重查全部旧尝试、来源和节点资源。无需先运行 control resume。执行端不会领取队列里的其他单。

```sh
./pos checkpoint run "$GRANT"
```

成功、拒绝或失联后均重复原只读查询，不重发执行命令。即使命令退出 5 且没收到回复，索引内也可能已经有结果。撤销或失效后保持原状。

```sh
./pos --read-only checkpoint status --grant "$GRANT" --evidence
```

* claimed 只证明已领取。看 claimed_attempt 的 state、completed、reused 与 claimed_receipt 的 execution、verification、scope。核对 claimed_worker.attempt 等于 claimed_attempt.id，recorded_pid 和 present 属于本次。没有回执或进程读数时分别保留未知。
* 仅按[该次核验的已存摘要](../../ecosystem/README.md#按许可核对进程和已存结果)报告仿真点数、条件、误差与真机未知项。后续重查成功不能替代原许可的未知或失败结果。若来源已不可用，去掉 `--evidence` 查基本状态，不能补发许可、换索引或重试。
* 网页切换后如已无权威索引，实验投影不能找回工作单。

## 换到新网页工作区

已有所有者的[统一私库](../../docs/OWNER_ASSETS.md)和研究授权时，让新会话只接收研究问题。仓库指引要求先运行 `python3 -B -S pos vault start --check-matches --query "去敏主题"`，从当前账号的 `personal-os-assets` 核对证据，按既有策略在本工作区启用有限归档。只想核对时用 `python3 -B -S pos --read-only vault recall --check-matches --query "去敏主题"`。这一步不依赖旧磁盘。用户指定只看公开代码时跳过。普通网页对话若没有加载本仓库的指引和 GitHub 连接，无法保证自动复用。

本批研究完成后，如有新增成果且已绑定私有 Site，按[目录刷新规则](OWNER_SITE.md)处理。读取既有成果不产生部署。

### 只有早期 PWM 单项授权

使用已连接个人 GitHub 的干净主线检出。实验必须已获授权保存在同一账号的私有资产库。新对话只给研究问题，例如“继续 personal-os 主线，读取我私有资产库中的 PWM 实验。复核来源、两组结果和未知项，不重新采集或仿真。”题面不提供任何答案。由当前 Codex 执行以下命令，无需再次启动模型。

```sh
python3 -B integrations/github/reuse.py --query PWM
```

* 需要 Python 3.10+ 与当前账号可用的 `gh api` 读权限。仓库名称约定为主项目名加 `-assets`，须由当前用户拥有，可见性为 private 且非 fork。只查询账号、仓库、版本和指定目录，获取唯一命中的文件。不会枚举其他仓库。本次授权不随检出传递。
* 多版本时用 `--list` 代替 `--query PWM`。目录只给出未复核的引用。再用 `--commit SHA --ref REF` 选择明确的版本。权限不足或私有副本缺失时记录阻塞。不得从公网搜索私有材料。
* 若宿主没有 gh，已有获准的 Git 副本时可按[离线步骤](../../ecosystem/README.md)读取。仅收到已获准的单个实验文件时，另需事前独立留存的 SHA-256 和完整引用，用同页的 `--from-stdin` 只读复核。不要用待查文件为自身提供校验依据。只报告文件复核，提交留空。不能代替全新对话自行检索和核对指定提交的验收。
* 从成功返回的 data 报告 asset、source、source_revision、receipt、commit、sha256 和范围，分别列出两帧的时刻、周期、高电平时长、占空比、样本数、末值与最大绝对误差（A）。明确区分归档读数、电压与初始条件假设、数值仿真及真机未知项。不要将重新计算解析误差表述为重新运行模型。校验摘要不能证明原始采集或作者身份。
* 验收需核对新旧会话确实分离、首次检索成功、证据与旧回执一致、条件完整、无重跑或人工转抄。记录缺测和失败。只有命令行新进程或相同会话内更换目录时，记为工作区恢复。独立的网页验收与原生 CLI 验收分开记录。
* 对方指定某次执行时，额外传入 `--receipt RID`。未指定且存在多个运行时，仅说明本次取用的记录，不能从内容版本单独推断执行身份。报告不一致时保留原记录，勿用重跑结果填补。

### 核对网页答案的事实与副本版本

此项按需执行。普通研究直接回答用户即可。验收时可在新网页对话中请 Codex 按下列 schema 命令返回的 data 结构额外提供一份 JSON。题面不给出原答案、ID 或副本提交。结构中的各个字段根据新对话自己的查询填写，interpretation 写明依据、推论和限制。

```sh
python3 -B integrations/codex/answer.py schema
```

commit 取自读取结果里的私有副本提交，sha256 是该提交中实验文件原始字节的 SHA-256。不要填写 POS 源码的版本、归档项目提交、Git blob ID 或格式化后的 JSON 摘要。相同内容可能出现在不同提交中，同一实验也可能有不同的执行回执。

在独立核验端使用事前保留的原始提交 COMMIT、资产引用 REF 和原始回执 RID。把回答的 JSON 对象本身作为标准输入，不含 Markdown 代码围栏、对话日志或其他内容。以下命令使用已有的授权 Git 副本。仅在明确授权时可将 `--from-git "$STORE"` 改为 `--from-github`。不用启动嵌套模型，Python 标准库足够。

```sh
python3 -B integrations/codex/answer.py check --from-git "$STORE" \
  --commit "$COMMIT" --ref "$REF" --receipt "$RID" < "$ANSWER"
```

结果为 `pos.answer-check/2`。正式复核要求 facts_match 和 copy_match 均为 true。前者检查实验版本、原回执、每帧定位、时刻、时长、占空比、点数、末值、电流误差、模型、来源条件、假设、验证范围和未验事项。后者核对答案声明的副本提交与原始文件摘要，并在结果中给出两者。末值取六位小数比较。误差须在原上限内，与复核值的差不超过相对 1e-5 或绝对 1e-16 A 中较大者。至少保留六位有效数字或直接使用输出精度。

旧答案没有这两个结构化字段时，默认核对会拒绝。保留原答案，不要用核验端的数据替它补填。在 `schema` 或 `check` 后明确加 `--facts-only` 可选用旧格式，仍需事先固定的提交、引用和回执。结果中的 copy_match 为 not_checked，不能据此判定副本一致。此选项也不会忽略新版答案写错的提交或摘要。本地原生 CLI 对照沿用索引格式，无需 Git 字段。

通过管道传入答案时，发送端须在写完后关闭。默认给整个输入 10 秒，可在 check 后加 `--input-timeout 30`，范围 1–300 秒。未读到结尾便超时时返回 5，丢弃未完成的输入，且不开始读取证据。该上限不控制文件重定向或后续 Git 查询。

检查器不分析自然语言解释。它不能凭一份答案证明是谁读取了文件、由哪个会话写作、是否重跑、是否由人补充或是否自动发现 Skill。即使全部字段相符，origin_authenticated 仍为 false，session_separation 和 model_rerun 仍为 not_checked。必须另外看对话和执行记录，并人工审核 interpretation。禁止把原始答案放到公开仓库。

## 复验两个原生宿主的接手

在 Linux 上从仓库根目录运行一次。需本机 Git、Bash、[POS 与仿真依赖](../../ecosystem/README.md)、含固定版本的本地 OEAL 检出，以及支持 `sandbox`、App Server stdio 和 `thread/shellCommand` 的官方 Codex CLI。已测 0.172.0-alpha.2。使用普通用户和可信程序。临时目录须可写。

```sh
python3 -B integrations/codex/native_handoff.py --oeal "$OEAL"
```

试验端新建临时合成归档和本机索引，先用固定 OEAL 做一次仿真。第一个宿主只提交，完全退出后试验端检查队列。第二个宿主只凭完整提交输出领取一次。两端各用空用户目录和独立临时线程，前一端的配置目录在后一端启动前清除。指定命令由外层 `codex sandbox` 限制写入和网络，不能只靠线程的 sandbox 设置。未请求模型推理，客户端仍可能尝试预连接。

成功须退出 0、`ok=true`、`hosts_exited=2`、`attempts=1`、`verification=passed` 且 `worker_exited=true`。失败时按 stage 排查依赖、沙箱、协议与索引检查。只输出摘要，不保留临时任务、账号或原始事件。不会接手环境变量指定的真实 POS_HOME。协议不兼容时保留失败，不降低隔离或替换宿主。见[本机验收范围](../../docs/ACCEPTANCE.md#双宿主接手的复验)。

## 原生 CLI 对照

下列试验会按官方账号实际能力调用模型，仅适用于获准交给该宿主的资料。

对照 A 在 OEAL 根目录开启新的只读会话。直接读取获准的归档帧及 OCR，调用原 simulate，从全零初态做一个周期的 1 V/0 V d 轴脉冲，q 轴与负载为零，沿用 examples/pmsm_step.json 的参数和步长。要求列出时间、周期、占空比、周期末电流、解析误差与适用限制。记录所有补充上下文和复算步骤。

试验 B 使用独立目录，ARCHIVE、OEAL、SAMPLE 照[操作手册](../../ecosystem/README.md)设置。每轮使用新的试验目录，不删除旧记录。

```sh
export POS_HOME="$(mktemp -d)"
python3 integrations/local_catalog.py --archive "$ARCHIVE"
python3 integrations/codex/accept.py --source "$ARCHIVE" --project "$(basename "$ARCHIVE")" \
  --sample "$SAMPLE" --oeal "$OEAL" --key native-001
```

适配器在专用的 POSIX 试验目录发起两次独立的 `codex exec --ephemeral --json`，使用 `--output-schema` 约束最终回答。第一次只在试验工作区有写权限。先用 discover 查目标、项目、能力与本地历史，再执行 study。退出后控制进程另行读取索引，核对执行结果。第二次只读，题面不给出结果、版本或回执，要求依次自行检索、追溯和复核。

按[官方非交互模式](https://developers.openai.com/codex/noninteractive/)及 [CLI 0.172.0-alpha.2 事件定义](https://github.com/openai/codex/blob/rust-v0.172.0-alpha.2/codex-rs/exec/src/exec_events.rs)检查不同会话 ID、完整回合、实际命令和顺序、开始及完成配对、退出状态和完整 POS 输出。缺失或截断按证据不足处理。命令格式限试验给定的字面命令或标准 sh、bash、zsh 包装。计数警告，缺失或全零的 token 统计按未知处理。只在内存中读取事件，输出两轮指标和结构化答案供本机复核。

事件检查只覆盖可见记录，不提供活动隔离或签名认证。仍需人工审查解释、授权与限制。该隔离试验用于 CLI 交接。Skill 自动发现、网页会话和直接项目 A 的完整比较另验。

使用实际官方 CLI。登录状态提示不能代替成功推理。超时、认证失败、无工具调用或缺失证据均不判通过，不自动切换服务。保留本机受限记录，统计各阶段 usage 与时延，费用不得由 token 倒推为已支付金额。
