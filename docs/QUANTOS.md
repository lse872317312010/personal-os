# 从 Personal OS 使用 QuantOs

**先确定研究问题和权限。** 例如“把演示成本翻倍，结果差多少，失败的情形有哪些？”在网页对话里，当前 Codex 可直接调用独立项目里的程序。无需额外启动一个模型会话。命令在获准的工作节点执行。在云工作区运行不会在用户的个人设备上安装程序。

## 谁负责什么

| 角色 | 责任 | 权限边界 |
|---|---|---|
| 所有者 | 决定研究目标、来源、费用、允许的节点与停止条件 | 可暂停或终止，保留最终判断和资金决定权 |
| 当前原生 Codex | 检索旧证据、提出可证伪假设、调用已授权工具、解释结果和反例 | 无权自行改评分规则、补造预测或宣布专业验收 |
| POS | 维护项目与能力目录、跨项目引用、授权范围内的摘要和工作单状态 | 不接管 QuantOs 内部队列、原始行情、预测登记或专业账本 |
| QuantOs | 管理数据质量、证据时间、预测、历史回放、验证和独立风险否决 | 保留独立 CLI、代码和数据。以[专业宪法](https://github.com/lse872317312010/QuantOs/blob/main/CONSTITUTION.md)和[专业路线](https://github.com/lse872317312010/QuantOs/blob/main/ROADMAP.md)为准 |
| 节点 | 核对权限、实际资源、环境、输入版本与本地可用性 | 可拒绝工作，不能因缺少工具而越权换源或把数据转交其他节点 |

**临时交互。** 在总控工作区先找适用结果，缺失时直接使用 QuantOs 原生工具。也可随时进入独立项目做研究，POS 离线时工具仍能运行。

**需要回查。** 限定 L3 仅支持用户明确发起的本机合成回放。短任务在前台同步执行，可在同一索引按键回查。保留直接用原程序和单独登记的方式。若需排队或跨设备，再考虑带输入版本、验收条件、预算和权限的持久工作单。尚无 QuantOs 后台执行工作单。持续监控还需明确触发、预算、来源、停止条件和验收。

研发和 PR 权限、读取来源、持续运行、对外发送与资金操作分别管理。本接入限离线合成样例，不访问资金账户、实时行情、交易所服务、私人持仓或正式预测。不提供下单、转账、自动晋级或替代风控的接口。

## 在空工作区或已有索引中操作

先在 POS 目录运行 `python3 -B pos --read-only discover --project 回测`。全新检出的公共目录仅需 Python 3.10+ 标准库。读取私有目录或已有本地索引时需要 [Python 依赖](../ecosystem/requirements.txt)。首次进入时 discover 返回 index 为 missing 或单查 assets 返回 no index，表示这台节点还没有本地索引，不能据此断言其他节点没有资料。

```sh
./pos --read-only projects --query QuantOs
./pos --read-only capabilities --query quantos
./pos --read-only assets --query quantos.costs
./pos --read-only payload "$REF"
```

核对资产的 source、正文格式和参数。现行摘要 `pos.costs/1` 包含 settings、metadata、report_sha256 和 check。来源一致且仍有原报告时，优先执行下方的 review。只有摘要时明确说明无法复核逐笔账本。不要用其他报告替换旧引用。

首次试验使用 QuantOs 的 09521714f704bf2ef53213666161b93814848081 和其原生[单标的回放说明](https://github.com/lse872317312010/QuantOs/blob/09521714f704bf2ef53213666161b93814848081/docs/research/013-backtrader.md)。只需所选项目，无需拉取全部仓库。QUANTOS 是该固定检出的路径，QPY 是独立 Python 3.12 解释器的绝对路径，安装 Backtrader 1.9.78.123（GPL-3.0-or-later）。OUT 指向已有、受限的本地试验目录，报告名每次换新。原始报告由专业项目的操作者管理。以下为 Bash 示例。

```sh
(
  cd "$QUANTOS" || exit 1
  PYTHONPATH=src "$QPY" -m quantos.backtest.cli \
    --input examples/backtrader_demo.csv --output "$OUT/costs.json" \
    --compare-costs --fee-bps 5 --slip-bps 2
)
```

QuantOs 返回 0 表示三个场景都已运行成功。1 表示部分或全部失败，保留这一次实际写出的报告与失败原因。2 表示参数、环境或目标文件有问题，停止，避免误用上次文件。只有与本次执行绑定的报告才进入登记。

```sh
python3 integrations/quantos_costs.py --quantos "$QUANTOS" register "$OUT/costs.json" --key costs-001
./pos --read-only receipt "$RID"
python3 integrations/quantos_costs.py --quantos "$QUANTOS" review "$REF" "$OUT/costs.json"
```

REF、RID 分别取自登记返回的 asset、receipt。登记成功表示保存了候选。查看 check.status、各 case 和原项目回执再解释成败。命令不上传文件。register 只存规范化报告摘要值、运行参数、范围、对账摘要和失败原因。原报告不进入新登记的索引记录。

review 从固定 Git 对象取合成 CSV，按另行提供的报告逐笔核对后对照已存版本，无需回测引擎。若本机早期开发索引中已有 `quantos.costs.v1` 原生演示报告，使用同一命令复核。此时比对两份报告的完整规范化内容。仅空白和键顺序有别时可通过，数字类型改变也会导致版本不符。复核只返回本次对账摘要，不改写旧记录、不补发回执，也不认证原执行来源。

## 按键发起和找回一次回放

当你需要比对、保留失败或担心回复丢失，在上面查过历史后，可以用这一条命令完成回放、逐笔对账和本机登记。QPY 环境另需安装 POS 依赖，QUANTOS 包含上面固定的 Git 对象。OUT 使用两仓库和 POS_HOME 之外的私有本地目录，文件系统须支持硬链接。键只用不含个人信息的标识。

```sh
"$QPY" integrations/quantos_call.py run --quantos "$QUANTOS" \
  --profile standard --output "$OUT/demo-001.json" --key demo-001
python3 integrations/quantos_call.py status --key demo-001
```

* standard 为默认演示。fee-limit 用 600 基点，insufficient-cash 用 1 单位资金。修改配置或输出路径需要新键。只读取固定 Git 对象，核对 11 个程序模块和合成日线的摘要，在临时目录运行原生模块，不加载项目工作区的改动。依赖和解释器由操作者提供，未作远程环境认证。
* 启动前核对本机准入并提交原键，原生进程限时 35 秒。只将本次新报告经核对后发布到空路径。不会覆盖已有文件。命令确认和报告验收分开。POS 返回成功表示取得结构化状态，仍须看 execution、native_exit、check.status、verification 和 failure。部分或全部失败的有效报告也会成为候选。成功报告保留 pending，不代表金融验收。
* 断线后优先在原 POS_HOME 执行 status。只需 POS 依赖，无需 QuantOs、回测引擎或原报告。它核对历史记录，无法证明外部文件当前还在。用原报告及上面的 review 复核。report_sha256 针对规范化报告，target_sha256 仅标识输出位置。索引不存明文路径、逐日账本或子进程日志。
* 同键不会再次启动。每次调用使用独立报告名。同一索引中，已提交的目标路径摘要只允许原键使用，即使原文件还没生成、后来移走或执行状态未知。另一个键争用同一目标会在启动前被拒绝，不占用新键。只比较解析父目录后按本机路径规则规范化的名称，无法识别所有文件系统别名。其他索引和外部写入者仍可能抢先写入，发布时保留硬链接防覆盖检查。
* 未找到回执时，可能还在运行，也可能已写出文件但事务未完成，均显示 unknown。遇到超时、发布冲突或对账失败，保留未知回执，不登记候选。先检查原进程和独立报告，不能用旧文件补发成功或直接换键重跑。索引遗失或回滚后不能保证去重。
* 前台调用不进入后台 worker 的并发计数。节点暂停阻止新调用，不负责终止已经启动的前台进程。强制结束可能留下临时文件。需要终止时在发起端操作并核实退出。可随时退回原生 CLI，仍可用 register 或 review。

## 已有报告但没收到结果

先查 `status --key KEY`。若报告仍在当初指定的路径，可以从同一个索引或其可信的本机恢复副本运行以下只读命令。需要 POS 依赖、Git 及原项目固定提交中的演示 CSV，无需回放引擎。

```sh
python3 integrations/quantos_call.py inspect --key demo-001 \
  --quantos "$QUANTOS" --output "$OUT/demo-001.json"
```

原生程序退出且首次逐笔核验通过后，适配器在文件写到目标路径前单独记录一次请求摘要、退出码、文件字节摘要和核验结果摘要。只读查询要求路径、文件原始字节、配置和本次对账都与该记录相符。未保存此记录的旧调用、文件缺失、链接文件、内容变化或已知写出失败时停止。旧版已有候选仍可按原来的 review 方法核对。

* `checked_native_exit` 和 `check.status` 说明原生程序的退出码与当前报告的三种成本场景。即使命令成功，也可能是 partial 或 failed。
* `bytes_match` 只说明本次读到的字节一致。相同内容可被另一进程放回，`file_origin_authenticated` 仍为 false。
* `execution`、`verification`、`receipt` 与 `asset` 沿用原索引的查询结果。回执可能稍后才写入，必要时再查 status。回执未提交时保持 unknown，不能自动接管文件、重跑或补发成功回执。

## 适用范围与验证标准

* 只识别公开 120 条合成日线、5/15 均线、50 单位、等量买入持有基准、单边 2 基点滑点。允许的初始现金与单边费用（基点）组合为 (10000, 5)、(10000, 600) 和 (1, 5)。后两项专门验证费率上限及资金不足。分别保留零成本、配置成本和双倍成本的实际结果。
* 独立对账按固定示例的收盘价窗口检查信号，核对下一行开盘、滑点方向、费用、持仓、每笔现金、逐日权益、期末估值与回撤。数值绝对容差 1e-8，时间与下标须一致。其他输入、篡改、缺失场景或不能解释的错误一律拒绝。其他研究需回到专业项目另行确定标准。
* 数据在下次开盘前可见属于假设。最后按收盘估值，不补造平仓。对账无法证明报告作者、实际运行来源、真实成交、收益或流动性。回测完成、历史解释、样本外结果、前向验证、人工复盘和资金授权必须分开。本样例不改变 QuantOs 自己的 P1–P6 验收进度。
