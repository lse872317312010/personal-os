# 在总控工作区复用研究

## 在新机器上查回 OEAL

在 POS 根目录使用 Python 3.12、Git、已登录本人的 GitHub CLI，并安装 ecosystem/requirements.txt。Windows 可用 `py -3.12 pos` 代替 `./pos`。不要迁移登录凭据。以下命令读取本人私库独立分支 indexes/oeal，主分支卡片、工作单和运行状态不在恢复范围。

```sh
./pos oeal search 电流环
./pos --read-only oeal read "$REF"
```

从 matches 选择完整 ref。首次查询自动写入本地 POS_HOME，后续查询只补缺少、已改变或记录缺失的分片。用 `./pos oeal restore` 可单独执行。断网时用 `./pos --read-only oeal search 电流环` 查看已恢复记录。查询匹配历史版本，不能默认任何版本最新。read 按固定版本从公开 OEAL 仓库读取不超过 512000 字节的 UTF-8 文本，核对 SHA-256 后返回。大型原件和二进制使用本地 check-link，发布附件另行核对。摘要匹配不证明专业验收。

无法从沙箱调用已登录的 gh 时，在可信宿主上运行 `./pos oeal cache /private/oeal-cache`。只将这个受保护的索引快照以只读方式提供给会话，设置环境变量 `POS_OEAL_CACHE` 指向该目录。Windows 宿主可写入本地盘，WSL 使用对应的 /mnt 路径。会话首次查询会按快照恢复，更新前需在宿主重新运行 cache。快照内的提交号和摘要不能独立证明来源，勿导入他人提供的快照。快照模式不需要在会话中传递 GitHub 凭据。

### 多版本查回

主题检索用于发现候选。将 location 中的 `git:` 前缀去掉得到区分大小写的原路径，再按已知条件定位。首次接续时用普通 search 恢复索引，后续命令可只读执行。

```sh
./pos oeal search --path "$FILE" --limit 2
./pos --read-only oeal search --path "$FILE" --limit 2 --offset "$NEXT" --expect-set "$SET"
./pos --read-only oeal search --path "$FILE" --source-commit "$SOURCE" --sha256 "$FILE_SHA256"
./pos --read-only oeal read "$REF" --expect-sha256 "$FILE_SHA256"
```

- 匹配范围是本机 POS 索引，可能包括以往恢复的版本。match_total 为全部命中的引用数，content_total 为这些引用中不同的原件 SHA-256 数，location_total 为该位置在本机登记的引用数。即使只显示一项，也要检查是否还有其他版本。total 和 commit（如有）描述本次恢复的私库目录。
- 翻页时 NEXT 取 next_offset，SET 取 match_set_sha256。校验值绑定原条件及全部命中记录，与导入顺序、分页大小无关。结果变化时重新查询。校验值不认证来源，也不是文件摘要。
- 可以单独或组合传入 --path、--source-commit、--sha256、--ref。source 是登记时选用的 OEAL 完整提交，不等价于分支当前指向或所有含同一文件的提交。版本后缀、原件 SHA-256 与私库目录提交各自独立。同内容异来源仍保留多项。
- 仅在无关键词、精确条件唯一命中且该项在当前页时返回 selected，其余情况为空。selected 指向索引记录，使用原件仍须逐份复核。零命中不放宽指定条件。发布附件不能用 Git 文件读取命令。

对照同一路径的两个文本版本时，LEFT、RIGHT 须为不同的完整 git.file 引用。有独立的原件摘要时同时传入。没有时省略对应选项。

```sh
./pos --read-only oeal compare "$LEFT" "$RIGHT" \
  --expect-left-sha256 "$LEFT_SHA" --expect-right-sha256 "$RIGHT_SHA"
```

两边均核对通过后，diff 按输入顺序列出差异，保留换行。identical 只说明字节是否一致，左右顺序不代表时间先后。每侧沿用 read 的字节上限，非相同文本每侧最多 4096 行。差异最多返回 120 行和 24000 字节，truncated 为真时用 read 分别查阅全文。compare 与 read 共用 --repo 和离线配置。

### 用本地原件离线接手

新工作区需要受信任的索引快照，以及含目标提交的本地 OEAL Git 仓库。索引只记录引用，不会补齐缺少的原件。安装好依赖后，在同一终端设置两个目录。

```sh
export POS_OEAL_CACHE=/private/oeal-cache
export POS_OEAL_REPO=/work/open-engineering-agent-lab
./pos oeal search 电流环
./pos --read-only oeal read "$REF" --expect-sha256 "$FILE_SHA256"
```

REF 取自匹配项。FILE_SHA256 是前一次独立留存的原文件摘要，和 ref 中的版本号不同。没有独立摘要时省略该选项，仍会按索引校验。只读检索已恢复的索引时用 `./pos --read-only oeal search 电流环`。不要给 Python 加 -S。

单次读取也可指定 `--repo`，优先于 POS_OEAL_REPO。选择本地仓库后只读固定提交的普通文件，不采用工作区改动，不下载缺失对象，也不回退到 GitHub。成功回复包含 transport=local-git、integrity=matched。仅设置 POS_OEAL_REPO 不会阻止非只读 search 请求远端目录。两项配置均未提供时保持原来的在线读取方式。

### 离线核验原件是否齐全

在新机器恢复索引后，先检查要接手的资料。audit 仅读取现有 POS 索引、本地 Git 对象和明确指定的附件。核验 Git 原件须传入 --repo 或设置 POS_OEAL_REPO。缺失提交、树或文件时不会联网补取。核对 Git 文件不采用未提交的工作区改动。核验过程不写索引、不保存原件，也不执行实验。

```sh
./pos --read-only oeal search --path "$FILE"
./pos --read-only oeal audit --repo "$LOCAL_OEAL" --path "$FILE" --expect-set "$SET"
./pos --read-only --timeout 180 oeal audit --repo "$LOCAL_OEAL" --all
./pos --read-only oeal audit --ref "$RELEASE_REF" --release-file "$ATTACHMENT"
```

- SET 取前一条相同精确查询的 match_set_sha256。--path、--ref、--sha256、--source-commit 可组合，检查全部命中项。零命中时不宣称齐全。全库检查须单独使用 --all，可能读取数 GB。--timeout 针对单个进程。
- 成功返回报告表示核验流程结束。先看 match_total、git_refs、matched 和 issue_counts。git_complete 仅在有 Git 引用且全部匹配时为真。all_matched 还要求本次命中没有未核验项。每类问题最多给出三项 issue_examples，可用完整引用单查。
- 发布附件须明确给出已有普通文件的路径。--release-file 可重复，也可与 --all 同用。文件名须与发布名一致，同名文件分开查。逐份核对文件摘要，未指定的记为 release_unchecked。git_matched 与 release_matched 分列，matched 为两者之和。release_bytes_hashed 单列本机读取的附件字节数。
- 按固定提交核对普通文件的位置和原件 SHA-256。相同 Git 对象只读取一次，每条引用分别比对。blobs_hashed、bytes_hashed 按实际读取的文件对象统计。matched_by_access 按匹配的引用统计，text 可用 read，binary 包含小型二进制和非 UTF-8，large 超过 read 的字节上限。Git LFS 指针不算原件。
- 完整性范围仅限本机已登记的候选。仍要核对索引是否为预期快照，专业验收另查原项目。缺失时可在获准的维护环境补齐所需提交后再验。不要用其他版本填补缺口。

