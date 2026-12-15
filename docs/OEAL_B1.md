# 复核 5 A 电流环的历史失败与修正

要回答“原来的 5 A 电流环实验为什么失败，后来哪次通过了”，可以直接核对 [OEAL 发布的完整记录](https://github.com/lse872317312010/open-engineering-agent-lab/tree/0fa22bb490a06822de37bea952bf38402dd369fd/evidence/toolkit/current-loop-design/2026-12-10)。原项目的固定演示有两次提案。报告顶层的成功涵盖了先失败、再修正和重复执行的一致性。只看这个字段会丢掉第一种配置的反例。

| 同步设定带宽与跟踪速率（每秒） | 稳态误差（A） | 超调（A） | 进入并保持在 2% 带内 | 电压越限 | 原项目判定 |
|---:|---:|---:|---:|---:|---|
| 50 | 2.027713 | 0 | 观测结束仍未稳定 | 0 | 未通过 |
| 2000 | 0.000129 | 0.000145 | 阶跃后 1.90 ms | 0 | 通过 |

[固定判据](https://github.com/lse872317312010/open-engineering-agent-lab/blob/6709e916ba91ad9fc2a3cecf027d9e4dd398584d/src/oeal/metrics.py)要求稳态误差不超过 0.05 A、超调不超过 0.5 A、调节时间不超过 5 ms、电压越限为零。未在时窗内稳定记为 null，不能按 0 处理。这里只比较原提案，两项设定同时改变，无法单独归因。

## 从新工作区查回

`OEAL` 指向已获准的本地 OEAL Git 仓库。需要归档提交 `0fa22bb490a06822de37bea952bf38402dd369fd` 下的 `examples/ir/foc-experiment.json` 和 `evidence/toolkit/current-loop-design/2026-12-10` 目录。缺少对象时停止。只读命令只需要 Git 和 Python 3.10+。不联网，不读取工作树改动，不运行仓库中的程序。

```sh
python3 -B -S integrations/oeal_b1.py --oeal "$OEAL"
```

1. 核对固定清单、目标与原账本五个对象的内容摘要，关联两份输入与原始轨迹、两张原验收记录和重复运行记录。每个候选保留 proposal、hypothesis、experiment_sha256、result_sha256、samples_sha256、原判定和指标。
2. 区分 archive_commit（承载公开资料的版本）和 source_commit（当时执行的版本）。原始记录可用 folder 下的 `p3/ledger/<run_record>.json` 与 `p3/ledger/<verification_record>.json` 定位。原始采样、运行机器路径和会话记录不进入本地摘要。摘要校验不能认证作者。
3. 已有 POS 契约依赖时，可用 `./pos --read-only discover --project 电流环` 查本地历史。要将本次核对保存为本地候选，在上述命令中去掉 `-S` 并增加 `--key 新键`。用 `./pos --read-only payload "$REF"` 和 `./pos --read-only receipt "$RID"` 查回。新回执仅记录历史核对，保持 pending。相同键重查时仍须能读取归档。

## 何时需要新实验

固定工况使用合成 PMSM，电阻 0.3 Ω，d、q 轴电感均为 0.8 mH。以 48 V 母线和线性平均逆变器运行 20 ms，在 1 ms 时将 q 轴指令从 0 变为 5 A，d 轴指令与负载为零。控制周期 50 µs，积分步长 5 µs，计算延迟为零。模型中 120 kHz 排程网格不能证明实际开关行为。参数速率单位是 1/s。

[零速脉冲研究](PWM_PERIODIC.md)可帮助核对电阻和电感的量纲。其输入是 d 轴开环电压，不能用该研究的周期末电流、有效值或核验回执替代 B1 的闭环 q 轴响应。两项证据各自保留。

要判断新提交、新工况或新提案是否达标，使用 OEAL 自己的 [current-loop-design](https://github.com/lse872317312010/open-engineering-agent-lab/blob/0fa22bb490a06822de37bea952bf38402dd369fd/plugins/oeal/skills/current-loop-design/SKILL.md)。先冻结目标和判据，再由原生工具在同一受保护会话内执行和验收。只读查询不重新授权旧会话，不执行控制器，不提供实机参数、稳定性证明或设备权限。复现实验和耗时见[验收记录](ACCEPTANCE.md#复用电流环的两次提案)。

## 通过是否必须同时提高两个速率

不必。在上述固定模型中，仅提高带宽也能通过。原归档将两个速率一起改变，为了区分作用，只需补做下面的两项交叉提案。带宽和跟踪速率的单位都是 1/s。

| 带宽 | 跟踪速率 | 证据 | 阶跃后 5 ms 的 q 轴电流（A） | 调节时间 | B1 |
|---:|---:|---|---:|---:|---|
| 50 | 50 | 历史失败 | 1.109433 | 未稳定 | 失败 |
| 50 | 2000 | 新提案 | 1.109433 | 未稳定 | 失败 |
| 2000 | 50 | 新提案 | 4.997342 | 1.90 ms | 通过 |
| 2000 | 2000 | 历史修正 | 4.997342 | 1.90 ms | 通过 |

固定任一带宽时，改变跟踪速率前后的 401 行、13 列采样完全相同。四组动作都没有触发电压限幅。[原控制器](https://github.com/lse872317312010/open-engineering-agent-lab/blob/0fa22bb490a06822de37bea952bf38402dd369fd/src/oeal/current_control.py#L101-L107)中，跟踪速率只影响积分状态里的限幅补偿系数。限幅前后的电压差为零时，这项修正也为零。[带宽](https://github.com/lse872317312010/open-engineering-agent-lab/blob/0fa22bb490a06822de37bea952bf38402dd369fd/src/oeal/foc.py#L121-L126)同时影响比例和积分增益。这里无法分离各增益的贡献，也无法推断发生限幅时跟踪速率的作用。

## 估算略超 5 ms 时能否淘汰候选

不能直接淘汰。理想一阶响应进入 2% 带的时间约为 `ln(50) / 带宽` 秒。对固定的跟踪速率 2000/s，预选 12 个带宽。下表在原生判定变化处比较估算和结果。原生时间从阶跃算起，5.00 ms 计为达标。

| 带宽（1/s） | 估算（ms） | 阶跃后 5 ms 的 q 轴电流（A） | 原生调节时间（ms） | B1 |
|---:|---:|---:|---:|---|
| 779 | 5.021852 | 4.899605 | 5.05 | 失败 |
| 780 | 5.015414 | 4.900094 | 5.00 | 通过 |

绝对时刻 6 ms 是从零编号的第 120 行。780/s 在该行至末行的 281 个样本都在 4.9 至 5.1 A 内，779/s 晚一个控制周期。把 780/s 的理想时间向上取整到 50 µs 网格仍为 5.05 ms，单靠这个取整无法解释差异。

在 760、775、777、778、779、780、781、782、782.4、782.41、783、800/s 中，前五组仅调节时间不合格，后七组通过。估算误判 780、781、782 和 782.4/s 为超时。这里检验的是能否直接用公式排除候选。没有证明全域单调性、最低合格带宽、最佳整定或实机性能。

## 按需复现新提案

明确需要重做离线合成实验时，先按上面的原项目 Skill 核对环境、允许的两个提案字段和固定判据。选择干净可信的 OEAL 检出 `0fa22bb490a06822de37bea952bf38402dd369fd`，含上述归档。在独立环境中以可编辑模式安装该检出。OEAL_PY 为该环境解释器的绝对路径，OUT 为两个项目外已有的个人目录。以下从 POS 根目录开始，每次只选一个模式、新的结果目录。

```sh
SCRIPT="$PWD/ecosystem/tests/b1_rates.py"
MODE=cross
(
  cd "$OEAL" || exit 1
  "$OEAL_PY" -I -B "$SCRIPT" "$MODE" "$OUT/$MODE"
)
```

* `cross` 只读核对两项归档，原提交为 `6709e916ba91ad9fc2a3cecf027d9e4dd398584d`，用新会话补做两项。若要在同一新版重做四项，单独用 `full`。用 `edge` 复现临界区的 12 项。
* 在 `data.cases` 核对 proposal、source、origin、samples_sha256、metrics 和 passed。origin 为 archive 的条目保留原判定。新结果的 iq_at_6ms_a 对应截止时刻，estimated_s 是公式估算。comparisons 中 left 和 right 为从零开始的条目序号，same_samples 只比较采样内容。
* 汇总只输出到终端。需要留存时，首次运行可在子 Shell 内先执行 `set -C` 防止覆盖，给解释器命令追加 `> "$OUT/$MODE.json"`。新记录在结果目录下的 `ledger/<run_record>.json` 和 `ledger/<verification_record>.json`，旧记录位置见上文。若中断或不一致，保留已有文件，核对后另选目录。
* 命令成功仅表示实验流程完成。逐项查看 OEAL 在同一受保护会话内返回的判定，包括失败、未稳定和验收限制。没有写入 POS 索引或签发历史验收。详见[独立复核与复用成本](ACCEPTANCE.md#复用历史提案补齐两组交叉实验)。
