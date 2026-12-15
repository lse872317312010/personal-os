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

**持久交接。** 需要跨会话、排队或跨设备时，才考虑带输入版本、验收条件、资源预算、授权与幂等键的工作单。必须收到持久化回执，任务状态与专业验收分别核对。当前接入为 L2，尚无 QuantOs 后台执行工作单。临时 CLI 成功不会启动守护进程。持续监控还需明确触发、预算、来源、停止条件和验收。

研发和 PR 权限、读取来源、持续运行、对外发送与资金操作分别管理。本接入限离线合成样例，不访问资金账户、实时行情、交易所服务、私人持仓或正式预测。不提供下单、转账、自动晋级或替代风控的接口。

## 在空工作区或已有索引中操作

先在 POS 目录查询。公共目录需要 [Python 依赖](../ecosystem/requirements.txt)。首次进入时 assets 返回 no index 表示这台节点还没有本地索引，不能据此断言其他节点没有资料。

```sh
./pos --read-only projects --query QuantOs
./pos --read-only capabilities --query quantos
./pos --read-only assets --query quantos.costs
./pos --read-only payload "$REF"
```

核对资产的 source、settings、metadata、report_sha256 和 check。来源一致且仍有原报告时，优先执行下方的 review。只有摘要时明确说明无法复核逐笔账本。不要用其他报告替换旧引用。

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

REF、RID 分别取自登记返回的 asset、receipt。登记成功表示保存了候选。查看 check.status、各 case 和原项目回执再解释成败。命令不上传文件。POS 只存规范化报告摘要值、运行参数、范围、对账摘要和失败原因。原报告不进入索引。再次 review 会从固定 Git 对象取合成 CSV，按提供的报告逐笔核对后对照已存版本，没有调用回测引擎。

## 适用范围与验证标准

* 只识别公开 120 条合成日线、5/15 均线、50 单位、等量买入持有基准、单边 2 基点滑点。允许的初始现金与单边费用（基点）组合为 (10000, 5)、(10000, 600) 和 (1, 5)。后两项专门验证费率上限及资金不足。分别保留零成本、配置成本和双倍成本的实际结果。
* 独立对账按固定示例的收盘价窗口检查信号，核对下一行开盘、滑点方向、费用、持仓、每笔现金、逐日权益、期末估值与回撤。数值绝对容差 1e-8，时间与下标须一致。其他输入、篡改、缺失场景或不能解释的错误一律拒绝。其他研究需回到专业项目另行确定标准。
* 数据在下次开盘前可见属于假设。最后按收盘估值，不补造平仓。对账无法证明报告作者、实际运行来源、真实成交、收益或流动性。回测完成、历史解释、样本外结果、前向验证、人工复盘和资金授权必须分开。本样例不改变 QuantOs 自己的 P1–P6 验收进度。