**换机复验。** 在原机保存核验范围和 match_set_sha256。新机在独立 POS_HOME 恢复目录，按相同条件和 --expect-set 核验。若提示结果已变，先核对两边快照和本机保留的历史版本。若仅缺 Git 对象，检查是否只取了主分支、浅历史或缺少标签。有些登记提交只在其他分支或标签的历史中。[维护机的获取命令](#增量发布)可在授权后向已有 OEAL 仓库补充远端分支与标签，不要求切换工作区。发布附件单独准备。全程无需向 POS 目录复制原件。

### 对照两次原件核验

同样是 20 项匹配，可能一份刚刚恢复，另一份却已无法核对。用 `audit --report` 保存**按完整引用列出的状态**，再用 `audit-diff` 逐项比较。报告只包含引用、状态、范围和集合摘要、统计与报告摘要。不会列出文件路径、提交清单、原件内容或机器信息。单份输入上限为 64 MiB。引用和范围摘要仍属私人数据，请保存在受保护的目录，按需转交，勿提交或上传。

1. 在两端分别用相同筛选条件生成报告。也可在同一台机器上补齐标签、分支或附件之前和之后各做一次。以下为全库示例，`PRIVATE` 是本人已有的私有目录，两个输出文件名须另行选取以免覆盖旧报告。命令仅读取本机资料，由调用者重定向完整的 JSON 回复。

```sh
./pos --read-only --timeout 180 oeal audit --all --report --repo "$LOCAL_OEAL" > "$PRIVATE/before.private"
./pos --read-only --timeout 180 oeal audit --all --report --repo "$LOCAL_OEAL" --release-file "$ATTACHMENT" > "$PRIVATE/after.private"
```

2. 不核对附件就省略 `--release-file`。如果只检查同一路径的多个版本，两次都把 `--all` 换成 `--path "$FILE"`。只接受相同版本集合时，第二次核验加 `--expect-set "$SET"`，使用第一份的 `data.match_set_sha256`。有意比较增量恢复时保留相同筛选条件，允许集合改变。
3. 只有一份报告，或希望换机前先核对文件时，可先用 `audit-check`。只检查报告无需 POS_HOME、Git、网络或额外 Python 包。

```sh
python3 -B -S pos --read-only oeal audit-check "$PRIVATE/before.private" --expect-report "$BEFORE"
```

`BEFORE` 取自独立留存的 `data.report_sha256`。没有独立摘要时省略 `--expect-report`。成功后 `summary` 只列出这份报告的摘要和重算汇总，不列出逐条引用。`expected_digest_checked` 表示是否与给定摘要核对过。内置摘要和明细自洽也可能有缺项，查看 `summary.all_matched`、`summary.matched` 和 `summary.issue_counts`。单份记录不能给出恢复数。

4. 两份报告按先后顺序交给 `audit-diff`。`BEFORE` 和 `AFTER` 分别取自独立留存的 `data.report_sha256`。该值覆盖规范化的报告版本、筛选范围、匹配集与逐项状态，计数另行重算。文件换行变化不影响结果。缺少独立摘要时可省略对应参数，内置校验不能认证报告的作者、设备或时间顺序。

```sh
python3 -B -S pos --read-only oeal audit-diff "$PRIVATE/before.private" "$PRIVATE/after.private" \
  --expect-before "$BEFORE" --expect-after "$AFTER"
```

| 输出 | 如何判断 |
| --- | --- |
| `before`、`after` | 先看两次总数、匹配数、问题分布和 `all_matched`。零命中不会判为齐全。 |
| `same_set`、`counts.added`、`counts.removed` | 新增或离开本次索引范围的引用单独计数。移出范围不能证明原件被删除。筛选条件不同直接拒绝。 |
| `gained_match`、`lost_match` | 同一引用由核验失败变为匹配，或由匹配变为失败。逐条看 `before` 和 `after` 中的原因。 |
| `newly_checked`、`now_unchecked` | 上次未提供的附件在本次得到核对，或本次没有再提供。开始核对后仍可能不匹配。 |
| `issue_changed`、`unchanged` | 两次都没匹配但原因改变，或两次状态完全相同。持续缺失也属于未变化。 |

若报错指向 `before report` 或 `after report`，先核对对应的原始文件和独立摘要。`audit-diff` 遇到第一份失败即停止，尚未核对的另一份可单独用 `audit-check` 检查。两份都通过单独检查仍需核对筛选范围和引用集合是否自洽。失败时保留差异未知，不改写原文件或根据失败的明细重算恢复情况。只有重新取得对应的有效报告后再比较。

在本人 Site 的 **OEAL 实验研究 → 换机核验** 也可选入两份完整报告，在浏览器中逐项对照。独立摘要填在各自的“核对独立摘要”中。使用“查索引”只检索对应的完整版本。需要访问本机原件时，在获准的研究工作区继续复核。

默认列出所有变化的第一页。`--show unmatched` 查后一次仍未核实的全部引用，包含两次都缺失的项。`--show all` 查两次的并集。`row_total` 对应当前筛选，`change_total` 和 `counts` 按整个并集统计。按 `more` 和 `next_offset` 续页，带上原来的两个摘要、`--show`、`--limit`（1 至 100）和新的 `--offset`。新出现的完整引用可在获准的相应索引上用 `oeal search --ref` 精确定位。`ref` 指向当时核对的版本，同路径或同内容的其他版本仍分开计数。报告只描述当时的文件状态，不推断当前可读性、工作单进度或专业验收。若旧版不支持报告，仍可使用原来的只读 `audit` 核对单次状态。

## 增量发布

仅在已获准发布的维护机器执行。先确保 OEAL 仓库具备远端新增提交对象，包括相关分支及标签。可以用下面的命令补齐对象，不切换当前工作树。首次获取完整历史可能很大。

```sh
git -C ../open-engineering-agent-lab fetch --no-tags origin 'refs/heads/*:refs/pos/inventory/heads/*' 'refs/tags/*:refs/pos/inventory/tags/*'
./pos --timeout 60 oeal sync --repo ../open-engineering-agent-lab
./pos --timeout 60 oeal sync --repo ../open-engineering-agent-lab --publish
```

默认仅预览。显式发布时将新增路径或内容版本追加到新分片，更新目录并恢复到本地。只扫描 GitHub 已发布的分支、标签端点与 Release 附件。旧版本保留，分支删除不会删除历史记录。只上传定位元数据，不上传原件、工作区修改或本地私有备注。并发发布冲突时重新预览。若网络中断，先查回远端目录确认是否已写入。不会启动后台进程。

## 按引用登记原件

领域项目已长期保留普通 Git 原件时，先确认项目和仓库相符。以下例子要求 OEAL 本地仓库已有指定提交，无需切换分支。

```sh
./pos link --repo ../open-engineering-agent-lab --project open-engineering-agent-lab \
  --commit 0fa22bb490a06822de37bea952bf38402dd369fd \
  --path evidence/toolkit/current-loop-design/2026-12-10/api-report.json \
  --title 'OEAL B1 5A current-loop design' \
  --conditions 'Native simulation only, 5 ms settling target. No hardware validation.' \
  --key oeal-b1-api-0fa22bb
./pos --read-only discover --query 'OEAL B1'
./pos --read-only check-link "$REF" --repo ../open-engineering-agent-lab
```

将 REF 设为登记返回的 data.ref。可重复传入 --depends-on 关联已登记的上游版本。文件有新版本时用新提交和新 key。命令只读取本地 Git 对象，不读取未提交修改，不下载、不上传。禁止将仅存于临时目录的唯一副本当成长期归档。Git LFS 指针、符号链接及子模块不适用。

本地 POS_HOME 索引只存描述和摘要。check-link 的 matched 表示内容一致，专业验收状态仍为 candidate。跨机时单独保存 data.manifest 为 UTF-8 JSON，在目标索引先登记依赖，再用 ./pos register asset manifest.json --key import-1 导入并复核。目标机需要可用的源仓库提交。仅移交清单无法恢复丢失的原件。此流程不改变私库的类型授权和已有专业归档。

## 按主题接手个人研究

已开通的个人研究用[唯一私库](../docs/OWNER_ASSETS.md)。`python3 -B -S pos vault start --check-matches --query "去敏主题"` 核对已授权的个人目录并绑定当前 POS_HOME。只查历史用 `python3 -B -S pos --read-only vault recall --check-matches --query "去敏主题"`。`./pos vault stop` 可在当前工作区持久暂停自动归档。原生项目保留各自的执行和专业验收。工作单、恢复目录和私人索引仍在原节点。

## 已有实验的只读复用

按当前授权选择一个来源，命令之间没有自动回退。网页工作区优先看[宿主指引](../integrations/codex/README.md)。只复核已有投影时无需安装 NumPy 或检出专业项目。

```sh
# 当前账号已授权的私有 GitHub 副本，需 gh
python3 -B integrations/github/reuse.py --query PWM
# 已授权的本地 Git 副本，只读提交，不读工作树或网络
python3 -B pos --read-only reuse --from-git "$STORE" --query PWM
# 已获准的单个文件，须另有此前留存的文件 SHA-256 和完整资产引用
python3 -B -S pos --read-only reuse --from-stdin "$SHA256" --ref "$REF" < "$FILE"
# 原始本地 POS 索引，需 jsonschema
./pos --read-only reuse --query PWM
```

查询仅匹配 pwm.pulse 的完整引用或其子串。多个命中时拒绝猜测。Git 入口可用 `--list` 代替查询，取出 commit 和 refs，再用 `--commit SHA --ref REF` 固定版本。本地索引用 assets 查询后改用 `--ref REF`。当前目录版本已变化时仅允许按固定引用查看历史，检查 matches_catalog。Git 入口无本地目录对照，该字段为 null。

读取会重建两个内容版本、校验原始回执的字段与关联、检查仿真假设并逐点复核数值。远程或本地 Git 投影均不写入索引，不执行材料内容。摘要能发现内容损坏，没有签名时不能证明原始采集、执行者或签发者身份。保留已知正确的引用和提交以便对照。

单文件入口只读标准输入中的原始字节，最多 2,000,000 字节。用文件重定向或发送完即关闭的二进制管道，勿粘贴文本或改动换行。摘要和引用须来自独立留存的可信记录。要核对指定执行可加 `--receipt "$RID"`。该入口不搜索、访问网络或写入索引。成功时 `rechecked=supplied_projection`，commit、file 和 matches_catalog 均为空，不能据此断言提交、仓库归属或可见性已经核对。

管道发送者必须结束写入。默认等待完整输入和结束标记共 10 秒，可在 reuse 前指定 `--timeout 30`，范围 1–300 秒。超时返回 5，不处理收到的前缀。普通文件重定向沿用字节上限，阻塞的文件系统读取不受此管道计时控制。

仅有上述单文件时，也可继续[推导周期稳态](../docs/PWM_PERIODIC.md)或[检查接单证据缺口](#用已有仿真检查接单证据缺口)。两条命令均重新校验输入，使用 `--from-stdin "$SHA256" --ref "$REF"`。可指定原回执和 `--input-timeout 30`，计时范围与 reuse 相同。此模式不接受主题查询、Git 提交或登记键。

相同内容可以由多次运行产生。REF 标识资产内容，RID 标识某一次运行。默认取当前本地索引中最先登记的匹配回执，不能由此推断其他索引或设备上的先后。Git 副本只含制作时所选的一次。要复核特定执行，使用已知 RID 并保留 REF、RID 和副本提交。若仅知 REF，可先从 receipts 找到 capability 为 oeal.pulse、artifacts 同时关联输入与结果的候选。

```sh
./pos --read-only receipts --query "$REF"
./pos --read-only reuse --ref "$REF" --receipt "$RID"
python3 -B pos --read-only reuse --from-git "$STORE" --commit "$COMMIT" --ref "$REF" --receipt "$RID"
python3 -B integrations/github/reuse.py --commit "$COMMIT" --ref "$REF" --receipt "$RID"
```

只在授权范围内选用相应来源。离线 Git 的 reuse、生成私有投影的 handoff 以及下文 oeal_compare.py run 也可加 `--receipt "$RID"`。缺失或不匹配时停止，不退回其他执行。`--list` 只读目录，不与此选项组合。同一对照实验键绑定原回执，切换运行需另选键。

只有另行获准整理这一个实验供所有者私下复用时，才可运行 `./pos --read-only handoff "$REF" --owner-private`。它向标准输出写一份 [限定格式](contracts/README.md) 的 JSON，不写外部存储。仅在私有环境审阅。版本文件相对路径为 `experiments/pwm.pulse/<64位版本>.json`。单次许可不会授权其他结果、公开发布或自动同步。不要传输整个注册表。

## 本地目录与依赖

复核 OEAL 既有的 5 A 电流环时，用 `python3 -B -S integrations/oeal_b1.py --oeal "$OEAL"` 查[两次提案的原判定](../docs/OEAL_B1.md)，保留失败和修正。须有原项目的固定 Git 证据目录，不能从单周期 PWM 的结果推断闭环性能。

若要解释两项参数各自的作用，先看[四组对照和 5 ms 门槛的反例](../docs/OEAL_B1.md#通过是否必须同时提高两个速率)。临界提案须交回 OEAL 逐项验收。只需要读结论时无需运行仿真。

核对[采样修正的边界](../docs/OEAL_B1.md#采样修正能代替原生验收吗)时，运行 `python3 -B -S ecosystem/tests/b1_rates.py review`。该入口用随仓库发布的 25 项合成摘要核对四种近似，区分原判定和估算。只提供历史读数，不读取原轨迹或重新验收。

需要了解一个主题时，用 `./pos --read-only discover --query QuantOs` 同时查询目标、项目、能力和本地历史资产。沿用以下各命令的字面匹配规则，忽略大小写，不执行清单、不读取资产正文、不访问 GitHub。输入为 1–256 个字符的非空主题。查到候选后另按项目规则复核。

查“调节时间”“无持仓”或“初始转速”时，能力的 acceptance 给出已有公开研究的章节位置。先读对应的版本、工况和反例。即使本机索引缺失也可查这些公开说明。[三问复用对照](../docs/ACCEPTANCE.md#直接定位已有研究)记录了检索局限。

要查一个项目做过什么，用 `./pos --read-only discover --project 回测`。按项目 ID、类别或职责匹配关键词，再按归属列出该组项目的全部能力和本机资产清单。也可试 `接单`、`OEAL`、`成片` 或 `微信`。该模式只做字面匹配，会保留多个合适的项目。查具体证据和跨项目引用仍用 `--query` 和 `trace`。例如查 `--project OEAL` 只会列出 OEAL 名下的结果，引用它们的其他项目另查。

查总控项目用 `./pos --read-only discover --project V2.0`。公开 Git 项目的 version 和 entry 用于找回[上次核对的入口](../docs/ECOSYSTEM.md#公开目录增量复核)。要了解此后的变化，按 authority 查看当前主线。执行旧实验时保留原引用，先复核版本差异。

* 返回 pos.discovery/1。index 为 available 且 assets 为空数组，表示本页没有命中。index 为 missing 且 assets 为 null，表示没有本地索引可查，历史未知。索引损坏返回错误。
* 全新检出可直接用 `python3 -B pos --read-only discover --project 回测`，无需安装依赖或初始化索引。intent、projects、capabilities 也支持标准库查询。只读查询仅对随代码发布且通过验收的公共目录复用校验结果。私有目录、编辑后的清单或契约、需要查询本机历史的 discover 仍走完整校验。缺少依赖时停止，不忽略本机历史或私有项目。
* `--limit` 和 `--offset` 同时应用于每类记录。more 列出仍有下一页的类别。使用相同查询和页长，offset 增加一个页长继续。若只关心单一类别，仍可使用原命令。每次查询读取当时状态，跨页不保证快照一致。

在仓库根目录运行。CLI 使用 Python 3.10+、SQLite、Git 和 jsonschema。实际仿真还需要 OEAL 的 NumPy 依赖。可在虚拟环境内运行下列命令，Windows 可用 `python pos` 代替 `./pos`。

```sh
python3 -m pip install -r ecosystem/requirements.txt 'numpy>=1.26,<3'
./pos intent
./pos projects --limit 10 --offset 0
./pos capabilities --query pulse
./pos assets --query PWM
./pos status
```

上例的 assets、status 与 receipts、tasks 一样，未加 `--read-only` 时可初始化本机索引。只想知道是否已有历史时，先用 discover。按引用查询单条记录、查看 attempts、提交核验单或控制已有任务都不会创建索引。缺少索引时核实 POS_HOME 和备份，不能据此认定原任务未执行。参见[空工作区验收](../docs/ACCEPTANCE.md#缺索引时保持历史未知)。

在已有索引上，`./pos --read-only status` 一次读取各类记录数和各状态工作单数。记录数包含其他工作和历史尝试，不能用回执总数代替已完成单数。项目数和能力数来自加载的目录。查本机是否接单、工作进程是否退出，用 `./pos --read-only node status`。查具体结果用[原提交键](#命令断开后查询)。这些查询只覆盖当前 POS_HOME。

task、tasks 和 attempts 各自在[一次查询内](../docs/ACCEPTANCE.md#工作单完成时查本机状态)读取同一时点的工作单和进度。跨页或重新查询可能看到后续变化。准备执行时仍要核对准入与目标单号。

默认索引在仓库根的 `.pos/`，已忽略。长期使用可在启动前将 POS_HOME 指向自己管理的本地专用目录。POSIX 要求所有者独占目录，Windows 需本地用户 ACL。单用户边界，不加密，不开放网络服务。不要存入凭据、私信、公司或客户数据，也不要把该目录同步到其他授权域。已有公开目录不依赖私有项目。

## 从离线材料建立一次可追溯仿真

将 ARCHIVE 设为已经授权的离线证据 Git 仓库，OEAL 设为本地工程仓库，SAMPLE 为其中符合下文格式的教学时序样本 ID。先在来源项目检查暂停和授权，再用其离线校验器验证本地记录。本适配器只读当前提交的 Git 对象，忽略未提交修改，不启动采集、登录、联网回退或发布。

```sh
(cd "$ARCHIVE" && python3 tests/quality/check_evidence.py)
python3 integrations/local_catalog.py --archive "$ARCHIVE"
./pos assets --query PWM
./pos --timeout 30 study --source "$ARCHIVE" --project "$(basename "$ARCHIVE")" \
  --sample "$SAMPLE" --oeal "$OEAL" --key research-001
```

目录初始化只在第一次执行。已有 private.json 时拒绝覆盖。可按 [Project 契约](contracts/project.v1.json) 审查后补充本地数组，项目 ID 和提交须与命令匹配。来源和 OEAL 都需已有 Git 对象，缺失时显式停止。

* 读取 data/evidence.jsonl 的两个 verified_local 帧点，要求同源、周期相同、占空比不同。校验时间、归档 OCR、原媒体摘要及占空比。适配范围只覆盖这种已知格式，不自动下载文件，也不重做 OCR。
* [相邻两帧](../docs/ACCEPTANCE.md#相邻两帧来自同一份归档)的报告和媒体路径均相同且核实为完整 Git 对象 ID 时，一次提取只读取这两份文件各一次。分别核对两帧的时间、读数和声明。要求该版本在提取期间保持可用，不在两帧间再次检测文件对象的物理损坏。下次提取仍从 Git 重读。
* 采用 OEAL 0fa22bb 的 examples/pmsm_step.json 和模型模块。执行前验证四个文件的 Git 路径和 SHA-256，仅在临时导入路径加载固定代码。使用原 simulate 分段衔接，保存完整轨迹。输入中的 1 V 为实验假设。
* 结果包含 asset、source、receipt 和 check。使用新进程查询，REF 为完整 id@version，RID 为回执 ID。

```sh
./pos --read-only assets --query PWM
./pos --read-only show "$REF"
./pos --read-only trace "$REF"
./pos --read-only verify "$REF"
./pos --read-only receipt "$RID"
./pos --read-only payload "$REF"
```

verify 从本地投影独立重算，检查摘要和每个采样，不读取原模型或重新运行仿真。再次验证原始材料时使用新幂等键重新执行 study。原始材料版本变化须另行登记。完整 JSON 产物通过 payload 显式读取。不同条件不应复用同一结论。

### 前台实验期间暂停后台接单

在同一 POS_HOME 另开终端执行 `./pos node pause --key stop-001`，再用 `./pos --read-only node status` 核对。暂停限制后台核验任务。正在运行的前台 study 或下节的对照仿真仍会继续，正常结束时可提交结果。需要停止前台命令时由操作者单独中断。变更来源登记前先停止相关实验。

* 这两种纯计算在读归档、运行模型与核验轨迹时不持有索引写锁。它们共用本机 POS_HOME 中的 compute.lock 串行计算，等待上限取对应命令的 --timeout。锁由 SQLite 管理，进程关闭后释放。文件可留在原处，无需清理或备份。不要在使用中替换文件或同时运行旧版写入程序。
* 提交时再次核对请求键、模型和本地来源登记，关联的投影、依赖、回执和请求结果一起写入。目录文件与 SQLite 不构成同一事务。已提交的相同请求可用原键取回。中断且未提交的纯计算可在确认原进程已退出后显式重做。带外部操作的任务不能借用本规则。

## 用历史结果回答第二个问题

相同周期、占空比与伏秒积分下，改用恒定平均电压或把高电平移到周期末，是否保留原来的末值？只有明确需要做新实验时才启动对照。仅查询上次结果时使用上面的只读命令。

先用 reuse 核对条件，取得完整 REF。以下第一行适用于已有原始研究的本地索引，第二行适用于只有已授权私有副本的新工作区。两者选一。COMMIT 为刚复核过的副本提交，也可用 `--from-git "$STORE"` 代替 `--from-github`。OEAL 为上面的固定模型检出。

```sh
python3 integrations/oeal_compare.py run --ref "$REF" --oeal "$OEAL" --key comparison-001
python3 integrations/oeal_compare.py run --from-github --commit "$COMMIT" --ref "$REF" --oeal "$OEAL" --key comparison-002
```

原前置脉冲直接复用。新运行只计算恒定平均电压和后置脉冲，分别按 10 µs 与 5 µs 核对。输出中的 asset 为新的 RESULT，receipt 为 RID。逐点解析误差达标时只表示数值核验通过。检查每组的 resolved_front_lt_average_lt_back 判断是否支持预设次序。差距不超过两倍误差上限时不判定有区分度。

```sh
./pos --read-only trace "$RESULT"
./pos --read-only receipt "$RID"
python3 integrations/oeal_compare.py review "$RESULT"
```

review 在本地复算新增轨迹，无需 OEAL 或网络。原索引保留完整父链。使用 Git 副本时，新增的本地依赖只保存复核摘要及固定引用，复核原波形仍需原副本。新实验和该摘要均为本地候选，不上传、不改变原资产的可信等级。仅在指定理想单周期模型内解释末值，不外推长期平均电流、控制参数或实机安全边界。

## 从首周期推导稳态

重复相同输入时，周期末采样与整周期均值有什么区别？用 `python3 integrations/oeal_periodic.py --ref "$REF" --receipt "$RID"` 复核原始单周期并解析计算。只需原始实验，未保存上一步的对照也能使用。默认只读。见[使用条件、Git 副本入口和公式](../docs/PWM_PERIODIC.md)。

## 登记其他成果

Local Motion Comic 与 Pocket NAS 按[成片归档核对](../docs/MEDIA_ARCHIVE.md)关联分镜参数、成片和字幕摘要、取回证据。查 `./pos --read-only assets --query media.readback` 后可用固定版本与已取回文件离线复核。不会自动传输或发布。

QuantOs 的合成回放先查 `./pos --read-only assets --query quantos.costs`，再按[使用说明](../docs/QUANTOS.md)调用独立项目的 CLI 或复核旧回执。限定 L3 仅支持按键发起一次本机合成回放及回查，不接入后台队列。

Android Automation 先查 `./pos --read-only discover --query android-automation`，可按[框架回执复核](../docs/ANDROID_FRAMEWORK.md)核对特定预发布包与原始 JUnit 明细。只支持模拟器证据，不接入手机。

`./pos register asset FILE --key KEY` 和 `./pos register receipt FILE --key KEY` 接收[契约](contracts/README.md)限定的单个 JSON 对象。外部资产只接受 candidate，外部回执不允许自称验收通过。不会读取 location 对应的文件或 URL。已有后续版本时增补依赖关系，不覆盖旧版。

接单领域的原有 CAN FD 演示在 8210b6a 的独立项目执行。PIPELINE 为该目录，OUT 为本地私有临时目录的绝对路径。登记前比对两份完整输出的规范化摘要，包含未实测提示。文件匹配本身不能证明作者或执行过程。登记成功仍保留原命令的 asset、receipt 字段。旧索引若有不同内容的候选，须回到该版本重新核对。

```sh
(cd "$PIPELINE" && python3 -m pipeline plan examples/order.json --json > "$OUT/plan.json" &&
 python3 -m pipeline verify examples/order.json examples/evidence.demo.json --json > "$OUT/review.json")
python3 integrations/pipeline_demo.py "$OUT/plan.json" "$OUT/review.json" --key demo-001
./pos receipts --query pipeline
```

### 用已有仿真检查接单证据缺口

只想知道仿真能支持哪一步时，先查 `./pos --read-only discover --query pipeline`。取得同一份 PWM 实验的 REF 和原仿真回执 RID。下列两条命令分别使用本机记录或已有 Git 副本。都不重跑仿真，不启动设备。

```sh
python3 integrations/pipeline_pulse.py --pipeline "$PIPELINE" --ref "$REF" --receipt "$RID"
python3 -B -S integrations/pipeline_pulse.py --pipeline "$PIPELINE" --from-git "$STORE" \
  --commit "$COMMIT" --ref "$REF" --receipt "$RID"
```

在网页空工作区中，只有明确获准使用本人的私有实验时，才可将第二条命令的 `--from-git "$STORE"` 换为 `--from-github`。没有固定引用时用 `--query PWM` 检索。多个版本先确认范围。指定旧回执但本机只有其他相同结果时必须停止。需要留存对照时使用带 POS 依赖的解释器，去掉 `-S` 并加 `--key KEY`。重复调用会重新核对，登记按键去重。不会回写来源或上传对照结果。

核对原引用、回执和全部采样点后，把两组的最大绝对误差、点数和绑定摘要交给固定 Pipeline 的本地 plan、verify。原始轨迹、媒体、来源目录和客户资料不交给接单程序。用同一虚构工时和预算对照两种范围，所有价格仅作为测试条件。

若获准使用的实验只有单个文件，仍需 Git 和上述 Pipeline 固定版本。按[单文件要求](#已有实验的只读复用)独立核对，不创建索引或确认提交。

```sh
python3 -B -S integrations/pipeline_pulse.py --pipeline "$PIPELINE" \
  --from-stdin "$SHA256" --ref "$REF" --receipt "$RID" < "$FILE"
```

| 要求 | 看 comparison 中的字段 | 可以得出的结论 |
|---|---|---|
| 主机逐点核对单周期模型，误差 ≤ 1e-8 A | host_plan、host_review | quote_review 到 demo_review。只核对数值和文件，无法证明固件或硬件表现 |
| 另需两组实物台架记录 | bench_plan、bench_review | 未落实台架时 renegotiate，bench_review 为空。不得拿主机日志替代 |

本机候选保留原引用与回执。Git 来源另记录提交和副本摘要，仅建立候选依赖。没有订单批准、外部报价、实际工时或交付事实。需要真实业务流程时回到独立项目，由负责人确认。

## 一次性核验工作单

一般复核直接用[前台只读入口](#已有实验的只读复用)。只有明确要求持久交接，且当前索引已有核验所需的已验证波形、来源和仿真回执时才提交。Git 副本可按提交、引用和原回执复核，但不会登记这些本机记录，无法单独用于排队。不要补签原回执或重跑仿真来填补缺口。

两份仿真记录的[命令计时](../docs/ACCEPTANCE.md#直接复核与持久交接的成本)显示，恢复时均复用了第一组的核验结果，但总耗时仍高于直接复核。

```sh
unset JOB
./pos submit "$REF" --key handoff-001 --priority 2 --seconds 10
```

确认本次提交返回 data.persisted=true，核对 data.input，再将 data.id 赋给 JOB。无回复或失败时先[用原提交键查回](#命令断开后查询)，不要沿用旧 JOB。下面演示暂停、分步执行和继续，假定节点已获准接单，目标在可领任务中排第一。逐条核对命令结果，状态不符时停止并查询。

```sh
./pos control pause "$JOB" --key pause-001
./pos control resume "$JOB" --key resume-001
./pos worker --expect "$JOB" --max-steps 1
./pos --read-only task "$JOB"
./pos control resume "$JOB" --key resume-002
./pos worker --expect "$JOB"
./pos --read-only attempts "$JOB"
```

重复提交或控制返回原凭证，当前状态查 task，历次结果查 attempts。如有其他单排在前面，先[预览并限定任务](#预览并限定下一张单)，保留原有优先级。一次 worker 仅领取一个排队任务，按优先级再按提交顺序选择，不启动常驻服务。`--expect` 只约束当前进程领取的 ID。检查返回的任务 ID、state、progress 和回执。worker 命令成功仅表示返回了状态。

**指定原实验。** 同一份轨迹可能来自两次独立仿真。仅按 REF 提交时核对内容版本及任一匹配的原始回执。要确认某次执行，首次提交时同时传 REF 和它的原仿真回执 RID。下面以新任务为例。

```sh
./pos submit "$REF" --receipt "$RID" --key bound-001
./pos --read-only outcome --key bound-001
```

核对返回的 submission.input_receipt 和 task.spec.input_receipt 是否都是指定的 RID。后续核验自身的回执另见 receipt。绑定随任务、检查点与本机快照保存。重复提交只回放原凭证，不能更改绑定或证明回执现在仍可用。老任务没有新增字段，不能事后推断是哪次原实验。使用前将同一索引的所有执行端更新到支持此字段的版本。

### 只记得主题时找未结单

在获准查看的原权威索引中运行。用完整凭证查指定工作时仍走[按提交回复查询](#命令断开后查询)。

```sh
./pos --read-only tasks --open --query PWM
```

按工作单号、输入引用和原仿真回执号做不区分大小写的字面子串匹配。主题由这些引用中的文本确定，不搜索聊天、提交键、报告正文或全局项目。只在本机索引读取，不建库。无索引时报告 no index，无法判断历史任务。

* matched 是全部匹配数，states 按当前任务状态计数。total 是需要继续核对的条数，包含排队、正在处理、挂起、暂停、失败、结果未知等工作，也包含已标完成或取消但记录不一致的单。不能直接把 states.completed 当作核验通过的数量。
* items 按单号排序，顺序与队列优先级无关。more 为 true 时用相同查询和 --limit，--offset 增加一个页长。一次命令共享同一个只读事务，跨页可能发生变化。普通 `tasks --query` 保留原来的完整记录匹配和列表格式。
* evidence 为 checked 表示原提交与最近一次尝试的现有记录已按 [outcome](#命令断开后查询) 规则核对。state 是当前任务状态，attempt 和 receipt 是最近一次尝试与回执摘要，未尝试时两者为空。例如已重排的任务可以仍有上次 unknown 的回执。progress 是记录的步数。查询不复算轨迹、不确认进程存活、当前准入或本次授权。
* evidence 为 unconfirmed 时仅列单号和状态。例如回执缺失、旧尝试无日志或提交记录冲突。先按单号回查，保留未知，不据此执行。无法可靠匹配任务引用时整条查询失败。

需要详情时用 `./pos --read-only outcome --job "$JOB"`，核对进程用 `./pos --read-only node status --attempt "$ATTEMPT_ID"`。排队顺序另查 `node plan`。已授权核对断点许可时查下一节。不同工作即使使用同一输入和原仿真回执，结果和许可也不能互相替代。查询结果不能用来拼造提交凭证或决定执行哪一张。

### 找回本机断点许可

新会话获准查看原节点上的断点，手里没有许可号、签发键或提交文件时，可以用输入名或引用的一部分查找。比如只记得 PWM。

```sh
./pos --read-only checkpoint find --query PWM
./pos --read-only checkpoint status --grant "$GRANT"
```

第一条按签发顺序列出匹配许可。只对许可号 id、单号 job、输入 input、原仿真回执 input_receipt 进行不区分大小写的字面子串匹配。不会读取聊天、搜索所有者的键或访问其他索引。attempt 是签发针对的暂停尝试号。state 是许可状态，task_state 是当前工作单状态。查看 total、more，可用 --limit 和 --offset 分页。一次查询在同一读事务中完成，不同页之间状态可能改变。

用第二条逐个确认目标。已撤回、已失效和已领取的许可都保留在列表里。若有多个可能的目标，按已有委托核对完整输入、回执和工作单号。仍有歧义时不要任选一条。无匹配只说明本机没有匹配的许可，不能断定没有工作单。缺索引或记录不完整时停止核实，不自行创建或补发。查询不启动执行。

### 原节点的一次断点许可

发起者准备结束会话，想让另一位获准操作者在原节点续办一张已经暂停的核验单。保留唯一权威 POS_HOME，所有读写端先升级到本版，安装 ecosystem/requirements.txt。无需常驻服务。工作单须在提交时绑定原仿真回执、有干净的 1/2 检查点且节点开放。普通排队任务仍按[原顺序](#预览并限定下一张单)处理。恢复副本用[快照流程](../docs/LOCAL_RECOVERY.md#仅续办一个断点)。

所有者先用完整 submit 回复查看当前暂停尝试。核对 task.id、task.spec.input、task.spec.input_receipt 和进度。取 attempt.id 的完整值作为 ATTEMPT_ID，取 expected 的完整摘要作为 EXPECTED。生成并私下保存本次唯一的 ISSUE_KEY。只在明确允许接手人单独续办该断点时签发。

```sh
./pos --read-only checkpoint preview < "$TICKET"
./pos --read-only node status --attempt "$ATTEMPT_ID"
./pos checkpoint grant --expect "$EXPECTED" --key "$ISSUE_KEY" < "$TICKET"
./pos --read-only checkpoint status --key "$ISSUE_KEY"
```

核对 requested_worker 的尝试号、进程号和 present。只有 false 表示[本机已确认退出](#跨沙箱核对旧进程)。其他任务启动后，旧尝试可能已移出 workers。单独查询不会改变观察名单或节点准入。记录缺失、缺进程观测依赖或权限不足时不能推定已退出。

preview 不写库。签发时重查同一断点和控制记录。预览后即使没有新尝试，恢复后再次暂停、节点重配或另一次许可已经签发并撤回，旧摘要也会失效。先重新了解变化并核实授权，不能自动换用新摘要。

签发成功必须有 persisted=true。签发时任务仍暂停，不预约资源、不启动进程。即使丢失回复，也可按原签发键查 grant.id 和状态。旧键重放只返回原凭证。将许可号 GRANT、唯一权威目录和本次操作范围交给[独立接手者](../integrations/codex/README.md#凭许可号续办)。不发送提交键、签发键或数据库。许可号用于查找本机记录，持有它不能证明身份。目录权限及操作授权仍由所有者管理。

| 状态 | 含义与下一步 |
|---|---|
| granted | 仍可申请这一次前台执行。接手人获准后运行 `./pos checkpoint run "$GRANT"`。领取时在同一写事务里重查暂停版本、原回执、输入、来源、同单旧进程退出与本机准入。直接从暂停进入指定尝试，不向普通队列开放。资源不足或退出未确认时保留许可 |
| revoked | 所有者已用 `./pos checkpoint revoke "$GRANT"` 撤回。决定与领取互斥。再次签发要重新确认当前断点并使用新键 |
| stale | 任务已变动、节点受控或原索引经恢复。即便稍后重新开放，旧许可也不能用于新的暂停。先核对原工作单 |
| claimed | 至多领取一次。失联后用 `./pos --read-only checkpoint status --grant "$GRANT"` 查该次尝试和回执。重放 run 不再领取。领取后按工作单暂停或取消，资源不足会按已有门槛请求暂停。结果未知先核对，后续新尝试需另作决定 |

未消费的许可不会按时间自动过期。所有者不再需要时应撤回，节点暂停或重配也会使现有许可失效。独立进程出入观察名单不改变所有者的决定。执行仍固定在一个索引，不在复制出的数据库或并行主副本间保证唯一性。若停用此入口，先核对并撤回未用许可，等待已领取进程退出，保留索引和回执，后续可按既有控制流程处理。

### 按许可核对进程和已存结果

获准查看这张许可的进程和已存摘要时，运行前、运行后及丢失回复后都用同一条只读命令。也可将 `--grant "$GRANT"` 换成 `--key "$ISSUE_KEY"`。不加 `--evidence` 的基本查询仍只返回许可、任务和本次领取记录。

```sh
./pos --read-only checkpoint status --grant "$GRANT" --evidence
```

| 顶层 state | 另外核对的证据 |
|---|---|
| granted | 复核断点输入、来源和原仿真回执。paused_worker 对应已暂停的上次尝试。present 为 false 是该进程已退出的证据，不能据此认定整台节点可接单 |
| claimed | claimed_worker 对应 claimed_attempt.id，即使原任务已有更新的尝试。只有本次执行已完成且回执、日志和当前来源许可均符合要求时，recorded 才提供与 `outcome --recorded-cases` 相同的两个摘要 |
| revoked、stale | 不跟随其他许可或新的暂停。三个附加字段均为 null |

核对 worker 的完整 attempt、recorded_pid 和 present。进程读数是瞬时观测，其余记录来自同一次只读事务。没有适用证据的字段为 null。recorded.recomputed 为 false，查询不读轨迹、不重新运行模型。若无法核对来源或发现记录不符，不显示未核实的数值。保留原错误，按需去掉 `--evidence` 查询基本状态，勿重发执行命令。

### 预览并限定下一张单

同一工作区有多项待办时，先用 `./pos --read-only node plan` 查看本机可领取的工作。队列依优先级降序，同级按提交顺序。要确保只执行选中的单，取 selected 返回的完整 JOB，运行 `./pos worker --expect "$JOB"`。也可加 `--max-steps 1`。只有该任务仍排在所有可领任务的第一位时才会领取。条件变化导致其无法领取时返回 4，不会转去执行另一张单。普通 worker 仍领取当前首个合格任务。

* blocked_by 描述节点限制，包括所有者暂停、并发上限及资源预留。selected 为 null 时没有可领任务。预览不改变队列、不保留名额。领取使用独立事务，再核对节点条件。
* input_receipt_unavailable 表示指定的原仿真回执缺失、损坏或与资产不匹配。先核实原索引与备份。即使另有相同内容的仿真也不能替代。缺少这张回执时不会通过快照保存检查。
* candidates 为 queued 和 node_held，工作中、手动暂停和已结束的单另查 tasks。使用 --limit 和 --offset 分页，检查 more。selected 覆盖全部队列，可能在当前页之外。条目 reason 为 null 只表示该单通过预检，仍须查看节点限制和排序。
* node_held 表示节点已挂起这项工作。缺少能力、输入或来源登记时，条目显示 capability_unavailable、input_missing 或 source_unavailable。保持原单，等条件恢复。invalid_task、invalid_manifest、input_changed 和 submission_mismatch 需检查记录、版本及备份。不要改原单或跳过验收。
* 预览检查清单和本地正文是否存在，不读证据正文。实际执行时另行核对来源和正文，校验失败会留下失败记录。来源在领取前不可用时等待，不消耗尝试。若在领取后、读取前发现来源已撤下，则不读正文，保留此次失败。
* 在两组计算之间和签发通过回执前，worker 再查来源登记。最终事务还核对输入版本、两份正文和原始仿真回执。指定执行的任务必须找回原回执。仅指定内容版本的任务须有至少一份对应回执。依据丢失时即使进度为 2/2 仍可能失败，查 `outcome` 的 receipt，不凭进度断定成功。核实并修复依据后，显式 retry 会从头检查。
* 目录登记不能代替授权。注册文件与数据库不在同一事务里，检查后的外部改动仍可能发生。变更登记前应先暂停节点并核实退出。历史通过记录只描述当时的执行，不能证明当前仍可访问来源。

这里的任务均固定在原本机索引，不能据此选择外部设备、复制资产或迁移任务。

### 凭完整提交回复首次领取

发起会话已退出，保留了原权威索引和完整的 submit 成功输出 TICKET。确认获准读取凭证和本机任务，先按原件查回并预览。若另一执行端仍在等待，应先核实其状态，不重复派发。

```sh
./pos --read-only outcome --from-submit < "$TICKET"
./pos --read-only node plan
```

仅在 submission.persisted 为 true、单号和输入符合本次授权、task.state 为 queued、task.attempt 为 0、attempt 和 receipt 均为 null、selected 正是该单且本机准入通过时，才可按明确授权执行一次。

```sh
./pos worker --from-submit < "$TICKET"
./pos --read-only outcome --from-submit < "$TICKET"
```

* 本机多个索引可以有相同的单号，甚至相同的仿真回执编号。领取的写事务内重查队首、原提交、输入版本和可选的 input_receipt，要求与整份凭证一致。仅匹配单号的 `--expect` 保留原语义。两种参数互斥。
* 仅首次领取。节点拒绝、另有任务在前、凭证不符、尝试次数非零时拒绝，不改领其他单。可搭配 --max-steps 1 或 --pause-on-pressure。已经尝试过的任务即使重新排队也要另行核对与授权。回复丢失时只查回，不用领取命令探测结果。
* 读取沿用[完整提交回复的限制](#命令断开后查询)。命令不建立新索引。凭证本身不授予权限，不包含预算和优先级，不能区分完全相同的两份副本。核实权威目录、当前任务规格和执行范围仍是必要步骤。

### Linux 终端关闭后执行一次

若已有独立于发起宿主的本机终端，可从该终端检查 `./pos --read-only node plan`，仅在已授权且 selected 符合原提交凭证时，直接前台执行一次 `./pos worker --expect "$JOB"`。独立终端和原索引都要保留。见[发起宿主退出后才领取](../docs/ACCEPTANCE.md#发起宿主退出后才领取)。暂停中的单次许可走[断点流程](#原节点的一次断点许可)，不要对同一任务启动两名执行者。

**原生宿主沙箱内启动的 setsid 也可能随宿主退出。** [三组对照和接手续办](../docs/ACCEPTANCE.md#从原生宿主内部启动一次性进程)验证了这一限制。仅在支持独立进程的本机终端使用下面的方式。确认已收到 persisted=true 的提交凭证，保留提交键。先核对节点准入与 selected。JOB 取自提交凭证，必须与计划一致。

```sh
./pos --read-only node plan
setsid --fork ./pos worker --expect "$JOB" </dev/null >/dev/null 2>&1
./pos --read-only outcome --key "$SUBMIT_KEY"
```

启动命令退出仅表示发出了进程启动请求。工作进程会重新检查准入，资格变化时可能没有领取。按原键查询是否已开始、暂停、结束或结果待核对，首次查询可能早于领取。没有定时触发、守护或自动重试。实际验收限 Linux 终端与保留工作区的云端命令，无法保证网页关闭后平台保留进程、云电脑或索引。

在支持 util-linux 的 Linux 上，若宿主能保留等待命令，也可让 setsid 等到工作进程退出。沿用上面凭证和准入检查。两种启动方式只选一种，只发起一次。

```sh
setsid --fork --wait ./pos worker --expect "$JOB" </dev/null >/dev/null 2>&1
```

此时 setsid 会等工作进程退出并收回它的进程记录。核对方仍按原提交键查结果。若等待命令本身被终止，进程去留和退出码需另查。未验证这种方式能随实际终端关闭继续运行。见[原生子任务发起后的核对](../docs/ACCEPTANCE.md#发起任务结束后谁来领取)。

### 命令断开后查询

若收到 submit 的完整成功回复，在获准的私有目录原样保留这一个 JSON 文件。新会话无需原对话或提交键。在原权威 POS_HOME 选择一条查询。

```sh
./pos --read-only outcome --from-submit < "$TICKET"
./pos --read-only outcome --job "$JOB"
```

优先用第一条，从标准输入读取一个至多 8 KiB 的 pos.cli/1 成功回复。使用管道时必须正常结束输入。逐字段核对提交凭证，包括 persisted、单号、输入版本和可选的原仿真回执。第二条只适用于仅有单号的情况。两者都在同一只读事务里核对原请求、工作单规格和已存提交回复。均不返回提交键，可搭配下文的 --recorded-cases。若需[核对恢复后的点名许可](../docs/LOCAL_RECOVERY.md#点名续办没有收到回复)，另加 `--admission-key "$ONE_KEY"` 或 `--admission-snapshot "$PIN"`。

工作单号由原键导出。同一键在另一个索引中会产生相同的单号。即使完整凭证相同，也不能用来区分内容相同的两个索引或证明哪一份有权接单。先独立确认目录和授权。缺索引或找不到单号时退出 3，已有单的提交缺失、重复或不匹配时退出 4。保持未知，不扫描其他目录，不凭实验文件重建队列。点名的 `worker --expect` 遇到缺索引也不会新建空库。

保留提交用的非机密键。若提交或执行完没有收到回复，回到同一 POS_HOME 运行 `./pos --read-only outcome --key handoff-001`。只需原 submit 的键，不用重填参数。命令不新建索引、不重新提交或领取。不要根据相同输入、优先级或时间猜测工作单。

当 worker 通过标准输出管道回复时，数据库关闭后还可能等待接收端读取。全局 --timeout 同时限制这一次管道写入，默认 10 秒。超时或管道关闭时退出 5，可能没有完整 JSON。已经写入的回执仍有效。检查 outcome，不能据此推断核验失败或盲目重跑。此限制不适用于常规文件或交互终端。

| 字段 | 看什么 |
|---|---|
| submission | 原始持久化凭证与任务 ID |
| task | 当前状态、输入、进度和可用的租约信息 |
| attempt | 最近一次尝试。尚未领取时为 null。旧版缺日志时检查 legacy |
| receipt | 最近尝试的回执。未写入、暂停结束或取消结束时可为 null |

点名续办时丢失回复，用 `./pos --read-only outcome --key "$SUBMIT_KEY" --admission-key "$ONE_KEY"` 查询。另看 admission 是否对应原工作单和快照，admitted_attempt 是否与最近一次尝试相同。不要用后一次成功填补前一次未知。见[点名续办的核对步骤](../docs/LOCAL_RECOVERY.md#点名续办没有收到回复)。

需要汇报已完成核验的分组结果时，在同一命令上加 `--recorded-cases`。来源仍获准且有完整尝试日志时，recorded.cases 给出两组时序、点数、末值与最大误差。recomputed 为 false。此查询核对历史步骤和结束记录，不重新加载原始轨迹。需要重新逐点复核时按[已有实验的只读复用](#已有实验的只读复用)办理。

**录像时间和仿真时长分开报告。** frame_s 指归档视频的取帧时刻，单位为秒。每组只核验一个 PWM 周期，时长为 period_ms 毫秒。两帧对应各自从零初态开始的独立算例。duty_pct 为百分数，高电平持续毫秒数可按 `period_ms × duty_pct / 100` 推算。不得把两帧之间的时间当作模型运行时间。

例如重新排队后，task.state 可以为 queued，而最近的 attempt.state 和 receipt.execution 仍是 unknown。先看这三项分别描述哪次工作。已完成时核对任务 ID、回执和输入版本。此查询只核对已存记录，没有重跑数值验证。查不到时先核实索引、备份时间和提交键。副本缺少记录无法证明原目录没有执行。检测到记录冲突时保留原件再核对。

当前只支持本机已验证波形的纯读取核验。每组是一个步骤，单次尝试默认处理两组。`--max-steps 1` 表示最多新增一组，未完成时提交检查点，结束本次尝试并暂停。再次 resume 后启动另一个 worker。检查点与任务、输入摘要、验证器版本绑定，恢复时需要当前来源仍可用。检查 progress.reused 可知本次跳过的组数。工作单保存在本节点的 POS_HOME。保留该目录及环境才能在日后继续。私有实验副本不含工作单。

| 场景 | 操作与完成依据 |
|---|---|
| 尚未开始 | 用 control pause、resume 或 cancel。取消后不重启 |
| 正在执行 | 另一进程可用 control pause 或 cancel。pause_requested 和 cancel_requested 只是请求。worker 在步骤边界确认后退出。若步骤已检测到失败，则保留失败原因。两种情况都没有专业通过回执。进程退出和资源释放需另外核实 |
| 验证失败 | 先查 receipt 的 failure。排除问题后 control retry 在新尝试中从头核验 |
| 进程丢失 | 先看 task 的 lease。确认中断后 control reconcile 可显式登记一张单的 unknown。仅获准处理整批时，才用 `./pos recover --key "$RECOVERY_KEY"` 将**所有**租约已过期的活动尝试转为 unknown。事先保留本次唯一的新键。[断开后按原键查](#按原键核对过期处理)。不会自行重排。旧版无租约的工作需逐项核对 |
| 输出存在但回执缺失 | 即使 progress 已达 2/2 也保留 unknown。查原输入和记录，确认允许纯读取重验后才可 control recheck 或 cancel。普通 retry 被拒绝。重验从头开始，旧尝试继续可查 |

租约只限同一个本地数据库。领取时生成代次，提交步骤时刷新进度时间。连续 15 秒无新进度或超出尝试预算 5 秒时租约到期，以较早者为准。恰好到期、时钟回退至上次进度之前，都拒绝工作进程在该时刻的写入。只读查询不改变状态。时钟恢复后显示的有效性可能变化。确认丢失结果后，使用上表的核对命令持久记录 unknown，旧进程即使恢复也不能再写。

seconds 限制每次核验预算。保存步骤和签发成功回执时，在写锁内同时检查本地时间和进程内的单调计时。宽限期只允许在租约有效时处理失败或停止等结果。详见[时间边界与复测](../docs/ACCEPTANCE.md#不用等待即可验证的时间边界)。这些检查不会强制中止进程，也不提供跨机接替。

### 按原键核对过期处理

在唯一原权威 POS_HOME 里，获准查看整批时，用当时的处理键查原结果。先核实目录和索引，另一份索引也可能有相同的键和单号。需要原索引依赖。

```sh
./pos --read-only recover --status --key "$RECOVERY_KEY"
```

* key_bound 为 true 时，unknown 列出该次**新登记**为结果未知的单号。空列表表示那次没有新登记。attempts 逐项给出原尝试编号、回执号、已记录的步数和当时的结果。即使后来重验通过，也只显示当时的 unknown。
* 旧版缺少批次凭据时，key_bound 为 false，unknown 和 attempts 都为空值。查无该键或记录冲突时命令报错。上述情况均不能据此认定没执行过。不要用写命令试探或换键重发，新键会处理当时到期的所有单。
* 另获准查某张单时，用 `./pos --read-only outcome --job "$JOB"` 查当前结果。用 `./pos --read-only node status --attempt "$ATTEMPT_ID"` 核对原进程，ATTEMPT_ID 取对应的 receipt。租约到期、unknown 和步骤齐全都不能证明进程已经退出。重验仍需确认旧进程已停并另获授权。

提交、任务控制、过期处理、断点许可、节点控制与核验命令向管道写回复时，读端关闭或写入超时会退出 5。此时操作可能已经生效，按原键、许可号或原单查回。`--timeout` 对管道写回复单独计时，不限制整个命令或普通文件写入的总时长。见[断开试验](../docs/ACCEPTANCE.md#原节点过期处理的回复丢失)。

### 查看一张单的执行链

只看最新状态会漏掉之前的暂停、失败和失联。获准查看一张原节点工作单的全部尝试时，在已确认的原 `POS_HOME` 中任选一条查询。用完整的 `job-…`，或用原提交命令的成功回复文件。

```sh
./pos --read-only outcome --job "$JOB" --timeline
./pos --read-only outcome --from-submit --timeline < "$TICKET"
```

要把它交给本地只读查看器，在受控的私有目录选择一个**未使用过**的输出文件名。仅打开命令成功后写出的 JSON。另行保存 SHA-256 可供以后对照原始字节。不要把文件加入源码库或发到其它服务。

```sh
(umask 077 && set -C && ./pos --read-only outcome --job "$JOB" --timeline > "$TRACE") &&
  sha256sum "$TRACE"
```

`pos.cli/1` 成功回复的 `data.schema` 为 `pos.task-timeline/1`。同一次只读事务核对原提交、历次尝试与回执，沿用下方摘要的字段。查看器应分开显示以下信息。

* `observed.state` 是查询时的工作单状态。`observed.attempts` 以尝试号排序。第一次暂停时可能为 1/2，重新排队后该次仍为暂停。第二次从断点完成时 `completed=2`、`reused=1` 表示只新核了一组。不要把两次进度相加。
* `started_ms` 和 `finished_ms` 是原节点的登记时间（Unix 毫秒）。尚未结束时后者为空。失联尝试的结束时间是登记未知的时刻，不能用来推算停机时间或运行费用。查询区间另见 `from_ms` 和 `through_ms`。
* 按每次的 `receipt.execution` 和 `receipt.verification` 分别报告执行与核验。暂停、取消或仍在执行可以没有回执。早先的 `unknown` 在重验通过后仍保留。视图不含控制键、许可、进程号或日志正文。要看进程和资源，另获准后在原节点用 `./pos --read-only node status --attempt "$ATTEMPT_ID"` 查询，保留各自的观测时刻。

导出按[租约和预算边界](../docs/ACCEPTANCE.md#不用等待即可验证的时间边界)逐步核对已保存的毫秒时刻。执行时的单调计时无法从历史恢复。可在租约到期后登记未知。若发生时钟回拨造成时间倒序，请回到原索引核实，不能推断任务未执行。

只适用于原索引中有完整尝试记录的单张仿真核验单。超过 100 次、记录缺失或核对冲突时拒绝整份视图，不静默截断。可回到普通 `outcome` 核对最近一次，用 `attempts` 分页排查。若只需最新摘要与离线核对，使用下方 `--brief`。`--from-brief` 不接收时间线。两种文件均不证明来源或当前状态，不能领取、恢复或重放命令。独立目录中的 `pwm-…` 单另查 [portable status](../docs/PORTABLE_PWM.md#只有以前的状态回复)。

### 离线核对历史进度

换工作区后只需回答“保存时查到什么”时，可保留一张原节点工作单的历史摘要。仅在原索引尚在、获准私下保留这条记录时生成。用一个全新的私有文件路径，保留成功命令的原始字节和单独保管的 SHA-256。以下示例适用于有 sha256sum 的 shell。提交文件 TICKET 应是原命令未改写的完整成功输出。

```sh
(umask 077 && set -C && ./pos --read-only outcome --from-submit --brief < "$TICKET" > "$BRIEF") &&
  sha256sum "$BRIEF" "$TICKET"
```

没有提交文件、已确认权威目录时也可在上述查询中用 --job 或 --key 取代 --from-submit 和输入重定向。不要同时请求案例或许可。若原件缺少尝试日志，无法生成可靠摘要。改用[原索引查询](#命令断开后查询)，保留缺口。

在另一工作区只需 Python 3.10+ 和当前代码。SHA256 为先前单独留存的摘要文件校验值。若另有原提交文件校验值 SUBMIT_SHA，只运行第二条。校验值均用 64 位小写十六进制。

```sh
python3 -B -S pos --read-only outcome --from-brief "$SHA256" < "$BRIEF"
python3 -B -S pos --read-only outcome --from-brief "$SHA256" --expect-submit "$SUBMIT_SHA" < "$BRIEF"
```

* 只读标准输入，不打开索引。observed 的 from_ms 和 through_ms 是查询前后的本地时钟读数（Unix 毫秒）。其间查到的 state 与最近的 attempt、progress、receipt 分开报告。排队时上次结果仍可能未知。running 只表示当时登记的状态。看通过与否须查回执，不能只看 2/2。
* 如两个索引使用同一提交键和同一仿真键，[单号与原回执号都可能相同](../docs/ACCEPTANCE.md#原索引消失后的单张历史摘要)。submission_compared 为真表示另行比对了完整提交回复的校验值，包含输入版本。它无法区分两份完全相同的提交。摘要文件、提交文件和校验值均需私下保管，避免从待查文件本身取得预期值。
* 时间、作者和来源未经独立认证。当前状态和进程存活未知。没有重算轨迹，不携带执行权、租约或检查点，不可用于 worker、断点接续或重建队列。提供文件和读取权限不包含外发授权。只有提交回复和实验文件时无法补出过去的进度。

### 单张工作单的控制回复丢失

如果发出 `control pause` 后断线，另一人可能已恢复任务。先回到原 POS_HOME，用当时的完整工作单 ID 和**这次控制的键**查记录。只有提交键时，先用 [outcome](#命令断开后查询) 找回 ID。不要用重发判断控制有没有生效。

```sh
./pos --read-only task "$JOB" --control-key pause-001
```

* `recorded_control` 核对指定单的 pause、resume、cancel、retry、reconcile 或 recheck。action 是提交的操作。新记录把控制键、请求摘要和回复一起校验，key_bound 为 true。state 和 attempt 是提交当时的状态和尝试次数。pause_requested 和 cancel_requested 只表示请求已记下。
* 顶层的 state、attempt、progress 和 lease 是同一读事务中的当前记录。过去的 paused 和现在的 queued 可以同时成立。再用 `node plan` 看此刻的准入与排序，用 `node status` 核对进程。记录不能证明实际退出或当前仍有运行许可。
* 旧记录可按请求摘要核对动作和目标，无法排除同单同动作的回复互换。此时 key_bound 为 false，历史 state 和 attempt 留空。原记录不改写。联合摘要用于检查一致性，不认证操作人。旧程序重放新版控制时可能多看到 task_control_sha256 字段，请统一写入端的版本。
* 返回 3 时检查工作目录、备份时间、单号和键。查不到记录不能证明其他副本未执行。键属于其他单、其他类型或回执冲突时返回 4，先核对原件。整台节点的控制另用 `node status --key` 查。

## 备份与恢复工作单

`./pos snapshot save DIR` 在新目录保存本机完整索引和可选项目清单，单独保留返回的 sha256。按[同机恢复说明](../docs/LOCAL_RECOVERY.md)执行 snapshot check 与 snapshot restore，核对后才能显式接单。快照包括私有元数据和请求记录，未加密。不得放进实验副本库。恢复副本不能自动阻止原设备继续工作。

若只获准[续办一个断点](../docs/LOCAL_RECOVERY.md#仅续办一个断点)或[首次领取原排队单](../docs/LOCAL_RECOVERY.md#仅首次领取原排队单)，先核实唯一恢复目录、提交凭证和原仿真回执。仅在本版恢复产生的初始保护暂停下，所有者才可点名一次 `node resume-one`。两种用途共用一次许可。不执行整队 `node resume`。普通 `worker --expect` 不能解除暂停。

同机换 Linux 沙箱恢复时，原目录中的锁不会进入备份。若需要这种单次续办，且能停止其他写入和派发，可事先按[保留退出证据](../docs/LOCAL_RECOVERY.md#同机换-linux-沙箱前保留退出证据)选用 `snapshot save DIR --record-exits`。只补充备份前的已退出记录，不能沿用未领取的原许可。普通备份不采集这项证据。

### 跨沙箱核对旧进程

Linux 上的两个 Codex 沙箱即使共用一个本地索引，也可能看不到对方的进程，甚至有相同的进程号。**先停用旧版，再让同一索引的全部读写端使用新版。** 旧代码可能把不可见误判为退出。未升级的历史记录不会补造证据。

* PID 命名空间及本机 /proc 视图相符时，按进程号和创建时间核对。跨视图不查询那个号码。独立的 `pos worker`、`checkpoint run` 和 `node resume-one` 在领取事务提交前持有 POS_HOME 内 worker.lock 的一个字节锁，直到命令退出，包括等候回复的时间。明确持锁时按在场处理，即使无法取得内存读数。
* 跨视图须能核实原尝试的进程观测条件、锁文件身份和对应位置的释放。文件为空，由所有尝试共用。要求支持 POSIX 字节锁的本地文件系统。请保留原件，不要清理、替换、修改属性或跨设备共享。创建或加锁失败会回滚领取。只读检查不会建锁或修复锁。
* 原件缺失、身份变化、无法观测或 Linux 旧记录没有可核对的视图与锁时，跨沙箱的 present 保留 null。旧记录即使可能来自同一视图也不能猜。嵌入调用没有独立命令的寿命保证。快照不复制锁。无法确认同单旧尝试退出时，单次许可不能领取。不要为了接手一张单而放开整个节点。

见[两个方向的实测和反例](../docs/ACCEPTANCE.md#跨沙箱看不到旧进程)。锁只用于可信、单用户的本地索引，不能证明设备身份、授权或专业核验结果。

## 优先把本机留给用户

一个节点在这里指同一台机器上使用同一 POS_HOME 的 POS 核验进程。这里的暂停控制 `pos worker` 和点名恢复的尝试，不接管独立运行的专业程序、其他索引或其他设备。所有工作进程都需使用本版代码。不要让不同机器共享 SQLite 文件。

```sh
./pos --read-only node status
./pos node pause --key take-001
./pos --read-only node status
./pos node resume --key return-001
```

* 暂停在同一事务内阻止领单，排队单和新单进入 node_held，正在工作的进程收到暂停请求。等待 active 为空再核实 workers 和 watched_processes_exited。按进程号和创建时间或上节的本机锁核对。仅当受观察的原进程全部消失时该值才为 true。没有可核对的对象或缺少观测时为 null。无清理其他进程的操作。
* 独立的 `pos worker` 从领取时就受观察。任务落库、进程交付回复和进程退出是不同事件。即使任务已结束，只要进程仍在或无法确认退出，仍占用一个名额。下一次领取清理已退出的观测引用。嵌入程序直接调用 jobs.work 时，调用者的进程寿命不等于单次工作寿命，不启用这项额外观察。
* 领取权失效后，旧进程可能仍占用资源。用本版执行 recover、reconcile 或从快照恢复活动尝试时，即使 active 已空，workers 仍保留旧尝试和 recorded_pid。查看 present 与 rss_bytes，内存读数为 null 不能推断退出。尚在运行或状态未知的旧进程继续计入 max_workers，直到确认退出或处理未知观测。取消任务不会清除进程观测。升级前已结算的尝试没有补建观察记录。
* 观察失败时优先恢复 psutil 与本机可见性，再查 node status。若仍为未知且所有者另行确认原进程已退出，可先暂停节点，再由所有者用 `./pos node resume --ack-unobserved --key KEY` 恢复接单。此确认只用于未知观测，不会覆盖已知存活或仍活动的尝试，也不确认工作结果。该操作会解除整个节点的暂停。
* 恢复接单时只释放 node_held。手动暂停的任务和因暂停结束本次尝试的任务仍为 paused，须显式 control resume 才能继续。状态为 unknown 的任务不参与。失联时先按上一节核对。暂停状态跨进程持久化。
* 默认最多一项活动工作。可配置下次领取时所需的空闲空间和电源条件。以下命令仅为示例。0 关闭对应的空间门槛，`--no-require-ac` 关闭接电要求。任一明确要求的指标未知或不足时拒绝领取，检查 blocked_by。主动收回资源用 node pause。

```sh
./pos node configure --max-workers 1 --reserve-memory-mib 256 --reserve-disk-mib 128 --require-ac --key policy-001
```

### 节点控制命令没有收到回复

在同一 POS_HOME 按原键查 `node pause`、`node resume` 或 `node configure`。这一步只读。键未提交时，重发原命令可能第一次改变接单状态。已经提交时，重发成功也只返回当时的回执。

```sh
./pos --read-only node status --key take-001
```

* `recorded_control` 只描述该键在此索引里的记录。action 区分三种操作，changes 列出明确设置的资源项，包括传入后值不变的项。ack_unobserved 只说明当时有无传入确认参数。policy 为该次提交后的策略。
* 顶层 policy、tasks 和 active 取自同一次只读事务。看当前能否接单要查顶层 accepting 和 blocked_by。判断资源是否收回还要看 workers 和 watched_processes_exited。进程和资源是本机瞬时观测。
* same_generation 表示记录和当前策略的代次是否相同。settings_match 对暂停或恢复只比较 paused，对配置只比较当时指定的几项。改动后再改回也会匹配。恢复设置匹配时仍可能因资源不足或供电未知而无法接单。恢复快照本身也会暂停接单。
* key_bound 为 true 时核对了控制键、请求摘要和原回复的联合摘要。新版在原事务内保存该摘要，不另存键或改写历史。旧记录为 false，仍核对请求摘要和原策略，但无法排除同一命令的两张有效旧回执被对调。摘要检查不能认证操作者或签发者。
* 未找到索引或键时返回 3，其他请求键或核对冲突返回 4。先核实目录、键和快照时间。单独查当前状态可去掉 `--key`。不要尝试猜键来执行控制。工作单用 `outcome --key` 查原提交键，点名续办另加 `--admission-key` 查续办键。

详见[丢失控制回复后的实测](../docs/ACCEPTANCE.md#节点控制回复丢失)。

### 领取后资源不足时暂停

普通 worker 在领取时检查门槛。要让本次核验在运行期间也遵守节点已配置的内存、磁盘和电源条件，加 `--pause-on-pressure`。以下命令限定本次可执行的工作单。

```sh
./pos worker --expect "$JOB" --pause-on-pressure
./pos --read-only attempts "$JOB"
./pos --read-only node status
```

* 读取输入正文前和每组核验开始前复查。发现不足或要求的指标未知时，再采样一次。若第二次按最新策略判断仍不能继续，本次尝试保存已提交的进度，任务变成 paused。进程正常退出，无完成回执。检查实际退出和最近一次尝试的 pause_reasons，例如 memory_below_reserve、disk_below_reserve、power_unknown。所有者取消、暂停和失效的租约优先按原规则处理。
* 资源恢复不会自动恢复任务。确认仍获授权后使用 `./pos control resume "$JOB" --key KEY`，重新检查节点计划，下一次执行按需再次加该选项。先前明确暂停的其他任务不受影响。
* 仅在上述位置复查，无法中止当前步骤或阻塞的系统调用。最后一组已开始时可正常完成。保留足够空间提交检查点。该选项没有常驻轮询，不修改节点配置，不会仅因工作进程名额用满而暂停，也不改变排队的单或前台工具。

cpu_capacity 计入可见的 CPU 亲和性和 Linux cgroup v2 配额，memory_available_bytes 取可用内存与可见 cgroup 余量的较小值。这些是采样值，不能当作预留成功或硬限额。未建索引时仍可用标准库查节点，返回 index_missing，不自动初始化。未获取 GPU、温度、用户活动与模型额度，不猜测其值。

## 稳定接口与测试

命令返回 pos.cli/1 单个 JSON 对象。成功取 data，错误检查 code 和 error。0 成功，2 参数或契约错误，3 引用不存在，4 冲突、权限或完整性拒绝，5 文件、数据库、工具或超时失败。目录和索引列表支持 query、limit（1–100）与 offset。全局 --timeout 单位为秒，作用于每次本地工具和数据库锁等待。--read-only 不创建索引。intent、projects 与 capabilities 可在无索引时查询。写入使用全局幂等键，相同请求返回原结果，不同请求冲突。键不能包含机密。SQLite 在提交成功后才回传结果。

```sh
OEAL_ROOT="$OEAL" QUANTOS_ROOT="$QUANTOS" PIPELINE_ROOT="$PIPELINE" python3 -m unittest discover -s ecosystem/tests -v
bash tool/check_contracts.sh
npm --prefix services/agent_gateway test
```

未指定 OEAL_ROOT、QUANTOS_ROOT 或 PIPELINE_ROOT 时跳过相应集成测试。三者一起运行还需 Python 3.12 和 `backtrader==1.9.78.123`。CI 仅用公开演示、合成输入和已审查的真实工具。原生验收见[宿主说明](../integrations/codex/README.md)。
