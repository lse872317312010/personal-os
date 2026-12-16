# 公共契约 v1

JSON Schema 2020-12，UTF-8。字段集合及枚举以本目录机器契约为准。拒绝重复键、非有限数、未知字段和错误版本。破坏性变更另起主版本，旧引用保持可解释。CLI 只接受本机同一操作者的非敏感资料，不执行清单文字。原始资产共享范围固定 local-only，禁止跨域输出。

单次获准制作的衍生副本使用 [pos.pulse-handoff/1](../handoff.py)，仅支持指定的 PWM 实验。外层为 pos.cli/1 成功回包。内含 owner-private 受众、来源项目、版本、两条定时证据的相对位置和摘要、模型参数、环境版本、数值对（秒与 A）、原校验和仿真回执。仅当补齐四列零值后能重建两个原始内容版本才可输出。排除原媒体、OCR 正文、目录清单、幂等键和对话。读取时校验成功仅产生 pos.reuse/1 摘要，不创建 verified 资产。原授权范围保持不变。

| 契约 | 身份与语义 |
|---|---|
| [Project](project.v1.json) | id 区分大小写。version 为观察版本，authority 指向实时权威。依赖记录上游或项目关系 |
| [Capability](capability.v1.json) | id 关联已登记项目。调用说明、输入输出、环境、资源、权限与验收为发现信息，不授予执行权 |
| [Asset](asset.v1.json) | id@version 不可覆盖。sha256 指向正文或规范化投影。父引用必须已存在。相互矛盾的版本并存 |
| [Task](task.v1.json) | 输入锁定资产版本。当前只支持本机固定、零付费、按尝试间隔抢占的解析核验。提交回执携带任务 ID |
| [公开样本接续试验](../../docs/PORTABLE_PWM.md#记录与证据) | 独立的 pos.portable-pwm/1 限两组固定合成样本，按步骤追加领取与结果。写入前按原始字节逐条核对完整历史的摘要和次序，独占创建后读回确认。发生 pos.portable-reconcile/1 时返回 pos.portable-status/2，保留失联尝试及所属组，重验产生新编号。拒绝输入 pos.task/1 |
| [公开样本预检](../../docs/PORTABLE_PWM.md#接入任务盘前) | pos.portable-check/1 只报告本机解释器、已知记录格式、固定样本摘要、引用和点数。未核对任务目录，未重算，无执行许可 |
| [固定执行端核对计划](../../docs/PORTABLE_PWM.md#固定执行端接单) | --expect-plan 比对单号和本地固定任务重建的完整 pos.cli/1 计划回复 SHA-256。该回复仅包含计划数据 task 和 persisted=false，未生成领取记录。--group 限制下一次获准操作的组号，仍须核对当前版本 |
| [已保存的试验回复](../../docs/PORTABLE_PWM.md#只有以前的状态回复) | pos.portable-observation/1 只从独立摘要匹配的 pos.cli/1 成功回复核对保存时的历史。首条记录无法重算，可另比对提交回复及历史版本。当前状态和进程未知，无执行许可 |
| [Receipt](receipt.v1.json) | id 固定，附节点、工具版本、尝试、执行、验收、覆盖、产物及未知项。外部报告只能 pending 或 unknown |

[pos.discovery/1](../cli.py) 默认对每类记录分别做字面检索。使用 `--project` 时额外返回 `match=project`，query 保留原输入，先在项目 id、category、role 中按忽略大小写的子串查找，再按完整项目集合精确匹配各清单的 project。三类各自分页，保留原顺序。索引缺失时 assets 为 null。两种模式都不加载资产正文，结果没有授权效力。

公共目录随代码发布。只读查询可复用已完整校验的固定集合。摘要按顺序覆盖项目数组、能力数组、意图、项目契约与能力契约的规范化 JSON。更新这五项时，先运行 `python -m unittest ecosystem.tests.test_discovery.Discovery.test_public_catalog_pin_matches_fully_validated_manifests`。确认契约验证完成、逐项审阅差异后，将所得摘要更新到 core.py 的 PUBLIC_CATALOG_SHA256，再跑完整测试。它不提供签名或执行授权，不适用于私有清单、索引或节点准入。

本机操作记录沿用既有 records 表。work.start 绑定任务代次、输入、预算、进程与验证器版本。work.step 保存完成一组的摘要和时间。work.end 记录尝试停止原因或结果引用，完成和失败回执与结束状态在同一事务写入。暂停和取消结束当前尝试，不颁发专业通过回执。旧记录没有过程数据时保留未知值。任何进程号只供诊断，不可用作远程控制授权。

对启用[运行中资源复查](../README.md#领取后资源不足时暂停)的单次尝试，work.start 增记 pause_on_pressure 为 true。因资源不足暂停时 work.end 另记 pause_reasons 列表，沿用节点的内存、磁盘或供电原因码。attempts 和 outcome 中对应的尝试可查这两个可选字段。状态、请求键与检查点格式不变。恢复是否再次启用取决于新尝试。

[pos.outcome/1](../jobs.py) 以原工作单提交键、工作单号或完整提交回复只读查询。单一数据库读事务关联 submission、task、attempt 和 receipt。提交凭证保留原 ID 与输入，不随状态变化。工作单可选的 input_receipt 指明原始仿真执行，同时进入提交凭证、请求指纹和检查点。省略时保留原格式和按内容核验的语义。attempt 和 receipt 允许 null。当前任务可能已重新排队或被取消，回执仍只描述对应尝试。旧版缺过程日志时不补造检查点。

显式请求 `--recorded-cases` 时，已完成且日志和来源仍可核对的单另有 recorded 字段，包含仿真范围、条件、容差、按顺序记录的两组摘要和 recomputed=false。无此选项时输出不变。节点在恢复后的初始保护暂停下可另有 initial_hold，包含清单摘要 snapshot 和原节点暂停标记 source_paused。缺失或 null 时不得推定原节点在接单。

[pos.task-brief/1](../brief.py) 是一次 outcome 查询的历史观测。scope 为 historical-only，observed 仅含本机查询时间范围、单号、固定输入、可选原仿真回执号、状态、最近尝试、进度和回执摘要。current_state、worker_present 为空，origin_authenticated、permits_execution 为 false。submission_sha256 覆盖规范的 pos.cli/1 成功提交回复及末尾 LF。离线验证读取最多 8 KiB 的规范成功回复，核对原始字节摘要与完整字段，返回时另附 checked_sha256 和 submission_compared。离线回复不能作为原摘要再次输入。两种格式均无 persisted，不能用作提交回复。

[pos.recovery-status/1](../jobs.py) 在一个读事务中按原 recover 键核对历史批次。新写入的 work.recovery 记录与请求、尝试和回执一同提交，校验值覆盖键、操作指纹、原回复和尝试编号。key_bound 为 true 时，unknown 与 attempts 按单号一一对应，可同为空列表。旧回复缺乏绑定记录时，两项均为 null。scope 为 historical-only，current_state 与 worker_present 为空，permits_execution 为 false。仅核对当前索引中的记录一致性。

[pos.node-plan/1](../scheduling.py) 在本机索引上只读预览。blocked_by 为节点拒绝条件，candidates 分页列出等待中的工作单及每项的首个阻塞原因。selected 是整个队列在当次观测下的首个可领取 ID，也可为 null。范围为本机 Pinned 的 pulse.verify，未签发租约或执行授权。

[pos.node-policy/1](../node.py) 只属于当前本地索引。generation 逐次增加，paused 控制准入，limits 记录并发上限（1–8）、内存和磁盘可用量下限（MiB）与接电要求，watched 保存暂停与结果待核对时仍需观测的尝试引用。pos.node/1 只读观测包含当前策略、活动任务、进程存活证据及资源读数。空值代表未知或不适用。策略和任务状态在同一数据库的写事务内更新。

[pos.local-snapshot/1](../snapshot.py) 是所有者在本机保存的私有完整恢复点。manifest.json 固定索引版本、保存时间、统计和文件摘要。只含 index.sqlite3 及可选 catalog.json 的说明，清单本身的摘要由所有者另存。恢复时记录 snapshot.restore，与来源清单摘要关联，写入新目录并暂停。不用于跨设备交换或共享资产。

[pos.resume-admission/1](../jobs.py) 记录所有者在新恢复目录点名续办的尝试。admission 含 persisted、job、snapshot（原清单摘要）、attempt（新尝试编号）和 generation（初始保护暂停代次）。领取与 work.resume 校验摘要同时提交。恢复时只记录暂停版本与进程证据，不授予执行权限。普通观察名单之外尚需补查的旧进程在 node status 的可选 recovery_workers 中单列。任务状态、原回执与结果仍按 outcome 核对。重放键不会重新执行。详见[恢复约束](../../docs/LOCAL_RECOVERY.md#仅续办一个断点)。

在 `outcome` 指定 --admission-key 或 --admission-snapshot 时，成功结果另含 admission 和 admitted_attempt。两种选择互斥。按原清单 SHA-256 查询时须找到与该单匹配的唯一点名请求及 work.resume 记录，不返回请求键。admission 为已绑定的原续办凭证，admitted_attempt 为该编号的尝试摘要，其 receipt 为回执引用或 null。两项和最近尝试在同一只读事务中核对。即使后来另有新尝试，也不改写当时的许可。未指定时保留原有输出。

摘要采用 SHA-256。文件用原始字节，结构化投影用 Python JSON 的 UTF-8、键排序、无多余空格、非 ASCII 不转义表示。Git 对象保留完整提交和相对路径。内置实验的证据记录原索引与 OCR 摘要、媒体摘要、行号、时刻；实验存模型文件摘要、环境版本、六列轨迹与独立校验。列顺序为秒、d/q 电流 A、机械角速度 rad/s、角度 rad、电磁转矩 Nm。摘要用于发现损坏，不能替代签名。

原始探索可形成候选。审查来源、许可、验证成本和反例后，按类型验证。知识查来源与条件，工具查真实执行和自动测试，Skill 查独立任务复用，方法查对照复现，设计查约束和验证，经验查失败条件，流程查幂等、异常恢复和稳定性。当前仅有内置核验路径可写入 verified，外部登记始终为 candidate。审查、更新与弃用应另立版本引用前例；本版尚无通用人工晋级或生产发布功能。
